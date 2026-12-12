from __future__ import annotations

import shutil
import tempfile
import zipfile
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree as ET

from modules import config
from modules import conversion_engine, xml_converter
from modules.hashing import directory_hashes, read_json, write_json_atomic
from modules.localization import read_po, domains_from_po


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


def _write_synthetic_package(source: Path, destination: Path, model_id: str, metadata: dict) -> None:
    nation = str(metadata.get("nation") or "common")
    vehicle_root = PurePosixPath("scripts", "item_defs", "vehicles", nation)
    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        model_root = source / "model"
        if model_root.is_dir():
            for path in sorted(model_root.rglob("*"), key=lambda item: item.as_posix().casefold()):
                if path.is_file():
                    archive.write(path, path.relative_to(model_root).as_posix())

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


def _copy_tree(source: Path, destination: Path) -> None:
    if not source.is_dir():
        return
    for path in source.rglob("*"):
        if not path.is_file():
            continue
        target = destination / path.relative_to(source)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)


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
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, target)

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
            shutil.copy2(source / "text.po", temporary / "text.po")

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


def convert_all(
    extracted_dir: Path | None = None,
    converted_dir: Path | None = None,
    input_csv: Path | None = None,
    clean_output: bool = True,
) -> dict:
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
    summary = {
        "requested": len(model_ids), "converted": 0, "unchanged": 0,
        "missing": [], "failed": [],
    }

    for index, model_id in enumerate(model_ids, 1):
        source_folder = extracted_dir / model_id
        source_archive = extracted_dir / f"{model_id}.zip"
        converted_archive = converted_dir / f"{model_id}.zip"
        converted_folder = converted_dir / model_id

        if not source_archive.is_file() and not source_folder.is_dir():
            summary["missing"].append(model_id)
            print(f"[{index}/{len(model_ids)}] {model_id}: no extracted data, skipped")
            continue

        try:
            with tempfile.TemporaryDirectory(prefix=f"wot_convert_{model_id}_") as temp_name:
                temporary_root = Path(temp_name)
                if source_archive.is_file():
                    source_sha_data = _read_zip_manifest(source_archive)
                    source_hashes = source_sha_data.get("files", {})
                    metadata = source_sha_data.get("metadata", {})
                    if not isinstance(source_hashes, dict) or not source_hashes:
                        raise ValueError("missing or invalid Extracted zip manifest")
                    source_digest = _digest_from_hashes(source_hashes, metadata)
                    source = temporary_root / "extracted"
                    source.mkdir(parents=True, exist_ok=True)
                    _extract_zip_safely(source_archive, source)
                else:
                    source = source_folder
                    source_sha_data = read_json(source / config.EXTRACTED_SHA_NAME)
                    if not source_sha_data.get("files"):
                        raise ValueError("missing or invalid Extracted sha.json")
                    metadata = source_sha_data.get("metadata", {})
                    source_digest = _source_digest(source, source_sha_data)

                current = _read_zip_manifest(converted_archive) if converted_archive.is_file() else {}
                if (
                    current.get("sha256") == source_digest
                    and current.get("metadata") == metadata
                ):
                    summary["unchanged"] += 1
                    print(f"[{index}/{len(model_ids)}] {model_id}: archive unchanged")
                    continue

                package_path = temporary_root / "extracted_vehicle.zip"
                engine_output = temporary_root / "converted"
                reshaped_output = temporary_root / "reshaped"
                _write_synthetic_package(source, package_path, model_id, metadata)
                result = conversion_engine.main(
                    model_ids=[model_id],
                    output_dir=engine_output,
                    package_files=[package_path],
                    extracted_res_root=None,
                    report_path=None,
                )
                if result != 0:
                    raise RuntimeError(f"legacy conversion engine returned {result}")
                if not engine_output.exists():
                    raise RuntimeError("legacy conversion engine produced no output")
                _reshape_output(
                    engine_output, reshaped_output, model_id, metadata,
                    source, source_digest,
                )
                _write_converted_archive(
                    reshaped_output, converted_archive, source_digest, metadata
                )

            summary["converted"] += 1
            print(f"[{index}/{len(model_ids)}] {model_id}: saved {converted_archive.name}")
        except Exception as exc:
            summary["failed"].append({
                "model_id": model_id,
                "error": f"{type(exc).__name__}: {exc}",
            })
            print(f"[{index}/{len(model_ids)}] {model_id}: FAILED — {type(exc).__name__}: {exc}")

    return summary
