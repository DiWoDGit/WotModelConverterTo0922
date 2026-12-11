from __future__ import annotations

import csv
import re
import shutil
import tempfile
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path, PurePosixPath
from typing import Iterable

from modules import config
from modules import model_converter as models
from modules import xml_converter as xml
from modules.hashing import sha256_bytes, read_json, write_json_atomic
from modules.localization import write_po


LOCALIZATION_REFERENCE = re.compile(r"""#([A-Za-z0-9_.-]+):([^\s<>'"]+)""")


def _packages(client_path: Path) -> list[Path]:
    package_root = Path(client_path) / config.PACKAGES_RELATIVE_PATH
    if not package_root.is_dir():
        return []
    return sorted(
        (item for item in package_root.rglob("*")
         if item.is_file() and item.suffix.casefold() in {".pkg", ".zip"}),
        key=lambda item: item.as_posix().casefold(),
    )


VEHICLE_CLASS_TAGS = {"lighttank", "mediumtank", "heavytank", "at-spg", "spg"}


def _normalise_model_resource_path(value: str) -> str:
    parts = models.clean_parts(value)
    while parts and parts[0].casefold() == "res":
        parts = parts[1:]
    return "/".join(parts).casefold()


def _model_target_id(value: str) -> str | None:
    parts = models.clean_parts(value)
    lowered = tuple(part.casefold() for part in parts)
    for index, part in enumerate(lowered[:-2]):
        if part != "vehicles":
            continue
        return models.canonical_vehicle_id(parts[index + 2])
    return None


def _is_machine_list_entry(node: ET.Element) -> bool:
    numeric_id = (node.findtext("id") or "").strip()
    if not numeric_id.isdigit():
        return False
    tags = set((node.findtext("tags") or "").casefold().replace(",", " ").split())
    return bool(tags & VEHICLE_CLASS_TAGS)


def _hull_model_reference(payload: bytes, description: str) -> str | None:
    try:
        readable, _representation = xml.unpack_xml_with_namespace_recovery(payload)
        root = xml.parse_xml_document(readable)
        reference = root.findtext("./hull/models/undamaged")
    except Exception as exc:
        print(
            f"[WARN] {description}: invalid vehicle config "
            f"({type(exc).__name__}: {exc})"
        )
        return None

    value = (reference or "").strip()
    if not value.casefold().endswith(".model"):
        return None
    normalised = _normalise_model_resource_path(value)
    if not normalised:
        return None
    return value


def _discover_ids(packages: list[Path]) -> dict[str, str]:
    """Discover actual list-backed vehicles and omit duplicate model variants.

    A resource directory named vehicles/<nation>/<ID> is not enough to prove
    that the ID is a tank. An ID must have a national list.xml entry with a
    known vehicle-class tag and its own top-level vehicle config containing a
    hull model reference.
    """
    list_entries: dict[tuple[str, str], str] = {}
    configs: dict[tuple[str, str], tuple[str, bytes]] = {}

    for package in packages:
        try:
            with zipfile.ZipFile(package, "r") as archive:
                for info in archive.infolist():
                    if info.is_dir():
                        continue

                    list_match = xml.vehicle_list_path_parts(info.filename)
                    if list_match:
                        nation, _relative = list_match
                        try:
                            readable, _representation = xml.unpack_xml_with_namespace_recovery(
                                archive.read(info)
                            )
                            list_root = xml.parse_xml_document(readable)
                        except Exception as exc:
                            print(
                                f"[WARN] Не удалось прочитать список машин "
                                f"{package.name}::{info.filename}: "
                                f"{type(exc).__name__}: {exc}"
                            )
                        else:
                            for entry in list(list_root):
                                model_id = models.canonical_vehicle_id(
                                    xml._xml_local_name(entry.tag)
                                )
                                if model_id is None or not _is_machine_list_entry(entry):
                                    continue
                                list_entries.setdefault(
                                    (nation.casefold(), model_id.casefold()),
                                    model_id,
                                )

                    config_match = xml.vehicle_config_path_parts(info.filename)
                    if config_match:
                        model_id, relative = config_match
                        nation = relative.parts[-2]
                        key = (nation.casefold(), model_id.casefold())
                        if key not in configs:
                            configs[key] = (
                                model_id,
                                archive.read(info),
                            )
        except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
            print(f"[WARN] Не удалось просканировать {package}: {exc}")

    candidates: list[dict] = []
    for key, model_id in list_entries.items():
        config_record = configs.get(key)
        if config_record is None:
            continue
        config_id, config_payload = config_record
        reference = _hull_model_reference(
            config_payload,
            f"{key[0]}/{config_id}",
        )
        if reference is None:
            continue
        candidates.append({
            "model_id": model_id,
            "family": model_id.split("_", 1)[0].casefold(),
            "reference": reference,
            "reference_key": _normalise_model_resource_path(reference),
            "target_id": _model_target_id(reference),
        })

    if not candidates:
        return {}

    # Read only the Hull.model resources actually referenced by candidate
    # vehicle configs. This avoids loading every model/skin/map object.
    wanted_paths = {item["reference_key"] for item in candidates}
    model_payloads: dict[str, bytes] = {}
    for package in packages:
        try:
            with zipfile.ZipFile(package, "r") as archive:
                for info in archive.infolist():
                    if info.is_dir() or not info.filename.casefold().endswith(".model"):
                        continue
                    resource_key = _normalise_model_resource_path(info.filename)
                    if resource_key not in wanted_paths or resource_key in model_payloads:
                        continue
                    try:
                        model_payloads[resource_key] = archive.read(info)
                    except (OSError, RuntimeError, zipfile.BadZipFile) as exc:
                        print(
                            f"[WARN] Не удалось прочитать модель "
                            f"{package.name}::{info.filename}: {exc}"
                        )
        except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
            print(f"[WARN] Не удалось просканировать модели в {package}: {exc}")

    family_members: dict[str, set[str]] = {}
    for item in candidates:
        family_members.setdefault(item["family"], set()).add(
            item["model_id"].casefold()
        )

    # Prefer the shortest ID (usually the canonical/base vehicle) within each
    # prefix group. Longer variants are retained only when they have their own
    # hull link and a byte-distinct Hull.model.
    candidates.sort(
        key=lambda item: (
            item["family"],
            len(item["model_id"]),
            item["model_id"].casefold(),
        )
    )
    selected: dict[str, str] = {}
    seen_links: dict[str, str] = {}
    seen_models: dict[str, list[tuple[bytes, str]]] = {}
    excluded = []

    for item in candidates:
        model_id = item["model_id"]
        key = model_id.casefold()
        family = item["family"]
        reference_key = item["reference_key"]
        target_id = item["target_id"]

        if (
            target_id
            and target_id.casefold() != key
            and target_id.casefold() in family_members[family]
        ):
            excluded.append((model_id, f"hull link points to sibling {target_id}"))
            continue

        linked_owner = seen_links.get(reference_key)
        if linked_owner is not None:
            excluded.append((model_id, f"same hull link as {linked_owner}"))
            continue

        payload = model_payloads.get(reference_key)
        if payload is not None:
            identical_owner = next(
                (
                    owner for existing, owner in seen_models.get(family, [])
                    if existing == payload
                ),
                None,
            )
            if identical_owner is not None:
                excluded.append((model_id, f"Hull.model is byte-identical to {identical_owner}"))
                continue

        selected[key] = model_id
        seen_links[reference_key] = model_id
        if payload is not None:
            seen_models.setdefault(family, []).append((payload, model_id))

    if excluded:
        print(
            f"[INFO] Excluded {len(excluded)} clone vehicle(s): "
            + "; ".join(f"{model_id} ({reason})" for model_id, reason in excluded[:20])
        )
        if len(excluded) > 20:
            print(f"[INFO] ...and {len(excluded) - 20} more clone vehicle(s)")

    return selected


def read_extract_sources(path: Path) -> dict[str, tuple[str, str]]:
    """Read extract.csv as model ID -> (canonical ID, RU/EU source client)."""
    if not path.is_file():
        raise FileNotFoundError(f"Не найден {path}. Запустите extract_gen.py для создания extract.csv.")

    result: dict[str, tuple[str, str]] = {}
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        for line_number, row in enumerate(csv.reader(stream), 1):
            if not row or not any(cell.strip() for cell in row):
                continue
            if len(row) < 2:
                raise ValueError(
                    f"{path}:{line_number}: expected two columns: ID, RU/EU"
                )
            raw_id = row[0].strip()
            raw_client = row[1].strip().upper()
            if raw_id.casefold() in {"id", "model_id", "model"}:
                if raw_client.casefold() in {"client", "region", "source"}:
                    continue
            model_id = models.canonical_vehicle_id(raw_id)
            if model_id is None:
                raise ValueError(f"{path}:{line_number}: invalid vehicle ID {raw_id!r}")
            if raw_client not in {"RU", "EU"}:
                raise ValueError(
                    f"{path}:{line_number}: client must be RU or EU, got {row[1]!r}"
                )
            key = model_id.casefold()
            previous = result.get(key)
            if previous and previous[1] != raw_client:
                raise ValueError(
                    f"{path}:{line_number}: {model_id} is assigned to both "
                    f"{previous[1]} and {raw_client}"
                )
            result.setdefault(key, (model_id, raw_client))

    if not result:
        raise ValueError(f"No valid vehicle IDs in {path}")
    return result


def generate_extract_csv(
    output_csv: Path | None = None,
    client_paths: dict[str, Path] | None = None,
    priority: str | None = None,
) -> dict:
    """Discover vehicles in RU/EU clients and save a priority-deduplicated extract.csv."""
    output_csv = Path(output_csv or config.EXTRACT_CSV)
    client_paths = client_paths or {
        "RU": config.RU_CLIENT_PATH,
        "EU": config.EU_CLIENT_PATH,
    }
    preferred = (priority or config.PRIORITY).upper()
    if preferred not in client_paths or preferred not in {"RU", "EU"}:
        raise ValueError(f"Unknown client priority: {preferred}")
    order = [preferred] + [name for name in client_paths if name != preferred]

    selected: dict[str, tuple[str, str]] = {}
    for client_name in order:
        if client_name not in {"RU", "EU"}:
            continue
        packages = _packages(Path(client_paths[client_name]))
        if not packages:
            print(f"[WARN] {client_name}: packages directory not found or empty")
            continue
        for key, model_id in _discover_ids(packages).items():
            selected.setdefault(key, (model_id, client_name))

    if not selected:
        raise ValueError("No vehicle IDs found in RU/EU client packages; extract.csv was not changed")

    rows = sorted(selected.values(), key=lambda item: item[0].casefold())
    output_csv.parent.mkdir(parents=True, exist_ok=True)
    temporary = output_csv.with_suffix(output_csv.suffix + ".tmp")
    try:
        with temporary.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(("ID", "Client"))
            writer.writerows(rows)
        temporary.replace(output_csv)
    finally:
        temporary.unlink(missing_ok=True)

    per_client = {
        client: sum(1 for _model_id, source in rows if source == client)
        for client in ("RU", "EU")
    }
    print(
        f"extract.csv generated: {len(rows)} vehicles "
        f"(RU={per_client['RU']}, EU={per_client['EU']}) -> {output_csv}"
    )
    return {"generated": len(rows), "clients": per_client, "output": str(output_csv)}


def _xml_bytes(root: ET.Element) -> bytes:
    ET.indent(root, space="  ")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True, short_empty_elements=True)


def _component_nodes(group: dict, component_index: dict) -> dict[str, list[ET.Element]]:
    config_resources = group.get("config_resources", {})
    if not config_resources:
        return {}
    rel, payload, _source = next(iter(config_resources.values()))
    readable, _representation = xml.unpack_xml_with_namespace_recovery(payload)
    vehicle_root = xml.parse_xml_document(readable)
    nation = rel.parts[-2].casefold() if len(rel.parts) >= 2 else "common"
    references = xml._component_refs_from_vehicle_config(vehicle_root)
    resolved: dict[str, dict[str, ET.Element]] = {}

    for category, category_refs in references.items():
        for component_id, inline_node in category_refs.items():
            record = xml._lookup_component_definition(component_index, nation, category, component_id)
            if record is not None:
                resolved.setdefault(category, {})[component_id.casefold()] = ET.fromstring(
                    ET.tostring(record["node"], encoding="utf-8")
                )
            elif list(inline_node) and (inline_node.text or "").strip().casefold() != "shared":
                resolved.setdefault(category, {})[component_id.casefold()] = ET.fromstring(
                    ET.tostring(inline_node, encoding="utf-8")
                )

    for gun in resolved.get("guns", {}).values():
        for shell_id in xml._shell_references_from_gun(gun):
            record = xml._lookup_component_definition(component_index, nation, "shells", shell_id)
            if record is not None:
                resolved.setdefault("shells", {})[shell_id.casefold()] = ET.fromstring(
                    ET.tostring(record["node"], encoding="utf-8")
                )

    return {
        category: [node for _key, node in sorted(nodes.items())]
        for category, nodes in resolved.items() if nodes
    }


def _referenced_localization(payloads: Iterable[bytes]) -> set[tuple[str, str]]:
    result: set[tuple[str, str]] = set()
    for payload in payloads:
        text = payload.decode("utf-8", errors="ignore")
        for match in LOCALIZATION_REFERENCE.finditer(text):
            result.add((match.group(1), match.group(2)))
    return result


def _build_source_mo_index(
    client_path: Path, packages: list[Path]
) -> dict[str, tuple[Path, str | None]]:
    """Index source catalogs once per client; extraction never rescans archives per tank."""
    candidates: dict[str, list[tuple[int, str, Path, str | None]]] = {}
    direct_root = Path(client_path) / "res" / "text"
    if direct_root.is_dir():
        for path in direct_root.rglob("*.mo"):
            domain = path.stem.casefold()
            parts = [part.casefold() for part in path.parts]
            candidates.setdefault(domain, []).append((
                0 if "ru" in parts else 1, path.as_posix().casefold(), path, None,
            ))

    for package in packages:
        try:
            with zipfile.ZipFile(package, "r") as archive:
                for info in archive.infolist():
                    if info.is_dir() or PurePosixPath(info.filename).suffix.casefold() != ".mo":
                        continue
                    domain = PurePosixPath(info.filename).stem.casefold()
                    parts = [part.casefold() for part in PurePosixPath(info.filename).parts]
                    if "lc_messages" not in parts or "text" not in parts:
                        continue
                    candidates.setdefault(domain, []).append((
                        0 if "ru" in parts else 1,
                        f"{package.as_posix().casefold()}::{info.filename.casefold()}",
                        package, info.filename,
                    ))
        except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
            print(f"[WARN] Не удалось построить индекс локализации {package}: {exc}")

    result: dict[str, tuple[Path, str | None]] = {}
    for domain, records in candidates.items():
        _priority, _sort_key, path, member = sorted(
            records, key=lambda item: (item[0], item[1])
        )[0]
        result[domain] = (path, member)
    return result


def _read_source_catalogs(
    references: set[tuple[str, str]],
    source_index: dict[str, tuple[Path, str | None]],
    catalog_cache: dict[str, dict[str, str]],
) -> dict[tuple[str, str], str]:
    wanted = {domain.casefold() for domain, _msgid in references}
    for domain in wanted:
        if domain in catalog_cache:
            continue
        source = source_index.get(domain)
        if source is None:
            catalog_cache[domain] = {}
            continue
        path, member = source
        try:
            if member is None:
                payload = path.read_bytes()
            else:
                with zipfile.ZipFile(path, "r") as archive:
                    payload = archive.read(member)
            catalog_cache[domain] = xml._read_gnu_mo_catalog(payload)
        except Exception as exc:
            print(f"[WARN] Не удалось прочитать локализацию {domain}.mo: {exc}")
            catalog_cache[domain] = {}

    return {
        (domain, msgid): catalog_cache.get(domain.casefold(), {}).get(msgid, "")
        for domain, msgid in references
    }


def _raw_external_resources(
    group: dict, index: dict[str, tuple[Path, str]]
) -> dict[str, bytes]:
    references = models.external_references_from_datasections(group.get("resources", {}))
    if not references:
        return {}
    result: dict[str, bytes] = {}
    for reference in sorted(references, key=str.casefold):
        keys = models._resource_lookup_keys(reference)
        source = next((index[key] for key in keys if key in index), None)
        if source is None:
            print(f"[WARN] Не найдена внешняя зависимость: {reference}")
            continue
        package, member = source
        try:
            with zipfile.ZipFile(package, "r") as archive:
                result[reference] = archive.read(member)
        except Exception as exc:
            print(f"[WARN] Не удалось извлечь {reference}: {exc}")
    return result


def _extract_group(
    group: dict,
    client_name: str,
    client_path: Path,
    packages: list[Path],
    component_index: dict,
    icon_index: dict,
    external_index: dict[str, tuple[Path, str]],
    localization_index: dict[str, tuple[Path, str | None]],
    localization_cache: dict[str, dict[str, str]],
    target_root: Path,
) -> tuple[dict[str, bytes], dict]:
    model_id = group["model_id"]
    files: dict[str, bytes] = {}
    raw_root = PurePosixPath(str(group.get("raw_root", "")))
    config_resources = group.get("config_resources", {})
    if config_resources:
        rel, payload, _source = next(iter(config_resources.values()))
        readable, _representation = xml.unpack_xml_with_namespace_recovery(payload)
        files["vehicle.xml"] = readable
        nation = rel.parts[-2] if len(rel.parts) >= 2 else "common"
    else:
        nation = raw_root.parts[-2] if len(raw_root.parts) >= 2 else "common"

    list_entry = group.get("list_entry")
    if list_entry:
        files["list.xml"] = list_entry["entry_xml"]

    for category, nodes in _component_nodes(group, component_index).items():
        wrapper = ET.Element("root")
        for node in nodes:
            wrapper.append(node)
        files[f"components/{category}.xml"] = _xml_bytes(wrapper)

    for rel, payload, _source in group.get("resources", {}).values():
        relative = PurePosixPath("model", *raw_root.parts, *rel.parts).as_posix()
        files[relative] = payload

    for reference, payload in _raw_external_resources(group, external_index).items():
        relative = PurePosixPath("model", *PurePosixPath(reference).parts).as_posix()
        files.setdefault(relative, payload)

    icon_report: dict = {}
    if icon_index:
        import tempfile as _tempfile
        with _tempfile.TemporaryDirectory(prefix="wot_icons_") as temporary:
            icon_root = Path(temporary)
            models.write_vehicle_icons(model_id, icon_root, icon_index, icon_report)
            for path in icon_root.rglob("*"):
                if path.is_file():
                    files[PurePosixPath("model", path.relative_to(icon_root).as_posix()).as_posix()] = path.read_bytes()

    refs = _referenced_localization(
        payload for name, payload in files.items()
        if name.endswith(".xml") and name != "list.xml"
    )
    if list_entry:
        refs.update(_referenced_localization([list_entry["entry_xml"]]))
        try:
            refs.update(
                (item["domain"], item["msgid"])
                for item in xml._extract_list_localization_refs(list_entry["entry_xml"])
            )
        except Exception:
            pass
    if refs:
        translations = _read_source_catalogs(refs, localization_index, localization_cache)
        files["text.po"] = write_po(translations)
    else:
        files["text.po"] = write_po({})

    metadata = {
        "client": client_name,
        "nation": nation,
        "resource_root": raw_root.as_posix(),
        "model_id": model_id,
    }
    return files, metadata


def extract_all(
    extracted_dir: Path | None = None,
    client_paths: dict[str, Path] | None = None,
    priority: str | None = None,
    input_csv: Path | None = None,
) -> dict:
    extracted_dir = Path(extracted_dir or config.EXTRACTED_DIR)
    input_csv = Path(input_csv or config.EXTRACT_CSV)
    requested = read_extract_sources(input_csv)

    client_paths = client_paths or {
        "RU": config.RU_CLIENT_PATH,
        "EU": config.EU_CLIENT_PATH,
    }
    preferred = (priority or config.PRIORITY).upper()
    if preferred not in client_paths:
        raise ValueError(f"Unknown client priority: {preferred}")
    order = [preferred] + [name for name in client_paths if name != preferred]

    requested_by_client: dict[str, list[tuple[str, str]]] = {}
    for key, (model_id, client_name) in requested.items():
        if client_name not in client_paths:
            raise ValueError(
                f"{input_csv}: {model_id} selects {client_name}, "
                f"but that client is not configured"
            )
        requested_by_client.setdefault(client_name, []).append((key, model_id))

    packages_by_client = {
        name: _packages(client_paths[name])
        for name in order if name in requested_by_client
    }
    selected: dict[str, tuple[str, str]] = {}
    for client_name in order:
        if client_name not in requested_by_client:
            continue
        packages = packages_by_client.get(client_name, [])
        if not packages:
            print(f"[WARN] {client_name}: packages directory not found or empty")
            continue
        discovered = _discover_ids(packages)
        for key, model_id in requested_by_client[client_name]:
            if key in discovered:
                selected[key] = (model_id, client_name)

    missing_ids = [
        model_id for key, (model_id, _client) in requested.items()
        if key not in selected
    ]
    extracted_dir.mkdir(parents=True, exist_ok=True)
    summary = {
        "requested": len(requested),
        "found": len(selected),
        "missing": missing_ids,
        "extracted": 0,
        "unchanged": 0,
        "preserved": 0,
        "clients": {},
        "errors": [],
    }
    for model_id in missing_ids:
        source = requested[model_id.casefold()][1]
        print(f"[WARN] {model_id}: not found in {source} client packages")

    for client_name in order:
        model_ids = [
            model_id for model_id, source in selected.values() if source == client_name
        ]
        if not model_ids:
            continue
        packages = packages_by_client[client_name]
        print(f"[{client_name}] extraction IDs: {len(model_ids)}")
        try:
            groups = models.load_groups_from_package_files(
                packages, {item.casefold() for item in model_ids}
            )
        except FileNotFoundError:
            groups = {}
        xml.attach_vehicle_config_xml(groups, packages, model_ids)
        xml.attach_vehicle_list_entries(groups, packages, model_ids)
        component_index = xml.build_component_definition_index(packages)
        icon_index = models.build_vehicle_icon_index(packages, model_ids)
        external_index = models.build_external_resource_index(packages)
        localization_index = _build_source_mo_index(Path(client_paths[client_name]), packages)
        localization_cache: dict[str, dict[str, str]] = {}

        best_groups: dict[str, dict] = {}
        for candidate in groups.values():
            key = candidate["model_id"].casefold()
            previous = best_groups.get(key)
            candidate_score = (
                bool(candidate.get("config_resources")),
                bool(candidate.get("resources")),
                len(candidate.get("resources", {})),
                bool(candidate.get("list_entry")),
            )
            previous_score = (
                bool(previous and previous.get("config_resources")),
                bool(previous and previous.get("resources")),
                len(previous.get("resources", {})) if previous else -1,
                bool(previous and previous.get("list_entry")),
            )
            if previous is None or candidate_score > previous_score:
                best_groups[key] = candidate

        for group in sorted(best_groups.values(), key=lambda item: item["model_id"].casefold()):
            model_id = group["model_id"]
            key = model_id.casefold()
            if selected.get(key, (None, None))[1] != client_name:
                continue
            target = extracted_dir / model_id
            try:
                payloads, metadata = _extract_group(
                    group, client_name, Path(client_paths[client_name]), packages,
                    component_index, icon_index, external_index,
                    localization_index, localization_cache, target,
                )
                hashes = {
                    name: sha256_bytes(payload)
                    for name, payload in sorted(payloads.items(), key=lambda item: item[0].casefold())
                }
                if target.exists():
                    existing = read_json(target / config.EXTRACTED_SHA_NAME)
                    previous_hashes = existing.get("files", {})
                    if not isinstance(previous_hashes, dict):
                        previous_hashes = {}

                    if previous_hashes == hashes and existing.get("metadata") == metadata:
                        summary["unchanged"] += 1
                        print(f"[{client_name}] {model_id}: already extracted; SHA matches")
                    else:
                        changed = sorted(
                            name for name in previous_hashes.keys() & hashes.keys()
                            if previous_hashes[name] != hashes[name]
                        )
                        added = sorted(hashes.keys() - previous_hashes.keys())
                        removed = sorted(previous_hashes.keys() - hashes.keys())
                        summary.setdefault("source_changes", []).append(model_id)
                        print(
                            f"[SHA MISMATCH] {model_id}: "
                            f"changed={len(changed)}, added={len(added)}, removed={len(removed)}, "
                            f"metadata_changed={existing.get('metadata') != metadata}. "
                            "Existing Extracted files were preserved."
                        )
                        for name in changed:
                            print(
                                f"  [SHA] {name}: saved={previous_hashes[name]} "
                                f"source={hashes[name]}"
                            )
                        for name in added:
                            print(f"  [SHA ADDED] {name}: source={hashes[name]}")
                        for name in removed:
                            print(f"  [SHA REMOVED] {name}: saved={previous_hashes[name]}")
                    summary["preserved"] = summary.get("preserved", 0) + 1
                    continue

                temporary = Path(tempfile.mkdtemp(prefix=f".{model_id}.", dir=extracted_dir))
                try:
                    for name, payload in payloads.items():
                        destination = temporary.joinpath(*PurePosixPath(name).parts)
                        destination.parent.mkdir(parents=True, exist_ok=True)
                        destination.write_bytes(payload)
                    write_json_atomic(temporary / config.EXTRACTED_SHA_NAME, {
                        "metadata": metadata,
                        "files": hashes,
                    })
                    if target.exists():
                        shutil.rmtree(target)
                    temporary.replace(target)
                finally:
                    if temporary.exists():
                        shutil.rmtree(temporary, ignore_errors=True)
                summary["extracted"] += 1
            except Exception as exc:
                summary["errors"].append({"model_id": model_id, "error": f"{type(exc).__name__}: {exc}"})
                print(f"[ERROR] {model_id}: {type(exc).__name__}: {exc}")
        summary["clients"][client_name] = len(model_ids)

    print(
        f"Extraction finished: extracted={summary['extracted']}, "
        f"already present={summary['preserved']}, "
        f"source SHA mismatches={len(summary.get('source_changes', []))}, "
        f"errors={len(summary['errors'])}"
    )
    return summary
