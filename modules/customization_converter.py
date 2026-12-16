"""Conservative conversion of modern customization XML to legacy 0.9.22 XML.

Only fields represented in the bundled 0.9.22 XML examples are emitted.
Modern-only fields are omitted and reported; this module never fabricates IDs,
vehicle mappings, tiling values, prices or asset payloads.
"""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path, PurePosixPath

from modules import xml_converter as xml


SOURCE_ROOT = Path("scripts") / "item_defs" / "customization"
OUTPUT_ROOT = Path("scripts") / "item_defs" / "customization"


# Child element allowlists are based on the 0.9.22 fixture layout. Unknown
# children are removed from the candidate output and listed in the report.
SCHEMAS: dict[str, dict[str, set[str]]] = {
    "camouflages": {
        "root": {"itemGroup"},
        "root/itemGroup": {
            "name", "userString", "season", "historical", "invisibilityFactor",
            "priceGroup", "vehicleFilter", "camouflage", "tags",
        },
        "root/itemGroup/vehicleFilter": {"include", "exclude"},
        "root/itemGroup/vehicleFilter/include": {"tags", "levels", "nations", "vehicles"},
        "root/itemGroup/vehicleFilter/exclude": {"tags", "levels", "nations", "vehicles"},
        "root/itemGroup/camouflage": {
            "id", "texture", "userString", "description", "scales",
            "palettes", "tiling",
        },
        "root/itemGroup/camouflage/palettes": {"palette"},
        "root/itemGroup/camouflage/palettes/palette": {"c0", "c1", "c2", "c3"},
        "root/itemGroup/camouflage/tiling": {"*"},
    },
    "decals": {
        "root": {"itemGroup"},
        "root/itemGroup": {
            "name", "userString", "season", "historical", "priceGroup", "tags",
            "vehicleFilter", "decal", "type",
        },
        "root/itemGroup/vehicleFilter": {"include", "exclude"},
        "root/itemGroup/vehicleFilter/include": {"tags", "levels", "nations", "vehicles"},
        "root/itemGroup/vehicleFilter/exclude": {"tags", "levels", "nations", "vehicles"},
        "root/itemGroup/decal": {
            "id", "name", "texture", "userString", "description", "mirror", "tags",
        },
    },
    "modifications": {
        "root": {"itemGroup"},
        "root/itemGroup": {
            "name", "userString", "season", "historical", "priceGroup",
            "vehicleFilter", "modification", "tags",
        },
        "root/itemGroup/vehicleFilter": {"include", "exclude"},
        "root/itemGroup/vehicleFilter/include": {"tags", "levels", "nations", "vehicles"},
        "root/itemGroup/vehicleFilter/exclude": {"tags", "levels", "nations", "vehicles"},
        "root/itemGroup/modification": {
            "id", "texture", "userString", "description", "season",
            "historical", "effects",
        },
        "root/itemGroup/modification/effects": {"effect"},
        "root/itemGroup/modification/effects/effect": {"type", "value"},
    },
    "paints": {
        "root": {"itemGroup"},
        "root/itemGroup": {
            "name", "userString", "season", "historical", "priceGroup",
            "vehicleFilter", "usages", "paint", "tags",
        },
        "root/itemGroup/vehicleFilter": {"include", "exclude"},
        "root/itemGroup/vehicleFilter/include": {"tags", "levels", "nations", "vehicles"},
        "root/itemGroup/vehicleFilter/exclude": {"tags", "levels", "nations", "vehicles"},
        "root/itemGroup/usages": {"item"},
        "root/itemGroup/usages/item": {"componentType", "cost"},
        "root/itemGroup/paint": {
            "id", "texture", "color", "gloss", "metallic", "userString",
            "description", "season", "historical", "tags",
        },
    },
    "styles": {
        "root": {"itemGroup"},
        "root/itemGroup": {
            "name", "userString", "season", "historical", "priceGroup",
            "vehicleFilter", "style", "tags",
        },
        "root/itemGroup/vehicleFilter": {"include", "exclude"},
        "root/itemGroup/vehicleFilter/include": {"tags", "levels", "nations", "vehicles"},
        "root/itemGroup/vehicleFilter/exclude": {"tags", "levels", "nations", "vehicles"},
        "root/itemGroup/style": {
            "id", "texture", "userString", "description", "season",
            "historical", "isRent", "rentCount", "tags", "outfits",
        },
        "root/itemGroup/style/outfits": {"outfit"},
        "root/itemGroup/style/outfits/outfit": {
            "season", "paints", "camouflages", "decals", "modifications",
        },
        "root/itemGroup/style/outfits/outfit/paints": {"item"},
        "root/itemGroup/style/outfits/outfit/paints/item": {"id", "appliedTo"},
        "root/itemGroup/style/outfits/outfit/camouflages": {"item"},
        "root/itemGroup/style/outfits/outfit/camouflages/item": {
            "id", "appliedTo", "patternSize", "palette",
        },
        "root/itemGroup/style/outfits/outfit/decals": {"item"},
        "root/itemGroup/style/outfits/outfit/decals/item": {"id", "appliedTo"},
        "root/itemGroup/style/outfits/outfit/modifications": {"item"},
    },
    "pricegroups": {
        "root": {"priceGroup"},
        "root/priceGroup": {"id", "name", "tags", "price", "notInShop"},
        "root/priceGroup/price": {"gold"},
    },
}


CATEGORY_SOURCES = {
    "camouflages": "camouflages/list.xml",
    "decals": "decals/list.xml",
    "modifications": "modifications/list.xml",
    "paints": "paints/list.xml",
    "styles": "styles/list.xml",
    "pricegroups": "priceGroups/list.xml",
}

CATEGORY_TARGETS = {
    "camouflages": ("camouflages/camouflages.xml",),
    "decals": ("decals/list.xml",),
    "modifications": ("modifications/list.xml", "modifications/modifications.xml"),
    "paints": ("paints/list.xml",),
    "styles": ("styles/list.xml",),
    "pricegroups": ("priceGroups/list.xml",),
}

PRICE_GROUP_SPLITS = {
    "camouflages.xml": ("camouflages.xml",),
    "inscriptions.xml": ("inscriptions.xml", "inscriptions_NA.xml", "inscriptions_nonNA.xml"),
    "legacy.xml": ("emblems.xml", "emblems_NA.xml", "emblems_nonNA.xml"),
    "modifications.xml": ("modifications.xml",),
    "paints.xml": ("paints.xml",),
    "styles.xml": ("styles.xml", "styles_EU.xml", "styles_NA.xml", "styles_nonEU.xml", "styles_nonNA.xml"),
}

SUPPORTED_PRICE_GROUP_TAGS = {
    "camouflages", "emblems", "inscriptions", "legacy", "modifications",
    "paints", "styles",
}


def _source_root(extracted_dir: Path) -> Path:
    root = Path(extracted_dir)
    candidates = (
        root / "_catalogues" / SOURCE_ROOT,
        root / SOURCE_ROOT,
        root,
    )
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    return candidates[0]


def _parse_source(path: Path) -> ET.Element:
    payload = path.read_bytes()
    readable, _representation = xml.unpack_xml_with_namespace_recovery(payload)
    return ET.fromstring(readable)


def _filtered_clone(
    node: ET.Element,
    category: str,
    path: str,
    dropped: Counter[str],
) -> ET.Element | None:
    schema = SCHEMAS[category]
    allowed = schema.get(path)
    children = list(node)
    if allowed is None and children:
        dropped[path] += 1
        return None

    result = ET.Element(node.tag)
    if node.attrib:
        for name in node.attrib:
            dropped[f"{path}/@{name}"] += 1

    if not children:
        result.text = node.text
        return result

    for child in children:
        if not isinstance(child.tag, str):
            continue
        if child.tag.startswith("xmlns:") or child.tag in {"xmlref", "xmlref_marker"}:
            continue
        if "*" not in allowed and child.tag not in allowed:
            dropped[f"{path}/{child.tag}"] += 1
            continue
        cloned = _filtered_clone(
            child, category, f"{path}/{child.tag}", dropped
        )
        if cloned is not None:
            result.append(cloned)

    if node.text and node.text.strip():
        result.text = node.text
    if node.tail and node.tail.strip():
        result.tail = node.tail
    return result


def _normalize_values(root: ET.Element, category: str) -> None:
    for node in root.iter():
        if not isinstance(node.tag, str):
            continue
        if node.tag.casefold() == "historical":
            value = (node.text or "").strip().casefold()
            if value in {"0", "false", "no"}:
                node.text = "false"
            elif value in {"1", "true", "yes"}:
                node.text = "true"
        elif category == "decals" and node.tag == "type":
            value = (node.text or "").strip().casefold()
            if value == "emblem":
                node.text = "EMBLEM"
            elif value == "inscription":
                node.text = "INSCRIPTION"


def _convert_one(
    category: str, source: Path, destination: Path
) -> dict:
    root = _parse_source(source)
    dropped: Counter[str] = Counter()
    converted_root = _filtered_clone(root, category, "root", dropped)
    if converted_root is None:
        raise ValueError(f"{category}: source root is not supported")
    _normalize_values(converted_root, category)

    record_tag = "priceGroup" if category == "pricegroups" else (
        "camouflage" if category == "camouflages" else (
            "decal" if category == "decals" else (
                "modification" if category == "modifications" else (
                    "paint" if category == "paints" else "style"
                )
            )
        )
    )
    records = sum(1 for _ in converted_root.iter(record_tag))
    if category == "pricegroups":
        records = sum(1 for _ in converted_root.findall("priceGroup"))
    payload = ET.tostring(
        converted_root, encoding="utf-8", xml_declaration=True
    )
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(payload)
    return {
        "source": source.as_posix(),
        "target": destination.as_posix(),
        "records": records,
        "bytes": len(payload),
        "dropped_paths": dict(dropped),
        "dropped_nodes": sum(dropped.values()),
    }


def _price_group_filter(root: ET.Element, dropped: Counter[str]) -> ET.Element:
    result = ET.Element("root")
    for group in root.findall("priceGroup"):
        tags = (group.findtext("tags") or "").casefold().split()
        category = next((token for token in tags if token in SUPPORTED_PRICE_GROUP_TAGS), "")
        if not category:
            dropped["root/priceGroup|unsupported price-group category"] += 1
            continue
        cloned = _filtered_clone(group, "pricegroups", "root/priceGroup", dropped)
        if cloned is not None:
            result.append(cloned)
    return result


def _convert_price_group_splits(
    source_root: Path, output_root: Path
) -> list[dict]:
    results: list[dict] = []
    source_dir = source_root / "priceGroups"
    for target_name, source_names in PRICE_GROUP_SPLITS.items():
        merged = ET.Element("root")
        seen_ids: dict[str, bytes] = {}
        for source_name in source_names:
            source = source_dir / source_name
            if not source.is_file():
                continue
            root = _parse_source(source)
            for group in root.findall("priceGroup"):
                cloned = _filtered_clone(
                    group, "pricegroups", "root/priceGroup", Counter()
                )
                if cloned is None:
                    continue
                identifier = (cloned.findtext("id") or "").strip()
                signature = ET.tostring(cloned, encoding="utf-8")
                if identifier and identifier in seen_ids:
                    if seen_ids[identifier] != signature:
                        raise ValueError(
                            f"conflicting price group ID {identifier} in {source_name}"
                        )
                    continue
                if identifier:
                    seen_ids[identifier] = signature
                merged.append(cloned)

        if not len(merged):
            continue
        target = output_root / "priceGroups" / target_name
        payload = ET.tostring(merged, encoding="utf-8", xml_declaration=True)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)
        results.append({
            "source": [str(source_dir / name) for name in source_names if (source_dir / name).is_file()],
            "target": target.as_posix(),
            "records": len(merged),
            "bytes": len(payload),
        })
    return results


def convert_customization_catalogues(
    extracted_dir: Path, output_dir: Path
) -> dict:
    """Write conservative 0.9.22-format candidates from Extracted sources."""
    source_root = _source_root(Path(extracted_dir))
    if not source_root.is_dir():
        raise FileNotFoundError(
            f"Extracted customization XML is missing: {source_root}"
        )
    output_root = Path(output_dir) / OUTPUT_ROOT
    results: dict[str, dict] = {}
    missing: list[str] = []

    for category, relative in CATEGORY_SOURCES.items():
        source = source_root / relative
        if not source.is_file():
            missing.append(relative)
            continue
        targets = CATEGORY_TARGETS[category]
        category_results = []
        for target_relative in targets:
            category_results.append(
                _convert_one(
                    category,
                    source,
                    output_root / PurePosixPath(target_relative),
                )
            )
        results[category] = {
            "status": "partial-candidate" if any(x["dropped_nodes"] for x in category_results) else "converted-candidate",
            "source": relative,
            "records": category_results[0]["records"],
            "targets": category_results,
            "dropped_nodes": sum(x["dropped_nodes"] for x in category_results),
            "dropped_paths": dict(Counter({
                key: value
                for item in category_results
                for key, value in item["dropped_paths"].items()
            })),
        }

    price_groups_source = source_root / "priceGroups" / "list.xml"
    if price_groups_source.is_file():
        source = _parse_source(price_groups_source)
        dropped: Counter[str] = Counter()
        converted = _price_group_filter(source, dropped)
        target = output_root / "priceGroups" / "list.xml"
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = ET.tostring(converted, encoding="utf-8", xml_declaration=True)
        target.write_bytes(payload)
        split_results = _convert_price_group_splits(source_root, output_root)
        results["pricegroups"] = {
            "status": "partial-candidate" if dropped else "converted-candidate",
            "source": "priceGroups/list.xml",
            "records": len(converted),
            "targets": [{
                "source": "priceGroups/list.xml",
                "target": target.as_posix(),
                "records": len(converted),
                "bytes": len(payload),
                "dropped_nodes": dict(dropped),
            }, *split_results],
            "dropped_nodes": sum(dropped.values()),
            "dropped_paths": dict(dropped),
        }
    elif "pricegroups" in missing:
        pass

    report = {
        "source_root": str(source_root),
        "output_root": str(output_root),
        "categories": results,
        "missing_source_files": missing,
        "policy": (
            "Only legacy-shaped fields are emitted. Modern-only fields and price groups "
            "without a confirmed legacy category are omitted and counted. Camouflage "
            "tilingSettings are not guessed into per-vehicle legacy tiling values."
        ),
    }
    report_path = Path(output_dir) / "customization_conversion_report.json"
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return report


__all__ = ["convert_customization_catalogues"]
