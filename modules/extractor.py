from __future__ import annotations

import csv
import hashlib
from contextlib import ExitStack
import json
import os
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


LOCALIZATION_REFERENCE = re.compile(r"#([A-Za-z0-9_.-]+):([A-Za-z0-9_.-]+)")
CUSTOMIZATION_ASSET_EXTENSIONS = {
    ".dds", ".png", ".tga", ".jpg", ".jpeg", ".webp", ".bmp", ".track",
}
CUSTOMIZATION_ASSET_REFERENCE = re.compile(
    r"(?i)(?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+\.(?:dds|png|tga|jpe?g|webp|bmp|track)"
)


def _packages(client_path: Path) -> list[Path]:
    package_root = Path(client_path) / config.PACKAGES_RELATIVE_PATH
    if not package_root.is_dir():
        return []
    return sorted(
        (item for item in package_root.rglob("*")
         if item.is_file() and item.suffix.casefold() in {".pkg", ".zip"}),
        key=lambda item: item.as_posix().casefold(),
    )


def _vehicle_catalogue_member(member_name: str) -> str | None:
    """Return vehicle catalogues and all new-client customization XML paths."""
    parts = models.clean_parts(member_name)
    lowered = tuple(part.casefold() for part in parts)

    for index in range(len(parts) - 2):
        marker = lowered[index:index + 3]
        if marker == ("scripts", "item_defs", "customization"):
            tail = parts[index + 3:]
            if not tail or not tail[-1].casefold().endswith(".xml"):
                continue
            if any(part in {"", ".", ".."} for part in tail):
                continue
            return PurePosixPath(
                "scripts", "item_defs", "customization", *tail
            ).as_posix()

        if marker == ("scripts", "item_defs", "vehicles"):
            tail = parts[index + 3:]
            if len(tail) != 2:
                continue
            nation, filename = tail
            nation_key = nation.casefold()
            filename_key = filename.casefold()
            if (
                filename_key == "customization.xml"
                or (nation_key == "common" and filename_key == "player_emblems.xml")
            ):
                return PurePosixPath(
                    "scripts", "item_defs", "vehicles", nation_key, filename_key
                ).as_posix()
    return None


def _extract_catalogue_sources(
    extracted_dir: Path,
    packages_by_client: dict[str, list[Path]],
    client_order: list[str],
) -> dict[str, dict]:
    """Materialize vehicle and customization XML into Extracted/_catalogues."""
    catalogue_root = Path(extracted_dir) / "_catalogues"
    if catalogue_root.is_symlink() or catalogue_root.is_file():
        catalogue_root.unlink()
    elif catalogue_root.exists():
        shutil.rmtree(catalogue_root)
    catalogue_root.mkdir(parents=True, exist_ok=True)

    sources: dict[str, dict] = {}
    for client_name in client_order:
        for package in packages_by_client.get(client_name, []):
            try:
                with zipfile.ZipFile(package, "r") as archive:
                    for info in archive.infolist():
                        if info.is_dir():
                            continue
                        relative = _vehicle_catalogue_member(info.filename)
                        if relative is None or relative.casefold() in sources:
                            continue
                        try:
                            packed = archive.read(info)
                            readable, representation = xml.unpack_xml_with_namespace_recovery(packed)
                        except Exception as exc:
                            print(
                                f"[WARN] Не удалось извлечь каталог {package.name}::{info.filename}: "
                                f"{type(exc).__name__}: {exc}"
                            )
                            continue

                        relative_path = PurePosixPath(relative)
                        if relative_path.is_absolute() or ".." in relative_path.parts:
                            raise ValueError(f"Unsafe catalogue path in source package: {relative}")
                        destination = catalogue_root.joinpath(*relative_path.parts)
                        destination.parent.mkdir(parents=True, exist_ok=True)
                        destination.write_bytes(readable)
                        sources[relative.casefold()] = {
                            "path": relative,
                            "client": client_name,
                            "package": package.name,
                            "member": info.filename,
                            "representation": representation,
                            "sha256": sha256_bytes(readable),
                        }
            except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
                print(
                    f"[WARN] Не удалось просканировать каталоги {package}: "
                    f"{type(exc).__name__}: {exc}"
                )



    _extract_customization_resources(
        Path(extracted_dir), catalogue_root, packages_by_client, client_order
    )

    manifest = {
        "source": "configured new-client packages, materialized during extraction",
        "files": sorted(sources.values(), key=lambda item: item["path"].casefold()),
    }
    (catalogue_root / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2),
        encoding="utf-8",
    )
    vehicle_count = sum(path.startswith("scripts/item_defs/vehicles/") for path in sources)
    customization_count = sum(
        path.startswith("scripts/item_defs/customization/") for path in sources
    )
    print(
        "[CATALOGUES] Extracted vehicle catalogues: "
        f"{vehicle_count}; customization XML files: {customization_count}"
    )
    return sources


def _customization_resource_keys(member_name: str) -> set[str]:
    parts = tuple(
        part for part in member_name.replace("\\", "/").lstrip("/").split("/")
        if part
    )
    if not parts or any(part in {".", ".."} for part in parts):
        return set()
    keys = {"/".join(parts).casefold()}
    for index, part in enumerate(parts):
        if part.casefold() in {"vehicles", "gui", "fonts"}:
            keys.add("/".join(parts[index:]).casefold())
    if parts[0].casefold() in {"res", "content", "resources"} and len(parts) > 1:
        keys.add("/".join(parts[1:]).casefold())
    return keys


def _customization_resource_references(catalogue_root: Path) -> set[str]:
    references: set[str] = set()
    for path in sorted(
        (item for item in catalogue_root.rglob("*.xml") if item.is_file()),
        key=lambda item: item.as_posix().casefold(),
    ):
        try:
            root = ET.fromstring(path.read_bytes())
        except (OSError, ET.ParseError) as exc:
            print(f"[WARN] Не удалось просканировать ссылки ресурсов {path}: {exc}")
            continue
        for node in root.iter():
            values = [node.text or "", *node.attrib.values()]
            for value in values:
                for match in CUSTOMIZATION_ASSET_REFERENCE.findall(
                    value.replace("\\", "/")
                ):
                    reference = match.strip().lstrip("/")
                    relative = PurePosixPath(reference)
                    if (
                        relative.is_absolute()
                        or not relative.parts
                        or any(part in {"", ".", ".."} for part in relative.parts)
                        or relative.suffix.casefold() not in CUSTOMIZATION_ASSET_EXTENSIONS
                    ):
                        continue
                    references.add(relative.as_posix())
    return references


def _extract_customization_resources(
    extracted_dir: Path,
    catalogue_root: Path,
    packages_by_client: dict[str, list[Path]],
    client_order: list[str],
) -> dict:
    """Extract only binary assets referenced by source customization XML."""
    asset_root = Path(extracted_dir) / "_catalogue_resources"
    if asset_root.is_symlink() or asset_root.is_file():
        asset_root.unlink()
    elif asset_root.exists():
        shutil.rmtree(asset_root)
    asset_root.mkdir(parents=True, exist_ok=True)

    references = _customization_resource_references(catalogue_root)
    index: dict[str, tuple[str, Path, str]] = {}
    for client_name in client_order:
        for package in packages_by_client.get(client_name, []):
            try:
                with zipfile.ZipFile(package, "r") as archive:
                    for info in archive.infolist():
                        if info.is_dir():
                            continue
                        suffix = PurePosixPath(info.filename).suffix.casefold()
                        if suffix not in CUSTOMIZATION_ASSET_EXTENSIONS:
                            continue
                        for key in _customization_resource_keys(info.filename):
                            index.setdefault(key, (client_name, package, info.filename))
            except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
                print(f"[WARN] Не удалось проиндексировать ресурсы {package}: {exc}")

    extracted: list[dict] = []
    missing: list[str] = []
    seen: set[str] = set()
    for reference in sorted(references, key=str.casefold):
        keys = _customization_resource_keys(reference)
        source = next((index[key] for key in keys if key in index), None)
        if source is None:
            missing.append(reference)
            continue
        client_name, package, member = source
        destination = asset_root.joinpath(*PurePosixPath(reference).parts)
        destination.parent.mkdir(parents=True, exist_ok=True)
        try:
            with zipfile.ZipFile(package, "r") as archive:
                payload = archive.read(member)
            destination.write_bytes(payload)
        except (OSError, KeyError, zipfile.BadZipFile, RuntimeError) as exc:
            missing.append(reference)
            print(f"[WARN] Не удалось извлечь ресурс {package.name}::{member}: {exc}")
            continue
        key = reference.casefold()
        if key in seen:
            continue
        seen.add(key)
        extracted.append({
            "path": reference,
            "client": client_name,
            "package": package.name,
            "member": member,
            "size": len(payload),
            "sha256": sha256_bytes(payload),
        })

    manifest = {
        "source": "configured new-client packages, referenced by extracted customization XML",
        "referenced": len(references),
        "extracted": extracted,
        "missing": sorted(set(missing), key=str.casefold),
    }
    (asset_root / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2),
        encoding="utf-8",
    )
    print(
        f"[CATALOGUE RESOURCES] referenced={len(references)} "
        f"extracted={len(extracted)} missing={len(manifest['missing'])}"
    )
    return manifest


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
    configs: dict[tuple[str, str], tuple[str, str]] = {}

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
                            try:
                                payload = archive.read(info)
                                reference = _hull_model_reference(
                                    payload, f"{key[0]}/{model_id}"
                                )
                            except (OSError, RuntimeError, zipfile.BadZipFile) as exc:
                                print(
                                    f"[WARN] Не удалось прочитать конфиг "
                                    f"{package.name}::{info.filename}: {exc}"
                                )
                            else:
                                if reference is not None:
                                    configs[key] = (model_id, reference)
        except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
            print(f"[WARN] Не удалось просканировать {package}: {exc}")

    candidates: list[dict] = []
    for key, model_id in list_entries.items():
        config_record = configs.get(key)
        if config_record is None:
            continue
        config_id, reference = config_record
        candidates.append({
            "model_id": model_id,
            # This grouping comes from the textual vehicle ID (for example
            # R155_Object_277), never from the numeric <id> inside list.xml.
            "text_id_group": model_id.split("_", 1)[0].casefold(),
            "reference": reference,
            "reference_key": _normalise_model_resource_path(reference),
        })

    if not candidates:
        return {}

    # Hull.model data is needed only for ties among the shortest textual
    # vehicle IDs in a group. Longer names are rejected by name length alone.
    _shortest, tied_shortest, _length_excluded = _shortest_name_candidates(candidates)
    wanted_paths = {item["reference_key"] for item in tied_shortest}
    model_fingerprints: dict[str, str] = {}
    for package in packages:
        try:
            with zipfile.ZipFile(package, "r") as archive:
                for info in archive.infolist():
                    if info.is_dir() or not info.filename.casefold().endswith(".model"):
                        continue
                    resource_key = _normalise_model_resource_path(info.filename)
                    if resource_key not in wanted_paths or resource_key in model_fingerprints:
                        continue
                    try:
                        payload = archive.read(info)
                        model_fingerprints[resource_key] = hashlib.sha256(payload).hexdigest()
                    except (OSError, RuntimeError, zipfile.BadZipFile) as exc:
                        print(
                            f"[WARN] Не удалось прочитать модель "
                            f"{package.name}::{info.filename}: {exc}"
                        )
        except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
            print(f"[WARN] Не удалось просканировать модели в {package}: {exc}")

    selected, excluded = _select_text_id_candidates(
        candidates, model_fingerprints
    )
    if excluded:
        print(
            f"[INFO] Excluded {len(excluded)} vehicle candidate(s): "
            + "; ".join(
                f"{model_id} ({reason})" for model_id, reason in excluded[:20]
            )
        )
        if len(excluded) > 20:
            print(f"[INFO] ...and {len(excluded) - 20} more duplicates")

    return selected


def _shortest_name_candidates(
    candidates: list[dict],
) -> tuple[list[dict], list[dict], list[tuple[str, str]]]:
    """Keep only minimum-length names in each textual vehicle-ID group.

    Returns all shortest candidates, the subset belonging to groups with a
    shortest-name tie (the only candidates whose Hull.model needs inspection),
    and longer-name exclusions.
    """
    grouped: dict[str, list[dict]] = {}
    for item in candidates:
        model_id = item["model_id"]
        group = item.get("text_id_group")
        if not group:
            group = model_id.split("_", 1)[0].casefold()
        grouped.setdefault(group, []).append(item)

    shortest_candidates: list[dict] = []
    tied_shortest: list[dict] = []
    excluded: list[tuple[str, str]] = []

    for items in grouped.values():
        min_length = min(len(item["model_id"]) for item in items)
        shortest = sorted(
            (item for item in items if len(item["model_id"]) == min_length),
            key=lambda item: (
                item["model_id"].casefold(),
                item["reference_key"].casefold(),
            ),
        )
        shortest_candidates.extend(shortest)
        if len(shortest) > 1:
            tied_shortest.extend(shortest)

        preferred_id = shortest[0]["model_id"]
        for item in items:
            if len(item["model_id"]) > min_length:
                excluded.append((
                    item["model_id"],
                    f"longer name than shortest ID {preferred_id}",
                ))

    return shortest_candidates, tied_shortest, excluded


def _select_text_id_candidates(
    candidates: list[dict], model_fingerprints: dict[str, str]
) -> tuple[dict[str, str], list[tuple[str, str]]]:
    """Choose shortest textual IDs first; compare hulls only for length ties.

    The text-ID group is the prefix before the first underscore (e.g. R155
    from R155_Object_277). Numeric <id> values from XML are deliberately not
    considered here.

    Within each group, every name longer than the minimum-length name is
    excluded immediately, regardless of its hull. Only when multiple shortest
    names have the same length are their Hull.model links/bytes compared:
    identical hulls are collapsed, while different hulls remain separate.
    Identical hulls from different text-ID groups are independent vehicles.
    """
    shortest_candidates, _tied_shortest, excluded = _shortest_name_candidates(
        candidates
    )

    grouped: dict[str, list[dict]] = {}
    for item in shortest_candidates:
        model_id = item["model_id"]
        group = item.get("text_id_group")
        if not group:
            group = model_id.split("_", 1)[0].casefold()
        grouped.setdefault(group, []).append(item)

    selected: dict[str, str] = {}

    for items in grouped.values():
        items.sort(
            key=lambda item: (
                item["model_id"].casefold(),
                item["reference_key"].casefold(),
            )
        )
        seen_links: dict[str, str] = {}
        seen_hulls: dict[str, str] = {}

        for item in items:
            model_id = item["model_id"]
            key = model_id.casefold()
            reference_key = item["reference_key"]

            previous = seen_links.get(reference_key)
            if previous is not None:
                excluded.append((model_id, f"same Hull.model link as {previous}"))
                continue

            fingerprint = model_fingerprints.get(reference_key)
            if fingerprint is not None:
                previous = seen_hulls.get(fingerprint)
                if previous is not None:
                    excluded.append(
                        (model_id, f"identical Hull.model to same-length ID {previous}")
                    )
                    continue

            selected[key] = model_id
            seen_links[reference_key] = model_id
            if fingerprint is not None:
                seen_hulls[fingerprint] = model_id

    return selected, excluded


def read_extract_sources(path: Path) -> dict[str, tuple[str, str]]:
    """Read extract.csv as model ID -> (canonical ID, RU/EU source client)."""
    if not path.is_file():
        raise FileNotFoundError(f"Не найден {path}. Запустите extract_gen.py для создания extract.csv.")

    result: dict[str, tuple[str, str]] = {}
    excluded_ids: list[str] = []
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
            if models.is_excluded_vehicle_id(model_id):
                excluded_ids.append(model_id)
                continue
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

    if excluded_ids:
        print(
            f"[INFO] Excluded {len(excluded_ids)} training/story/onboarding/test IDs "
            f"from {path}"
        )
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
    excluded_count = 0
    for client_name in order:
        if client_name not in {"RU", "EU"}:
            continue
        packages = _packages(Path(client_paths[client_name]))
        if not packages:
            print(f"[WARN] {client_name}: packages directory not found or empty")
            continue
        for key, model_id in _discover_ids(packages).items():
            if models.is_excluded_vehicle_id(model_id):
                excluded_count += 1
                continue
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
    if excluded_count:
        print(f"Excluded {excluded_count} training/story/onboarding/test vehicle IDs")
    return {
        "generated": len(rows),
        "excluded": excluded_count,
        "clients": per_client,
        "output": str(output_csv),
    }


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


def _read_archive_json(path: Path, member: str) -> dict:
    try:
        with zipfile.ZipFile(path, "r") as archive:
            return json.loads(archive.read(member).decode("utf-8"))
    except (
        OSError, KeyError, UnicodeDecodeError, json.JSONDecodeError, zipfile.BadZipFile
    ):
        return {}


def _write_extracted_archive(
    target: Path,
    payloads: dict[str, bytes],
    metadata: dict,
    hashes: dict[str, str],
    shared_textures: dict[str, str] | None = None,
) -> None:
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{target.stem}.", suffix=".tmp", dir=target.parent
    )
    os.close(descriptor)
    temporary = Path(temporary_name)
    try:
        with zipfile.ZipFile(
            temporary, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6
        ) as archive:
            for name, payload in sorted(
                payloads.items(), key=lambda item: item[0].casefold()
            ):
                archive.writestr(
                    name, payload,
                    compress_type=zipfile.ZIP_DEFLATED, compresslevel=6,
                )
            manifest = json.dumps(
                {
                    "metadata": metadata,
                    "files": hashes,
                    "shared_textures": shared_textures or {},
                },
                ensure_ascii=False, sort_keys=True, indent=2,
            ).encode("utf-8")
            archive.writestr(
                config.EXTRACTED_SHA_NAME, manifest,
                compress_type=zipfile.ZIP_DEFLATED, compresslevel=6,
            )
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)


SHARED_TEXTURES_ARCHIVE = "_shared.zip"
SHARED_TEXTURES_INDEX = "_sha.json"
LEGACY_SHARED_TEXTURES_ARCHIVE = "_shared.dds.zip"
LEGACY_SHARED_TEXTURES_INDEX = "_sha.dss.json"


def rebuild_shared_textures(extracted_dir: Path) -> dict:
    """Move DDS files used by multiple vehicles into one shared archive.

    The per-vehicle manifest keeps shared texture hashes separately so the
    converter can materialize those files again when building a vehicle.
    Re-running this function also restores a formerly shared texture to the
    sole remaining vehicle after another vehicle is deleted.
    """
    extracted_dir = Path(extracted_dir)
    extracted_dir.mkdir(parents=True, exist_ok=True)
    shared_archive_path = extracted_dir / SHARED_TEXTURES_ARCHIVE
    index_path = extracted_dir / SHARED_TEXTURES_INDEX

    previous_index = {}
    for candidate in (
        index_path,
        extracted_dir / LEGACY_SHARED_TEXTURES_INDEX,
    ):
        try:
            loaded = json.loads(candidate.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                previous_index = loaded
                break
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue

    previous_shared = {}
    previous_archive_path = (
        shared_archive_path
        if shared_archive_path.is_file()
        else extracted_dir / LEGACY_SHARED_TEXTURES_ARCHIVE
    )
    if previous_archive_path.is_file():
        try:
            with zipfile.ZipFile(previous_archive_path, "r") as archive:
                previous_shared = {
                    info.filename: archive.read(info)
                    for info in archive.infolist()
                    if not info.is_dir()
                }
        except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
            print(f"[WARN] Cannot read {previous_archive_path.name}: {exc}")

    excluded_archives = {
        SHARED_TEXTURES_ARCHIVE.casefold(),
        LEGACY_SHARED_TEXTURES_ARCHIVE.casefold(),
    }
    vehicles = {}
    archive_paths = sorted(
        (
            path for path in extracted_dir.glob("*.zip")
            if path.name.casefold() not in excluded_archives
        ),
        key=lambda item: item.name.casefold(),
    )
    for archive_path in archive_paths:
        model_id = archive_path.stem
        try:
            with zipfile.ZipFile(archive_path, "r") as archive:
                manifest = _read_archive_json(archive_path, config.EXTRACTED_SHA_NAME)
                payloads = {
                    info.filename: archive.read(info)
                    for info in archive.infolist()
                    if not info.is_dir() and info.filename != config.EXTRACTED_SHA_NAME
                }
        except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
            print(f"[WARN] Cannot scan extracted archive {archive_path.name}: {exc}")
            continue

        shared_refs = manifest.get("shared_textures", {})
        if isinstance(shared_refs, dict):
            for member in shared_refs:
                if member in previous_shared:
                    payloads.setdefault(member, previous_shared[member])

        # Restore index references only for manifests created before the
        # shared_textures field existed. A present-but-empty map means a fresh
        # extraction intentionally no longer references those old textures.
        if "shared_textures" not in manifest:
            for record in previous_index.get("textures", []):
                if not isinstance(record, dict):
                    continue
                users = record.get("vehicles", [])
                member = str(record.get("path") or "")
                if model_id in users and member in previous_shared:
                    payloads.setdefault(member, previous_shared[member])

        vehicles[model_id] = {
            "archive": archive_path,
            "metadata": manifest.get("metadata", {}),
            "manifest": manifest,
            "payloads": payloads,
        }

    groups = {}
    path_hashes = {}
    for model_id, vehicle in vehicles.items():
        for member, payload in vehicle["payloads"].items():
            pure = PurePosixPath(member)
            if pure.suffix.casefold() != ".dds":
                continue
            digest = sha256_bytes(payload)
            path_key = member.casefold()
            key = (path_key, digest)
            group = groups.setdefault(key, {
                "path": member, "sha256": digest, "payload": payload, "vehicles": set()
            })
            group["vehicles"].add(model_id)
            path_hashes.setdefault(path_key, set()).add(digest)

    shared_keys = {
        key for key, group in groups.items()
        if len(group["vehicles"]) > 1 and len(path_hashes.get(key[0], ())) == 1
    }
    shared_payloads = {}
    index_records = []
    references = {model_id: {} for model_id in vehicles}

    for key, group in sorted(groups.items(), key=lambda item: (item[1]["path"].casefold(), item[1]["sha256"])):
        is_shared = key in shared_keys
        if is_shared:
            shared_payloads[group["path"]] = group["payload"]
            for model_id in group["vehicles"]:
                references[model_id][group["path"]] = group["sha256"]
        index_records.append({
            "path": group["path"],
            "sha256": group["sha256"],
            "vehicles": sorted(group["vehicles"], key=str.casefold),
            "shared": is_shared,
        })

    rewritten = 0
    for model_id, vehicle in vehicles.items():
        payloads = {
            member: payload for member, payload in vehicle["payloads"].items()
            if (member.casefold(), sha256_bytes(payload)) not in shared_keys
        }
        hashes = {
            member: sha256_bytes(payload)
            for member, payload in payloads.items()
        }
        shared_refs = references[model_id]
        old_manifest = vehicle["manifest"]
        if (
            old_manifest.get("files") == hashes
            and old_manifest.get("shared_textures", {}) == shared_refs
            and old_manifest.get("metadata", {}) == vehicle["metadata"]
        ):
            continue
        _write_extracted_archive(
            vehicle["archive"], payloads, vehicle["metadata"], hashes, shared_refs
        )
        rewritten += 1

    descriptor, temporary_name = tempfile.mkstemp(
        prefix="._shared.dds.", suffix=".tmp", dir=extracted_dir
    )
    os.close(descriptor)
    temporary = Path(temporary_name)
    try:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_STORED) as archive:
            for member, payload in sorted(shared_payloads.items(), key=lambda item: item[0].casefold()):
                archive.writestr(member, payload, compress_type=zipfile.ZIP_STORED)
        temporary.replace(shared_archive_path)
    finally:
        temporary.unlink(missing_ok=True)

    index = {
        "version": 1,
        "archive": SHARED_TEXTURES_ARCHIVE,
        "textures": index_records,
    }
    write_json_atomic(index_path, index)
    for legacy_name in (
        LEGACY_SHARED_TEXTURES_ARCHIVE,
        LEGACY_SHARED_TEXTURES_INDEX,
    ):
        (extracted_dir / legacy_name).unlink(missing_ok=True)
    return {
        "textures": len(index_records),
        "shared": len(shared_payloads),
        "vehicles": len(vehicles),
        "rewritten": rewritten,
        "archive": str(shared_archive_path),
        "index": str(index_path),
    }


def _read_incremental_shared_state(extracted_dir: Path) -> dict | None:
    """Load a usable shared-texture index without scanning vehicle archives."""
    index_path = Path(extracted_dir) / SHARED_TEXTURES_INDEX
    archive_path = Path(extracted_dir) / SHARED_TEXTURES_ARCHIVE
    try:
        index = json.loads(index_path.read_text(encoding="utf-8"))
        if (
            not isinstance(index, dict)
            or index.get("version") != 1
            or index.get("archive") != SHARED_TEXTURES_ARCHIVE
            or not isinstance(index.get("textures"), list)
            or not archive_path.is_file()
        ):
            return None

        with zipfile.ZipFile(archive_path, "r") as archive:
            shared_members = {
                info.filename.casefold()
                for info in archive.infolist()
                if not info.is_dir()
            }

        for record in index["textures"]:
            if not isinstance(record, dict):
                return None
            member = record.get("path")
            digest = record.get("sha256")
            vehicles = record.get("vehicles")
            if (
                not isinstance(member, str)
                or not member
                or PurePosixPath(member).is_absolute()
                or ".." in PurePosixPath(member).parts
                or not isinstance(digest, str)
                or len(digest) != 64
                or any(char not in "0123456789abcdefABCDEF" for char in digest)
                or not isinstance(vehicles, list)
                or any(not isinstance(vehicle, str) or not vehicle for vehicle in vehicles)
                or not isinstance(record.get("shared"), bool)
            ):
                return None
            if record["shared"] and member.casefold() not in shared_members:
                return None
        return {"index": index, "archive": archive_path}
    except (
        OSError, UnicodeDecodeError, json.JSONDecodeError, zipfile.BadZipFile,
        RuntimeError,
    ):
        return None


def _serialise_shared_texture_records(groups: dict, shared_keys: set) -> list[dict]:
    records = []
    for key, group in groups.items():
        vehicles = sorted(group["vehicles"], key=str.casefold)
        if not vehicles:
            continue
        records.append({
            "path": group["path"],
            "sha256": group["sha256"],
            "vehicles": vehicles,
            "shared": key in shared_keys,
        })
    return sorted(
        records,
        key=lambda item: (item["path"].casefold(), item["sha256"]),
    )


def _shared_texture_keys(groups: dict) -> set:
    path_hashes: dict[str, set[str]] = {}
    for key, group in groups.items():
        if not group["vehicles"]:
            continue
        path_hashes.setdefault(key[0], set()).add(key[1])
    return {
        key for key, group in groups.items()
        if len(group["vehicles"]) > 1 and len(path_hashes.get(key[0], ())) == 1
    }


def _copy_zip_member(
    source: zipfile.ZipFile,
    source_member: str,
    destination: zipfile.ZipFile,
    destination_member: str,
    expected_sha256: str | None = None,
) -> None:
    """Stream one member between ZIPs and optionally validate its digest."""
    info = source.getinfo(source_member)
    digest = hashlib.sha256()
    with source.open(info, "r") as source_stream:
        with destination.open(destination_member, "w") as destination_stream:
            while True:
                chunk = source_stream.read(1024 * 1024)
                if not chunk:
                    break
                destination_stream.write(chunk)
                digest.update(chunk)
    if expected_sha256 and digest.hexdigest() != expected_sha256:
        raise ValueError(
            f"Shared texture hash mismatch while copying {source_member}"
        )


def _rewrite_vehicle_shared_state(
    source_path: Path,
    target_path: Path,
    shared_refs: dict[str, str],
    restore_refs: dict[str, str],
    previous_shared_archive: Path,
) -> None:
    """Stream-rewrite one affected vehicle archive and its manifest."""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{target_path.stem}.shared.",
        suffix=".tmp",
        dir=target_path.parent,
    )
    os.close(descriptor)
    temporary = Path(temporary_name)

    try:
        with zipfile.ZipFile(source_path, "r") as source:
            try:
                manifest = json.loads(
                    source.read(config.EXTRACTED_SHA_NAME).decode("utf-8")
                )
            except (
                KeyError, UnicodeDecodeError, json.JSONDecodeError,
            ) as exc:
                raise ValueError(
                    f"{source_path.name}: missing or invalid "
                    f"{config.EXTRACTED_SHA_NAME}"
                ) from exc
            if not isinstance(manifest, dict):
                raise ValueError(f"{source_path.name}: invalid extraction manifest")

            files = manifest.get("files", {})
            if not isinstance(files, dict):
                files = {}
            files = {str(member): str(digest) for member, digest in files.items()}

            old_refs = manifest.get("shared_textures", {})
            if not isinstance(old_refs, dict):
                old_refs = {}
            restore = dict(old_refs)
            restore.update(restore_refs)

            shared_by_key = {
                member.casefold(): digest
                for member, digest in shared_refs.items()
            }
            current_members = {}
            for info in source.infolist():
                if info.is_dir() or info.filename == config.EXTRACTED_SHA_NAME:
                    continue
                current_members.setdefault(info.filename.casefold(), info.filename)

            files = {
                member: digest
                for member, digest in files.items()
                if member.casefold() not in shared_by_key
            }

            with zipfile.ZipFile(
                temporary, "w",
                compression=zipfile.ZIP_DEFLATED,
                compresslevel=6,
            ) as destination:
                for info in source.infolist():
                    if info.is_dir() or info.filename == config.EXTRACTED_SHA_NAME:
                        continue
                    if info.filename.casefold() in shared_by_key:
                        continue
                    with source.open(info, "r") as source_stream:
                        with destination.open(info.filename, "w") as destination_stream:
                            shutil.copyfileobj(
                                source_stream, destination_stream, length=1024 * 1024
                            )

                pending_restore = [
                    (member, digest)
                    for member, digest in restore.items()
                    if (
                        isinstance(member, str)
                        and isinstance(digest, str)
                        and member.casefold() not in shared_by_key
                        and member.casefold() not in current_members
                    )
                ]
                if pending_restore:
                    if not previous_shared_archive.is_file():
                        raise FileNotFoundError(
                            "Cannot restore a demoted texture: _shared.zip is missing"
                        )
                    with zipfile.ZipFile(previous_shared_archive, "r") as shared:
                        shared_names = {
                            info.filename.casefold(): info.filename
                            for info in shared.infolist()
                            if not info.is_dir()
                        }
                        for member, digest in pending_restore:
                            source_member = shared_names.get(member.casefold())
                            if source_member is None:
                                raise FileNotFoundError(
                                    f"Shared texture is missing during restore: {member}"
                                )
                            _copy_zip_member(
                                shared,
                                source_member,
                                destination,
                                member,
                                expected_sha256=digest,
                            )
                            files = {
                                name: value
                                for name, value in files.items()
                                if name.casefold() != member.casefold()
                            }
                            files[member] = digest

                manifest["files"] = files
                manifest["shared_textures"] = dict(sorted(
                    shared_refs.items(), key=lambda item: item[0].casefold()
                ))
                destination.writestr(
                    config.EXTRACTED_SHA_NAME,
                    json.dumps(
                        manifest,
                        ensure_ascii=False,
                        sort_keys=True,
                        indent=2,
                    ).encode("utf-8"),
                    compress_type=zipfile.ZIP_DEFLATED,
                    compresslevel=6,
                )

        temporary.replace(target_path)
    finally:
        temporary.unlink(missing_ok=True)


class IncrementalSharedTextureBuilder:
    """Maintain shared DDS membership from per-vehicle hashes during extraction."""

    def __init__(self, extracted_dir: Path):
        self.extracted_dir = Path(extracted_dir)
        self.recovered_index = False
        state = _read_incremental_shared_state(self.extracted_dir)
        if state is None:
            print("[INFO] Shared texture index is missing or invalid; rebuilding it once.")
            rebuild_shared_textures(self.extracted_dir)
            state = _read_incremental_shared_state(self.extracted_dir)
            self.recovered_index = True
        if state is None:
            raise RuntimeError("Unable to create a valid shared texture index")

        self.shared_archive_path = state["archive"]
        self.groups: dict[tuple[str, str], dict] = {}
        self.old_shared_keys = set()
        self.old_shared_paths: dict[tuple[str, str], str] = {}
        for record in state["index"]["textures"]:
            key = (record["path"].casefold(), record["sha256"])
            group = self.groups.setdefault(key, {
                "path": record["path"],
                "sha256": record["sha256"],
                "vehicles": set(),
            })
            group["vehicles"].update(record["vehicles"])
            if record["shared"]:
                self.old_shared_keys.add(key)
                self.old_shared_paths[key] = record["path"]

        self.vehicle_names = {
            path.stem.casefold(): path.stem
            for path in self.extracted_dir.glob("*.zip")
            if path.name.casefold() not in {
                SHARED_TEXTURES_ARCHIVE.casefold(),
                LEGACY_SHARED_TEXTURES_ARCHIVE.casefold(),
            }
        }
        existing_ids = set(self.vehicle_names)
        for key in list(self.groups):
            group = self.groups[key]
            group["vehicles"] = {
                vehicle for vehicle in group["vehicles"]
                if vehicle.casefold() in existing_ids
            }
            if not group["vehicles"]:
                del self.groups[key]

        self.old_groups = {
            key: {
                "path": group["path"],
                "sha256": group["sha256"],
                "vehicles": set(group["vehicles"]),
            }
            for key, group in self.groups.items()
        }
        self.initial_records = _serialise_shared_texture_records(
            self.groups, self.old_shared_keys
        )
        self.stage_dir = Path(tempfile.mkdtemp(
            prefix=".extract-stage-", dir=self.extracted_dir
        ))
        self.staged_archives: dict[str, Path] = {}

    def stage_vehicle(
        self,
        model_id: str,
        payloads: dict[str, bytes],
        metadata: dict,
        hashes: dict[str, str],
    ) -> Path:
        """Write changed vehicle data to a temporary ZIP until sharing is final."""
        stage_path = self.stage_dir / f"{model_id}.zip"
        _write_extracted_archive(stage_path, payloads, metadata, hashes)
        key_id = model_id.casefold()
        self.vehicle_names[key_id] = model_id

        for key in list(self.groups):
            group = self.groups[key]
            group["vehicles"] = {
                vehicle for vehicle in group["vehicles"]
                if vehicle.casefold() != key_id
            }
            if not group["vehicles"]:
                del self.groups[key]

        for member, digest in hashes.items():
            if PurePosixPath(member).suffix.casefold() != ".dds":
                continue
            key = (member.casefold(), digest)
            group = self.groups.setdefault(key, {
                "path": member,
                "sha256": digest,
                "vehicles": set(),
            })
            group["vehicles"].add(model_id)

        self.staged_archives[key_id] = stage_path
        return stage_path

    def _build_shared_archive(self, shared_keys: set) -> Path:
        descriptor, temporary_name = tempfile.mkstemp(
            prefix="._shared.",
            suffix=".tmp",
            dir=self.extracted_dir,
        )
        os.close(descriptor)
        temporary = Path(temporary_name)

        try:
            with ExitStack() as stack:
                archive_cache = {}
                member_cache = {}

                def read_archive(path: Path):
                    path = Path(path)
                    if path not in archive_cache:
                        archive = stack.enter_context(zipfile.ZipFile(path, "r"))
                        archive_cache[path] = archive
                        member_cache[path] = {
                            info.filename.casefold(): info.filename
                            for info in archive.infolist()
                            if not info.is_dir()
                        }
                    return archive_cache[path], member_cache[path]

                with zipfile.ZipFile(
                    temporary, "w", compression=zipfile.ZIP_STORED
                ) as destination:
                    ordered_keys = sorted(
                        shared_keys,
                        key=lambda key: (
                            self.groups[key]["path"].casefold(),
                            self.groups[key]["sha256"],
                        ),
                    )
                    for key in ordered_keys:
                        group = self.groups[key]
                        if key in self.old_shared_keys:
                            source, source_members = read_archive(
                                self.shared_archive_path
                            )
                            source_member = source_members.get(
                                self.old_shared_paths[key].casefold()
                            )
                            if source_member is None:
                                raise FileNotFoundError(
                                    "Previous shared texture is missing: "
                                    f"{self.old_shared_paths[key]}"
                                )
                        else:
                            source = None
                            source_member = None
                            for vehicle in sorted(group["vehicles"], key=str.casefold):
                                source_path = self.staged_archives.get(
                                    vehicle.casefold(),
                                    self.extracted_dir / f"{self.vehicle_names.get(vehicle.casefold(), vehicle)}.zip",
                                )
                                if not source_path.is_file():
                                    continue
                                try:
                                    candidate, candidate_members = read_archive(source_path)
                                except (OSError, zipfile.BadZipFile, RuntimeError):
                                    continue
                                source_member = candidate_members.get(
                                    group["path"].casefold()
                                )
                                if source_member is not None:
                                    source = candidate
                                    break
                            if source is None or source_member is None:
                                raise FileNotFoundError(
                                    f"Cannot locate source for shared texture: {group['path']}"
                                )

                        _copy_zip_member(
                            source,
                            source_member,
                            destination,
                            group["path"],
                            expected_sha256=group["sha256"],
                        )
            return temporary
        except Exception:
            temporary.unlink(missing_ok=True)
            raise

    def finalize(self) -> dict:
        shared_keys = _shared_texture_keys(self.groups)
        records = _serialise_shared_texture_records(self.groups, shared_keys)
        shared_refs: dict[str, dict[str, str]] = {}
        for key in shared_keys:
            group = self.groups[key]
            for vehicle in group["vehicles"]:
                shared_refs.setdefault(vehicle.casefold(), {})[
                    group["path"]
                ] = group["sha256"]

        changed_shared_keys = {
            key for key in self.old_shared_keys | shared_keys
            if (key in self.old_shared_keys) != (key in shared_keys)
        }
        affected_ids = set(self.staged_archives)
        for key in changed_shared_keys:
            old_group = self.old_groups.get(key)
            new_group = self.groups.get(key)
            if old_group:
                affected_ids.update(
                    vehicle.casefold() for vehicle in old_group["vehicles"]
                )
            if new_group:
                affected_ids.update(
                    vehicle.casefold() for vehicle in new_group["vehicles"]
                )

        index_changed = records != self.initial_records
        shared_changed = self.old_shared_keys != shared_keys
        shared_temporary = None
        rewritten = 0

        try:
            if shared_changed:
                shared_temporary = self._build_shared_archive(shared_keys)

            for vehicle_key in sorted(affected_ids):
                model_id = self.vehicle_names.get(vehicle_key, vehicle_key)
                target_path = self.extracted_dir / f"{model_id}.zip"
                source_path = self.staged_archives.get(vehicle_key, target_path)
                if not source_path.is_file():
                    continue

                restore_refs = {}
                if vehicle_key not in self.staged_archives:
                    for key in self.old_shared_keys:
                        old_group = self.old_groups.get(key)
                        if (
                            old_group
                            and any(
                                user.casefold() == vehicle_key
                                for user in old_group["vehicles"]
                            )
                            and key not in shared_keys
                        ):
                            restore_refs[old_group["path"]] = old_group["sha256"]

                _rewrite_vehicle_shared_state(
                    source_path,
                    target_path,
                    shared_refs.get(vehicle_key, {}),
                    restore_refs,
                    self.shared_archive_path,
                )
                rewritten += 1

            if shared_temporary is not None:
                shared_temporary.replace(self.shared_archive_path)
                shared_temporary = None

            if index_changed:
                write_json_atomic(
                    self.extracted_dir / SHARED_TEXTURES_INDEX,
                    {
                        "version": 1,
                        "archive": SHARED_TEXTURES_ARCHIVE,
                        "textures": records,
                    },
                )

            for legacy_name in (
                LEGACY_SHARED_TEXTURES_ARCHIVE,
                LEGACY_SHARED_TEXTURES_INDEX,
            ):
                (self.extracted_dir / legacy_name).unlink(missing_ok=True)

            vehicle_count = sum(
                1 for path in self.extracted_dir.glob("*.zip")
                if path.name.casefold() not in {
                    SHARED_TEXTURES_ARCHIVE.casefold(),
                    LEGACY_SHARED_TEXTURES_ARCHIVE.casefold(),
                }
            )
            return {
                "textures": len(records),
                "shared": len(shared_keys),
                "vehicles": vehicle_count,
                "rewritten": rewritten,
                "archive": str(self.shared_archive_path),
                "index": str(self.extracted_dir / SHARED_TEXTURES_INDEX),
                "incremental": True,
                "recovered_index": self.recovered_index,
            }
        finally:
            if shared_temporary is not None:
                shared_temporary.unlink(missing_ok=True)
            shutil.rmtree(self.stage_dir, ignore_errors=True)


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
    extracted_dir.mkdir(parents=True, exist_ok=True)
    catalogue_sources = _extract_catalogue_sources(
        extracted_dir, packages_by_client, order
    )
    shared_builder = IncrementalSharedTextureBuilder(extracted_dir)
    summary = {
        "requested": len(requested),
        "found": 0,
        "missing": [],
        "extracted": 0,
        "catalogues": len(catalogue_sources),
        "unchanged": 0,
        "preserved": 0,
        "clients": {},
        "errors": [],
    }

    for client_name in order:
        client_requested = requested_by_client.get(client_name, [])
        if not client_requested:
            continue
        packages = packages_by_client.get(client_name, [])
        if not packages:
            print(f"[WARN] {client_name}: packages directory not found or empty")
            summary["missing"].extend(model_id for _key, model_id in client_requested)
            continue

        model_ids = [model_id for _key, model_id in client_requested]
        try:
            groups = models.index_group_resources_from_package_files(
                packages, {model_id.casefold() for model_id in model_ids}
            )
        except FileNotFoundError:
            groups = {}

        # Use the existing extract.csv; only extract_gen.py runs ID discovery.
        xml.attach_vehicle_config_xml(groups, packages, model_ids)
        xml.attach_vehicle_list_entries(groups, packages, model_ids)

        found_ids = {
            group["model_id"].casefold()
            for group in groups.values()
            if (
                group.get("resource_refs")
                or group.get("resources")
                or group.get("config_resources")
                or group.get("list_entry")
            )
        }
        for key, model_id in client_requested:
            if key not in found_ids:
                summary["missing"].append(model_id)
                print(
                    f"[WARN] {model_id}: no selected vehicle resources/config/list "
                    f"in {client_name} packages"
                )
        summary["found"] += len(found_ids)
        selected_ids = {key for key, _model_id in client_requested} & found_ids
        if not selected_ids:
            continue

        print(f"[{client_name}] extraction IDs: {len(selected_ids)}")
        component_index = xml.build_component_definition_index(packages)
        # Vehicle icons are loaded lazily when a user opens an individual preview.
        icon_index = {}
        external_index = models.build_external_resource_index(packages)
        localization_index = _build_source_mo_index(
            Path(client_paths[client_name]), packages
        )
        localization_cache: dict[str, dict[str, str]] = {}

        best_groups: dict[str, dict] = {}
        for candidate in groups.values():
            key = candidate["model_id"].casefold()
            if key not in selected_ids:
                continue
            resources = candidate.get("resource_refs") or candidate.get("resources", {})
            candidate_score = (
                bool(candidate.get("config_resources")),
                bool(resources),
                len(resources),
                bool(candidate.get("list_entry")),
            )
            previous = best_groups.get(key)
            previous_resources = (
                previous.get("resource_refs") or previous.get("resources", {})
                if previous else {}
            )
            previous_score = (
                bool(previous and previous.get("config_resources")),
                bool(previous_resources),
                len(previous_resources),
                bool(previous and previous.get("list_entry")),
            )
            if previous is None or candidate_score > previous_score:
                best_groups[key] = candidate

        for key, group in sorted(
            best_groups.items(), key=lambda item: item[1]["model_id"].casefold()
        ):
            model_id = group["model_id"]
            payloads = None
            try:
                models.load_group_resources(group)
                payloads, metadata = _extract_group(
                    group, client_name, Path(client_paths[client_name]), packages,
                    component_index, icon_index, external_index,
                    localization_index, localization_cache, extracted_dir,
                )
                hashes = {
                    name: sha256_bytes(payload)
                    for name, payload in sorted(
                        payloads.items(), key=lambda item: item[0].casefold()
                    )
                }
                target = extracted_dir / f"{model_id}.zip"
                if target.is_file():
                    existing = _read_archive_json(target, config.EXTRACTED_SHA_NAME)
                    previous_hashes = existing.get("files", {})
                    if not isinstance(previous_hashes, dict):
                        previous_hashes = {}
                    else:
                        previous_hashes = dict(previous_hashes)
                    shared_hashes = existing.get("shared_textures", {})
                    if isinstance(shared_hashes, dict):
                        previous_hashes.update(shared_hashes)

                    if previous_hashes == hashes and existing.get("metadata") == metadata:
                        summary["unchanged"] += 1
                        summary["preserved"] += 1
                        print(f"[{client_name}] {model_id}: archive SHA matches")
                        legacy_target = extracted_dir / model_id
                        if legacy_target.is_dir() and not legacy_target.is_symlink():
                            shutil.rmtree(legacy_target)
                        continue

                    changed = sorted(
                        name for name in previous_hashes.keys() & hashes.keys()
                        if previous_hashes[name] != hashes[name]
                    )
                    added = sorted(hashes.keys() - previous_hashes.keys())
                    removed = sorted(previous_hashes.keys() - hashes.keys())
                    summary.setdefault("source_changes", []).append(model_id)
                    print(
                        f"[SHA MISMATCH] {model_id}: changed={len(changed)}, "
                        f"added={len(added)}, removed={len(removed)}, "
                        f"metadata_changed={existing.get('metadata') != metadata}. "
                        "Replacing extracted archive with current source data."
                    )
                    shared_builder.stage_vehicle(model_id, payloads, metadata, hashes)
                    summary.setdefault("updated", []).append(model_id)
                    summary["extracted"] += 1
                    continue

                shared_builder.stage_vehicle(model_id, payloads, metadata, hashes)
                summary["extracted"] += 1
                print(f"[{client_name}] {model_id}: saved {target.name}")
            except Exception as exc:
                summary["errors"].append({
                    "model_id": model_id,
                    "error": f"{type(exc).__name__}: {exc}",
                })
                print(f"[ERROR] {model_id}: {type(exc).__name__}: {exc}")
            finally:
                # Release each vehicle's payload memory before processing the next one.
                group["resources"] = {}
                payloads = None

        summary["clients"][client_name] = len(selected_ids)

    shared_summary = shared_builder.finalize()
    summary["shared_textures"] = shared_summary

    for vehicle_key in shared_builder.staged_archives:
        model_id = shared_builder.vehicle_names.get(vehicle_key, vehicle_key)
        legacy_target = extracted_dir / model_id
        if legacy_target.is_dir() and not legacy_target.is_symlink():
            shutil.rmtree(legacy_target)

    print(
        f"Extraction finished: extracted={summary['extracted']}, "
        f"already present={summary['preserved']}, "
        f"source SHA mismatches={len(summary.get('source_changes', []))}, "
        f"errors={len(summary['errors'])}"
    )
    return summary
