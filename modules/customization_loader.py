"""Load and audit extracted modern customization catalogues.

This module is read-only. It builds indexes for conversion and reports
unsupported legacy categories without copying modern XML into res_mods.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Optional

from modules import config
from modules import xml_converter as xml
from modules.customization_library import (
    CUSTOMIZATION_SOURCE_ROOT,
    LEGACY_CUSTOMIZATION_LIBRARY,
    LEGACY_CUSTOMIZATION_PATHS,
    NO_LEGACY_CUSTOMIZATION_COUNTERPART,
)


@dataclass
class CatalogueItem:
    category: str
    identifier: str
    element: ET.Element
    source_path: str
    group_name: str


@dataclass
class CustomizationLibrary:
    items: dict[str, dict[str, CatalogueItem]]
    report: dict

    def get(self, category: str, identifier: str) -> Optional[CatalogueItem]:
        return self.items.get(category.casefold(), {}).get(str(identifier).strip())


def _catalogue_root(extracted_dir: Path) -> Path:
    root = Path(extracted_dir)
    for candidate in (root / "_catalogues", root, *root.parents):
        if (candidate / "scripts" / "item_defs").is_dir():
            return candidate
    return root / "_catalogues"


def _parse_source_xml(payload: bytes) -> ET.Element:
    try:
        readable, _representation = xml.unpack_xml_with_namespace_recovery(payload)
        return ET.fromstring(readable)
    except Exception as exc:
        raise ET.ParseError(str(exc)) from exc


def _source_root(extracted_dir: Path) -> Path:
    return _catalogue_root(extracted_dir) / CUSTOMIZATION_SOURCE_ROOT


def _record_nodes(root: ET.Element, record_tag: str):
    groups = list(root.iter("itemGroup"))
    if groups:
        for group in groups:
            group_name = (group.findtext("name") or "").strip()
            for record in group.iter(record_tag):
                identifier = (record.findtext("id") or "").strip()
                if identifier:
                    yield identifier, record, group_name
    else:
        for record in root.findall(record_tag):
            identifier = (record.findtext("id") or "").strip()
            if identifier:
                yield identifier, record, (record.findtext("name") or "").strip()


def _canonical_element(element: ET.Element) -> bytes:
    return ET.tostring(element, encoding="utf-8")


def _legacy_schema_paths(root: ET.Element) -> set[str]:
    """Collect generic XML paths, collapsing vehicle-keyed tiling entries."""
    result: set[str] = set()

    def visit(node: ET.Element, parent: tuple[str, ...]) -> None:
        if not isinstance(node.tag, str) or node.tag.casefold().startswith("xmlns:"):
            return
        tag = node.tag
        if ":" in tag or (parent and parent[-1].casefold() == "tiling"):
            tag = "*"
        elif re.match(r"^[A-Za-z]{1,3}\d{1,4}_", tag, re.IGNORECASE):
            tag = "*"
        current = parent + (tag,)
        path = "/".join(current)
        result.add(path)
        for attribute in node.attrib:
            result.add(path + "/@" + attribute)
        for child in list(node):
            visit(child, current)

    visit(root, ())
    return result


def _style_references(style: ET.Element):
    for outfit in style.findall(".//outfit"):
        for category in ("paints", "camouflages", "decals"):
            for node in outfit.findall(f"./{category}/item/id"):
                identifier = (node.text or "").strip()
                if identifier:
                    yield category, identifier


def _audit_extracted_customization_resources(extracted_dir: Path) -> dict:
    asset_root = Path(extracted_dir) / "_catalogue_resources"
    manifest_path = asset_root / "manifest.json"
    if not manifest_path.is_file():
        return {
            "manifest_present": False,
            "referenced": 0,
            "extracted": 0,
            "missing_in_source": [],
            "missing_on_disk": [],
            "integrity_errors": [],
        }

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {
            "manifest_present": True,
            "manifest_error": f"{type(exc).__name__}: {exc}",
            "referenced": 0,
            "extracted": 0,
            "missing_in_source": [],
            "missing_on_disk": [],
            "integrity_errors": [],
        }

    entries = manifest.get("extracted", [])
    if not isinstance(entries, list):
        entries = []
    missing_on_disk: list[str] = []
    integrity_errors: list[dict] = []
    verified = 0

    for entry in entries:
        if not isinstance(entry, dict):
            integrity_errors.append({"path": "", "error": "invalid manifest entry"})
            continue
        relative = PurePosixPath(str(entry.get("path", "")).replace("\\", "/"))
        if (
            relative.is_absolute()
            or not relative.parts
            or any(part in {"", ".", ".."} for part in relative.parts)
        ):
            integrity_errors.append({
                "path": str(entry.get("path", "")),
                "error": "unsafe asset path in manifest",
            })
            continue
        path = asset_root.joinpath(*relative.parts)
        if not path.is_file():
            missing_on_disk.append(relative.as_posix())
            continue
        payload = path.read_bytes()
        expected_size = entry.get("size")
        expected_hash = str(entry.get("sha256", ""))
        if expected_size is not None and len(payload) != expected_size:
            integrity_errors.append({
                "path": relative.as_posix(),
                "error": "size mismatch",
                "expected": expected_size,
                "actual": len(payload),
            })
        elif expected_hash and hashlib.sha256(payload).hexdigest() != expected_hash:
            integrity_errors.append({
                "path": relative.as_posix(),
                "error": "sha256 mismatch",
            })
        else:
            verified += 1

    missing = manifest.get("missing", [])
    if not isinstance(missing, list):
        missing = []
    return {
        "manifest_present": True,
        "referenced": int(manifest.get("referenced", len(entries) + len(missing))),
        "extracted": len(entries),
        "verified": verified,
        "missing_in_source": sorted(
            {str(value) for value in missing}, key=str.casefold
        ),
        "missing_on_disk": sorted(set(missing_on_disk), key=str.casefold),
        "integrity_errors": integrity_errors,
    }


def load_customization_library(extracted_dir: Path) -> CustomizationLibrary:
    """Index extracted customization records and produce compatibility checks."""
    source_root = _source_root(Path(extracted_dir))
    if not source_root.is_dir():
        raise FileNotFoundError(
            f"Extracted customization catalogue directory not found: {source_root}"
        )

    xml_files = sorted(
        (
            path for path in source_root.rglob("*")
            if path.is_file() and path.suffix.casefold() == ".xml"
        ),
        key=lambda path: path.relative_to(source_root).as_posix().casefold(),
    )
    categories_found = sorted({
        path.relative_to(source_root).parts[0].casefold()
        for path in xml_files
        if path.relative_to(source_root).parts
    })
    parsed_roots: dict[str, ET.Element] = {}
    invalid_xml: list[dict] = []
    for path in xml_files:
        relative = path.relative_to(source_root).as_posix()
        try:
            parsed_roots[relative] = _parse_source_xml(path.read_bytes())
        except (OSError, ET.ParseError) as exc:
            invalid_xml.append({
                "path": relative,
                "error": f"{type(exc).__name__}: {exc}",
            })

    items: dict[str, dict[str, CatalogueItem]] = {
        category: {} for category in LEGACY_CUSTOMIZATION_LIBRARY
    }
    items["player_emblems"] = {}
    duplicate_ids: list[dict] = []
    conflicting_ids: list[dict] = []
    record_counts: Counter[str] = Counter()

    for relative, root in parsed_roots.items():
        parts = Path(relative).parts
        if not parts:
            continue
        category = parts[0].casefold()
        spec = LEGACY_CUSTOMIZATION_LIBRARY.get(category)
        if spec is None:
            continue
        for identifier, element, group_name in _record_nodes(root, spec.record_tag):
            record_counts[category] += 1
            previous = items[category].get(identifier)
            if previous is None:
                items[category][identifier] = CatalogueItem(
                    category=category,
                    identifier=identifier,
                    element=element,
                    source_path=relative,
                    group_name=group_name,
                )
                continue
            duplicate = {
                "category": category,
                "id": identifier,
                "first": previous.source_path,
                "duplicate": relative,
            }
            if _canonical_element(previous.element) == _canonical_element(element):
                duplicate_ids.append(duplicate)
            else:
                conflicting_ids.append(duplicate)

    unsupported_paths: dict[str, Counter[str]] = {}
    for relative, root in parsed_roots.items():
        parts = Path(relative).parts
        if not parts:
            continue
        category = parts[0].casefold()
        legacy_paths = LEGACY_CUSTOMIZATION_PATHS.get(category)
        if legacy_paths is None:
            continue
        unknown = _legacy_schema_paths(root) - legacy_paths
        if unknown:
            counts = unsupported_paths.setdefault(category, Counter())
            counts.update(unknown)

    catalogue_root = _catalogue_root(Path(extracted_dir))
    vehicles_root = catalogue_root / "scripts" / "item_defs" / "vehicles"
    vehicle_catalogue_report: dict = {
        "player_emblems": {
            "file_present": False, "groups": 0, "records": 0, "indexed_ids": 0,
        },
        "common_customization": {"file_present": False, "valid": None},
        "national_customization": {"files": 0, "valid": 0, "invalid": []},
    }

    player_emblems_path = vehicles_root / "common" / "player_emblems.xml"
    if player_emblems_path.is_file():
        vehicle_catalogue_report["player_emblems"]["file_present"] = True
        try:
            emblem_root = _parse_source_xml(player_emblems_path.read_bytes())
            groups = [node for node in list(emblem_root) if isinstance(node.tag, str)]
            vehicle_catalogue_report["player_emblems"]["groups"] = len(groups)
            for group in groups:
                emblems = group.find("emblems")
                if emblems is None:
                    continue
                for emblem in list(emblems):
                    if not isinstance(emblem.tag, str):
                        continue
                    identifier = (emblem.findtext("id") or "").strip()
                    if not identifier:
                        continue
                    vehicle_catalogue_report["player_emblems"]["records"] += 1
                    previous = items["player_emblems"].get(identifier)
                    current = CatalogueItem(
                        category="player_emblems",
                        identifier=identifier,
                        element=emblem,
                        source_path="scripts/item_defs/vehicles/common/player_emblems.xml",
                        group_name=group.tag,
                    )
                    if previous is None:
                        items["player_emblems"][identifier] = current
                    else:
                        duplicate = {
                            "category": "player_emblems",
                            "id": identifier,
                            "first": previous.source_path + ":" + previous.group_name,
                            "duplicate": current.source_path + ":" + current.group_name,
                        }
                        if _canonical_element(previous.element) == _canonical_element(emblem):
                            duplicate_ids.append(duplicate)
                        else:
                            conflicting_ids.append(duplicate)
        except (OSError, ET.ParseError) as exc:
            invalid_xml.append({
                "path": "scripts/item_defs/vehicles/common/player_emblems.xml",
                "error": f"{type(exc).__name__}: {exc}",
            })
        vehicle_catalogue_report["player_emblems"]["indexed_ids"] = len(
            items["player_emblems"]
        )

    common_customization = vehicles_root / "common" / "customization.xml"
    if common_customization.is_file():
        vehicle_catalogue_report["common_customization"]["file_present"] = True
        try:
            _parse_source_xml(common_customization.read_bytes())
            vehicle_catalogue_report["common_customization"]["valid"] = True
        except (OSError, ET.ParseError) as exc:
            vehicle_catalogue_report["common_customization"]["valid"] = False
            invalid_xml.append({
                "path": "scripts/item_defs/vehicles/common/customization.xml",
                "error": f"{type(exc).__name__}: {exc}",
            })

    national_files = sorted(
        vehicles_root.glob("*/customization.xml"),
        key=lambda path: path.as_posix().casefold(),
    )
    for path in national_files:
        if path.parent.name.casefold() == "common":
            continue
        vehicle_catalogue_report["national_customization"]["files"] += 1
        try:
            _parse_source_xml(path.read_bytes())
            vehicle_catalogue_report["national_customization"]["valid"] += 1
        except (OSError, ET.ParseError) as exc:
            vehicle_catalogue_report["national_customization"]["invalid"].append({
                "path": path.relative_to(catalogue_root).as_posix(),
                "error": f"{type(exc).__name__}: {exc}",
            })
            invalid_xml.append({
                "path": path.relative_to(catalogue_root).as_posix(),
                "error": f"{type(exc).__name__}: {exc}",
            })

    unresolved_references: list[dict] = []
    checked_references = 0
    for category, category_items in items.items():
        if category != "styles":
            continue
        for style in category_items.values():
            for target_category, identifier in _style_references(style.element):
                if target_category not in items or not items[target_category]:
                    continue
                checked_references += 1
                if identifier not in items[target_category]:
                    unresolved_references.append({
                        "source": style.source_path,
                        "style_id": style.identifier,
                        "target_category": target_category,
                        "target_id": identifier,
                    })

    category_report = {}
    categories = (
        set(categories_found)
        | set(LEGACY_CUSTOMIZATION_LIBRARY)
        | set(NO_LEGACY_CUSTOMIZATION_COUNTERPART)
    )
    for category in sorted(categories):
        files = [
            relative for relative in parsed_roots
            if Path(relative).parts and Path(relative).parts[0].casefold() == category
        ]
        spec = LEGACY_CUSTOMIZATION_LIBRARY.get(category)
        if spec is not None:
            status = "requires-transform"
            targets = list(spec.legacy_targets)
            note = spec.note
        else:
            status = "no-confirmed-legacy-counterpart"
            targets = []
            note = NO_LEGACY_CUSTOMIZATION_COUNTERPART.get(
                category, "No legacy conversion rule is registered for this category."
            )
        path_counts = unsupported_paths.get(category, Counter())
        category_report[category] = {
            "status": status if files else "not-present",
            "files": len(files),
            "records": record_counts.get(category, 0),
            "indexed_ids": len(items.get(category, {})),
            "unmatched_reference_paths": len(path_counts),
            "unmatched_path_examples": [
                {"path": path, "files": count}
                for path, count in path_counts.most_common(100)
            ],
            "legacy_targets": targets,
            "source_patterns": list(spec.source_patterns) if spec is not None else [],
            "note": note,
        }

    report = {
        "source_root": str(source_root),
        "xml_files": len(xml_files),
        "valid_xml_files": len(parsed_roots),
        "invalid_xml_files": invalid_xml,
        "categories": category_report,
        "duplicate_ids": duplicate_ids,
        "conflicting_ids": conflicting_ids,
        "unmatched_legacy_reference_paths": {
            category: [
                {"path": path, "files": count}
                for path, count in counts.most_common()
            ]
            for category, counts in sorted(unsupported_paths.items())
        },
        "style_references_checked": checked_references,
        "unresolved_style_references": unresolved_references,
        "vehicle_catalogues": vehicle_catalogue_report,
        "resources": _audit_extracted_customization_resources(Path(extracted_dir)),
        "legacy_schema_note": (
            "The embedded legacy element paths are a generic reference derived from "
            "bundled 0.9.22 fixture XML. An unmatched path is not by itself proof "
            "that the old client rejects the field; it requires semantic review."
        ),
        "conversion_policy": (
            "Only categories with an explicit legacy transform may be converted. "
            "Modern XML is never copied directly to the legacy client."
        ),
    }
    return CustomizationLibrary(items=items, report=report)


def audit_customization_catalogues(extracted_dir: Path) -> dict:
    return load_customization_library(extracted_dir).report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Load and validate extracted World of Tanks customization catalogues."
    )
    parser.add_argument(
        "--extracted",
        type=Path,
        default=config.EXTRACTED_DIR,
        help="Output/Extracted directory (default: configured Extracted directory).",
    )
    parser.add_argument(
        "--report",
        type=Path,
        default=None,
        help="Optional JSON report destination.",
    )
    args = parser.parse_args(argv)

    try:
        report = audit_customization_catalogues(args.extracted)
    except Exception as exc:
        print(f"[ERROR] {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    payload = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True)
    if args.report is not None:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(payload + "\n", encoding="utf-8")
    print(payload)

    resources = report["resources"]
    if (
        report["invalid_xml_files"]
        or report["conflicting_ids"]
        or resources.get("manifest_error")
        or resources.get("missing_in_source")
        or resources.get("missing_on_disk")
        or resources.get("integrity_errors")
    ):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
