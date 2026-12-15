from __future__ import annotations

import contextlib
import hashlib
import json
import os
import multiprocessing
import shutil
import tempfile
import zipfile
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path, PurePosixPath
from time import perf_counter
from xml.etree import ElementTree as ET

from modules import config
from modules import conversion_engine, xml_converter
from modules.component_validation import validate_vehicle_component_references
from modules.hashing import directory_hashes, read_json, write_json_atomic
from modules.localization import read_po, write_po, domains_from_po


def _source_digest(source: Path, sha_data: dict) -> str:
    files = directory_hashes(source, excluded={config.EXTRACTED_SHA_NAME})
    metadata = sha_data.get("metadata", {})
    import hashlib
    import json
    payload = json.dumps(
        {"files": files, "metadata": metadata},
        ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _synthetic_model_resource_path(
    relative: PurePosixPath, model_id: str, nation: str
) -> PurePosixPath:
    """Place legacy/flat model branches under the canonical vehicle resource root."""
    parts = relative.parts
    if not parts:
        return relative

    branches = {
        branch.casefold() for branch in conversion_engine.models.VEHICLE_BRANCHES
    }
    if parts[0].casefold() in branches:
        return PurePosixPath("vehicles", nation, model_id, *parts)

    if (
        len(parts) > 1
        and parts[0].casefold() == model_id.casefold()
        and parts[1].casefold() in branches
    ):
        return PurePosixPath("vehicles", nation, *parts)

    if (
        len(parts) > 2
        and parts[0].casefold() == "vehicles"
        and parts[1].casefold() == model_id.casefold()
        and parts[2].casefold() in branches
    ):
        return PurePosixPath("vehicles", nation, *parts[1:])

    return relative


def _write_synthetic_package(
    source: Path,
    destination: Path,
    model_id: str,
    metadata: dict,
    xml_only: bool = False,
) -> None:
    nation_value = str(metadata.get("nation") or "common").replace("\\", "/")
    nation_parts = PurePosixPath(nation_value).parts
    if len(nation_parts) != 1 or nation_parts[0] in {"", ".", ".."}:
        raise ValueError(f"Invalid vehicle nation in extracted metadata: {nation_value!r}")
    nation = nation_parts[0]
    vehicle_root = PurePosixPath("scripts", "item_defs", "vehicles", nation)
    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_STORED) as archive:
        model_root = source / "model"
        if model_root.is_dir() and not xml_only:
            for path in sorted(model_root.rglob("*"), key=lambda item: item.as_posix().casefold()):
                if path.is_file():
                    relative = PurePosixPath(path.relative_to(model_root).as_posix())
                    if relative.is_absolute() or ".." in relative.parts:
                        raise ValueError(f"Unsafe model resource path: {relative}")
                    member = _synthetic_model_resource_path(relative, model_id, nation)
                    archive.write(path, member.as_posix())

        if xml_only:
            # A sentinel only lets discovery create the selected vehicle group.
            # The XML-only engine never reads or converts model resources.
            archive.writestr(
                PurePosixPath(
                    "vehicles", nation, model_id, "normal",
                    "__xml_reconvert__.model",
                ).as_posix(),
                b"",
            )

        vehicle_xml = source / "vehicle.xml"
        if vehicle_xml.is_file():
            archive.write(vehicle_xml, (vehicle_root / f"{model_id}.xml").as_posix())

        list_xml = source / "list.xml"
        if list_xml.is_file():
            archive.write(list_xml, (vehicle_root / "list.xml").as_posix())

        components = source / "components"
        if components.is_dir():
            for path in sorted(components.glob("*.xml"), key=lambda item: item.name.casefold()):
                archive.write(
                    path,
                    (vehicle_root / "components" / path.name).as_posix(),
                )

        po_path = source / "text.po"
        if po_path.is_file():
            entries = read_po(po_path.read_bytes())
            for domain, messages in domains_from_po(entries).items():
                archive.writestr(
                    f"text/ru/lc_messages/{domain}.mo",
                    xml_converter._write_gnu_mo_catalog(messages),
                )


def _link_or_copy_file(source: Path, destination: Path) -> None:
    """Avoid copying large immutable resources between temporary directories."""
    source = Path(source)
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(source, destination)
    except OSError:
        shutil.copy2(source, destination)


def _copy_tree(source: Path, destination: Path) -> None:
    if not source.is_dir():
        return
    for path in source.rglob("*"):
        if not path.is_file():
            continue
        target = destination / path.relative_to(source)
        _link_or_copy_file(path, target)


def _reshape_output(
    engine_output: Path,
    destination: Path,
    model_id: str,
    metadata: dict,
    source: Path,
    source_digest: str,
) -> None:
    nation = str(metadata.get("nation") or "common")
    vehicle_root = engine_output / "scripts" / "item_defs" / "vehicles" / nation
    vehicle_candidates = [
        path for path in vehicle_root.glob("*.xml")
        if path.stem.casefold() == model_id.casefold()
    ] if vehicle_root.is_dir() else []
    list_source = engine_output / "_lists" / f"{model_id}.xml"

    temporary = Path(tempfile.mkdtemp(prefix=f".{model_id}.", dir=destination.parent))
    try:
        if vehicle_candidates:
            shutil.copy2(vehicle_candidates[0], temporary / "vehicle.xml")
        if list_source.is_file():
            shutil.copy2(list_source, temporary / "list.xml")

        component_dir = temporary / "components"
        for category_dir in sorted(engine_output.glob("_*"), key=lambda item: item.name.casefold()):
            if not category_dir.is_dir() or category_dir.name.casefold() == "_lists":
                continue
            candidate = next(
                (path for path in category_dir.glob("*.xml")
                 if path.stem.casefold() == model_id.casefold()),
                None,
            )
            if candidate is None:
                continue
            component_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(candidate, component_dir / f"{category_dir.name[1:]}.xml")

        model_dir = temporary / "model"
        for path in sorted(engine_output.iterdir(), key=lambda item: item.name.casefold()):
            if path.name in {"scripts", "_lists", "text"} or path.name.startswith("_"):
                continue
            if path.is_dir():
                _copy_tree(path, model_dir / path.name)
            elif path.is_file():
                target = model_dir / path.name
                _link_or_copy_file(path, target)

        generated_mo = engine_output / "text" / "lc_messages" / f"{model_id}.mo"
        if generated_mo.is_file():
            shutil.copy2(generated_mo, temporary / "text.mo")
        elif (source / "text.po").is_file():
            entries = read_po((source / "text.po").read_bytes())
            all_messages: dict[str, str] = {}
            for (_domain, msgid), msgstr in entries.items():
                if msgid:
                    all_messages.setdefault(msgid, msgstr)
            (temporary / "text.mo").write_bytes(xml_converter._write_gnu_mo_catalog(all_messages))

        if (source / "text.po").is_file():
            entries = read_po((source / "text.po").read_bytes())
            source_list = source / "list.xml"
            if source_list.is_file():
                for ref in xml_converter._extract_list_localization_refs(source_list.read_bytes()):
                    original_key = (ref["domain"], ref["msgid"])
                    translated = entries.get(original_key)
                    if translated is None:
                        translated = next(
                            (value for (domain, msgid), value in entries.items()
                             if domain.casefold() == ref["domain"].casefold()
                             and msgid == ref["msgid"]),
                            None,
                        )
                    if translated is not None:
                        entries[(model_id, ref["msgid"])] = translated
            (temporary / "text.po").write_bytes(write_po(entries))

        write_json_atomic(temporary / config.CONVERTED_SHA_NAME, {
            "sha256": source_digest,
            "metadata": metadata,
        })
        if destination.exists():
            shutil.rmtree(destination)
        temporary.replace(destination)
    finally:
        if temporary.exists():
            shutil.rmtree(temporary, ignore_errors=True)



def _materialize_shared_textures(
    extracted_dir: Path,
    source: Path,
    shared_textures: dict[str, str],
) -> None:
    """Materialize shared DDS files exclusively from the Extracted directory."""
    if not shared_textures:
        return

    extracted_dir = Path(extracted_dir)
    source = Path(source)
    shared_archive = extracted_dir / "_shared.zip"
    if not shared_archive.is_file():
        legacy_archive = extracted_dir / "_shared.dds.zip"
        if legacy_archive.is_file():
            shared_archive = legacy_archive

    resolved: dict[str, bytes] = {}
    unresolved: dict[str, str] = {}
    safe_members: dict[str, PurePosixPath] = {}
    for member in shared_textures:
        relative = PurePosixPath(str(member).replace("\\", "/"))
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError(f"Unsafe shared texture path: {member}")
        safe_members[str(member)] = relative

    if shared_archive.is_file():
        try:
            with zipfile.ZipFile(shared_archive, "r") as archive:
                archive_members = {
                    info.filename.casefold(): info.filename
                    for info in archive.infolist()
                    if not info.is_dir()
                }
                for member, expected_hash in shared_textures.items():
                    archive_member = archive_members.get(str(member).casefold())
                    if archive_member is None:
                        unresolved[str(member)] = "missing from Extracted/_shared.zip"
                        continue
                    payload = archive.read(archive_member)
                    actual_hash = hashlib.sha256(payload).hexdigest()
                    if expected_hash and actual_hash.casefold() != str(expected_hash).casefold():
                        unresolved[str(member)] = "Extracted shared archive SHA-256 mismatch"
                        continue
                    resolved[str(member)] = payload
        except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
            unresolved = {
                str(member): f"Extracted shared archive could not be read: {type(exc).__name__}: {exc}"
                for member in shared_textures
            }
    else:
        unresolved = {
            str(member): "Extracted/_shared.zip is missing"
            for member in shared_textures
        }

    # Older Extracted layouts may keep a shared DDS inside the vehicle archive
    # or folder. This is still the same extracted source, not a package lookup.
    for member in list(unresolved):
        relative = safe_members[member]
        candidate = source.joinpath(*relative.parts)
        if not candidate.is_file():
            continue
        payload = candidate.read_bytes()
        expected_hash = str(shared_textures.get(member) or "")
        actual_hash = hashlib.sha256(payload).hexdigest()
        if expected_hash and actual_hash.casefold() != expected_hash.casefold():
            unresolved[member] = "inline Extracted resource SHA-256 mismatch"
            continue
        resolved[member] = payload
        unresolved.pop(member, None)

    if unresolved:
        details = "; ".join(
            f"{member} ({reason})" for member, reason in sorted(
                unresolved.items(), key=lambda item: item[0].casefold()
            )
        )
        raise FileNotFoundError(
            "Shared resources are missing from Extracted; conversion does not "
            f"read client packages directly: {details}"
        )

    for member, payload in resolved.items():
        relative = safe_members[member]
        target = source.joinpath(*relative.parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)


def _overlay_module_override(target: ET.Element, override: ET.Element) -> None:
    """Apply a vehicle-local module override without replacing the full shared record."""
    for name, value in override.attrib.items():
        target.set(name, value)

    override_text = (override.text or "").strip()
    if override_text and not (override_text.casefold() == "shared" and list(override)):
        if not list(override):
            target.text = override.text

    occurrences: dict[str, int] = {}
    for override_child in list(override):
        key = override_child.tag.rsplit("}", 1)[-1].casefold()
        matches = [
            child for child in list(target)
            if child.tag.rsplit("}", 1)[-1].casefold() == key
        ]
        occurrence = occurrences.get(key, 0)
        occurrences[key] = occurrence + 1
        if occurrence < len(matches):
            _overlay_module_override(matches[occurrence], override_child)
        else:
            target.append(ET.fromstring(ET.tostring(override_child, encoding="utf-8")))


def _promote_shared_modules(destination: Path) -> None:
    """Move full non-turret module definitions into shared and apply vehicle overrides."""
    vehicle_path = destination / "vehicle.xml"
    if not vehicle_path.is_file():
        return
    try:
        vehicle_root = ET.fromstring(vehicle_path.read_bytes())
    except ET.ParseError:
        return

    references = xml_converter._component_refs_from_vehicle_config(vehicle_root)
    # Chassis and turrets are ID-only catalogues in 0.9.22. Their complete
    # definitions must remain inline in vehicle.xml.
    # Shells use direct root records in 0.9.22; only these categories have <shared>.
    shared_categories = {"engines", "guns", "radios", "fueltanks"}
    components_dir = destination / "components"

    for category in sorted(shared_categories):
        component_path = components_dir / f"{category}.xml"
        component_root = None
        if component_path.is_file():
            try:
                component_root = ET.fromstring(component_path.read_bytes())
            except ET.ParseError:
                component_root = None
        if component_root is None:
            component_root = ET.Element("root")

        shared = next(
            (
                child for child in list(component_root)
                if child.tag.rsplit("}", 1)[-1].casefold() == "shared"
            ),
            None,
        )
        if shared is None:
            shared = ET.SubElement(component_root, "shared")

        # Promote complete records first. The per-vehicle refs below often
        # contain only "shared" plus a handful of overrides, not a full gun.
        for child in list(component_root):
            local_tag = child.tag.rsplit("}", 1)[-1].casefold()
            if child is shared or local_tag in {"ids", "icons", "xmlref", "xmlref_marker"}:
                continue
            existing = next(
                (
                    item for item in list(shared)
                    if item.tag.rsplit("}", 1)[-1].casefold() == local_tag
                ),
                None,
            )
            if existing is None:
                shared.append(child)
            else:
                _overlay_module_override(existing, child)
            component_root.remove(child)

        # Overlay the vehicle-specific values onto the complete shared record.
        # Only use a standalone inline node as fallback when it is a real
        # definition, not an unresolved "shared" reference with partial fields.
        for module_ref in references.get(category, {}).values():
            if not list(module_ref):
                continue
            module_id = module_ref.tag.rsplit("}", 1)[-1]
            existing = next(
                (
                    item for item in list(shared)
                    if item.tag.rsplit("}", 1)[-1].casefold() == module_id.casefold()
                ),
                None,
            )
            is_shared_reference = (module_ref.text or "").strip().casefold() == "shared"

            # Gun model and collision paths are vehicle-specific. Promoting
            # them into the shared gun catalogue makes them point at one
            # vehicle's assets for every tank using the same gun. Keep these
            # sections on the inline vehicle reference, even while the other
            # gun overrides are merged into the shared component record.
            vehicle_local_children: list[ET.Element] = []
            shared_override = module_ref
            if category == "guns":
                shared_override = ET.fromstring(
                    ET.tostring(module_ref, encoding="utf-8")
                )
                for child in list(shared_override):
                    child_name = child.tag.rsplit("}", 1)[-1].casefold()
                    if child_name in {"models", "hittester"}:
                        vehicle_local_children.append(
                            ET.fromstring(ET.tostring(child, encoding="utf-8"))
                        )
                        shared_override.remove(child)

            if existing is not None:
                _overlay_module_override(existing, shared_override)
            elif not is_shared_reference:
                shared.append(
                    ET.fromstring(ET.tostring(shared_override, encoding="utf-8"))
                )
            else:
                # A shared marker without a matching full component record is
                # unresolved. Keep its original payload intact; the conversion
                # report already marks the missing catalogue definition.
                continue

            # The legacy catalog now owns the common module definition.
            # Keep vehicle-specific models and hitTester on the inline gun ref.
            module_ref.clear()
            module_ref.text = "shared"
            for child in vehicle_local_children:
                module_ref.append(child)

        if len(list(shared)) or component_path.is_file():
            components_dir.mkdir(parents=True, exist_ok=True)
            ET.indent(component_root, space="  ")
            component_path.write_bytes(
                ET.tostring(component_root, encoding="utf-8", xml_declaration=True)
            )

    ET.indent(vehicle_root, space="  ")
    vehicle_path.write_bytes(
        ET.tostring(vehicle_root, encoding="utf-8", xml_declaration=True)
    )
    validate_vehicle_component_references(
        vehicle_path.read_bytes(), components_dir
    )

def _clear_directory(path: Path) -> None:
    """Remove only the generated output directory, never the Extracted source tree."""
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True, exist_ok=True)


def _digest_from_hashes(files: dict, metadata: dict) -> str:
    import hashlib
    import json
    payload = json.dumps(
        {"files": files, "metadata": metadata},
        ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _read_zip_manifest(path: Path) -> dict:
    try:
        with zipfile.ZipFile(path, "r") as archive:
            import json
            return json.loads(archive.read(config.EXTRACTED_SHA_NAME).decode("utf-8"))
    except (
        OSError, KeyError, UnicodeDecodeError, ValueError, zipfile.BadZipFile
    ):
        return {}


def _extract_zip_safely(archive_path: Path, destination: Path) -> None:
    with zipfile.ZipFile(archive_path, "r") as archive:
        for info in archive.infolist():
            member = PurePosixPath(info.filename)
            if member.is_absolute() or ".." in member.parts:
                raise ValueError(f"Unsafe path in {archive_path.name}: {info.filename}")
            if info.is_dir():
                continue
            target = destination.joinpath(*member.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info, "r") as source, target.open("wb") as output:
                shutil.copyfileobj(source, output, length=1024 * 1024)


def _write_converted_archive(
    source: Path, destination: Path, source_digest: str, metadata: dict
) -> None:
    import json
    import os

    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{destination.stem}.", suffix=".tmp", dir=destination.parent
    )
    os.close(descriptor)
    temporary = Path(temporary_name)
    try:
        # Converted vehicle archives are intentionally uncompressed. The editor
        # reads many small resources repeatedly while displaying and editing tanks.
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_STORED) as archive:
            for path in sorted(
                source.rglob("*"), key=lambda item: item.as_posix().casefold()
            ):
                if path.is_file():
                    archive.write(
                        path, path.relative_to(source).as_posix(),
                        compress_type=zipfile.ZIP_STORED,
                    )
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)


def _conversion_worker_count(workers: int | None, model_count: int) -> int:
    """Choose a conservative process count; WOT_CONVERT_WORKERS overrides the default."""
    if model_count < 2:
        return 1
    if workers is None:
        configured = os.environ.get("WOT_CONVERT_WORKERS", "").strip()
        if configured:
            try:
                workers = int(configured)
            except ValueError:
                workers = None
        if workers is None:
            workers = min(4, os.cpu_count() or 1)
    return max(1, min(16, int(workers), model_count))


def _convert_one_vehicle(
    extracted_dir: str,
    converted_dir: str,
    model_id: str,
    force: bool,
) -> dict:
    """Convert one vehicle in an isolated process and temporary workspace."""
    extracted_dir = Path(extracted_dir)
    converted_dir = Path(converted_dir)
    source_folder = extracted_dir / model_id
    source_archive = extracted_dir / f"{model_id}.zip"
    converted_archive = converted_dir / f"{model_id}.zip"

    if not source_archive.is_file() and not source_folder.is_dir():
        return {"model_id": model_id, "status": "missing"}

    timings = {}
    total_started = perf_counter()
    try:
        with tempfile.TemporaryDirectory(prefix=f"wot_convert_{model_id}_") as temp_name:
            temporary_root = Path(temp_name)
            phase_started = perf_counter()
            if source_archive.is_file():
                source_sha_data = _read_zip_manifest(source_archive)
                source_hashes = source_sha_data.get("files", {})
                shared_textures = source_sha_data.get("shared_textures", {})
                metadata = source_sha_data.get("metadata", {})
                if not isinstance(source_hashes, dict) or not source_hashes:
                    raise ValueError("missing or invalid Extracted zip manifest")
                if not isinstance(shared_textures, dict):
                    shared_textures = {}
                source_digest = _digest_from_hashes(
                    {**source_hashes, **shared_textures}, metadata
                )
                current = _read_zip_manifest(converted_archive) if converted_archive.is_file() else {}
                if not force and current.get("sha256") == source_digest and current.get("metadata") == metadata:
                    return {"model_id": model_id, "status": "unchanged",
                            "timings": {"manifest_check_seconds": perf_counter() - total_started}}
                source = temporary_root / "extracted"
                source.mkdir(parents=True, exist_ok=True)
                _extract_zip_safely(source_archive, source)
                _materialize_shared_textures(extracted_dir, source, shared_textures)
            else:
                source_sha_data = read_json(source_folder / config.EXTRACTED_SHA_NAME)
                if not source_sha_data.get("files"):
                    raise ValueError("missing or invalid Extracted sha.json")
                metadata = source_sha_data.get("metadata", {})
                shared_textures = source_sha_data.get("shared_textures", {})
                if not isinstance(shared_textures, dict):
                    shared_textures = {}
                source_digest = _digest_from_hashes(
                    {**source_sha_data.get("files", {}), **shared_textures}, metadata
                )
                current = _read_zip_manifest(converted_archive) if converted_archive.is_file() else {}
                if not force and current.get("sha256") == source_digest and current.get("metadata") == metadata:
                    return {"model_id": model_id, "status": "unchanged",
                            "timings": {"manifest_check_seconds": perf_counter() - total_started}}
                # Never materialize shared resources into the user's Extracted folder.
                source = temporary_root / "extracted"
                shutil.copytree(source_folder, source, copy_function=_link_or_copy_file)
                _materialize_shared_textures(extracted_dir, source, shared_textures)

            timings["source_materialization_seconds"] = perf_counter() - phase_started
            package_path = temporary_root / "extracted_vehicle.zip"
            engine_output = temporary_root / "converted"
            reshaped_output = temporary_root / "reshaped"
            engine_report_path = temporary_root / "conversion-report.json"
            engine_log_path = temporary_root / "conversion.log"
            phase_started = perf_counter()
            _write_synthetic_package(source, package_path, model_id, metadata)
            timings["synthetic_package_seconds"] = perf_counter() - phase_started
            phase_started = perf_counter()
            with open(os.devnull, "w", encoding="utf-8") as sink:
                with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
                    try:
                        result = conversion_engine.main(
                            model_ids=[model_id],
                            output_dir=engine_output,
                            package_files=[package_path],
                            extracted_res_root=None,
                            report_path=engine_report_path,
                            log_path=engine_log_path,
                            audit_output=False,
                        )
                    except SystemExit as exc:
                        detail = str(exc.code if exc.code is not None else "")
                        if "не найдены деревья ресурсов" in detail.casefold():
                            return {
                                "model_id": model_id,
                                "status": "no_model",
                                "reason": detail or "No model resources found",
                            }
                        raise RuntimeError(
                            f"legacy conversion engine exited: {detail or 'unknown reason'}"
                        ) from exc

            timings["conversion_engine_seconds"] = perf_counter() - phase_started
            if not engine_output.exists():
                raise RuntimeError("legacy conversion engine produced no output directory")
            generated_files = [path for path in engine_output.rglob("*") if path.is_file()]
            if not generated_files:
                report_data = read_json(engine_report_path) if engine_report_path.is_file() else {}
                vehicles = report_data.get("vehicles", [])
                details = []
                for item in vehicles:
                    details.extend(
                        str(error.get("error") or error)
                        for error in item.get("errors", [])
                    )
                detail = "; ".join(details[:5]) or "no converted resources were generated"
                raise RuntimeError(
                    f"legacy conversion engine returned {result} without output: {detail}"
                )

            report_data = read_json(engine_report_path) if engine_report_path.is_file() else {}
            vehicle_report = next(
                (
                    item for item in report_data.get("vehicles", [])
                    if str(item.get("model_id", "")).casefold() == model_id.casefold()
                ),
                {},
            )
            engine_summary = report_data.get("summary", {})
            timings["engine_phases_seconds"] = engine_summary.get(
                "performance_seconds", {}
            )
            timings["vehicle_stages_seconds"] = vehicle_report.get(
                "timings_seconds", {}
            )
            timings["collision_stages_seconds"] = [
                item.get("timings_seconds", {})
                for item in vehicle_report.get("havok_conversions", [])
            ]
            timings["opencl"] = [
                item.get("bsp2_acceleration", {})
                for item in vehicle_report.get("havok_conversions", [])
            ]
            timings["resource_performance_counts"] = vehicle_report.get(
                "performance_counts", {}
            )
            timings["slowest_dds"] = vehicle_report.get(
                "dds_performance", []
            )[:5]
            timings["slowest_models"] = vehicle_report.get(
                "model_performance", []
            )[:5]
            timings["slowest_tracks"] = vehicle_report.get(
                "track_performance", []
            )[:5]
            engine_errors = [
                str(error.get("error") or error.get("reason") or error)
                for error in vehicle_report.get("errors", [])
            ]
            if result != 0 and not engine_errors:
                engine_errors.append(
                    f"legacy conversion engine returned {result}; inspect conversion log"
                )

            blocking_conversion_errors = []
            for issue in vehicle_report.get("errors", []):
                detail = (
                    str(issue.get("error") or issue.get("reason") or "")
                    if isinstance(issue, dict) else str(issue)
                ).casefold()
                if (
                    "vehicle config xml conversion failed" in detail
                    or "unresolved shared" in detail
                    or "missing shared combat component definitions" in detail
                ):
                    blocking_conversion_errors.append(detail)

            if engine_errors:
                report_errors = vehicle_report.get("errors", [])
                if not report_errors:
                    report_errors = [{"error": error} for error in engine_errors]
                report_dir = converted_dir / "_reports"
                report_dir.mkdir(parents=True, exist_ok=True)
                write_json_atomic(report_dir / f"{model_id}.json", {
                    "model_id": model_id,
                    "status": vehicle_report.get("status", "failed"),
                    "errors": report_errors,
                    "omitted": vehicle_report.get("omitted", []),
                    "warnings": vehicle_report.get("warnings", []),
                    "converted": vehicle_report.get("converted", []),
                })

            if blocking_conversion_errors:
                timings["total_seconds"] = perf_counter() - total_started
                return {
                    "model_id": model_id,
                    "status": "partial",
                    "error_count": len(engine_errors),
                    "errors": engine_errors[:10],
                    "timings": timings,
                }

            phase_started = perf_counter()
            _reshape_output(
                engine_output, reshaped_output, model_id, metadata,
                source, source_digest,
            )
            timings["reshape_output_seconds"] = perf_counter() - phase_started
            phase_started = perf_counter()
            _promote_shared_modules(reshaped_output)
            timings["promote_modules_seconds"] = perf_counter() - phase_started
            phase_started = perf_counter()
            _write_converted_archive(
                reshaped_output, converted_archive, source_digest, metadata
            )
            timings["write_archive_seconds"] = perf_counter() - phase_started

        timings["total_seconds"] = perf_counter() - total_started
        if engine_errors:
            return {"model_id": model_id, "status": "partial",
                    "error_count": len(engine_errors), "errors": engine_errors[:10],
                    "timings": timings}
        return {"model_id": model_id, "status": "converted", "timings": timings}
    except SystemExit as exc:
        timings["total_seconds"] = perf_counter() - total_started
        return {"model_id": model_id, "status": "failed",
                "error": f"SystemExit: {exc.code}", "timings": timings}
    except Exception as exc:
        timings["total_seconds"] = perf_counter() - total_started
        return {"model_id": model_id, "status": "failed",
                "error": f"{type(exc).__name__}: {exc}", "timings": timings}


def convert_all(
    extracted_dir: Path | None = None,
    converted_dir: Path | None = None,
    input_csv: Path | None = None,
    clean_output: bool = False,
    force: bool = False,
    workers: int | None = None,
) -> dict:
    """Convert all requested vehicles; both CLI and Asset Editor use this pipeline.

    Vehicles are independent archives, so each worker owns its temporary engine
    output and writes only its own Converted/<vehicle>.zip. This keeps the
    converter's existing per-vehicle output semantics while allowing CPU-heavy
    Havok/XML work to run concurrently.
    """
    extracted_dir = Path(extracted_dir or config.EXTRACTED_DIR)
    converted_dir = Path(converted_dir or config.CONVERTED_DIR)
    input_csv = Path(input_csv or config.INPUT_CSV)
    model_ids = conversion_engine.models.read_model_ids(input_csv)
    if not model_ids:
        raise ValueError(f"No valid vehicle IDs in {input_csv}")

    extracted_resolved = extracted_dir.resolve()
    converted_resolved = converted_dir.resolve()
    if (
        extracted_resolved == converted_resolved
        or extracted_resolved in converted_resolved.parents
        or converted_resolved in extracted_resolved.parents
    ):
        raise ValueError(
            "Extracted and Converted paths must be separate; "
            "clean conversion must never delete extracted originals"
        )

    if clean_output:
        _clear_directory(converted_dir)
    else:
        converted_dir.mkdir(parents=True, exist_ok=True)

    worker_count = _conversion_worker_count(workers, len(model_ids))
    print(
        f"Конвертация {len(model_ids)} машин; параллельных процессов: "
        f"{worker_count}"
    )
    summary = {
        "requested": len(model_ids), "converted": 0, "unchanged": 0,
        "partial": [], "missing": [], "no_model": [], "failed": [],
    }

    def record_result(index: int, result: dict) -> None:
        model_id = result.get("model_id") or model_ids[index - 1]
        status = result.get("status")
        if status == "converted":
            summary["converted"] += 1
            print(f"[{index}/{len(model_ids)}] {model_id}: saved {model_id}.zip")
        elif status == "unchanged":
            summary["unchanged"] += 1
            print(f"[{index}/{len(model_ids)}] {model_id}: archive unchanged")
        elif status == "partial":
            summary["converted"] += 1
            details = result.get("errors", [])
            summary["partial"].append({
                "model_id": model_id,
                "error_count": result.get("error_count", len(details)),
                "errors": details,
            })
            print(
                f"[{index}/{len(model_ids)}] {model_id}: saved partial archive "
                f"({result.get('error_count', len(details))} resource errors; "
                f"details: Converted/_reports/{model_id}.json)"
            )
        elif status == "missing":
            summary["missing"].append(model_id)
            print(f"[{index}/{len(model_ids)}] {model_id}: no extracted data, skipped")
        elif status == "no_model":
            summary["no_model"].append({
                "model_id": model_id,
                "reason": result.get("reason", "No model resources found"),
            })
            print(f"[{index}/{len(model_ids)}] {model_id}: no model resources, skipped")
        else:
            summary["failed"].append({
                "model_id": model_id,
                "error": result.get("error", "unknown conversion worker error"),
            })
            print(
                f"[{index}/{len(model_ids)}] {model_id}: FAILED — "
                f"{result.get('error', 'unknown conversion worker error')}"
            )
        timings = result.get("timings") or {}
        if timings:
            summary.setdefault("vehicle_timings", {})[model_id] = timings
            compact = ", ".join(
                f"{name}={value:.2f}s"
                for name, value in timings.items()
                if isinstance(value, (int, float))
            )
            print(f"  [TIME] {model_id}: {compact}")
            for key in ("engine_phases_seconds", "vehicle_stages_seconds",
                        "collision_stages_seconds", "opencl",
                        "resource_performance_counts", "slowest_dds",
                        "slowest_models", "slowest_tracks"):
                detail = timings.get(key)
                if detail:
                    print(
                        f"  [TIME DETAIL] {model_id} {key}: "
                        f"{json.dumps(detail, ensure_ascii=False, sort_keys=True)}"
                    )

    tasks = [
        (str(extracted_dir), str(converted_dir), model_id, force)
        for model_id in model_ids
    ]
    if worker_count == 1:
        for index, task in enumerate(tasks, 1):
            record_result(index, _convert_one_vehicle(*task))
    else:
        # Use spawn on every platform. The web editor runs jobs from HTTP
        # threads; forking a threaded server can inherit unsafe runtime state.
        context = multiprocessing.get_context("spawn")
        with ProcessPoolExecutor(
            max_workers=worker_count, mp_context=context
        ) as executor:
            futures = {
                executor.submit(_convert_one_vehicle, *task): index
                for index, task in enumerate(tasks, 1)
            }
            for future in as_completed(futures):
                index = futures[future]
                try:
                    result = future.result()
                except Exception as exc:
                    result = {
                        "model_id": model_ids[index - 1],
                        "status": "failed",
                        "error": f"{type(exc).__name__}: {exc}",
                    }
                record_result(index, result)

    # Keep summary arrays deterministic even though worker completion order varies.
    input_order = {model_id.casefold(): index for index, model_id in enumerate(model_ids)}
    summary["partial"].sort(
        key=lambda item: input_order.get(
            str(item.get("model_id") or "").casefold(), len(input_order)
        )
    )
    summary["missing"].sort(key=lambda value: input_order.get(value.casefold(), len(input_order)))
    summary["no_model"].sort(
        key=lambda item: input_order.get(
            str(item.get("model_id") or "").casefold(), len(input_order)
        )
    )
    summary["failed"].sort(
        key=lambda item: input_order.get(
            str(item.get("model_id") or "").casefold(), len(input_order)
        )
    )
    return summary



_RECONVERSION_ROOT_FILES = {"vehicle.xml", "list.xml", "text.po"}


def _reconversion_source_name(member_name: str) -> str | None:
    member = PurePosixPath(member_name.replace("\\", "/"))
    if member.is_absolute() or ".." in member.parts:
        raise ValueError(f"Unsafe Extracted archive path: {member_name}")
    if len(member.parts) == 1 and member.name.casefold() in _RECONVERSION_ROOT_FILES:
        return member.name.casefold()
    if (
        len(member.parts) == 2
        and member.parts[0].casefold() == "components"
        and member.suffix.casefold() == ".xml"
    ):
        return PurePosixPath("components", member.name).as_posix()
    return None


def _copy_reconversion_source_file(source: Path, member_name: str, payload: bytes) -> None:
    relative = _reconversion_source_name(member_name)
    if relative is None:
        return
    destination = source.joinpath(*PurePosixPath(relative).parts)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(payload)


def _reconversion_source(
    extracted_dir: Path,
    model_id: str,
    workspace: Path,
    progress=None,
) -> tuple[Path, dict, str]:
    """Read only XML inputs needed for reconversion; skip models/textures entirely."""
    from tqdm import tqdm

    progress = progress or tqdm
    source_archive = next(
        (
            path for path in extracted_dir.glob("*.zip")
            if path.stem.casefold() == model_id.casefold()
        ),
        None,
    )
    source_folder = next(
        (
            path for path in extracted_dir.iterdir()
            if path.is_dir() and path.name.casefold() == model_id.casefold()
        ),
        None,
    )
    if source_archive is None and source_folder is None:
        raise FileNotFoundError(f"Extracted source for {model_id} was not found")

    source = workspace / "extracted"
    source.mkdir(parents=True, exist_ok=True)
    if source_archive is not None:
        source_manifest = _read_zip_manifest(source_archive)
        source_hashes = source_manifest.get("files", {})
        metadata = source_manifest.get("metadata", {})
        shared_textures = source_manifest.get("shared_textures", {})
        if not isinstance(source_hashes, dict) or not source_hashes:
            raise ValueError(f"{model_id}: Extracted archive has no valid sha.json files manifest")
        if not isinstance(metadata, dict):
            raise ValueError(f"{model_id}: Extracted archive metadata is invalid")
        if not isinstance(shared_textures, dict):
            shared_textures = {}
        with zipfile.ZipFile(source_archive, "r") as archive:
            members = archive.infolist()
            with progress(
                members,
                desc=f"  XML-источники {model_id}",
                unit="entry",
                leave=False,
                dynamic_ncols=True,
            ) as bar:
                for info in bar:
                    if info.is_dir():
                        continue
                    target_name = _reconversion_source_name(info.filename)
                    if target_name is None:
                        continue
                    _copy_reconversion_source_file(
                        source, target_name, archive.read(info)
                    )
    else:
        source_manifest = read_json(source_folder / config.EXTRACTED_SHA_NAME)
        source_hashes = source_manifest.get("files", {})
        metadata = source_manifest.get("metadata", {})
        shared_textures = source_manifest.get("shared_textures", {})
        if not isinstance(source_hashes, dict) or not source_hashes:
            raise ValueError(f"{model_id}: Extracted folder has no valid sha.json files manifest")
        if not isinstance(metadata, dict):
            raise ValueError(f"{model_id}: Extracted folder metadata is invalid")
        if not isinstance(shared_textures, dict):
            shared_textures = {}

        source_files = [
            path for name in ("vehicle.xml", "list.xml", "text.po")
            if (path := source_folder / name).is_file()
        ]
        component_dir = source_folder / "components"
        if component_dir.is_dir():
            source_files.extend(
                path for path in component_dir.glob("*.xml") if path.is_file()
            )
        with progress(
            source_files,
            desc=f"  XML-источники {model_id}",
            unit="file",
            leave=False,
            dynamic_ncols=True,
        ) as bar:
            for path in bar:
                relative = path.relative_to(source_folder).as_posix()
                _copy_reconversion_source_file(source, relative, path.read_bytes())

    source_digest = _digest_from_hashes(
        {**source_hashes, **shared_textures}, metadata
    )
    return source, metadata, source_digest


def _read_archive_payloads(path: Path, progress=None) -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    with zipfile.ZipFile(path, "r") as archive:
        members = archive.infolist()
        iterator = (
            progress(
                members,
                desc=f"  Чтение {path.name}",
                unit="entry",
                leave=False,
                dynamic_ncols=True,
            )
            if progress is not None else members
        )
        for info in iterator:
            if info.is_dir():
                continue
            member = PurePosixPath(info.filename)
            if member.is_absolute() or ".." in member.parts:
                raise ValueError(f"Unsafe path in {path.name}: {info.filename}")
            files[info.filename] = archive.read(info)
    return files



def _reconversion_xml_updates(generated_dir: Path) -> dict[str, bytes]:
    """Select only per-vehicle XML; never copy models, MO, PNG or binary resources."""
    updates: dict[str, bytes] = {}
    for path in sorted(
        generated_dir.rglob("*.xml"),
        key=lambda item: item.relative_to(generated_dir).as_posix().casefold(),
    ):
        relative = PurePosixPath(path.relative_to(generated_dir).as_posix())
        is_vehicle_xml = (
            len(relative.parts) == 1
            and relative.name.casefold() in {"vehicle.xml", "list.xml"}
        )
        is_component_xml = (
            len(relative.parts) == 2
            and relative.parts[0].casefold() == "components"
            and relative.suffix.casefold() == ".xml"
        )
        if is_vehicle_xml or is_component_xml:
            updates[relative.as_posix()] = path.read_bytes()

    if not any(name.casefold() == "vehicle.xml" for name in updates):
        raise ValueError("XML reconversion did not produce vehicle.xml")
    return updates


def _merge_reconversion_archive(
    existing_files: dict[str, bytes],
    generated_dir: Path,
    generated_manifest: dict | None = None,
) -> tuple[dict[str, bytes], int]:
    """Overlay XML on an existing archive and preserve every non-XML payload."""
    files = dict(existing_files)
    updates = _reconversion_xml_updates(generated_dir)
    files.update(updates)

    component_payloads = {
        name: payload
        for name, payload in files.items()
        if PurePosixPath(name).parent.as_posix().casefold() == "components"
        and PurePosixPath(name).suffix.casefold() == ".xml"
    }
    validate_vehicle_component_references(files["vehicle.xml"], component_payloads)

    manifest: dict = {}
    try:
        stored = json.loads(files.get(config.CONVERTED_SHA_NAME, b"{}").decode("utf-8"))
        if isinstance(stored, dict):
            manifest = stored
    except (UnicodeDecodeError, ValueError):
        pass
    if isinstance(generated_manifest, dict):
        for key in ("sha256", "metadata"):
            if key in generated_manifest:
                manifest[key] = generated_manifest[key]
    manifest["files"] = {
        name: hashlib.sha256(payload).hexdigest()
        for name, payload in files.items()
        if name != config.CONVERTED_SHA_NAME
    }
    files[config.CONVERTED_SHA_NAME] = json.dumps(
        manifest, ensure_ascii=False, sort_keys=True, indent=2
    ).encode("utf-8")
    return files, len(updates)


def _write_archive_payloads_atomic(
    target: Path,
    files: dict[str, bytes],
    progress=None,
) -> None:
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{target.stem}.", suffix=".tmp", dir=target.parent
    )
    os.close(descriptor)
    temporary = Path(temporary_name)
    try:
        with zipfile.ZipFile(
            temporary, "w", compression=zipfile.ZIP_STORED
        ) as archive:
            names = sorted(files, key=str.casefold)
            iterator = (
                progress(
                    names,
                    desc=f"  Запись {target.name}",
                    unit="entry",
                    leave=False,
                    dynamic_ncols=True,
                )
                if progress is not None else names
            )
            for name in iterator:
                safe = PurePosixPath(name)
                if safe.is_absolute() or ".." in safe.parts:
                    raise ValueError(f"Unsafe archive path: {name}")
                archive.writestr(
                    name, files[name], compress_type=zipfile.ZIP_STORED
                )
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)


def _is_vehicle_archive(path: Path) -> bool:
    try:
        with zipfile.ZipFile(path, "r") as archive:
            names = {
                PurePosixPath(info.filename).as_posix().casefold()
                for info in archive.infolist() if not info.is_dir()
            }
        return "vehicle.xml" in names
    except (OSError, zipfile.BadZipFile, RuntimeError):
        return False


def reconvert_archives(
    extracted_dir: Path | None = None,
    converted_dir: Path | None = None,
    vehicle_res_dir: Path | None = None,
    model_ids: list[str] | None = None,
    dry_run: bool = False,
) -> dict:
    """Refresh XML in existing archives and show progress for every expensive stage."""
    from tqdm import tqdm

    extracted_dir = Path(extracted_dir or config.EXTRACTED_DIR)
    converted_dir = Path(converted_dir or config.CONVERTED_DIR)
    vehicle_res_dir = Path(
        vehicle_res_dir or (config.OUTPUT_DIR / "VehicleRes")
    )
    print("XML-переконвертация запущена", flush=True)
    print(f"Extracted: {extracted_dir}", flush=True)
    print(f"Converted: {converted_dir}", flush=True)
    print(f"VehicleRes: {vehicle_res_dir}", flush=True)

    requested_keys = {
        str(value).strip().casefold()
        for value in (model_ids or [])
        if str(value).strip()
    }
    archive_candidates: list[Path] = []
    with tqdm(
        desc="[1/8] Сканирование папок с ZIP",
        unit="zip",
        dynamic_ncols=True,
    ) as scan_bar:
        for directory in (converted_dir, vehicle_res_dir):
            if not directory.is_dir():
                continue
            for archive in directory.glob("*.zip"):
                if archive.is_file():
                    archive_candidates.append(archive)
                    scan_bar.update(1)

    targets_by_id: dict[str, list[Path]] = {}
    display_ids: dict[str, str] = {}
    with tqdm(
        total=len(archive_candidates),
        desc="[2/8] Проверка архивов техники",
        unit="zip",
        dynamic_ncols=True,
    ) as bar:
        for archive in archive_candidates:
            bar.set_postfix_str(archive.name, refresh=False)
            key = archive.stem.casefold()
            if requested_keys and key not in requested_keys:
                bar.update(1)
                continue
            if _is_vehicle_archive(archive):
                targets_by_id.setdefault(key, []).append(archive)
                display_ids.setdefault(key, archive.stem)
            bar.update(1)

    if model_ids:
        requested = []
        seen = set()
        for value in model_ids:
            model_id = str(value).strip()
            key = model_id.casefold()
            if model_id and key not in seen:
                requested.append(model_id)
                seen.add(key)
    else:
        requested = sorted(display_ids.values(), key=str.casefold)

    summary = {
        "requested": len(requested),
        "updated_archives": 0,
        "updated_xml_files": 0,
        "dry_run": bool(dry_run),
        "missing_archives": [],
        "missing_sources": [],
        "failed": [],
    }
    package_data: dict[str, dict] = {}
    usable_ids: list[str] = []

    with tempfile.TemporaryDirectory(prefix="wot_xml_reconvert_") as temporary_name:
        workspace_root = Path(temporary_name)
        package_root = workspace_root / "source_packages"
        package_root.mkdir(parents=True, exist_ok=True)

        print(f"Найдено архивов техники: {len(display_ids)}; к обработке: {len(requested)}", flush=True)

        # Stage 3: read only the source XML files. Model trees and binary resources
        # are intentionally not extracted from Output/Extracted.
        with tqdm(
            total=len(requested),
            desc="[3/8] Чтение XML-источников",
            unit="машина",
            dynamic_ncols=True,
        ) as bar:
            for model_id in requested:
                bar.set_postfix_str(model_id, refresh=False)
                if conversion_engine.models.canonical_vehicle_id(model_id) is None:
                    summary["failed"].append({
                        "model_id": model_id,
                        "error": "Invalid vehicle ID",
                    })
                    bar.update(1)
                    continue
                targets = targets_by_id.get(model_id.casefold(), [])
                if not targets:
                    summary["missing_archives"].append(model_id)
                    bar.update(1)
                    continue
                try:
                    source_workspace = workspace_root / "sources" / model_id
                    source_workspace.mkdir(parents=True, exist_ok=True)
                    source, metadata, source_digest = _reconversion_source(
                        extracted_dir, model_id, source_workspace, progress=tqdm
                    )
                    package_data[model_id.casefold()] = {
                        "model_id": model_id,
                        "source": source,
                        "metadata": metadata,
                        "source_digest": source_digest,
                        "targets": targets,
                    }
                    usable_ids.append(model_id)
                except FileNotFoundError as exc:
                    summary["missing_sources"].append({
                        "model_id": model_id, "reason": str(exc),
                    })
                except Exception as exc:
                    summary["failed"].append({
                        "model_id": model_id,
                        "error": f"{type(exc).__name__}: {exc}",
                    })
                bar.update(1)

        # Stage 3: build tiny XML-only input packages for the converter.
        with tqdm(
            total=len(usable_ids),
            desc="[4/8] Подготовка XML-пакетов",
            unit="машина",
            dynamic_ncols=True,
        ) as bar:
            for model_id in usable_ids:
                bar.set_postfix_str(model_id, refresh=False)
                item = package_data[model_id.casefold()]
                try:
                    package_path = package_root / f"{model_id}.zip"
                    _write_synthetic_package(
                        item["source"], package_path, model_id,
                        item["metadata"], xml_only=True
                    )
                    item["package"] = package_path
                except Exception as exc:
                    summary["failed"].append({
                        "model_id": model_id,
                        "error": f"{type(exc).__name__}: {exc}",
                    })
                bar.update(1)

        usable_ids = [
            model_id for model_id in usable_ids
            if "package" in package_data[model_id.casefold()]
        ]

        engine_output = workspace_root / "xml_output"
        engine_report = workspace_root / "xml_report.json"
        engine_log = workspace_root / "xml_reconvert.log"
        engine_result = 0
        if usable_ids:
            # Stage 5: conversion_engine.main displays its own per-vehicle tqdm.
            try:
                engine_result = conversion_engine.main(
                    model_ids=usable_ids,
                    output_dir=engine_output,
                    package_files=[
                        package_data[model_id.casefold()]["package"]
                        for model_id in usable_ids
                    ],
                    report_path=engine_report,
                    log_path=engine_log,
                    audit_output=False,
                    xml_only=True,
                )
            except Exception as exc:
                for model_id in usable_ids:
                    summary["failed"].append({
                        "model_id": model_id,
                        "error": f"{type(exc).__name__}: {exc}",
                    })
                engine_result = 1

        report_payload = read_json(engine_report) if engine_report.is_file() else {}
        report_by_id = {
            str(item.get("model_id") or "").casefold(): item
            for item in report_payload.get("vehicles", [])
            if isinstance(item, dict)
        }

        # Stage 6: reshape converted XML and run the shared-component validator.
        ready: dict[str, dict] = {}
        reshaped_root = workspace_root / "reshaped"
        reshaped_root.mkdir(parents=True, exist_ok=True)
        with tqdm(
            total=len(usable_ids),
            desc="[6/8] Проверка и подготовка XML",
            unit="машина",
            dynamic_ncols=True,
        ) as bar:
            for model_id in usable_ids:
                bar.set_postfix_str(model_id, refresh=False)
                item = package_data[model_id.casefold()]
                vehicle_report = report_by_id.get(model_id.casefold())
                if not vehicle_report or vehicle_report.get("status") != "complete":
                    detail = (
                        "; ".join(
                            str(error.get("error") or error)
                            for error in (vehicle_report or {}).get("errors", [])
                        )
                        or f"XML converter returned {engine_result}"
                    )
                    summary["failed"].append({
                        "model_id": model_id,
                        "error": detail,
                    })
                    bar.update(1)
                    continue

                try:
                    reshaped = reshaped_root / model_id
                    _reshape_output(
                        engine_output, reshaped, model_id,
                        item["metadata"], item["source"],
                        item["source_digest"],
                    )
                    _promote_shared_modules(reshaped)
                    generated_manifest = read_json(
                        reshaped / config.CONVERTED_SHA_NAME
                    )
                    ready[model_id.casefold()] = {
                        **item,
                        "reshaped": reshaped,
                        "generated_manifest": generated_manifest,
                    }
                except Exception as exc:
                    summary["failed"].append({
                        "model_id": model_id,
                        "error": f"{type(exc).__name__}: {exc}",
                    })
                bar.update(1)

        # Stage 7: read each existing ZIP, merge only XML, and validate before
        # any archive for that vehicle is replaced.
        archive_count = sum(
            len(item["targets"]) for item in ready.values()
        )
        prepared_by_id: dict[str, list[tuple[Path, dict[str, bytes], int]]] = {}
        with tqdm(
            total=archive_count,
            desc="[7/8] Проверка существующих ZIP",
            unit="archive",
            dynamic_ncols=True,
        ) as bar:
            for model_id, item in ready.items():
                model_prepared = []
                model_failed = False
                for target in item["targets"]:
                    bar.set_postfix_str(target.name, refresh=False)
                    try:
                        existing_files = _read_archive_payloads(
                            target, progress=tqdm
                        )
                        updated_files, changed_count = _merge_reconversion_archive(
                            existing_files, item["reshaped"],
                            item["generated_manifest"],
                        )
                        model_prepared.append((target, updated_files, changed_count))
                    except Exception as exc:
                        summary["failed"].append({
                            "model_id": model_id,
                            "error": f"{target.name}: {type(exc).__name__}: {exc}",
                        })
                        model_failed = True
                    bar.update(1)
                if model_prepared and not model_failed:
                    prepared_by_id[model_id] = model_prepared

        # Stage 7: atomically replace each archive after its validation succeeded.
        save_count = sum(len(items) for items in prepared_by_id.values())
        with tqdm(
            total=save_count,
            desc="[8/8] Сохранение обновлённых ZIP",
            unit="archive",
            dynamic_ncols=True,
        ) as bar:
            for model_id, prepared in prepared_by_id.items():
                for target, updated_files, changed_count in prepared:
                    bar.set_postfix_str(target.name, refresh=False)
                    if not dry_run:
                        _write_archive_payloads_atomic(
                            target, updated_files, progress=tqdm
                        )
                    summary["updated_archives"] += 1
                    summary["updated_xml_files"] += changed_count
                    bar.update(1)

    summary["missing_archives"].sort(key=str.casefold)
    summary["missing_sources"].sort(key=lambda item: item["model_id"].casefold())
    summary["failed"].sort(key=lambda item: item["model_id"].casefold())
    print(
        "XML-переконвертация завершена: "
        f"архивов={summary['updated_archives']}, "
        f"XML-файлов={summary['updated_xml_files']}, "
        f"ошибок={len(summary['failed'])}, "
        f"без архива={len(summary['missing_archives'])}, "
        f"без исходника={len(summary['missing_sources'])}",
        flush=True,
    )
    return summary

