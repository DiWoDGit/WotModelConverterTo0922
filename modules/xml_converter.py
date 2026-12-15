# -*- coding: utf-8 -*-
"""XML conversion pipeline: new World of Tanks XML -> old-client XML.

This module owns Packed XML unpacking, legacy schema discovery, element/
attribute/tag-value transforms, vehicle list extraction and localization.
The generic 0.9.22 schema is embedded in this module. No old vehicle or
module IDs are required or consulted during conversion.
"""
from __future__ import annotations

import base64
import csv
import gzip
import json
import math
import os
import re
import struct
import sys
import zipfile
import zlib
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, BinaryIO, Dict, Iterable, Optional, Set, Tuple

PACKED_XML_MAGIC = 0x62A14E45
BIGWORLD_PACKED_MAGIC = PACKED_XML_MAGIC


class PackedXmlError(ValueError):
    """Malformed or unsupported BigWorld Packed XML resource."""


class PackedXmlUnpacker:
    def __init__(self, data: bytes):
        self.data = data
        self.pos = 0
        self.dictionary: list[str] = []

    def _read(self, length: int) -> bytes:
        if length < 0 or self.pos + length > len(self.data):
            raise PackedXmlError(
                f"Truncated Packed XML at 0x{self.pos:X}: requested {length} bytes"
            )
        result = self.data[self.pos:self.pos + length]
        self.pos += length
        return result

    def _u8(self) -> int:
        return self._read(1)[0]

    def _u16(self) -> int:
        return struct.unpack("<H", self._read(2))[0]

    def _u32(self) -> int:
        return struct.unpack("<I", self._read(4))[0]

    def _cstring(self) -> str:
        end = self.data.find(b"\0", self.pos)
        if end < 0:
            raise PackedXmlError("Unterminated Packed XML string dictionary")
        raw = self.data[self.pos:end]
        self.pos = end + 1
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise PackedXmlError(f"Invalid UTF-8 in dictionary at 0x{self.pos:X}") from exc

    @staticmethod
    def _decode_integer(raw: bytes) -> int:
        # BigWorld DataSection integer values are signed little-endian values.
        # Accept the widths emitted by the original client (0/1/2/4/8 bytes).
        if len(raw) not in (0, 1, 2, 4, 8):
            raise PackedXmlError(f"Unsupported integer payload width: {len(raw)}")
        if not raw:
            return 0
        return int.from_bytes(raw, "little", signed=True)

    def _read_dictionary(self) -> None:
        if len(self.data) < 6:
            raise PackedXmlError("Packed XML header is truncated")
        if self._u32() != PACKED_XML_MAGIC:
            raise PackedXmlError("Not a BigWorld Packed XML resource")
        version = self._u8()
        if version != 0:
            raise PackedXmlError(f"Unsupported Packed XML version: {version}")
        while True:
            entry = self._cstring()
            if not entry:
                break
            self.dictionary.append(entry)
            if len(self.dictionary) > 65535:
                raise PackedXmlError("Packed XML dictionary exceeds 65535 entries")

    def _read_descriptor(self) -> tuple[int, int]:
        raw = self._u32()
        return (raw >> 28) & 0xF, raw & 0x0FFFFFFF

    def _read_section(self, parent: ET.Element, depth: int = 0) -> None:
        if depth > 64:
            raise PackedXmlError("Packed XML nesting exceeds 64 levels")

        child_count = self._u16()
        own_type, own_end = self._read_descriptor()
        children: list[tuple[int, int, int]] = []
        for _ in range(child_count):
            name_index = self._u16()
            child_type, child_end = self._read_descriptor()
            children.append((name_index, child_type, child_end))

        self._read_value(parent, own_type, own_end, previous_end=0, depth=depth)
        previous_end = own_end
        for name_index, child_type, child_end in children:
            if name_index >= len(self.dictionary):
                raise PackedXmlError(f"Invalid string dictionary index: {name_index}")
            if child_end < previous_end:
                raise PackedXmlError("Packed XML child offsets are not monotonic")
            child = ET.SubElement(parent, self.dictionary[name_index])
            self._read_value(child, child_type, child_end,
                             previous_end=previous_end, depth=depth)
            previous_end = child_end

    def _read_value(self, node: ET.Element, kind: int, end: int,
                    previous_end: int, depth: int) -> None:
        length = end - previous_end
        if length < 0:
            raise PackedXmlError("Packed XML data offsets are not monotonic")

        if kind == 0:
            # Nested section data is self-describing; its own byte layout starts
            # at the current stream position rather than using the parent's end.
            self._read_section(node, depth + 1)
            return

        raw = self._read(length)
        if kind == 1:
            try:
                node.text = raw.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise PackedXmlError("Invalid UTF-8 string in Packed XML") from exc
        elif kind == 2:
            node.text = str(self._decode_integer(raw))
        elif kind == 3:
            if len(raw) % 4:
                raise PackedXmlError(f"Float vector size is not divisible by 4: {len(raw)}")
            values = struct.unpack("<" + "f" * (len(raw) // 4), raw) if raw else ()
            if not all(math.isfinite(value) for value in values):
                raise PackedXmlError("Non-finite float in Packed XML")
            if len(values) == 12:
                for row_index in range(4):
                    row = ET.SubElement(node, f"row{row_index}")
                    row.text = " ".join(format(x, ".9g") for x in values[row_index * 3:row_index * 3 + 3])
            else:
                node.text = " ".join(format(value, ".9g") for value in values)
        elif kind == 4:
            if len(raw) not in (0, 1):
                raise PackedXmlError(f"Boolean payload must be 0 or 1 byte, got {len(raw)}")
            node.text = "true" if raw and raw[0] == 1 else "false"
        elif kind == 5:
            # BigWorld compressed-string payload: the original XML representation
            # is the base64 encoding of the stored bytes.
            node.text = base64.b64encode(raw).decode("ascii")
        elif kind == 6:
            # Preserve encrypted/opaque payloads losslessly rather than guessing.
            node.set("encoding", "encrypted-base64")
            node.text = base64.b64encode(raw).decode("ascii")
        else:
            raise PackedXmlError(f"Unknown Packed XML value type: {kind}")

    def unpack(self) -> ET.Element:
        self._read_dictionary()
        root = ET.Element("root")
        self._read_section(root)
        if self.pos != len(self.data):
            raise PackedXmlError(
                f"Packed XML has {len(self.data) - self.pos} trailing bytes"
            )
        return root


def unpack_xml_bytes(payload: bytes) -> tuple[bytes, str]:
    """Return readable XML bytes and representation label.

    Packed XML gets decoded and pretty-printed. Existing plain XML is validated
    but returned byte-for-byte unchanged, preserving its original formatting,
    encoding declaration, comments and attribute order.
    """
    if len(payload) >= 4 and struct.unpack_from("<I", payload, 0)[0] == PACKED_XML_MAGIC:
        root = PackedXmlUnpacker(payload).unpack()
        tree = ET.ElementTree(root)
        ET.indent(tree, space="  ")
        import io
        stream = io.BytesIO()
        tree.write(stream, encoding="utf-8", xml_declaration=True,
                   short_empty_elements=True)
        return stream.getvalue(), "bigworld-packed-xml-unpacked"

    try:
        ET.fromstring(payload)
    except ET.ParseError as exc:
        raise PackedXmlError(f"XML is neither BigWorld packed data nor readable XML: {exc}") from exc
    return payload, "plain-xml-copied-unchanged"


def unpack_file(source: Path, destination: Path) -> str:
    payload = source.read_bytes()
    readable, kind = unpack_xml_bytes(payload)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(readable)
    return kind

# ---------------------------------------------------------------------------
# Embedded generic new -> legacy tag-value rules
# ---------------------------------------------------------------------------
_STABILIZER_NEW_RE = re.compile(r"^aimingStabilizer_class[0-9]+_user$")
_RAMMER_NEW_RE = re.compile(r"^tankRammer_class[0-9]+_user$")
_STABILIZER_OLD_RE = re.compile(r"^aimingStabilizer_Mk[0-9]+_user$")
_RAMMER_OLD_RE = re.compile(r"^(?:medium|large)Caliber(?:Tank|Howitzer)Rammer_user$")
_VENTILATION_RE = re.compile(r"^improvedVentilation_class[0-9]+_user$")
_ANTIFRAG_RE = re.compile(r"^antifragmentationLining_[A-Za-z0-9]+_user$")
_VEHICLE_CLASS_RES = (
    re.compile(r"^(?:light|medium|heavy)Tank(?:[0-9]+|Artefacts_User)?$"),
    re.compile(r"^(?:AT-SPG[0-9]*|SPG|(?:light|medium|heavy)(?:AT-SPG|SPG))$"),
)

# Generic per-nation legacy default emblems (0.9.22 token vocabulary).
# These are static defaults, never looked up from a same-ID old vehicle.
LEGACY_DEFAULT_EMBLEM_BY_NATION = {
    "china": "china_star",
    "czech": "czech_round",
    "france": "french_rose",
    "germany": "germany_cross",
    "japan": "japanese_sun",
    "poland": "poland_chekers",
    "sweden": "swedish_flag",
    "uk": "britain_color",
    "usa": "usa_star",
    "ussr": "ussr_star",
}
LEGACY_FALLBACK_EMBLEM = "ussr_star"


def _family(token: str) -> Optional[str]:
    """Return the semantic token family, if it has versioned variants."""
    if _STABILIZER_NEW_RE.fullmatch(token):
        return "aimingStabilizer"
    if _RAMMER_NEW_RE.fullmatch(token):
        return "tankRammer"
    if _VENTILATION_RE.fullmatch(token):
        return "improvedVentilation"
    if _ANTIFRAG_RE.fullmatch(token):
        return "antifragmentationLining"
    if any(pattern.fullmatch(token) for pattern in _VEHICLE_CLASS_RES):
        return "vehicleClass"
    return None


def _family_values(family: str, values: Set[str]) -> Set[str]:
    """Select legacy values belonging to a semantic family."""
    if family == "aimingStabilizer":
        return {value for value in values if _STABILIZER_OLD_RE.fullmatch(value)}
    if family == "tankRammer":
        return {value for value in values if _RAMMER_OLD_RE.fullmatch(value)}
    if family == "improvedVentilation":
        return {value for value in values if _VENTILATION_RE.fullmatch(value)}
    if family == "antifragmentationLining":
        return {value for value in values if _ANTIFRAG_RE.fullmatch(value)}
    if family == "vehicleClass":
        return {value for value in values
                if any(pattern.fullmatch(value) for pattern in _VEHICLE_CLASS_RES)}
    return set()


def vehicle_tag_family(token: str) -> Optional[str]:
    """Public classifier used by the semantic validator."""
    return _family(token)


def legacy_family_values(family: str, values: Set[str]) -> Set[str]:
    """Public selector for legacy values in a marker family."""
    return _family_values(family, values)


def _resolve_alias(token: str, allowed_values: Set[str], kind: str,
                   new_vehicle_tags: Set[str]) -> Tuple[bool, Set[str]]:
    """Return generic legacy alias replacements for a tag token.

    Only the new vehicle's own classification tags may inform a conversion;
    no same-ID vehicle or module is looked up in the old client.
    """
    family = _family(token)
    if not family:
        return False, set()

    if kind == "list":
        if family == "vehicleClass":
            if token in allowed_values:
                return True, {token}
            # Keep the base class only when it is a valid legacy token.
            for base in ("lightTank", "mediumTank", "heavyTank", "AT-SPG", "SPG"):
                if token.startswith(base) and base in allowed_values:
                    return True, {base}
            return True, set()
        if family == "aimingStabilizer":
            if "heavyTank" in new_vehicle_tags:
                value = "aimingStabilizer_Mk2_user"
            elif {"mediumTank", "lightTank"} & new_vehicle_tags:
                value = "aimingStabilizer_Mk1_user"
            else:
                value = ""
            return True, ({value} if value in allowed_values else set())
        if family in {"improvedVentilation", "antifragmentationLining"}:
            return True, ({token} if token in allowed_values else set())
        # `classN` does not reveal caliber/type, so unsupported rammer tokens
        # are dropped rather than guessed.
        if family == "tankRammer":
            return True, set()
        return True, set()

    if family == "aimingStabilizer":
        return True, {value for value in allowed_values if _STABILIZER_OLD_RE.fullmatch(value)}
    if family == "tankRammer":
        return True, {value for value in allowed_values if _RAMMER_OLD_RE.fullmatch(value)}
    return False, set()

def transform_tag_values(text: Optional[str], allowed_values: Set[str], *,
                          kind: str, path: str,
                          new_vehicle_tags: Optional[Set[str]] = None
                          ) -> tuple[Optional[str], dict]:
    """Convert values inside one XML ``<tags>`` node.

    Returns ``(converted_text, stats)``. All ordinary values must occur in
    the embedded 0.9.22 vocabulary at this exact XML path. Versioned marker
    families are translated only through generic deterministic rules.
    """
    new_vehicle_tags = new_vehicle_tags or set()
    kept = []
    aliases = Counter()
    removed = Counter()

    for token in (text or "").split():
        handled, replacements = _resolve_alias(
            token, allowed_values, kind, new_vehicle_tags,
        )
        if handled:
            if replacements:
                for replacement in sorted(replacements):
                    if replacement not in kept:
                        kept.append(replacement)
                    if replacement != token:
                        aliases[f"{token} -> {replacement}"] += 1
            else:
                removed[f"{path}|{token}|no matching legacy value for this vehicle or context"] += 1
            continue

        if token in allowed_values:
            if token not in kept:
                kept.append(token)
        else:
            removed[f"{path}|{token}|tag value absent from the legacy <tags> vocabulary at this XML path"] += 1

    return (" ".join(kept) if kept else None,
            {"tag_value_aliases": dict(aliases),
             "removed_tag_values": dict(removed)})

# ---------------------------------------------------------------------------
# Embedded new -> legacy XML schema transformer
# ---------------------------------------------------------------------------
PathKey = Tuple[str, ...]

# Identifiers below these collections differ between vehicles and are not
# structural element names.  They are represented by a wildcard in the schema.
DYNAMIC_CHILDREN = {
    "chassis", "turrets0", "turrets1", "turrets2", "turrets3",
    "guns", "engines", "radios", "fuelTanks", "suspensions", "shots",
}
DYNAMIC_ROOT_KINDS = {"components", "list"}

_COMPONENT_FILENAME_ALIASES = {
    "fueltanks": ("fueltanks.xml", "fueltank.xml", "fuel_tanks.xml"),
    "fuel_tanks": ("fuelTanks.xml", "fueltanks.xml", "fuel_tanks.xml"),
    "engines": ("engines.xml",),
    "guns": ("guns.xml",),
    "radios": ("radios.xml",),
    "shells": ("shells.xml",),
    "chassis": ("chassis.xml",),
    "turrets": ("turrets.xml",),
}

_COMPONENT_ENUM_PATHS = {
    "effects", "reloadEffect", "recoil/recoilEffect", "wwsoundPC", "wwsoundNPC",
    "kind", "icon", "notInShop", "hasStun", "isTracer",
}

# These are the root-level nation identifiers in customization.xml, not schema
# fields.  Keep them as data keys only when the old corpus contains a nation key.
# Intentionally no wildcard here: a nation absent from the legacy corpus is not
# assumed to be understood by the legacy client.

@dataclass
class LegacySchema:
    paths: Dict[str, Set[PathKey]] = field(default_factory=dict)
    files: Dict[str, Set[str]] = field(default_factory=dict)
    tags: Dict[str, Set[str]] = field(default_factory=dict)
    attributes: Dict[str, Dict[PathKey, Set[str]]] = field(default_factory=dict)
    tag_contexts: Dict[str, Set[str]] = field(default_factory=dict)
    # Allowed text values for legacy <tags> nodes, keyed by exact normalized
    # path. Generic vocabularies are embedded, without runtime client lookup.
    tag_values: Dict[str, Dict[PathKey, Set[str]]] = field(default_factory=dict)
    # Component catalogue scalar vocabularies and required paths are embedded
    # from the 0.9.22 format corpus. Paths are
    # normalized with dynamic component-name wildcards, so newly named modules
    # are checked against the category schema rather than their own name.
    component_text_values: Dict[str, Dict[PathKey, Set[str]]] = field(default_factory=dict)
    component_required_paths: Dict[str, Set[PathKey]] = field(default_factory=dict)
    # Generic legacy scalar vocabularies embedded from the 0.9.22 format.
    # This schema contains no vehicle IDs, no module names and no per-vehicle
    # source records. New vehicles are always converted from generic rules.
    vehicle_text_values: Dict[PathKey, Counter[str]] = field(default_factory=dict)
    required_vehicle_paths: Set[PathKey] = field(default_factory=set)
    required_list_entry_fields: Set[str] = field(default_factory=set)
    legacy_defaults: Dict[str, str] = field(default_factory=dict)
    legacy_float_defaults: Dict[str, float] = field(default_factory=dict)
    legacy_maxload_ratio: float = 1.9
    chassis_health_ratio: float = 0.25
    chassis_regen_ratio: float = 0.75
    emblem_slot_names: Dict[str, Set[str]] = field(default_factory=dict)

    def has_path(self, kind: str, path: PathKey) -> bool:
        return path in self.paths.get(kind, set())


@dataclass
class TransformResult:
    xml_bytes: bytes
    stats: dict


def _strip_unknown_element_prefixes(data: bytes) -> bytes:
    """Strip unbound element prefixes used as data keys in the provided dumps."""
    return re.sub(
        rb"(<\s*/?\s*)[A-Za-z_][A-Za-z0-9_.-]*:([A-Za-z_][A-Za-z0-9_.-]*)(?=[\s>/])",
        rb"\1\2",
        data,
    )


def _kind_from_relative_path(relative_path: str) -> Optional[str]:
    p = relative_path.replace("\\", "/")
    marker = "/scripts/item_defs/vehicles/"
    if marker not in "/" + p:
        return None
    tail = ("/" + p).split(marker, 1)[1]
    parts = tail.split("/")
    if not parts:
        return None
    if parts[0] == "common":
        return "common/" + "/".join(parts[1:])
    if len(parts) >= 2 and parts[1] == "components":
        return "components/" + parts[-1]
    if parts[-1].casefold() == "list.xml":
        return "list"
    if parts[-1].casefold() == "customization.xml":
        return "customization"
    if len(parts) >= 2 and parts[-1].casefold().endswith(".xml"):
        return "vehicle"
    return None


def is_vehicle_definition_path(relative_path: str) -> bool:
    return _kind_from_relative_path(relative_path) is not None


def _norm_path(parent_path: PathKey, tag: str, kind: str) -> PathKey:
    if parent_path == ("root",) and (
        kind in DYNAMIC_ROOT_KINDS or kind.startswith("components/")
    ):
        # Module names are dynamic root keys in each components/*.xml catalog.
        # This lets us convert a newly introduced module using the legacy
        # schema of its category without requiring that its ID already existed.
        return parent_path + ("*",)
    if (
        kind.startswith("components/")
        and kind.casefold() != "components/shells.xml"
        and parent_path == ("root", "*")
    ):
        # Old non-shell component catalogues are <root><shared><MODULE>...</MODULE>
        # (or <root><ids>...</ids>). The shared/ids container and the module
        # identifier are both dynamic positions. The previous implementation
        # wildcarded only the container, then treated MODULE as a literal tag;
        # exported fragments omit no field intentionally, but that mismatch
        # stripped every field such as engines/V_64/tags during filtering.
        return parent_path + ("*",)
    if parent_path and parent_path[-1] in DYNAMIC_CHILDREN:
        return parent_path + ("*",)
    return parent_path + (tag,)


def _walk_paths(root: ET.Element, kind: str) -> Iterable[tuple[PathKey, ET.Element]]:
    def walk(node: ET.Element, parent: PathKey):
        path = _norm_path(parent, node.tag, kind)
        yield path, node
        for child in list(node):
            yield from walk(child, path)
    yield from walk(root, ())


def _parse_xml(data: bytes) -> ET.Element:
    cooked = _strip_unknown_element_prefixes(data).lstrip(b"\xef\xbb\xbf")
    return ET.fromstring(cooked, parser=ET.XMLParser())


def _safe_float(value: Optional[str], fallback: float = 0.0) -> float:
    try:
        result = float(value) if value is not None else fallback
        return result if math.isfinite(result) else fallback
    except (TypeError, ValueError):
        return fallback



def _component_records_from_root(root: ET.Element, kind: str) -> list[ET.Element]:
    """Return real legacy module records (not ids/shared containers)."""
    filename = kind.rsplit("/", 1)[-1].casefold()
    if filename == "shells.xml":
        return [
            child for child in list(root)
            if isinstance(child.tag, str)
            and child.tag.casefold() not in {"icons", "ids", "shared", "xmlref", "xmlref_marker"}
            and list(child)
        ]
    if filename in {"chassis.xml", "turrets.xml"}:
        # In 0.9.22 these catalogues contain only name -> numeric ID maps.
        return []
    shared = root.find("shared")
    if shared is None:
        return []
    return [child for child in list(shared) if isinstance(child.tag, str)]


def _component_record_base_path(kind: str) -> PathKey:
    # Parent context before a module record: root for shells, root/shared for
    # the dictionaries whose records are nested under <shared>.
    return ("root",) if kind.rsplit("/", 1)[-1].casefold() == "shells.xml" else ("root", "*")


def _component_nation_from_rel(rel: str) -> str:
    parts = PurePosixPath(rel).parts
    try:
        index = [i for i, part in enumerate(parts) if part.casefold() == "vehicles"][-1]
        if index + 1 < len(parts):
            return parts[index + 1].casefold()
    except (ValueError, IndexError):
        pass
    return "common"


def _component_walk_record(record: ET.Element, kind: str) -> list[tuple[PathKey, ET.Element]]:
    base = _component_record_base_path(kind)
    record_path = _norm_path(base, record.tag, kind)
    result: list[tuple[PathKey, ET.Element]] = []
    def walk(node: ET.Element, path: PathKey):
        result.append((path, node))
        for child in list(node):
            child_path = _norm_path(path, child.tag, kind)
            walk(child, child_path)
    walk(record, record_path)
    return result


def _component_path_present(record: ET.Element, suffix: PathKey) -> bool:
    """Match a required relative path; '*' means every dynamic child must match."""
    def match(node: ET.Element, tokens: tuple[str, ...]) -> bool:
        if not tokens:
            return True
        token, rest = tokens[0], tokens[1:]
        if token == "*":
            children = [child for child in list(node) if isinstance(child.tag, str)]
            return bool(children) and all(match(child, rest) for child in children)
        child = next((child for child in list(node) if child.tag == token), None)
        return child is not None and match(child, rest)
    return match(record, tuple(suffix))


def _component_kind_for_category(category: str, schema: LegacySchema) -> Optional[str]:
    normalized = re.sub(r"[^a-z0-9]", "", category.casefold())
    candidates = {
        "fueltanks": {"components/fueltanks.xml", "components/fueltank.xml", "components/fuelTanks.xml"},
        "fueltank": {"components/fueltanks.xml", "components/fueltank.xml", "components/fuelTanks.xml"},
        "fuel": {"components/fueltanks.xml", "components/fuelTanks.xml"},
        "chassis": {"components/chassis.xml"},
        "turrets": {"components/turrets.xml"},
        "guns": {"components/guns.xml"},
        "engines": {"components/engines.xml"},
        "radios": {"components/radios.xml"},
        "shells": {"components/shells.xml"},
    }.get(normalized, {f"components/{category}.xml"})
    for kind in schema.paths:
        if kind.casefold() in {item.casefold() for item in candidates}:
            return kind
    return None


def _component_kind_is_shells(kind: str) -> bool:
    return kind.rsplit("/", 1)[-1].casefold() == "shells.xml"


def _component_kind_is_ids_only(kind: str) -> bool:
    return kind.rsplit("/", 1)[-1].casefold() in {"chassis.xml", "turrets.xml"}


def _restore_required_gun_armor(record: ET.Element, schema: LegacySchema,
                                stats: Optional[dict] = None) -> bool:
    """Restore the minimum legacy armor record required by new shared guns."""
    armor = record.find("armor")
    if armor is None:
        armor = ET.SubElement(record, "armor")
    if armor.find("gun") is not None:
        return False
    ET.SubElement(armor, "gun").text = schema.legacy_defaults.get("gun_armor", "10")
    if stats is not None:
        stats["restored_required_fields"]["armor/gun <- embedded legacy default"] += 1
    return True


def _restore_component_required_fields(root: ET.Element, kind: str, schema: LegacySchema,
                                       stats: dict, nation: str) -> None:
    """Restore only required legacy fields with generic, data-driven defaults.

    No same-name or same-ID legacy component is consulted. Current new catalogs
    contain all common required fields except guns/recoil/recoilEffect, which is
    inferred from the gun's legacy-mapped shot effect. Empty <tags/> is kept
    when the new module has no legacy tag tokens.
    """
    if not kind.startswith("components/") or _component_kind_is_ids_only(kind):
        return
    records = _component_records_from_root(root, kind)
    if kind.casefold() == "components/guns.xml":
        for record in records:
            _restore_required_gun_armor(record, schema, stats)
    required_paths = schema.component_required_paths.get(kind, set())
    for record in records:
        record_base = ("root", "*") if _component_kind_is_shells(kind) else ("root", "*", "*")
        for required in sorted(required_paths, key=lambda value: (len(value), value)):
            if required[:len(record_base)] != record_base:
                continue
            suffix = required[len(record_base):]
            if not suffix or _component_path_present(record, suffix):
                continue
            restored = False
            if suffix == ("tags",):
                ET.SubElement(record, "tags")
                restored = True
            elif kind.casefold() == "components/guns.xml" and suffix == ("recoil", "recoilEffect"):
                effects = (record.findtext("effects") or "").casefold()
                if "auto" in effects or "flame" in effects:
                    candidate = "auto"
                elif "superhuge" in effects or "huge" in effects or "gravizapa" in effects:
                    candidate = "huge"
                elif "large" in effects:
                    candidate = "large"
                elif "medium" in effects:
                    candidate = "medium"
                elif "small" in effects:
                    candidate = "small"
                else:
                    candidate = "main"
                allowed = schema.component_text_values.get(kind, {}).get(required, set())
                if candidate not in allowed:
                    candidate = "main" if "main" in allowed else sorted(allowed)[0] if allowed else ""
                if candidate:
                    recoil = record.find("recoil")
                    if recoil is None:
                        recoil = ET.SubElement(record, "recoil")
                    recoil_effect = recoil.find("recoilEffect")
                    if recoil_effect is None:
                        recoil_effect = ET.SubElement(recoil, "recoilEffect")
                    recoil_effect.text = candidate
                    restored = True
            if restored:
                stats["restored_required_fields"][f"{'/'.join(required)} <- generic legacy rule"] += 1

def _map_component_enum_value(kind: str, path: PathKey, value: str,
                              allowed: Set[str], record: Optional[ET.Element]) -> Optional[str]:
    """Map known modern enum spellings to the legacy vocabulary; drop unknowns."""
    value = value.strip()
    if not value:
        return value
    leaf = path[-1] if path else ""
    category = kind.rsplit("/", 1)[-1].casefold()
    allowed_ci = {item.casefold(): item for item in allowed}
    if value in allowed:
        return value
    if leaf == "notInShop":
        normalized = value.casefold()
        if normalized in {"true", "false"}:
            return allowed_ci.get(normalized, normalized)
        return None
    if leaf == "isTracer":
        # The old field is a boolean, not an enum. The old corpus happens to
        # contain only true, but false is still a valid value in 0.9.22.
        return value.casefold() if value.casefold() in {"true", "false"} else None
    if leaf == "hasStun":
        normalized = value.casefold()
        if normalized in {"true", "false"}:
            return allowed_ci.get(normalized, normalized)
        return None
    if category == "engines.xml" and leaf in {"wwsoundPC", "wwsoundNPC"}:
        side = "pc" if leaf == "wwsoundPC" else "npc"
        low = value.casefold()
        if low.startswith("eng_v2_34_") or low.startswith("eng_v2k_"):
            candidate = f"eng_v55_{side}"
        elif low.startswith("eng_continental_r975_c1_") or low.startswith("eng_cadillac_series_42_"):
            candidate = f"eng_Continental_R975_{side}"
        elif low.startswith("eng_skoda_prague_"):
            candidate = f"eng_Hetzer_{side}"
        elif low == "eb_obj_helicopter":
            tags = set((record.findtext("tags") or "").split()) if record is not None else set()
            candidate = f"eng_v55_{side}" if "diesel" in tags else f"eng_Continental_R975_{side}"
        else:
            candidate = "eng_v55_pc" if side == "pc" else "eng_v55_npc"
        return allowed_ci.get(candidate.casefold(), (sorted(allowed)[0] if allowed else None))
    if category == "guns.xml":
        if leaf == "effects":
            low = value.casefold()
            if "autoshoot_medium" in low:
                preferred = "shot_medium"
            elif "autoshoot_small" in low:
                preferred = "shot_small"
            elif "superhuge" in low:
                preferred = "shot_superhuge"
            elif "gravizapa" in low:
                preferred = "shot_huge"
            elif "largeext" in low:
                preferred = "shot_largeext"
            elif "large" in low:
                # Includes shot_large_aspg and shot_large_100mm; these are
                # large-shot effects, not superhuge/largeext just because of
                # the suffix.
                preferred = "shot_large"
            elif "medium" in low:
                preferred = "shot_medium"
            elif "small" in low:
                preferred = "shot_small"
            elif "flame" in low or "autoshoot" in low or low in {"shot_empty"}:
                preferred = "shot_auto"
            else:
                preferred = "shot_medium"
            return allowed_ci.get(preferred.casefold(), allowed_ci.get("shot_medium"))
        if leaf == "reloadEffect":
            low = value.casefold()
            match = re.search(r"(12_25|20_45|20_49|50_75|50_84|85_107|115_152|155_170|180)", low)
            # The modern Gravizapa weapon family is a 150 mm-class module;
            # the closest 0.9.22 reload bucket is 115_152, not the generic
            # 85_107 fallback.
            range_key = "115_152" if "gravizapa" in low else (match.group(1) if match else "85_107")
            range_key = {"20_49": "20_45", "50_84": "50_75", "180": "155_170"}.get(range_key, range_key)
            automatic = any(token in low for token in ("auto", "dualgun", "autoshoot", "flame"))
            candidates = []
            if automatic:
                candidates.append(f"reload_automat_reloading_{range_key}")
            candidates.append(f"reload{range_key}")
            for candidate in candidates:
                if candidate.casefold() in allowed_ci:
                    return allowed_ci[candidate.casefold()]
            return allowed_ci.get("reload85_107", sorted(allowed)[0] if allowed else None)
        if leaf == "recoilEffect":
            low = value.casefold()
            if low.startswith("reload_automat"):
                preferred = "auto"
            elif "155_projekt" in low:
                preferred = "huge"
            else:
                effects = (record.findtext("effects") or "").casefold() if record is not None else ""
                if "auto" in effects or "flame" in effects:
                    preferred = "auto"
                elif "huge" in effects or "gravizapa" in effects:
                    preferred = "huge"
                elif "large" in effects:
                    preferred = "large"
                elif "medium" in effects:
                    preferred = "medium"
                elif "small" in effects:
                    preferred = "small"
                else:
                    preferred = "main"
            return allowed_ci.get(preferred.casefold(), allowed_ci.get("main", sorted(allowed)[0] if allowed else None))
    if category == "shells.xml":
        if leaf == "kind":
            normalized = value.casefold()
            aliases = {
                "armor_piercing_fsds": "ARMOR_PIERCING_CR",
                "flame": "HIGH_EXPLOSIVE",
                "smoke": "HIGH_EXPLOSIVE",
            }
            candidate = aliases.get(normalized, value)
            return allowed_ci.get(candidate.casefold())
        if leaf == "icon":
            low = value.casefold()
            aliases = {
                "ap_premium": "ap", "ap_cr_premium": "ap_cr", "ap_fsds_premium": "ap_cr",
                "hc_premium": "hc", "hc_df": "hc", "he_modern": "he", "he_spg": "he",
                "he_spg_stun": "he", "he_modern_df": "he", "flame": "he",
                "flame_alternative": "he", "he_modern_premium": "he_premium",
            }
            candidate = aliases.get(low)
            if candidate is None:
                shell_kind = (record.findtext("kind") or "").casefold() if record is not None else ""
                candidate = "ap_cr" if "piercing_cr" in shell_kind or "fsds" in shell_kind else (
                    "ap" if "piercing" in shell_kind else "hc" if "hollow" in shell_kind else "he"
                )
            return allowed_ci.get(candidate.casefold(), sorted(allowed)[0] if allowed else None)
        if leaf == "effects":
            low = value.casefold()
            if low in allowed_ci:
                return allowed_ci[low]

            # A few modern systems have explicit old equivalents.
            if "airbombstrike" in low:
                return allowed_ci.get("airbombstrike")
            if "artillerystrike" in low:
                return allowed_ci.get("artillerystrike")

            shell_kind = (record.findtext("kind") or "").casefold() if record is not None else ""
            if low.startswith("br"):
                low = low[2:]
            low = re.sub(r"_(autoshoot|autoshoot_reloading)$", "", low)

            if "nursmissle" in low:
                preferred = "largeHollowCharge" if "cumulative" in low or "hollow" in shell_kind else "largeHighExplosive"
                return allowed_ci.get(preferred.casefold())
            if "rw_sc" in low:
                return allowed_ci.get("hugehollowcharge")
            if "rw_he" in low:
                return allowed_ci.get("hugehighexplosive")
            if "gravizapa" in low or low == "mortal" or low == "g00_feuerbunker":
                if "armor_piercing" in shell_kind or "railgun" in low and "armor" in low:
                    preferred = "mainArmorPiercing"
                elif "hollow_charge" in shell_kind:
                    preferred = "mainHollowCharge"
                elif "armor_piercing_cr" in shell_kind or "fsds" in shell_kind:
                    preferred = "mainAPCR"
                else:
                    preferred = "mainHighExplosive"
                return allowed_ci.get(preferred.casefold(), allowed_ci.get("mainHighExplosive"))

            # Legacy 0.9.22 has no autoHighExplosive token. Its modern 20-30 mm
            # autocannon HE rounds are best represented by smallHighExplosive.
            if low == "autohighexplosive":
                return allowed_ci.get("smallhighexplosive")

            size = next((candidate for candidate in
                         ("superhuge", "huge", "large", "medium", "small", "main", "auto")
                         if low.startswith(candidate)), "main")
            if size == "superhuge":
                size = "huge"

            # Derive the effect family from the actual shell kind first. This
            # avoids misclassifying SA/SC/SH/SF suffixes when names are opaque.
            if "fsds" in low or "armor_piercing_fsds" in shell_kind or "armor_piercing_cr" in shell_kind or "apcr" in low:
                suffix = "APCR"
            elif "hollow_charge" in shell_kind or "hollow" in low or low.endswith(("sc", "sca")):
                suffix = "HollowCharge"
            elif "armor_piercing" in shell_kind or shell_kind == "armor_piercing" or "piercing" in low or low.endswith("sa"):
                suffix = "ArmorPiercing"
            elif shell_kind in {"high_explosive", "flame", "smoke"} or low.endswith(("sh", "sf", "sfa")) or "flame" in low:
                suffix = "HighExplosive"
            else:
                suffix = "HighExplosive"

            candidate = f"{size}{suffix}"
            mapped = allowed_ci.get(candidate.casefold())
            if mapped is not None:
                return mapped
            # When the exact size has no old effect, fall back only within the
            # same damage family; never pick an arbitrary alphabetic enum.
            fallback_candidates = [f"main{suffix}", f"large{suffix}", f"small{suffix}"]
            for fallback in fallback_candidates:
                if fallback.casefold() in allowed_ci:
                    return allowed_ci[fallback.casefold()]
            return allowed_ci.get("mainhighexplosive")
    # Any non-enum values (numbers, tuples, localization keys) are preserved.
    return value


def _vehicle_component_enum_path(current_path: PathKey) -> Optional[PathKey]:
    """Map an inline vehicle gun path to its standalone guns.xml schema path."""
    try:
        index = current_path.index("guns")
    except ValueError:
        return None
    if index + 2 >= len(current_path):
        return None
    suffix = current_path[index + 2:]
    return ("root", "*", "*") + tuple(suffix)


def _map_vehicle_module_value(node: ET.Element, current_path: PathKey, value: str,
                              schema: LegacySchema,
                              component_record: Optional[ET.Element],
                              stats: dict) -> Optional[str]:
    """Translate inline module enums using generic 0.9.22 rules only."""
    raw = node.text or ""
    value = raw.strip()
    if not value:
        return raw
    leaf = current_path[-1] if current_path else node.tag
    component_path = _vehicle_component_enum_path(current_path)
    inline_gun_enum = component_path is not None and (
        leaf in _COMPONENT_ENUM_PATHS
        or (len(component_path) >= 2 and component_path[-2:] == ("recoil", "recoilEffect"))
    )
    vehicle_enum = leaf in {
        "lodDist", "mud", "wwsoundPC", "wwsoundNPC",
        "notInShop", "rotationIsAroundCenter", "animateEmblemSlots",
    }
    if not inline_gun_enum and not vehicle_enum:
        return raw
    if inline_gun_enum:
        allowed = schema.component_text_values.get("components/guns.xml", {}).get(component_path, set())
        mapped = _map_component_enum_value("components/guns.xml", component_path, value, allowed, component_record)
        if mapped is None:
            _record_removed(stats, node, current_path[:-1], "inline gun enum has no legacy equivalent")
            stats["removed_reasons"][f"inline gun enum removed: {'/'.join(current_path)}={value}"] += 1
            return None
        if mapped != value:
            stats["aliases"][f"{'/'.join(current_path)}: {value} -> {mapped} (embedded gun enum rule)"] += 1
        return mapped

    allowed_counter = schema.vehicle_text_values.get(current_path, Counter())
    allowed = set(allowed_counter)
    if value in allowed and leaf not in {"notInShop", "rotationIsAroundCenter", "animateEmblemSlots"}:
        return raw
    if leaf in {"notInShop", "rotationIsAroundCenter", "animateEmblemSlots"}:
        normalized = value.casefold()
        if normalized in {"true", "false"}:
            exact = next((candidate for candidate in allowed if candidate.casefold() == normalized), None)
            mapped = exact or normalized
            if mapped != value:
                stats["aliases"][f"{'/'.join(current_path)}: {value} -> {mapped} (boolean normalization)"] += 1
            return mapped
        return None
    if leaf == "lodDist":
        # SPLINE_TRACK is not known to 0.9.22. The old spline reader accepts
        # MEDIUM. Tracks use MEDIUM_TRACK; traces use FAR (their modal old LOD).
        preferred = "MEDIUM_TRACK" if "tracks" in current_path else "FAR" if "traces" in current_path else "MEDIUM"
        if preferred not in allowed:
            preferred = allowed_counter.most_common(1)[0][0] if allowed_counter else None
        if preferred is not None and (not allowed or preferred in allowed):
            if preferred != value:
                stats["aliases"][f"{'/'.join(current_path)}: {value} -> {preferred} (legacy LOD rule)"] += 1
            return preferred
        return None
    if leaf == "mud" and "chassis" in current_path:
        preferred = "mediumTankMud" if "mediumTankMud" in allowed else (allowed_counter.most_common(1)[0][0] if allowed_counter else None)
        if preferred:
            stats["aliases"][f"{'/'.join(current_path)}: {value} -> {preferred} (legacy mud rule)"] += 1
            return preferred
        return None
    if leaf in {"wwsoundPC", "wwsoundNPC"} and "chassis" in current_path:
        side = "pc" if leaf == "wwsoundPC" else "npc"
        lower = value.casefold()
        if lower.startswith("wheels_suspension_"):
            preferred = "treads_type_pc" if side == "pc" else "trds_med_npc"
        elif lower.startswith("trds_yoh_"):
            preferred = "treads_type_pc" if side == "pc" else "trds_chf_npc"
        else:
            preferred = "treads_type_pc" if side == "pc" else "trds_chf_npc"
        mapped = next((candidate for candidate in allowed if candidate.casefold() == preferred.casefold()), None)
        if mapped is None and allowed_counter:
            mapped = allowed_counter.most_common(1)[0][0]
        if mapped:
            stats["aliases"][f"{'/'.join(current_path)}: {value} -> {mapped} (legacy chassis sound rule)"] += 1
            return mapped
        return None
    return raw

def _component_value_for_path(node: ET.Element, current_path: PathKey, kind: str,
                              schema: LegacySchema, record: Optional[ET.Element],
                              template: Optional[ET.Element],
                              stats: dict) -> Optional[str]:
    """Convert component scalar enums using only the embedded legacy vocabulary."""
    value = (node.text or "").strip()
    leaf = node.tag
    if leaf == "tags":
        return _filter_tag_text(node, current_path, kind, None, set(), schema, stats)
    allowed = schema.component_text_values.get(kind, {}).get(current_path, set())
    is_recoil_enum = len(current_path) >= 2 and current_path[-2:] == ("recoil", "recoilEffect")
    if leaf in {"notInShop", "hasStun", "isTracer"} or leaf in _COMPONENT_ENUM_PATHS or is_recoil_enum:
        mapped = _map_component_enum_value(kind, current_path, value, allowed, record)
        if mapped is None:
            _record_removed(stats, node, current_path[:-1],
                            "component enum has no legacy equivalent; unsupported value removed")
            stats["removed_reasons"][f"component enum removed: {'/'.join(current_path)}={value}"] += 1
            return None
        if mapped != value:
            stats["aliases"][f"{'/'.join(current_path)}: {value} -> {mapped} (embedded legacy rule)"] += 1
        return mapped
    return node.text

def load_embedded_legacy_schema() -> LegacySchema:
    """Load the static 0.9.22 schema and conversion vocabulary bundled here.

    This data contains only generic paths, attributes, common enum vocabularies
    and modal defaults. It deliberately contains no old vehicle IDs, no old
    module names and no per-vehicle XML snapshots.
    """
    encoded = (
        'ABzY8000000{`uOYjfL1vi4uu(#KO-Qz9(O&No?hES*TUN|c?vyX8Vb<WQUy2=HJ)$x2H9{hb?tx%FH?WjEP!mCGWgpK'
        'c81(sS$S{(Y}#+XmlkTSWGL{C#g;uQzpts+LUVtAY?rUVK}ZjMCI~yZ7Tizy82~P5wvyEuNl!P}xy+iz}4CK0Hm9xIwe'
        'FXj)v|o~(*$jtoGF?onx^t&4A`s3_Z&oqmOGQRO67b$eFLR`te6-_#GNG1D4sWu!ry0yif$X-'
        '&drozpkFQgLOZl2zTbp9yMav?{7wgW49i#7Npg*aw7fS7ufo9!R~d79TH9+ys%X*WPlA%Il)K8&`j$sv@a)9fdM{yZ$M'
        '++iKib6qr`k?KNJTxw_dlR)%=mWKPS|O=*hO6f-'
        'aJ#*yR{!U+x;Xt_l5)+~zKhSlpY#k~o~>&><#R%&&R3BJK4ZXbUt=55^^x3o{Rah>jXy{`Yzu87<D>YUbv^_dEViN0iy'
        'J_xRy5NEra*SK^hPKx!07Swj(=9!fB;vKftfgp-'
        'M?|G$Jh_Wsg9+IOW!rG^9ix$__Y=h7uN!w6rOY^@$4Way^HINw0q*%68rrm7Z=yuyQsJ)W;jAD6M;Szn=R_}^+aqIdlh'
        '3BeR;H@j)&NQp*%hbsNEsJg0UeXeC=aTT=R@~E`15jzhWbMH*h$)Cum)`E^8;qJct*J}LnABm2qoN%;Qk44tD;}KvDPm'
        'aBRck{_xgMun7w$6o;|KN~N15a@A}dsuab;9&jK_T5m?<kg^Yfy_H%6;i@c!XQniS2tc428dzo*4Q9He*KhWF5unhrG@'
        '-8J-}Z=13P`rqxgXo{+(?R3`CPAuhW5IW;zG(ByuKO*BX-'
        '!y2Aw`(mK&ke~~?;Mz1H^tm2w>w<vD0dsuy5o6Gh|o`OAD!LYZf`tga$A@B%Lr5`dW+K=m*~%FbM%srP66-'
        '&k$HnRR%VQHw7V-%X3?eK8Jw)%XqC)8TH$$#9A7st*7bH-'
        '>iuF!qz!joZdt><D9D`~!gDO@+6`#w1WL=YTtV3>T4DETljBeC5be;!OQcmp|3pA0E$wb(SvTt>Fr7O*>?d;^By&uYIW'
        'i}QsnZM!ZKBJTb@sa$%tW>zF~zVe+u&=M$`1)2K+)1~n&J-'
        'qR5x0mQOMi!P7Hb;8SWPEAcO6eseuOHQ`#>pgn(vgj{+9WF(tM!>+Qlx7fYFs^#YL)o&Vm%p{zxg4~xk;Z6J|gIxG3KT'
        'oM$G$5j%ZuziuUYJt8*GPH;;SoD?S0AJzu8j%(?ekv`ll8zfpKT^r%Nr@3qdJxMDHTTe4wq<$D*V+N{q}bB=W)x^rRJS'
        'GKv)nI5xkYhIzJ_Xn`Q8ah!A=(SL&f*C#&Jz*T7>+YW;?vwl;YkWdIo``<<ZCI_)b&I?jH(C93`;cjAD9*Mqmrst!Q9*'
        'W5qo~3vfu;`758P{<oWSB_Mfrs(nDl*kTEY8!2t4s)vN^`iak2@rm7Du<Tsz&)4Ps(#8qfxz3-'
        'lvj@a^q+Qko8w=(EV6K#PN`n@&E!m)o`1m!HNJ+s?{#E0uWmCf>uF~8p472b#YVwO(wnj?fsuwfVvNJ-'
        'G&cWvC=VH2N?Aas;xNLCU=v%)7H>J~g^7`hO%|s!DwRfpe&+B3V(cD{~3WUwNiHF4Yc-'
        'p3ZL<=8?@8~W37}_nYE%^ad758gIRv&N!<kYogG*Hd0qk-bwwpGaTY~hR?^EJ^4U9tcj20AVo5b(Z~hVdSq1d!eCzy(#'
        'UYiN1p<#e2;D4ZL*%17@InFq*|qAd#&1)6-'
        'm#wCixeu=`C&`Mjyc$R4jtTE11oFIa3Sz%B4BK17t<r>3P$}2p}d>eg^s#~DH*x=O6C+FRhbz@gnA)uxyaCL=<Psh@+m'
        'S^OoXqrd9tB!%D&xQw}{Rq<JX1iRX=CVOcFN|+3egOB1RMa*4)@~c*!}%Jcgb@6jS41n`GDEPGJ9r0dAWv@SuZN;pyr='
        '!G{W*lDN_zw8G6ja1Fg%BbITcwIHzf+8mUR=KNBeBm38U@x?rmL#ONiSm*yr~U*4OR_U{!~OF-'
        '&6paF)nQ;@J3_;_#%3;2fTfP!r1Z_zd5av3akGbzB+N(N!V_fXGaQ#9q@8_Kr3%PYd&rczIkDR3~EK@TS8B)Cq;~&x(='
        'N=@qKT+-1A1${NbIr1=i9Obl?W)uH;+xiDrjhh}wK{~XLRfKy2DA%-'
        'A%&JR?8=jcF#c{+=RYs{l^02kQ!*Rb9_e~By+eX%^-'
        'nLSo>c%9NQc$%h!@IOHSFB<;xIOsC`PFR0vsBl>e9PyWje`mqDQ@~G5ju-#hl9o-'
        'V9IFF2f*&Gon+Tx$zz+i3z1ok|`*sLBDay^Nh~SV`!tuzceDqj$l6qf9a4;j$NLW-'
        '31dvW5%QmJM*0r#{jDVV!$q;TZ=~TfDdN3ZTI$N&`w%cVA*x|38O24eKQ<;IHoyzUQsBk0w*NuH{O><wb-wAWO6K6~22'
        '>csg;eIsNx%M%1cd*<aLpo@3+hRtS&B$C3pf#P#u8Eyuwe2ol8Vfoow&t|ky{ml>?bsfvEt*V;fS9AJjkAYp5Mv7KEyr'
        'DH+Sjo?Q{&NP0;8o{)-MjK)9}TMGi_di;DZ$KGzFZQ;9|Y5-'
        'xiP7PM=L=>X$CFuj^CX`hl*EM>ov9%jm#5H{%4Z!fV>U-'
        't)dND|HiGfiO&XhD7mye&8kU`>6q|8=J%bwu5AOQ$ICXUgoDJ%X{gkCd)hYQ<LSr@>7%L9eJs*{nX^Qz4231<#`)Za$B'
        '12`>DzD4*b+)dH&B$|K7|`O_t~FJ5z5@n0njw)Z0p@ul>~I@9?%#Z=q%0CX{&_L^kzPQ$NF78{W!D)=J*W^VZ!_>Z`nU'
        'om|!4nodwhu4RLZ952yYZ&<W=Sz?s}O&mIEygZi`u}bF4ALw-*HQ{xFW9p~I%X1nkD|E7L?h!kFdB-'
        'n;xIuiLy2iv<OmT#B^TD8iM)oGoGDzkC1WzCp5?v1$Rfs-W;RQNd+84>(XiP3})6`7_v?(6nS5Yw21Plaz-ULy`0h0w<'
        ';%{gnCg71UnSQp2#YdN@$`n_yDo40{4Ro-'
        'W4ZOd!Rd7_HpH;4VG(l{9@vBT}b)a%a7OTM$SGERIL;<TDp;E?i1&qfOlgbp=RB=+7;>6;_DJ6*$3UN~wkM_uGBjSrr;'
        '^Rt9g2M$i0E1;UK>fuean2I@wko#veuhluM~nm_Ztyn@3FP<qK~BS-!lF$U7!g!@A-'
        '4soOMNepgO<e|x)xUkJ*3G^(YB?Jna)6NZXQj*s;F*@X0|F8^@D9VAs~+HCORQ>)5MFmE}3vNxZ7o!$SJ8#>o}F}FpN{'
        'lE}J+`-'
        '!yn#G>^xwJumWr**5Dfl<wF_*6G~c!DZ1DYXV{#T4VtTVdjo4W|kM%^_k@}f`i4?)6=3^aFZPpqSNLff4Y&K^(+aH<+F'
        '*pFB)7pveBjUr>URnnZ<%YV6tl9J#$wW>72?2;C>AqVs>lb2rj2Oj^ML(bBM{Ms69NM=|LRV=mHH-'
        '1>%`gi#Iq?h~!NyZ1*%G$S}HygOiLfZ*t89rXW$AN%i5Gpcq_2G44m9V7(oH!)n~g2x@gdI-unFQ|6~e>)b3&=VrU;+-'
        '#K2%|`0nY>dv$M(EsZl+MkbLFZ<>=-'
        'g~Koty2TbF=X}H%ryI*={;F+d=1MBXw>zTIXitbZ$0E=VnnlH%rsG*;t*MCF$HOQs-'
        'J0l`J(c%=`LEs#t~iXtepf=eFVtFN)jZozyf}bMAtOU*P#in1u{H+=!2iU=hR%&4XhiFRqe!&C5rsS3V$FS%<u>E6uPG'
        'fPF-*7s)(tUZRSwmce(f>wCTGH7cR&A$4;ClkQg1%%E&mj|9(&okEx1ZGrX1VUipMj1WY#If6mba|THQ%fDlICTq0N-'
        'BzWt@|8TTik})hHwN1XQEN&nN3e{_x5~L&wn>p%+>B#XrWM8=^IX*r=^W$oJTUH<=eE}N4`W%z<yzs~E!z)uy-'
        '4R6m1%`BCC|3yCj{{;uE8LatT*L*{$zTHl&<l<h-'
        '2bkFRdeD;lR;K(B9l7Ic!i(l1K;wOp{RyWt*Qu5K9y@L#$f9zlrE<f%s@NWqDGUdWnFb3*ENY3H(sjghYW{(oFM7g3&F'
        '?*ZS?UAyGB~F^4z(Gb%8C8-d$6Ghf=bC=SJLM8zU20QkTrI-izH!*#6<sZ0c$3t2u&mDK(!9YB_M+Z3vFmALOn(wh5_X'
        'xXKjB!_h>1PPdGKy3Rln31w$vOPB6(-'
        '_Q1*;x!`r0kb5n31v%V=yCSzly<(lzkM&L{#_4+K#B~k#!wW)gx;<qM}FEb3`?dtmTMGJ{l+abp&Lb<TnwJRLL%@Mi`V'
        'T-C>moVp3&0Ob|g#s%+RiP=PuRPn~qo5YUabPFPhK!ey!7%2uhknQzOY`GTE3sTHLAu)qy4&j>syaGTY~W9^Ryz~-'
        'iC0IuzX`mo0KCjfQZ7KXtt6SoMi!~zXk8%FTO)<?kdFpevxc05*yJ`T4nVkAdub;Z~v#_}gsK)^;Zfi=1+JobtJ8&0VT'
        'JiaJ{7K{;mv89hk6+BKabDUh<)*+b}ms-faBQZZqY|+98U_pkM0(BpEDPTG$aX2^B0R*N%>uY&Q-Wg}f0rTA>b-'
        '>}pyNd9y;a$l1$&-tFKLNVin-'
        'V^0$8VY@KzDmnmH^%DO)nFmyS?c!0lM3pUL`<xdQ*IZ*sVRpH;3I?LwsY{tu4eih22_0d_&l+9UR3YcY4q3c;rs+c@vK'
        'u`JUTt6^DA;Afy>t*jO`6A%L*_SwT1>{GbgB?EqM?n2i9N$+sWSq4m&;Za~C`yTUHoD1JG$`d`zu#}AyW3*#b06y9_;7'
        '{^4);vSKaY~s&O%)8`TN@xw=l4C_MCo9Qf#=Si5eYWc&2PSgTYb=xSZH0?Z)rWvm0l8vULO~greExFT)Ef~)QL{No5#w'
        '7c#V~tTPBHACHzRqyt12i2j|UaHAQjJQ-IlUhBO=4vOm<9I2gba51wowmut2cmQWl7H-'
        'O#eZ?&z~#oGTV>fWeMTYcp6eX(5O+LM;fkuatpMAbPC}?~G*&0fS5bkZ1Ks4rhqkSY9w-'
        'ZL9z|d~HaA@8CjVh(H8(VuE3BVHVp_GmLeI#D(!t09=^E42SDLvU;3{d!4{tcX4yQSU9?_jkS%bKumB^px{h<C>U&6dx'
        'xO$qHXi7Al4&1Fg}hM7{`o=_E6}?nSovulItR}O7@J2af4yhC>S^Vxq@;iWND5#TNN9ip3S%&I>~hfT0uYoITQ#SkwXV'
        'Phz(=nnFceb>30YkQ97!Bq%@Amef8{wh8hRR<o3`Q<a8PwDqMye0+lihgmvS4u>%<TN`NK!jV`{>7kV{tQ1!;?+!$pWt'
        '!1OsYrJ0F2KtV5@kgaSXeG`=WL*^17FyjsI>to${?lz)^7}kbEUdM#u+CS!`f?r#d+*2n7t_Om*06>!kd6+OXxNnae_P'
        'z3MZPK86=6Z3l}OoAf{2vO@}SV9DYc{x@v@cZ?(AL+UqRC1I^k|s_pGS(&XDzRym~b#J)hWEQR>|x>ebZEI;T>tBwX#8'
        'QS99z?CtpVYRcf|+)ky5dLi~cetpH5S}t+LV1A(d6g_`z-r>udatf)WcAGOw5|;ij)Ffz`9B3nanY=^sC~H%9@~{+z=-'
        'tZGU+R42X{9I&O`Fz@mNrFOMr!1KF&J+7+5|x%xR;6{fU+_SLXCxB5O1#gKnA(YGw61L-fn?4n*-'
        '4;(HtaoMdl#u3or+OnAKo*NpoowtB&+OEN+4Ldhx>X6+3I^aat(hyT}TarSV+@)4VA0jau$v;%+`miw84x!DoF+&McLN'
        '=W2VwN<Cu2d`7CTzQdJ5H%dnNV*UH%OrRTlpVU#C1*ysJS&VLT$kvAC--jYpmnM5{vqgJf-'
        'J=#IQyKY5UD08iiY&^je0F{HC9gJfnrn;ZOwO;~933j8pXz3je>gr?l1@?k8)}q<+v2ypD3pZzLm}d;b07ut>CPscOFN'
        'Th9?dLjIb<1p@(t?0KLJDP@AimEKZ<FG{4Jf46?w63*+|DzKGgFSZAU~){Q2SM{QTvs?(yRKe5TQ_Kh93I1obzn?sGOb'
        'D@)Woc8RMk?<4*1e0|eBmPIqr_=8ELjnaHpAnSt9u=?KyNnw_cDnMK{)SeVFSr=v5KWypHpngZ6z&O;#<nI&i{o6fRgz'
        '^Plp~#OL^2u}b)f%V=IpX=?;4nWpoHBJFo~O(KcK<}%*TK<#|2*B#Uk=p6{rqTndQGAGNBtwO>UF^;`0SCYm)v}p3u3&'
        '`0ny*;0LY9OokAUj{A%e5)bhWZ+L-'
        'bjcP;pm4KPhNy`V$QO})NhiuI1wPv6jo6q@nl%ag0_CmRPY<&Z7wSCaWp2l<o^O7GdO5yAJUORLMWexQq;W@sK#jQDNH'
        ';fbaok*G^z4NMB+KMgr7%@o7a3@N;Qc5=jnDT$|AvP7ybjW=>BO#C)v@kCRUNK_>a-Gr_;XD#17F#97PZ&~--'
        'unODcb2h%Nm?B>BvPZeRx2y7WBe5-'
        'x56P_gTwQ#+$}i8}U!9zN{6Gci2|53^)3Xn!`TJil&p*x1zPx7%pU%%e{gR)Y9$$TUuSj*ZX4;&^IcH8vs*G63Ek0%s8'
        'xni`YQztF>ZJhrq*|Z<u!qej<*53HJ!!AY`cH{&i}_<NXSZUC&~FB?X;?0HIQ9--u)f~Wcm%whdF{@nA?V)JrgOL0I)I'
        'L8eZoPPK<9?JbZWA<|F;AB?{5Q*s{euZ_bDU(or~fwKZH}voN%w0dE2?g?8=O4lP%3qQBAJ)_w&n=*72$?+0`QDcYdmP'
        '*1RY-FBS_nedEzXa}o5EH5nH5RJLw5X7>oX63Z8S<8tq(<EuVd98B-'
        '+zj*bx{TD}lvdm)6qap6yqGnxGkNN(A1js^N_u&U+DpQ>2IiZcQ;wu4(9bSF${@vN<i~RcP_~hrFE-Jt&?8*|>=S;*i-'
        '1|Gz|6*#H%l&9p&TK<^@8HG${yzOK_CNG{|HUEy|3LX||NlzI><w*lNr#D6Z<)Q3QeM$a-'
        '3U)Bl$&)c?jayw_AUaL(3h_c2YIxW@o`9QZymgN{rWJQX4&g(|Mknmqoa&=jNr}|@4x+&Tv>VS1^2w1T>rK`utDMc+cw'
        '6`BZNQ4o>{0G{zQ9dp{%<1)P!B4nINt4tYmI|r=)VzKI7Tu9SryUn|Z>S$1lY_`g3maxqHQb<G$Y?w;u@g@$XxOf528D'
        'Z{Ma?{PXW4hBVn9v9IXv+y8;hM#sk&8}+wXq708K^oQ+Eiu89|vHTTYZQ!j-'
        'Bo<?Khq&F+1$5OS7TlBer)^{Oz;1OmB+QlHNd4Wf#-'
        '3rr)KTSHpE$1x5z650qutAlw!t4Kw{(dxq!H)WMsCb{=Z>W?eSk0vq%P<jMPu|9S4l*C9;D6n{-'
        'A%avOHBYuiRF!QjCiUHl1fqngQ8Vc|$>u483OtinbDl=%*k>#y<_vl?bTOND%`y34V|UpQgbx8?NaPBUuU26#_W#<^W7'
        'e<g6efPVP-p+@YW9W@zgQZCl=nfdb-ov|0zv-'
        '2&w`g)Zp3qnQ~B)*_g*I~%axE^MNhWq;%WQ+z}by*>h>PxyU689zP(NeAjr%O%_Phymj&9!%Jx`K(%?Z!zc=(b=`Kav8'
        '9LB_vF8TR}$Sr3Ivo-'
        '<IXE@cHYZO^Pk^{})6|3g#!5PvO3>lfMWKu;E!qBHXyf0w;_5p%Rxv(pe@oEiL{Xv$1bAML4z)o<Z6;VO!?pXvfbpW$g'
        'HUkhpYd^(LKT*ZQ_4>`)xAuu-yht!#&g-9GL)s(QOg?AnrHd_@BSMioUs))-'
        'OaYZ;QT)0aJ09jA0=f#0o$pQ$7JMU9ZOTlGFy7Y@jRMD;#qEULD6)RP;!#NUz)i&zG6Y7mhU4V?UoUFl`>vv`(L+nWmG'
        '`TQ{L75qdjnx$UMP|J>ONFtm~iqFN&OWle{;J$2d-'
        '6&g$11lxc+3EU*$4qdN^(`}vbY2$=C&97TrqIO=8z5b|T>~Ndn>7$%xK(2zs^Wf)$m#=bTv@aBLk5zzFES+C8-'
        'of>ZaJTkW4^u+p)+8dwrxI;f$bIz0B@lOVBKo@f@;6DbCKd@Gk4V$whfDY`3{k}k2WdVvLIo^<nuKyQ4H`)7+5;jqACD'
        'd<|vp(-'
        'ClPh2)bn@I^|2c^Uymr^i{NQX#HzL&rx;jYV$TSDZ^>`g|e&e94e`(X$o9jAp)vCI>PanpA=2=$Tx7Ys}Xan3Ie51g!#'
        'rLx88s-d~@uBduv36bU{}k5ZJgRom+%JL}`67LjeCBu)Q<TdY|p@X>VzN_Cl!^-8eOlf<a6So;wE@6~-'
        'eCc_GqUd_=yCgE1$Dw!FKybrmQKel~0zqe4Ki?GC7_4v1lZlp5gpm}=m_$hzRz_|oQZXa~>4G2J@DH)T|QneAE_RmYXP'
        '(8w|G_6oeF<Jw)toEf|6U^@Twi_VA&1o?VD3(dhkA}FO(1KbA70(EyPAp&?7Vgg*JBj)|b5J230v{9b<jBe1QqyziqA|'
        '2YcR;kdAwT6M3x&~^rqfP+i+j7=`@NTn&m5AFy^Am&FV>Jh+>m3?uWRlMR_^G@U_&XzT%fPFEj;=uh1u8(q^XZ-'
        'yvc2Nv8}i4Ce{D(2rX}W_*-hq0P1`1favTmpNTVP6VM=cd0VhSdSrs987X&E|7JmH@4C#gr&~*sT-PJ~5!Y}T;f1$Dse'
        ')PJQ!TbU^&FB#VDX{@NWP={m-'
        '%2b4HI+Lm)00HV0WC>H3eb|c(agH2)Wlym#yKU;WxakU?2At9*2u~DH@<NDs4d@&lgI8ju|J(M338du!w_jxV_~6Aj7P'
        'm$c8Ssu%1kztn9*3RMmaP-WB9WOG9^UU1}+<9jDH|N6VscTS_#94ust~Sw`Gr@CF-UK4w7w!;00+02tnjQG;$h^%rs=N'
        'Ue|AnM}05JrZCk<*N4~jDQ-'
        'O|Ydg!0aco~XfcDmp0NEb0HL_|wF{Jb!utCbchvc()u;HGU9HdE_dPr%KG7l+D(n}91P12!<lqTtwhm<Di2qwMukkVfA'
        '#zRVy1h<d0<}uy(kkTX_ct~lIJRg_%b(x2hCJAo*Q@Axx;pRDo+uQWDhm@9UxV^z8lfg|QgX=h(dPqr`hD#bQ=rpYX*9'
        'u%IM@eshYcQ<>;rfeJ7uGD<MT?ZB&#f&&q?A5N7)*+kWSK;&v@Tv4Op1MrfKNT7NJ+M_r9w1=kl6@6nOkF`t`|7jUKbn'
        '5ZhK!7q#IRoDgx$OR=6-'
        '9(Qvcug(^{Iyg2DDIfT)yV?fmBjUS>O99RhbE^rVt1e%Hg$CVrq1uO<0C`V_^uSl?`RILbKUZ8%pIu00F%y1a5XttOVb'
        'O!B8;Ruzb6`~75<A}1v$%O*M;fjF=iVvrh9F8tD99v%Us=l8bSxR;wtpGAmHfGqYFwRpVYLF}q^KDgZjfJ>O<A+1UN!j'
        '3U*eQo!T6OcNC)E~VvcQO-'
        '5~kl4q%M`sCyrPacS!g)CQ$n1rfAy|WTQj;&CR1mT`ArQj3a45H_h1fRIdfQ7pfbtbEtdUMYjV|l57(om1tW3s5Hy)hZ'
        '8kVw<>`=V76^{>r6B^Aax?Y#>*qh6E}dl8t~Bxv(#!aJIB7R&-'
        'AO#94T&vofggFQp7az5ovYHpAJ}O(MNo=&O53Kxi1=An6K^<`P0-'
        'xf+l<*$~Cn!z|c$&hS?Lp0M?@>L!1sx7{Owz#Rw)tM}{~oh3R2{2H!ZAam5!HYvVbS3e!IlM>3`qtz(=HqQ@1ee-'
        'sZhrd5J(jE`cAFM4POV6X^nwjYK73O0ZR^sST2t$zJbpEl-CnTHgoC9?!AnT^(xS-'
        'O_Y#%RebSxaWAS~5%5lG(0WG8?TWvmLZ#Hdae!Bei6fq$RT*v}86`OJ-'
        'xVWHwGqW+Sv@maZkUu$Igcv}86)OJ?y}GK<lYy73tI{#IyLW|br{iw6m`UA*UJs|y&y?UGJvnhowyOqlrpBY-CZ1Gi=('
        'sdz!W7<_9bGU6(pQM;9(I$(08DYN;v-'
        '0zwn^AWW$jCne{L={~(x?i=f@0DuRNQ61(>?x$Xr7%;IrL#KYk*+=40xMN+rkh4v5PdM{fD!WEIf+NgzsU@f-'
        'jVDmzKL|4_fzLLFJ8`?lFC$kdUjQ|9db*Gq{3zJ^t>uuyJWSh9}?jsvN~|>lGU~zw!C8TBQmS7?U37tx?Uv0)AOouMQ7'
        'D8frIEC%`;f3k@cp0&!03mVA9Ld7jaPd>!p53C_HxQPs7`~XVU=BOcx1$s%AB3K@8hFh^`A^)>>7|x8zWZ24i1~KvR|{'
        'b*X$dh`3Pf7M-XMWlcyJVad_V$_Pfx*SK=GWJr-!D(1bKqb>!*t)ID(Ci572iy|QGl0+1&a-'
        'kmBOybjWsk#lc>6J!i(+u68oRZYvnQ_tNRhB&?;?bTJ0m)9$&GF21(<l$3`wrG2p8X(TjMQLON9A=I1dNfI1p#BEz6=7'
        '!NIeV!#z=h?1dNe-6aa*3b4+E1>T*m~hH7$5MTY8eOf`mTaZDwK>hNfU%-'
        '13M2$^p}^dy;<6&Q?2l55&>fq*2brtKC8NRkQ|SSdLBSj|avTT{8A`oWuuK`hF}FojV`xS4OuqWOYt*PjZ^u@~*8YFp4'
        'Ah<m5c$Dr@h1(4d-'
        'TmU=l$N7NjCLDlsSZ9Timhn&oOG?@K?X@D9qRQQ8yA{V0tOdx9%LjK@b49|FswHUI70Vo7);=q*1irXZhb+DT9vofjcx'
        '1u(ZNMU!q6!+PmoZK(UYu64`k9IslvJMJ35p*dRf@oQNe~?@JICpW9vj{Cfn`Ka--80Gg9Jwq1_uVbIp)9u>sFQQS-'
        '!epk<%0x>wYY5hj+w&#xCD6jm7Qojw}|p!#iHa;&yn)VJvQkcf5+ljekdEmG4mFkrlo}eMeUJ4z(Rw**nyAWL57_(?^l'
        '8@o#t?2^;^0H<7S0Z@Ar75s<eHLc^K44b<Wa0c70`3j|UF2iX|!D%ipV7sECOxF+tPN(dx3HT0QQcqALbudG%7t65(7Q'
        'ImC{T6IT(HNRDH9HcDn5gEfH{*31womt7=s*cFU@-s&TX);E<HsVc&!wv@^W-@84E3_z(sVu?OLr?%FpTAr-'
        '^+p6n8jJ^0WPt077*1%l5ySg=Glmgfi8vz;cp%<;8}WSlB@UY}6o}2{Fru(I0NQmBh;H8v0g>iK5fEtI8nKa%U~gWK75'
        'XiJHUh!fXgvxXM7LwYfk@+a3y5>Yi*teP=y4FrzX<j^vyFt?(cxkl-Lc|gxq--WA$D-'
        '@TtSD(zP$&3#5ovmxY>k(j%ai+*cpBfhHJs-'
        '957Z>^FZejpzAJb9Sj5l+u1<F#03QSC)El_vsHnSy1{D*7b(;*rwIZfvA%ICd4NhDnd~9S0n%L9E9uq^MU@5(Oc5hecq'
        'ob(gDkJ)3Qd}L&3MFR2f1;dA-b+aDrBcea)l1KB-arSVk474GfC#E_6|9fdq?t&QpPzcSbI*Kx4uCRhg+~9n{Cadu&8&'
        '5)#PCisvGcq4wUz^0KEUBTuk0if)%4*BSxsgpbm^veqpT_sqVJE_OD+<PzeuOnevz%7e%#ou5%vEk%+$YbX%7H*!%iKQ'
        '_%lyaf22)iwc=jHQGGpON`0|VNn+KSdcsjWT*W)tsvW<9;mUGDnCD$;m#A{Hhz!G_}7ce=nJv9Td>6cOti!QaG1X2C_3'
        'K*vHWSGt^E0dsr&`PWBjpUE&d8#_n+UR{eP7o_ay)9QC_r7zt?|Z@71FmL&y3?{<nBNww&vLPWhh6RnvC|NB<QLjz&8t'
        '(sk-z@nZ7#8_3^pAb-Ds{QU;<_Z!H{Nl@U9v3)uA&vkF~S#HJrF&4-%7Q^1-'
        'sz0F}!gr$qC;C5o68D!pWE**q7I9J*JO}%JlJ%!N$$IYNov-'
        '}BCBHAqEgeFC{C#g;uQznQz%2gc@ciQ2x}=n+A5@wgG9^vC@qfB9X9qo<&*9#=@K;?xzn1`sFz`&*L_)>*90?{XRF>{<'
        'lqERO*pZeZvisKK>%Y$~KhSR#KMwj|?D*vL9sN&`#dVumTd;N4Z>Y&H?hbNRqi))?r&TRpHU*DW%=`5@t|&Ms+YM?~sJ'
        'MUZkT<B{&1POyRo&({D5r(bG{6EA?lbJHx~dE5cx+L#|53$*R4v}3@_{Y`e<^5zG^7*QQBUgz|5nr2m${7RO8@fhWFM4'
        'lSW6}OoU)K<EHH}z8i;ciYu-'
        '++X(Mg73rttV*EQeVwlFhq7H8gk&D@z8BHrgGtA;iij69Gp`0mb;cLhN!b5U9%x(_;NAxZ{P4lT+T)X+MOsNEjuuUj`P'
        '3&J`&GmNLBX1;9db<P%sH#KuBw=BxC-'
        'm(_X77RowH{K2Uj>w;spG?uHzYo+0)=Tkv)71AYL$t4zypxG6_Z<{OOoNF2vvKu7>{Zjb_$@jqN_>Nw)A|9ow8vi+>ox'
        '875~?CtCJid8Xqztx`qJAAluY;c1;C$_pRxe@-^Wdhmc^Xb?`J8op5L8_4Q}@H)3#mmpmky`*2@)--'
        'kfU?JL`h1N|SjT9uBmpsrJN<nClzT&GI%y+w%2@^bvLT;fg+xxo9K=&BX>Cck^>0O!Ns=2blfcpt(3$X=!7pYM=iiT~T'
        'c-'
        'W@Jj=B2DBUP<v9ZZ;JMkF5Zl`;h@P@!3LYorlT7;j1x3EB7rXb2bwvpp~H?)^6%&(mQT0o0Lc#2FtdL6`t&3XDLf;(w4'
        'L}0kL&;3W4nsn@|^b0la)Nq>!#A`bjX_OsP<u9*wTK!YEE(3pUpa73*V9K7k36}TXfmRA*}S}v`0J58IEth`sN+~^nZm'
        'f$1*SS^<RP6%0Ks1yI<|bt!fwD-B6Mjc)CkEmUZlKoHQ81ip`T>#03`IZ)$tY;kz0fHroeFc-?N+D4o-'
        ';td&)vRcOi@P-_K-jjg^C?Mqr-'
        'J?c%%4O4H!rdu=Kb~P(wDP%V(=xiM@hwkj2I}>2p3M?CK+iDkRw1#>1S8yuJCe?ktr1!yaOLk@OD>zxE4V%d=Hu<~}e^'
        '<Ow%N?D$7ywus=3mzTc(-'
        'kM8FhZ)7JNNNw6@Jx&04YFih1nqwrJ>d7_kFVT4qud8_f&CQrNFKAKdwWxf~W)Z<r4zXP7XXBA&TB%y+iIc6weDBHF~;'
        'N2Ob+D{s~q^vvkCYtV{f(7$3`VOqz@Pu7g&oHZ)*5TPu;Dx(oyw+yyxpRcj-'
        '`1_^%0c$OJ;A|fBs@kkz_Cmbje_;ztp5kyL(6yDpC4h2uU%6qgT!dHdt1H*amD}ISC2hs^m=cXt2`4&SwpJo~Dj_+Qn3'
        '_sZOeLzN62(%9TB$^-'
        'RH9NUVI_wv*h<()B}}9e7IL^tJ=}R7?j{d+h=;qr!=2ndGJMg}DGB?#6+SMN{parIdp7U?nJ37YKAL@97du@yx^bA<_2'
        'ZaoifJEnIuA7!zfOAO<l$@)*vXb&nt+Jt>aaRkT>u-'
        '6z;>c)>mf~VyD?hYg&4*kaJ+MOsB@Ry2Tj|^wYsz+<$rrJdl;+?2BQya*3bo^S2rw`6WxBZW>G&>-'
        '9<z3n`;{5!fzkT(lnw}6u4MMiusA+dq_WG7))AFC8yba7<88l(cz@Wyg5DCZzvnCdI&51fLwQO<?yaFoWsapeGgI1VwB'
        'KX=6tOG@lo2345!++vI51yhI)TpKV%Ue;QAk2L&}2|x1ovZ+TOhKs&2natDP=bQWv{}{XOpd(i;Y&y3=~yCz5$R*RXqV'
        'UV`z=PE`;0s-;+O4W>Evu|26f?&|)F70O4k04#+--fCx$)x0xqEroEyc8@*I@Qt(%S1p$NNi@2bi*ou`-'
        'MQflZaMj*{C8B(@rEE=@by1<wJMQPyRd1)<edJRp_Z+|2%qN3TGZz3$I9?)n(cb0^wLb1|61s<Ps=4i_H6&M!F405)}H'
        '%!C%&D518p#am|<bCuKVWEpR)8OD#CVJ+VvSWx$>fYXOyK*h=h0Gx_cY10JehX6Omch`33_Q<8;NjKC#y+Ly!X{Y=Lf='
        ')Y*mg{;h@uFyP6$o6G5!6igGU&P6r*yB2;4`-'
        'AEJP*<*>x>$kzopa?1d3PfmTw@KcrVXFcit}j0OLS;mW_r2SmLc7_g=z81cd`1;XWRzREWKQ&0?P8wVSjBNkqN62d7(m'
        'Hl#mx7_{9ck149tshoAE4fz(G@+Lip6F0pU@GU1$#V!S2GXNMq{97T-'
        'Ngzfnjw)Wwm=IdM9Om_}5dY>D%>4Y@JaX9)WU1#i8(YnC|*|0J79bFCawH0l(XLRcIt$UDqT)$;&U#C^B@^uz&oyCpq&'
        'lEcERE!l(2jYgqaH0$)onMV^a{$q@5&hC-'
        '9&ea%Yj)@Ty(GwJzPFO+_TaK;`rkd_nrfW8N=&YM<8}4Ukr5%gw{0Av@i>C+*w&K3K8ShRYVVFHhA!%f_?FGNbp<}$=G'
        '$&MmBxPYF`&PTW^89DQ6q;tc5Z(}_I(NaDugz_QTB3#={p#Ir#Gz!Bkn+fZtPq9(jE)g^klz1clw4qe98`W&RU*w6dbt'
        'vL=hM7-'
        '<^HF*!%Hd|KRY+dlia;`H=>jIA5^mm#+@geSMymWmBd{in8pJrU(11+cx+7>0tWgyx1frtrNb!b>=UIPbj5HzXqBZa|i'
        'Xd0F~Xc88}sow|LRi`HD7yoNs&NOhC>RRnDQ$`tta9kAJn<=e!@ztLs_69D04i+sD1U-'
        't1WA^=9mM!>^8h^XM1vTHQN+^^TQ2;=ARbF}A9=o3SlC@Z#9_j(zRuYTo^e$5!%A-'
        '#orI^Vg1P)&AE;zIEhFcdOnVzILa|^?dKJvS(tNEu!;-!-'
        'J>TE4GwrS+J#%m}v+Bhlek10mEv;HFbFN=FL;+dMSnfbbLjzM@K*OjM?j_(9O^OHTm_`@yXA89(D8-'
        'x_B9!cNsO`EJ!|IE%RzK-}~{1O|f_qoqLI-'
        '>FeytbNjIq(Pl4m4rlzRU@4Cq#FJ<?dJ*PbLnXJbUiYOhuIJfjLPM<`_I38;y(iX{y&^oyiFMzo4i1ivo?;!7Ip>s4uQ'
        '<K@!|9u+2xl^?<fo^n{|^z~N>+YZ0RR'
    )
    payload = gzip.decompress(base64.b85decode(encoded.encode("ascii")))
    data = json.loads(payload.decode("utf-8"))
    schema = LegacySchema()

    def decode_paths(values):
        return {tuple(item.split("/")) for item in values}

    schema.paths = {kind: decode_paths(values) for kind, values in data["paths"].items()}
    schema.tags = {kind: set(values) for kind, values in data["tags"].items()}
    schema.attributes = {
        kind: {tuple(path.split("/")): set(names) for path, names in paths.items()}
        for kind, paths in data["attributes"].items()
    }
    schema.tag_values = {
        kind: {tuple(path.split("/")): set(values) for path, values in paths.items()}
        for kind, paths in data["tag_values"].items()
    }
    schema.component_text_values = {
        kind: {tuple(path.split("/")): set(values) for path, values in paths.items()}
        for kind, paths in data["component_text_values"].items()
    }
    schema.component_required_paths = {
        kind: decode_paths(values) for kind, values in data["component_required_paths"].items()
    }
    schema.vehicle_text_values = {
        tuple(path.split("/")): Counter(values)
        for path, values in data["vehicle_text_values"].items()
    }
    schema.required_vehicle_paths = decode_paths(data["required_vehicle_paths"])
    schema.required_list_entry_fields = set(data["required_list_entry_fields"])
    schema.legacy_defaults = dict(data["legacy_defaults"])
    schema.legacy_float_defaults = {key: float(value) for key, value in data["legacy_float_defaults"].items()}
    schema.legacy_maxload_ratio = float(data["legacy_maxload_ratio"])
    schema.chassis_health_ratio = float(data["chassis_health_ratio"])
    schema.chassis_regen_ratio = float(data["chassis_regen_ratio"])
    schema.emblem_slot_names = {kind: set(values) for kind, values in data["emblem_slot_names"].items()}
    return schema

def _make_stats() -> dict:
    return {
        "aliases": Counter(),
        "lossy_aliases": Counter(),
        "removed_tags": Counter(),
        "removed_paths": Counter(),
        "removed_path_reasons": Counter(),
        "removed_reasons": Counter(),
        "removed_attributes": Counter(),
        "removed_attribute_paths": Counter(),
        "consumed_source_paths": Counter(),
        "tag_value_aliases": Counter(),
        "removed_tag_values": Counter(),
        "restored_required_fields": Counter(),
        "computed_max_loads": Counter(),
        "warnings": Counter(),
    }


def _record_removed(stats: dict, node: ET.Element, parent: PathKey, reason: str) -> None:
    def visit(cur: ET.Element, path: PathKey):
        tag = cur.tag
        stats["removed_tags"][tag] += 1
        full = "/".join(path + (tag,))
        stats["removed_paths"][full] += 1
        stats["removed_path_reasons"][f"{full}|{reason}"] += 1
        stats["removed_reasons"][reason] += 1
        for attr in cur.attrib:
            stats["removed_attributes"][attr] += 1
            stats["removed_attribute_paths"][f"{full}/@{attr}"] += 1
        for ch in list(cur):
            visit(ch, path + (tag,))
    visit(node, parent)


def _legacy_attributes(node: ET.Element, path: PathKey, kind: str,
                       schema: LegacySchema, stats: dict) -> dict:
    allowed = schema.attributes.get(kind, {}).get(path, set())
    attrs = {}
    for name, value in node.attrib.items():
        if name in allowed:
            attrs[name] = value
        else:
            stats["removed_attributes"][name] += 1
            stats["removed_attribute_paths"][f"{'/'.join(path)}/@{name}"] += 1
    return attrs


# Only legacy anchor geometry plus the two legacy anchor-display flags.
# No emblem IDs, slot IDs, paint/camouflage/projection payloads or other
# customization metadata is copied into emblemSlots.
LEGACY_EMBLEM_ANCHOR_FIELDS = {
    "rayStart", "rayEnd", "rayUp", "size", "hideIfDamaged", "isMirrored",
}


def _clone_legacy_fields(slot: ET.Element, target_name: str, parent_path: PathKey,
                         schema: LegacySchema, kind: str,
                         stats: dict) -> Optional[ET.Element]:
    # The old client's emblemSlots are only decal/emblem anchors. Never copy
    # paint, camouflage, projectionDecal, clan-management or other modern
    # customization payloads into this legacy container.
    legacy_slot_names = schema.emblem_slot_names.get(kind, set())
    if target_name not in legacy_slot_names:
        return None
    target_path = _norm_path(parent_path + ("emblemSlots",), target_name, kind)
    paths = schema.paths.get(kind, set())
    if target_path not in paths:
        return None
    converted = ET.Element(
        target_name,
        _legacy_attributes(slot, target_path, kind, schema, stats),
    )
    converted.text = slot.text
    for field_node in list(slot):
        if field_node.tag == "slotType":
            continue
        if field_node.tag not in LEGACY_EMBLEM_ANCHOR_FIELDS:
            _record_removed(stats, field_node, target_path,
                            "modern customization metadata is not an old emblem position field")
            continue
        field_path = _norm_path(target_path, field_node.tag, kind)
        if field_path not in paths:
            _record_removed(stats, field_node, target_path,
                            "customization slot field has no legacy equivalent")
            continue
        child = ET.Element(
            field_node.tag,
            _legacy_attributes(field_node, field_path, kind, schema, stats),
        )
        child.text = field_node.text
        child.tail = field_node.tail
        converted.append(child)
    return converted


def _convert_customization_slots(node: ET.Element, parent_path: PathKey,
                                 schema: LegacySchema, kind: str,
                                 stats: dict,
                                 legacy_template_parent: Optional[ET.Element] = None) -> Optional[ET.Element]:
    """Convert only actual legacy emblem/inscription anchors from new slots."""
    legacy_parent = parent_path + ("emblemSlots",)
    paths = schema.paths.get(kind, set())
    if legacy_parent not in paths:
        _record_removed(stats, node, parent_path, "customization slots have no legacy parent")
        return None
    result = ET.Element("emblemSlots")
    for slot in list(node):
        slot_type = (slot.findtext("slotType") or "").strip()
        if not slot_type:
            _record_removed(stats, slot, parent_path + ("customizationSlots",), "slot has no slotType")
            continue
        if slot_type not in schema.emblem_slot_names.get(kind, set()):
            _record_removed(stats, slot, parent_path + ("customizationSlots",),
                            f"slot type {slot_type!r} is not a legacy emblem/inscription anchor")
            continue
        converted = _clone_legacy_fields(slot, slot_type, parent_path, schema, kind, stats)
        if converted is None:
            _record_removed(stats, slot, parent_path + ("customizationSlots",),
                            f"slot type {slot_type!r} has no legacy equivalent")
            continue
        result.append(converted)
        stats["aliases"][f"customizationSlots/slot[{slot_type}] -> emblemSlots/{slot_type}"] += 1
    return result

def _convert_opt_devs(root: ET.Element, schema: LegacySchema, kind: str,
                      stats: dict, vehicle_id: Optional[str] = None) -> None:
    """Map modern camouflage-net overrides into the legacy scalar field."""
    if kind != "vehicle":
        return
    legacy_path = ("root", "invisibility", "camouflageNetBonus")
    if legacy_path not in schema.paths.get(kind, set()):
        return
    overrides = root.find("optDevsOverrides")
    camouflage_net = overrides.find("camouflageNet") if overrides is not None else None
    value_node = camouflage_net.find("invisibilityBonus") if camouflage_net is not None else None
    source_values = value_node.text.split() if value_node is not None and value_node.text else []
    invisibility = root.find("invisibility")
    if invisibility is None:
        invisibility = ET.SubElement(root, "invisibility")
    old_node = invisibility.find("camouflageNetBonus")
    if old_node is None:
        old_node = ET.SubElement(invisibility, "camouflageNetBonus")
    if source_values and _is_float_tuple(source_values[0], expected_count=1):
        old_node.text = source_values[0]
        source = "optDevsOverrides/camouflageNet/invisibilityBonus[0]"
        if len(source_values) > 1:
            stats["lossy_aliases"]["camouflageNet upgraded value (2nd scalar has no legacy field)"] += 1
    else:
        old_node.text = str(schema.legacy_float_defaults.get("camouflage_net_bonus", 0.1))
        source = "embedded legacy modal fallback"
    stats["aliases"][f"invisibility/camouflageNetBonus <- {source}"] += 1
    if value_node is not None:
        stats["consumed_source_paths"]["optDevsOverrides/camouflageNet/invisibilityBonus"] += 1
    if overrides is not None:
        for child in list(overrides):
            if child.tag != "camouflageNet":
                _record_removed(stats, child, ("root", "optDevsOverrides"),
                                "new optional-device override has no legacy field")
            elif child is camouflage_net:
                for other in list(child):
                    if other is not value_node:
                        _record_removed(stats, other, ("root", "optDevsOverrides", "camouflageNet"),
                                        "new optional-device override has no legacy field")
        root.remove(overrides)
        stats["aliases"]["optDevsOverrides -> partial legacy invisibility mapping"] += 1

def _component_category_key(value: str) -> str:
    key = re.sub(r"[^a-z0-9]", "", str(value).casefold())
    aliases = {
        "gun": "guns", "turret": "turrets", "radio": "radios",
        "fueltank": "fueltanks", "fueltanks": "fueltanks",
        "fuel": "fueltanks", "chassis": "chassis",
    }
    return aliases.get(key, key)


def _component_weight_from_index(component: ET.Element, category: str,
                                 component_weight_index: dict,
                                 nation: Optional[str] = None) -> Optional[float]:
    """Resolve module mass strictly from the new client's own nation catalog."""
    inline = component.findtext("weight")
    if inline is not None and inline.strip():
        value = _safe_float(inline, -1.0)
        if value >= 0:
            return value
    cat = _component_category_key(category)
    component_id = component.tag.casefold()
    if not component_weight_index:
        return None
    by_nation = component_weight_index.get("__by_nation__")
    if isinstance(by_nation, dict):
        nation_key = (nation or "").casefold()
        nation_map = by_nation.get(nation_key, {})
        value = nation_map.get(cat, {}).get(component_id)
        if value is None:
            value = by_nation.get("common", {}).get(cat, {}).get(component_id)
        if value is None:
            return None
    else:
        value = component_weight_index.get(cat, {}).get(component_id)
    return float(value) if value is not None else None


def _max_module_weight(section: Optional[ET.Element], category: str,
                       component_weight_index: dict,
                       unresolved: list[str], nation: Optional[str] = None) -> float:
    if section is None:
        return 0.0
    values = []
    for component in list(section):
        value = _component_weight_from_index(component, category, component_weight_index, nation=nation)
        if value is None:
            unresolved.append(f"{category}:{component.tag}")
        else:
            values.append(value)
    return max(values or [0.0])

def _compute_chassis_max_loads(root: ET.Element, vehicle_id: str,
                               schema: LegacySchema, stats: dict,
                               component_weight_index: Optional[dict] = None,
                               nation: Optional[str] = None) -> None:
    """Calculate maxLoad from this new vehicle's heaviest module combination."""
    chassis_root = root.find("chassis")
    if chassis_root is None:
        return
    unresolved: list[str] = []
    hull_weight = _safe_float(root.findtext("./hull/weight"), -1.0)
    if hull_weight < 0:
        unresolved.append("hull:weight")
        hull_weight = 0.0
    index = component_weight_index or {}
    turret_weights = []
    for turret in root.findall("./turrets0/*"):
        value = _component_weight_from_index(turret, "turrets", index, nation=nation)
        if value is None:
            unresolved.append(f"turrets:{turret.tag}")
        else:
            turret_weights.append(value)
    max_turret_weight = max(turret_weights or [0.0])
    gun_section = ET.Element("guns")
    for turret in root.findall("./turrets0/*"):
        for gun in turret.findall("./guns/*"):
            gun_section.append(deepcopy(gun))
    max_gun_weight = _max_module_weight(gun_section, "guns", index, unresolved, nation=nation)
    max_radio_weight = _max_module_weight(root.find("radios"), "radios", index, unresolved, nation=nation)
    max_fuel_tank_weight = _max_module_weight(root.find("fuelTanks"), "fueltanks", index, unresolved, nation=nation)
    chassis_nodes = list(chassis_root)
    if not chassis_nodes:
        return
    if unresolved:
        raise ValueError("cannot calculate chassis maxLoad from new-client module weights: " + ", ".join(sorted(set(unresolved))))
    explicit_top = [i for i, node in enumerate(chassis_nodes)
                    if (node.findtext("isTop") or node.findtext("topChassis") or "").strip().casefold()
                    in {"1", "true", "yes"}]
    ranked = []
    for i, node in enumerate(chassis_nodes):
        raw_rank = next((node.findtext(name) for name in ("chassisLevel", "unlockLevel", "tier", "level")
                         if node.findtext(name) and node.findtext(name).strip()), None)
        try:
            ranked.append((i, float(raw_rank)))
        except (TypeError, ValueError):
            pass
    if explicit_top:
        top_index = explicit_top[-1]
    elif len({rank for _i, rank in ranked}) > 1:
        highest = max(rank for _i, rank in ranked)
        top_index = max(i for i, rank in ranked if rank == highest)
    else:
        top_index = len(chassis_nodes) - 1
    for i, chassis in enumerate(chassis_nodes):
        chassis_weight = _component_weight_from_index(chassis, "chassis", index, nation=nation)
        if chassis_weight is None:
            raise ValueError(f"cannot calculate chassis maxLoad: no new-client weight for {chassis.tag}")
        base = hull_weight + max_gun_weight + max_turret_weight + chassis_weight + max_radio_weight + max_fuel_tank_weight
        is_top = i == top_index
        value = math.ceil((base * (1.2 if is_top else 1.0) - 1e-9) / 100.0) * 100.0
        node = chassis.find("maxLoad")
        if node is None:
            node = ET.SubElement(chassis, "maxLoad")
        node.text = f"{value:.0f}"
        stats["computed_max_loads"][chassis.tag] = (
            f"{value:.0f} (hull={hull_weight:g}, gun={max_gun_weight:g}, turret={max_turret_weight:g}, "
            f"chassis={chassis_weight:g}, radio={max_radio_weight:g}, fuelTank={max_fuel_tank_weight:g}, top={str(is_top).lower()})"
        )
        stats["restored_required_fields"]["chassis/maxLoad <- heaviest new-client module mass formula"] += 1

def _restore_chassis_legacy_fields(root: ET.Element, vehicle_id: str,
                                   schema: LegacySchema, stats: dict,
                                   component_weight_index: Optional[dict] = None,
                                   nation: Optional[str] = None) -> None:
    """Synthesize required 0.9.22 chassis fields without old-vehicle lookups."""
    chassis_root = root.find("chassis")
    if chassis_root is None:
        return
    hull_hp = _safe_float(root.findtext("hull/maxHealth"), 0.0)
    _compute_chassis_max_loads(root, vehicle_id, schema, stats,
                               component_weight_index=component_weight_index, nation=nation)
    for chassis in list(chassis_root):
        for field_name in ("maxHealth", "maxRegenHealth", "repairCost"):
            if chassis.find(field_name) is not None:
                continue
            if field_name == "maxHealth":
                value = max(40.0, round((hull_hp * schema.chassis_health_ratio) / 10.0) * 10.0)
            elif field_name == "maxRegenHealth":
                hp = _safe_float(chassis.findtext("maxHealth"), hull_hp * schema.chassis_health_ratio)
                value = max(30.0, round((hp * schema.chassis_regen_ratio) / 10.0) * 10.0)
            else:
                value = _safe_float(schema.legacy_defaults.get("chassis_repair_cost", "5.0"), 5.0)
            ET.SubElement(chassis, field_name).text = f"{value:g}"
            stats["restored_required_fields"][f"chassis/{field_name} <- embedded legacy rule"] += 1

        armor = chassis.find("armor")
        if armor is None:
            armor = ET.SubElement(chassis, "armor")
        for side in ("leftTrack", "rightTrack"):
            if armor.find(side) is None:
                ET.SubElement(armor, side).text = schema.legacy_defaults.get(f"chassis_track_{side.lower()}_armor", "20")
                stats["restored_required_fields"][f"chassis/armor/{side} <- embedded legacy modal"] += 1

        tracks = chassis.find("tracks")
        if tracks is None:
            tracks = ET.SubElement(chassis, "tracks")
        for field_name, key, fallback in (
            ("lodDist", "track_lod_dist", "MEDIUM_TRACK"),
            ("leftMaterial", "track_left_material", "track_mat_L_skinned"),
            ("rightMaterial", "track_right_material", "track_mat_R_skinned"),
            ("textureScale", "track_texture_scale", "-2"),
        ):
            if tracks.find(field_name) is None and not any(pair.find(field_name) is not None for pair in tracks.findall("trackPair")):
                ET.SubElement(tracks, field_name).text = schema.legacy_defaults.get(key, fallback)
                stats["restored_required_fields"][f"chassis/tracks/{field_name} <- embedded legacy modal"] += 1

        traces = chassis.find("traces")
        if traces is None:
            traces = ET.SubElement(chassis, "traces")
        for field_name, key, fallback in (
            ("bufferPrefs", "trace_buffer_prefs", "mediumTank"),
            ("textureSet", "trace_texture_set", "germany_01"),
            ("size", "trace_size", "0.6 0.7"),
            ("lodDist", "trace_lod_dist", "FAR"),
        ):
            if traces.find(field_name) is None:
                ET.SubElement(traces, field_name).text = schema.legacy_defaults.get(key, fallback)
                stats["restored_required_fields"][f"chassis/traces/{field_name} <- embedded legacy modal"] += 1

        wheels = chassis.find("wheels")
        if wheels is not None:
            wheel_nodes = list(wheels.iter("wheel"))
            existing_radii = []
            for wheel in wheel_nodes:
                radius = wheel.find("radius")
                if radius is None:
                    radius = wheel.find("geometry/radius")
                if radius is not None and radius.text:
                    val = _safe_float(radius.text, -1.0)
                    if val > 0:
                        existing_radii.append(val)
            radius_default = sorted(existing_radii)[len(existing_radii)//2] if existing_radii else 0.5
            for wheel in wheel_nodes:
                radius = wheel.find("radius")
                if radius is None:
                    radius = wheel.find("geometry/radius")
                if radius is None:
                    ET.SubElement(wheel, "radius").text = f"{radius_default:.8g}"
                    stats["restored_required_fields"]["wheels/wheel/radius <- same-chassis median or 0.5"] += 1
                if wheel.find("isLeading") is None:
                    wheel_name = (wheel.findtext("name") or wheel.tag).upper()
                    match = re.search(r"(WD|W)_[LR](\d+)$", wheel_name)
                    if match:
                        family, ordinal = match.group(1), int(match.group(2))
                        # 0.9.22 convention from wheel-name families: W_* rollers
                        # are non-leading; WD_* drive wheels are leading, except
                        # index 1 which is the road/return roller in the legacy layout.
                        leading = family == "WD" and ordinal != 1
                    else:
                        leading = True
                    ET.SubElement(wheel, "isLeading").text = "true" if leading else "false"
                    stats["restored_required_fields"][f"wheels/{wheel_name}/isLeading <- wheel-family rule"] += 1

def _restore_legacy_emblem_default(root: ET.Element, vehicle_id: str, nation: Optional[str],
                                   schema: LegacySchema, stats: dict) -> None:
    """Set the legacy-supported default emblem for the vehicle's nation.

    Modern clients may store a numeric customization ID (e.g. ``15501``),
    which the 0.9.22 reader rejects. Use a hard-coded per-nation legacy token
    derived from the modal value in the old corpus. Unknown/missing nations
    deliberately fall back to ``ussr_star`` and emit a console warning.
    """
    legacy_path = ("root", "emblems", "default")
    if legacy_path not in schema.paths.get("vehicle", set()):
        return

    normalized_nation = (nation or "").strip().casefold()
    replacement = LEGACY_DEFAULT_EMBLEM_BY_NATION.get(normalized_nation)
    if replacement is None:
        replacement = LEGACY_FALLBACK_EMBLEM
        shown_nation = normalized_nation or "<not detected>"
        print(
            f"[XML WARNING] {vehicle_id}: nation {shown_nation!r} has no legacy "
            f"default-emblem mapping; using {LEGACY_FALLBACK_EMBLEM!r}."
        )
        stats["warnings"][f"unknown nation for default emblem: {shown_nation}"] += 1
        source = f"unknown-nation fallback ({LEGACY_FALLBACK_EMBLEM})"
    else:
        source = f"hard-coded nation default ({normalized_nation})"

    emblems = root.find("emblems")
    if emblems is None:
        emblems = ET.SubElement(root, "emblems")
        stats["restored_required_fields"]["emblems <- legacy default emblem section"] += 1

    default_node = emblems.find("default")
    current = (default_node.text or "").strip() if default_node is not None else ""
    if default_node is None:
        default_node = ET.SubElement(emblems, "default")
    if current != replacement:
        default_node.text = replacement
        stats["aliases"][f"emblems/default {current or '<missing>'} -> {replacement}"] += 1
        stats["restored_required_fields"][f"emblems/default <- {source}"] += 1


def _restore_root_legacy_fields(root: ET.Element, vehicle_id: str,
                                schema: LegacySchema, stats: dict) -> None:
    """Restore common old-reader fields using embedded generic defaults only."""
    effects = root.find("effects")
    if effects is None:
        effects = ET.SubElement(root, "effects")
    damaged = effects.find("damagedStateGroup")
    if damaged is None:
        damaged = ET.SubElement(effects, "damagedStateGroup")
    current = (damaged.text or "").strip()
    aliases = {"cosm_medium": "medium", "medium_damaged": "medium", "default": "medium"}
    allowed = {"large", "medium", "small", "dominationLarge", "empty"}
    if current in aliases:
        damaged.text = aliases[current]
        stats["aliases"][f"effects/damagedStateGroup {current} -> {damaged.text}"] += 1
    elif current not in allowed:
        damaged.text = "medium"
        stats["aliases"][f"effects/damagedStateGroup {current or '<missing>'} -> medium"] += 1

    hull = root.find("hull")
    if hull is not None:
        if hull.find("emblemSlots") is None:
            ET.SubElement(hull, "emblemSlots")
            stats["restored_required_fields"]["hull/emblemSlots <- empty legacy anchor container"] += 1
        if hull.find("hangarShadowTexture") is None:
            value = schema.legacy_defaults.get("hull_hangar_shadow_texture",
                "vehicles/russian/R00_Placeholder/Placeholder_HangarShadowMap.dds")
            ET.SubElement(hull, "hangarShadowTexture").text = value
            stats["restored_required_fields"]["hull/hangarShadowTexture <- embedded legacy default"] += 1

    for turret in root.findall("./turrets0/*"):
        if turret.find("emblemSlots") is None:
            ET.SubElement(turret, "emblemSlots")
        if turret.find("showEmblemsOnGun") is None:
            ET.SubElement(turret, "showEmblemsOnGun").text = "false"
        if turret.find("physicsShape") is None:
            ET.SubElement(turret, "physicsShape").text = schema.legacy_defaults.get("turret_physics_shape", "")
        for gun in turret.findall("./guns/*"):
            armor = gun.find("armor")
            if armor is None:
                armor = ET.SubElement(gun, "armor")
            if armor.find("gun") is None:
                ET.SubElement(armor, "gun").text = schema.legacy_defaults.get("gun_armor", "10")
            pitch = gun.find("pitchLimits")
            if pitch is None:
                pitch = ET.SubElement(gun, "pitchLimits")
            for name, key in (("minPitch", "gun_min_pitch"), ("maxPitch", "gun_max_pitch")):
                if pitch.find(name) is None:
                    ET.SubElement(pitch, name).text = schema.legacy_defaults.get(key, "0 0 1 0")

def _restore_legacy_ground_physics(root: ET.Element, vehicle_id: str,
                                   schema: LegacySchema, stats: dict) -> None:
    """Map modern soft/medium/firm ground into the six legacy surface buckets."""
    surfaces = ("ground", "sand", "wood", "snow", "stone", "metal")
    default_friction = schema.legacy_float_defaults.get("rolling_friction", 0.10465)
    for physics_node in root.findall("./physics/detailed/chassis/*"):
        grounds = physics_node.find("grounds")
        if grounds is None:
            grounds = ET.SubElement(physics_node, "grounds")
        medium = grounds.find("medium/rollingFriction")
        friction = (medium.text or "").strip() if medium is not None else ""
        if not _is_float_tuple(friction, 1):
            soft = grounds.find("soft/rollingFriction")
            friction = (soft.text or "").strip() if soft is not None else ""
        if not _is_float_tuple(friction, 1):
            friction = f"{default_friction:.8g}"
        for surface in surfaces:
            surface_node = grounds.find(surface)
            if surface_node is None:
                surface_node = ET.SubElement(grounds, surface)
            medium_node = surface_node.find("medium")
            if medium_node is None:
                medium_node = ET.SubElement(surface_node, "medium")
            roll = medium_node.find("rollingFriction")
            if roll is None:
                roll = ET.SubElement(medium_node, "rollingFriction")
            roll.text = friction
        # New soft/firm buckets are not legacy fields; the recursive filter
        # removes them after the six supported surface groups are populated.
        stats["aliases"]["physics/grounds/{soft,medium,firm} -> legacy six surface groups"] += 1

def _restore_missing_universal_paths(converted: ET.Element, schema: LegacySchema,
                                     vehicle_id: str, stats: dict) -> None:
    """Apply generic required-field repairs; never copy another vehicle's XML."""
    for chassis in converted.findall("./chassis/*"):
        wheels = chassis.find("wheels")
        if wheels is None:
            continue
        for wheel in wheels.findall("wheel"):
            if wheel.find("isLeading") is not None:
                continue
            wheel_name = (wheel.findtext("name") or wheel.tag).upper()
            match = re.search(r"(WD|W)_[LR](\d+)$", wheel_name)
            if match:
                leading = match.group(1) == "WD" and int(match.group(2)) != 1
            else:
                leading = True
            ET.SubElement(wheel, "isLeading").text = "true" if leading else "false"
            stats["restored_required_fields"][f"wheels/{wheel_name}/isLeading <- generic wheel family rule"] += 1

def _nodes_matching_pattern(root: ET.Element, pattern: PathKey) -> list[tuple[tuple[str, ...], ET.Element]]:
    if not pattern:
        return []
    nodes: list[tuple[tuple[str, ...], ET.Element]] = [((), root)] if root.tag == pattern[0] else []
    for token in pattern[1:]:
        next_nodes: list[tuple[tuple[str, ...], ET.Element]] = []
        for key, parent in nodes:
            for child in list(parent):
                if token == "*":
                    next_nodes.append((key + (child.tag,), child))
                elif child.tag == token:
                    next_nodes.append((key, child))
        nodes = next_nodes
        if not nodes:
            break
    return nodes


def _convert_ground_nodes_to_legacy_groups(chassis: ET.Element, stats: dict) -> None:
    """Convert modern per-node ground contacts into the legacy grouped form.

    WoT 0.9.22 expects groundNodes/group records such as Track_L + startIndex
    + count. New vehicle XML instead stores individual Track_L0, Track_L1, ...
    records. Passing those modern node elements through the old-schema filter
    silently removes every contact point, leaving the legacy chassis without
    its ground-node groups.
    """
    ground_nodes = chassis.find("groundNodes")
    if ground_nodes is None:
        return

    source_nodes = list(ground_nodes.findall("node"))
    if not source_nodes:
        return

    grouped: dict[tuple[str, str, str, str], list[tuple[int, ET.Element]]] = {}
    group_order: list[tuple[str, str, str, str]] = []
    skipped = 0

    for source in source_nodes:
        name = (source.findtext("name") or "").strip()
        match = re.fullmatch(r"(.+?)(\d+)", name)
        is_left = (source.findtext("isLeft") or "").strip().casefold()
        min_offset = (source.findtext("minOffset") or "").strip()
        max_offset = (source.findtext("maxOffset") or "").strip()
        if (
            match is None
            or is_left not in {"true", "false"}
            or not _is_float_tuple(min_offset, 1)
            or not _is_float_tuple(max_offset, 1)
        ):
            skipped += 1
            continue

        template = match.group(1)
        index = int(match.group(2))
        key = (template, is_left, min_offset, max_offset)
        if key not in grouped:
            grouped[key] = []
            group_order.append(key)
        grouped[key].append((index, source))

    converted_sources: set[int] = set()
    legacy_groups = []
    for key in group_order:
        template, is_left, min_offset, max_offset = key
        entries = sorted(grouped[key], key=lambda item: item[0])
        indices = [index for index, _source in entries]
        if len(indices) != len(set(indices)):
            skipped += len(entries)
            continue

        # A legacy group represents a contiguous run of template indices.
        # Split gaps into separate groups rather than claiming absent nodes.
        runs: list[list[tuple[int, ET.Element]]] = []
        for entry in entries:
            if not runs or entry[0] != runs[-1][-1][0] + 1:
                runs.append([entry])
            else:
                runs[-1].append(entry)

        for run in runs:
            group = ET.Element("group")
            for tag, value in (
                ("template", template),
                ("startIndex", str(run[0][0])),
                ("count", str(len(run))),
                ("isLeft", is_left),
                ("minOffset", min_offset),
                ("maxOffset", max_offset),
            ):
                ET.SubElement(group, tag).text = value
            legacy_groups.append(group)
            converted_sources.update(id(source) for _index, source in run)

    if legacy_groups:
        for group in legacy_groups:
            ground_nodes.append(group)
        for source in source_nodes:
            if id(source) in converted_sources:
                ground_nodes.remove(source)
        stats["aliases"][
            "groundNodes/node -> groundNodes/group (template/index ranges)"
        ] += len(legacy_groups)
        stats["consumed_source_paths"]["groundNodes/node -> groundNodes/group"] += len(
            converted_sources
        )

    if skipped:
        stats["warnings"][
            "groundNodes contained node records that could not be represented as legacy groups"
        ] += skipped


def _flatten_modern_wrappers(node: ET.Element, parent_path: PathKey,
                             stats: dict) -> None:
    """Move known legacy payload fields out of new-only structural wrappers."""
    # Convert modern per-node ground contacts before the old-schema filter
    # sees them. Legacy groundNodes are grouped by name template and contact
    # index; dropping the modern node records removes the tank's ground contacts.
    for chassis in node.findall("./chassis/*"):
        _convert_ground_nodes_to_legacy_groups(chassis, stats)

    # The modern client stores trackThickness inside trackNodes/trackPair.
    # WoT 0.9.22 reads it directly from the chassis, beside trackNodes.
    for chassis in node.findall("./chassis/*"):
        track_nodes = chassis.find("trackNodes")
        if track_nodes is None:
            continue

        nested_thickness = [
            (pair, thickness)
            for pair in track_nodes.findall("trackPair")
            for thickness in list(pair.findall("trackThickness"))
        ]
        if not nested_thickness:
            continue

        chassis_thickness = chassis.find("trackThickness")
        if chassis_thickness is not None:
            for pair, thickness in nested_thickness:
                _record_removed(
                    stats, thickness,
                    ("root", "chassis", chassis.tag, "trackNodes", "trackPair"),
                    "chassis already has the legacy trackThickness field; nested duplicate ignored",
                )
                pair.remove(thickness)
            continue

        values = {(thickness.text or "").strip() for _pair, thickness in nested_thickness}
        if len(values) != 1:
            for pair, thickness in nested_thickness:
                _record_removed(
                    stats, thickness,
                    ("root", "chassis", chassis.tag, "trackNodes", "trackPair"),
                    "multiple trackPair trackThickness values cannot be represented by one legacy chassis field",
                )
                pair.remove(thickness)
            continue

        pair, thickness = nested_thickness[0]
        pair.remove(thickness)
        chassis.insert(list(chassis).index(track_nodes) + 1, thickness)
        stats["aliases"]["trackNodes/trackPair/trackThickness -> chassis/trackThickness"] += 1

        for duplicate_pair, duplicate in nested_thickness[1:]:
            _record_removed(
                stats, duplicate,
                ("root", "chassis", chassis.tag, "trackNodes", "trackPair"),
                "duplicate trackPair trackThickness value; one chassis-level legacy value retained",
            )
            duplicate_pair.remove(duplicate)

    for parent in node.iter():
        if parent.tag == "traces":
            params = parent.find("tracesParams")
            if params is not None:
                legacy_trace_fields = {"bufferPrefs", "textureSet", "size", "lodDist"}
                for child in list(params):
                    if child.tag in legacy_trace_fields and parent.find(child.tag) is None:
                        parent.append(deepcopy(child))
                        stats["aliases"][f"traces/tracesParams/{child.tag} -> traces/{child.tag}"] += 1
                    elif child.tag not in legacy_trace_fields:
                        _record_removed(stats, child, ("root", "chassis", "*", "traces", "tracesParams"),
                                        "modern tracesParams field has no legacy equivalent")
                parent.remove(params)
                stats["removed_paths"]["traces/tracesParams"] += 1
                stats["removed_path_reasons"]["traces/tracesParams|legacy fields flattened"] += 1
        if parent.tag in {"wheel", "group"}:
            geometry = parent.find("geometry")
            if geometry is not None:
                radius = geometry.find("radius")
                if radius is not None and parent.find("radius") is None:
                    parent.append(deepcopy(radius))
                    stats["aliases"][f"{parent.tag}/geometry/radius -> {parent.tag}/radius"] += 1
                parent.remove(geometry)
                stats["removed_paths"][f"{parent.tag}/geometry"] += 1
                stats["removed_path_reasons"][f"{parent.tag}/geometry|geometry wrapper flattened"] += 1


def _rename_legacy_aliases(root: ET.Element, schema: LegacySchema,
                            kind: str, stats: dict) -> None:
    aliases = {
        "leftTrack0Health": "leftTrackHealth",
        "rightTrack0Health": "rightTrackHealth",
    }

    def walk(parent: ET.Element, parent_path: PathKey):
        for child in list(parent):
            original = child.tag
            target = aliases.get(original)
            if target:
                target_path = _norm_path(parent_path, target, kind)
                if target_path in schema.paths.get(kind, set()):
                    child.tag = target
                    stats["aliases"][f"{original} -> {target}"] += 1
            effective = child.tag
            child_path = _norm_path(parent_path, effective, kind)
            walk(child, child_path)
    # Include the root element in the context path.  Without this, alias
    # detection checks e.g. ("extras", "leftTrackHealth") instead of the
    # schema path ("root", "extras", "leftTrackHealth").
    root_path = _norm_path((), root.tag, kind)
    walk(root, root_path)


def _is_float_tuple(value: str, expected_count: int) -> bool:
    """Return True when value contains exactly N finite numeric scalars."""
    parts = value.split()
    if len(parts) != expected_count:
        return False
    try:
        return all(math.isfinite(float(part)) for part in parts)
    except (TypeError, ValueError):
        return False


def _restore_required_root_camouflage_tiling(
    root: ET.Element, source_path: str, schema: LegacySchema, kind: str, stats: dict
) -> None:
    """Ensure the mandatory legacy root camouflage tiling tuple exists."""
    required_path = ("root", "camouflage", "tiling")
    if kind != "vehicle" or required_path not in schema.paths.get(kind, set()):
        return
    camouflage = root.find("./camouflage")
    if camouflage is None:
        camouflage = ET.SubElement(root, "camouflage")
    tiling = camouflage.find("./tiling")
    current = (tiling.text or "").strip() if tiling is not None else ""
    if tiling is not None and _is_float_tuple(current, expected_count=4):
        return
    if tiling is None:
        tiling = ET.SubElement(camouflage, "tiling")
    tiling.text = "1 1 0 0"
    stats["restored_required_fields"]["camouflage/tiling <- embedded legacy default 1 1 0 0"] += 1

def _is_track_pair_wrapper(parent_tag: str, child_tag: str) -> bool:
    # The legacy client reads trackThickness and node fields directly from trackNodes.
    return child_tag == "trackPair" and parent_tag in {"tracks", "splineDesc", "trackNodes"}


def _filter_tag_text(node: ET.Element, current_path: PathKey,
                     kind: str, vehicle_id: Optional[str],
                     new_vehicle_tags: Set[str],
                     schema: LegacySchema, stats: dict) -> Optional[str]:
    allowed = schema.tag_values.get(kind, {}).get(current_path, set())
    result_text, tag_stats = transform_tag_values(
        node.text, allowed, kind=kind, path="/".join(current_path),
        new_vehicle_tags=new_vehicle_tags,
    )
    stats["tag_value_aliases"].update(tag_stats["tag_value_aliases"])
    stats["removed_tag_values"].update(tag_stats["removed_tag_values"])
    return result_text

def _filter_node(node: ET.Element, parent_path: PathKey, kind: str,
                 schema: LegacySchema, stats: dict,
                 vehicle_id: Optional[str] = None,
                 new_vehicle_tags: Optional[Set[str]] = None,
                 component_record: Optional[ET.Element] = None) -> Optional[ET.Element]:
    tag = node.tag
    current_path = _norm_path(parent_path, tag, kind)
    if kind == "vehicle" and parent_path and parent_path[-1] == "guns":
        component_record = node
    if kind.startswith("components/"):
        is_record = (
            (_component_kind_is_shells(kind) and parent_path == ("root",))
            or (not _component_kind_is_shells(kind) and parent_path == ("root", "*")
                and tag.casefold() not in {"shared", "ids"})
        )
        if is_record:
            component_record = node
    if kind == "list" and parent_path == ("root",):
        vehicle_id = tag
        new_vehicle_tags = set((node.findtext("tags") or "").split())
    if new_vehicle_tags is None:
        new_vehicle_tags = set()
    paths = schema.paths.get(kind, set())
    if current_path not in paths:
        reason = (
            "tag absent from old schema" if tag not in schema.tags.get(kind, set())
            else "tag exists elsewhere but not at this legacy path"
        )
        _record_removed(stats, node, parent_path, reason)
        return None

    component_text: Optional[str] = None
    vehicle_module_text: Optional[str] = None
    is_component_text_leaf = (
        kind.startswith("components/")
        and not list(node)
        and node.text is not None
        and bool(node.text.strip())
    )
    is_vehicle_text_leaf = (
        kind == "vehicle"
        and not list(node)
        and node.text is not None
        and bool(node.text.strip())
    )
    if is_vehicle_text_leaf and tag == "tags":
        vehicle_module_text = _filter_tag_text(node, current_path, kind,
                                               vehicle_id, new_vehicle_tags, schema, stats)
    elif is_component_text_leaf:
        component_text = _component_value_for_path(
            node, current_path, kind, schema, component_record, None, stats
        )
        # An empty legacy <tags/> element is still required by several old
        # component readers. Keep the node with empty text when every modern
        # tag token was unsupported instead of deleting the required field.
        if component_text is None and tag == "tags":
            component_text = ""
        elif component_text is None:
            return None
    elif is_vehicle_text_leaf:
        vehicle_module_text = _map_vehicle_module_value(
            node, current_path, node.text or "", schema, component_record, stats
        )
        if vehicle_module_text is None:
            return None

    out = ET.Element(tag, _legacy_attributes(node, current_path, kind, schema, stats))
    if is_component_text_leaf:
        out.text = component_text
    elif is_vehicle_text_leaf and (vehicle_module_text is not None or tag == "tags"):
        out.text = vehicle_module_text or ""
    elif tag == "tags":
        out.text = _filter_tag_text(node, current_path, kind,
                                    vehicle_id, new_vehicle_tags, schema, stats)
    else:
        out.text = node.text
    out.tail = node.tail

    for child in list(node):
        if _is_track_pair_wrapper(tag, child.tag):
            stats["aliases"][f"{tag}/trackPair -> {tag} (flatten)"] += 1
            for nested in list(child):
                if nested.tag == "trackPairIdx":
                    _record_removed(stats, nested, current_path + ("trackPair",),
                                    "track pair index has no legacy field")
                    continue
                kept = _filter_node(nested, current_path, kind, schema, stats,
                                    vehicle_id, new_vehicle_tags, component_record)
                if kept is not None:
                    out.append(kept)
            for attr in child.attrib:
                stats["removed_attributes"][attr] += 1
                stats["removed_attribute_paths"][
                    f"{'/'.join(current_path + ('trackPair',))}/@{attr}"
                ] += 1
            continue

        if child.tag == "customizationSlots":
            converted = _convert_customization_slots(child, current_path,
                                                     schema, kind, stats)
            if converted is not None:
                out.append(converted)
            continue

        if child.tag in {"tracesParams", "geometry"}:
            # Handled by the parent-level wrapper pass; any wrapper left here
            # has no legacy-compatible payload.
            _record_removed(stats, child, current_path,
                            "new wrapper has no legacy element; compatible child was flattened")
            continue

        kept = _filter_node(child, current_path, kind, schema, stats,
                            vehicle_id, new_vehicle_tags, component_record)
        if kept is not None:
            out.append(kept)
    return out


def _component_local_name(tag: object) -> str:
    value = str(tag)
    if value.startswith("{") and "}" in value:
        value = value.rsplit("}", 1)[1]
    return value.rsplit(":", 1)[-1].casefold()


_COMPONENT_CONTAINER_CATEGORIES = {
    "engines": "engines",
    "guns": "guns",
    "radios": "radios",
    "fueltanks": "fueltanks",
    "suspensions": "suspensions",
    "shells": "shells",
    "shelllist": "shells",
    "ammo": "shells",
    "ammunition": "shells",
    "shots": "shells",
}


def _vehicle_component_container_category(tag: object) -> Optional[str]:
    name = _component_local_name(tag)
    if name == "chassis":
        return "chassis"
    if name.startswith("turrets") and name[7:].isdigit():
        return "turrets"
    return _COMPONENT_CONTAINER_CATEGORIES.get(name)


def _has_component_definition(node: ET.Element) -> bool:
    metadata = {"id", "userstring", "tags"}
    return any(
        _component_local_name(child.tag) not in metadata
        for child in list(node)
    )


def _overlay_component_values(base: ET.Element, override: ET.Element) -> None:
    """Overlay local XML values on a complete component definition."""
    for name, value in override.attrib.items():
        base.set(name, value)

    override_text = (override.text or "").strip()
    if override_text and override_text.casefold() != "shared" and not list(override):
        base.text = override.text

    occurrences: dict[str, int] = defaultdict(int)
    for child in list(override):
        key = _component_local_name(child.tag)
        matches = [
            item for item in list(base)
            if _component_local_name(item.tag) == key
        ]
        occurrence = occurrences[key]
        occurrences[key] += 1
        if occurrence < len(matches):
            _overlay_component_values(matches[occurrence], child)
        else:
            base.append(deepcopy(child))


def _flatten_self_named_component_wrapper(
    component: ET.Element, location: str, stats: dict
) -> ET.Element:
    """Collapse same-name wrappers around any installable component record.

    Source XML dumps can contain a component nested inside another element
    carrying the component's own name. The legacy client interprets that
    child as another installable component rather than as a wrapper. Resolve
    the structure from the XML payload itself, preserving definition fields,
    attributes, local overrides and marker text.
    """
    while True:
        component_name = _component_local_name(component.tag)
        nested_nodes = [
            child for child in list(component)
            if _component_local_name(child.tag) == component_name
        ]
        if not nested_nodes:
            return component
        if len(nested_nodes) != 1:
            raise ValueError(
                f"{location}/{component_name}: ambiguous nested self-named "
                "component wrappers; refusing to discard component data"
            )

        nested = nested_nodes[0]
        outer = deepcopy(component)
        outer_nested = next(
            child for child in list(outer)
            if _component_local_name(child.tag) == component_name
        )
        outer.remove(outer_nested)

        if _has_component_definition(nested):
            flattened = deepcopy(nested)
            flattened.tag = component.tag
            _overlay_component_values(flattened, outer)
        else:
            flattened = outer
            _overlay_component_values(flattened, nested)

        if not _has_component_definition(flattened):
            has_shared_marker = any(
                (value or "").strip().casefold() == "shared"
                for value in (component.text, nested.text)
            )
            if not has_shared_marker:
                raise ValueError(
                    f"{location}/{component_name}: nested component wrapper "
                    "contains no complete definition or resolvable shared marker"
                )
            flattened.text = "shared"

        flattened.tail = component.tail
        stats["aliases"][
            f"{location}/{component_name}: nested component wrapper flattened"
        ] += 1
        component = flattened


def _normalize_vehicle_component_wrappers(root: ET.Element, stats: dict) -> None:
    """Normalize self-named wrappers in every recognized vehicle component slot."""
    while True:
        changed = False
        # Work bottom-up so normalized nested component containers survive
        # when an enclosing component definition is copied and overlaid.
        for container in reversed(list(root.iter())):
            category = _vehicle_component_container_category(container.tag)
            if category is None:
                continue
            container_name = _component_local_name(container.tag)
            for index, current in enumerate(list(container)):
                location = f"{container_name}/{_component_local_name(current.tag)}"
                flattened = _flatten_self_named_component_wrapper(
                    current, location, stats
                )
                if flattened is current:
                    continue
                container.remove(current)
                container.insert(index, flattened)
                changed = True
        if not changed:
            return


def _restore_inline_id_only_components(root: ET.Element, nation: str,
                                       component_definition_index: Optional[dict],
                                       stats: dict) -> None:
    """Expand new-client shared chassis/turret refs into legacy inline definitions.

    WoT 0.9.22 registers these modules by numeric ID only. Their complete
    definitions must be present in the vehicle XML; writing only the modern
    'shared' marker makes the legacy client reject the component at startup.
    """
    component_definition_index = component_definition_index or {}
    _normalize_vehicle_component_wrappers(root, stats)

    for section in list(root):
        category = _vehicle_component_container_category(section.tag)
        if category not in {"chassis", "turrets"}:
            continue
        section_name = _component_local_name(section.tag)

        for index, current in enumerate(list(section)):
            record = _lookup_component_definition(
                component_definition_index, nation, category, current.tag
            )
            shared_reference = (current.text or "").strip().casefold() == "shared"
            if record is None:
                if shared_reference:
                    raise ValueError(
                        f"{section_name}/{current.tag}: unresolved shared {category} reference; "
                        "0.9.22 requires the complete definition inline in vehicle XML"
                    )
                continue

            source = record.get("node")
            if not isinstance(source, ET.Element):
                if shared_reference:
                    raise ValueError(
                        f"{section_name}/{current.tag}: shared {category} record has no "
                        "complete source definition for 0.9.22"
                    )
                continue
            if shared_reference and not _has_component_definition(source):
                raise ValueError(
                    f"{section_name}/{current.tag}: shared {category} source record "
                    "contains no full inline definition for 0.9.22"
                )

            expanded = deepcopy(source)
            expanded.tag = current.tag
            _overlay_component_values(expanded, current)
            location = f"{section_name}/{_component_local_name(current.tag)}"
            expanded = _flatten_self_named_component_wrapper(
                expanded, location, stats
            )
            expanded.tail = current.tail
            section.remove(current)
            section.insert(index, expanded)
            stats["aliases"][
                f"{section_name}/{current.tag}: shared reference -> inline definition"
            ] += 1

    # A resolved catalogue record can itself contain a wrapper. Normalize
    # once more after expansion so every emitted component follows one rule.
    _normalize_vehicle_component_wrappers(root, stats)


def transform_vehicle_xml(xml_data: bytes, schema: LegacySchema,
                           source_path: str = "",
                           component_weight_index: Optional[dict] = None,
                           component_definition_index: Optional[dict] = None) -> TransformResult:
    """Convert one new-format vehicle XML document into legacy-compatible XML."""
    kind = _kind_from_relative_path(source_path)
    if kind is None:
        raise ValueError(f"Not a supported vehicle definition XML path: {source_path}")
    if kind not in schema.paths:
        raise ValueError(f"No matching legacy schema for {kind}: {source_path}")

    stats = _make_stats()
    root = _parse_xml(xml_data)

    for child in list(root):
        if child.tag in {"xmlref", "xmlref_marker"}:
            _record_removed(stats, child, ("root",), "dump-only XML reference marker")
            root.remove(child)

    normalized_source = source_path.replace("\\", "/")
    source_parts = PurePosixPath(normalized_source).parts
    vehicle_id = PurePosixPath(normalized_source).stem
    nation = None
    try:
        vehicles_index = [i for i, part in enumerate(source_parts) if part.casefold() == "vehicles"][-1]
        if vehicles_index + 1 < len(source_parts) - 1:
            nation = source_parts[vehicles_index + 1].casefold()
    except (ValueError, IndexError):
        nation = None
    if kind == "vehicle":
        _restore_inline_id_only_components(root, nation or "", component_definition_index, stats)
        _restore_required_root_camouflage_tiling(root, source_path, schema, kind, stats)
        _flatten_modern_wrappers(root, (), stats)
        _restore_chassis_legacy_fields(
            root, vehicle_id, schema, stats,
            component_weight_index=component_weight_index,
            nation=nation,
        )
        _restore_root_legacy_fields(root, vehicle_id, schema, stats)
        _restore_legacy_emblem_default(root, vehicle_id, nation, schema, stats)
        _restore_legacy_ground_physics(root, vehicle_id, schema, stats)
    elif kind.startswith("components/"):
        _restore_component_required_fields(root, kind, schema, stats, nation or "common")
    _convert_opt_devs(root, schema, kind, stats, vehicle_id=vehicle_id)
    _rename_legacy_aliases(root, schema, kind, stats)
    converted = _filter_node(
        root, (), kind, schema, stats,
        vehicle_id=vehicle_id if kind == "vehicle" else None,
    )
    if converted is None:
        raise ValueError(f"Root element rejected by legacy schema: {source_path}")
    if kind == "vehicle":
        _restore_missing_universal_paths(converted, schema, vehicle_id, stats)

    payload = ET.tostring(converted, encoding="utf-8", xml_declaration=True)
    frozen_stats = {
        key: dict(value) if isinstance(value, Counter) else value
        for key, value in stats.items()
    }
    return TransformResult(payload, frozen_stats)


def validate_legacy_xml(xml_data: bytes, schema: LegacySchema, source_path: str) -> dict:
    """Validate that every output element path/attribute is known to old XML."""
    kind = _kind_from_relative_path(source_path)
    if kind is None or kind not in schema.paths:
        return {"valid": False, "error": "no legacy schema kind"}
    try:
        root = _parse_xml(xml_data)
    except ET.ParseError as exc:
        return {"valid": False, "error": f"parse error: {exc}"}

    bad_paths = Counter()
    bad_attrs = Counter()
    bad_tag_values = Counter()
    bad_vehicle_tag_values = Counter()
    bad_component_values = Counter()
    bad_required_fields = Counter()

    if kind == "vehicle":
        mandatory_static = {
            "camouflage/tiling": ("./camouflage/tiling", 4),
            "invisibility/camouflageNetBonus": ("./invisibility/camouflageNetBonus", 1),
        }
        for label, (xpath, number_count) in mandatory_static.items():
            if ("root", *label.split("/")) in schema.required_vehicle_paths:
                value_node = root.find(xpath)
                value = (value_node.text or "").strip() if value_node is not None else ""
                if not _is_float_tuple(value, expected_count=number_count):
                    bad_required_fields[label] += 1
        for label, xpath in (
            ("effects/damagedStateGroup", "./effects/damagedStateGroup"),
            ("hull/emblemSlots", "./hull/emblemSlots"),
            ("hull/hangarShadowTexture", "./hull/hangarShadowTexture"),
        ):
            if ("root", *label.split("/")) in schema.required_vehicle_paths and root.find(xpath) is None:
                bad_required_fields[label] += 1
        # Legacy readers resolve these values per physical chassis/turret.
        for ci, chassis in enumerate(root.findall("./chassis/*")):
            for name in ("maxLoad", "maxHealth", "maxRegenHealth", "repairCost"):
                if chassis.find(name) is None:
                    bad_required_fields[f"chassis[{chassis.tag}]/{name}"] += 1
            for name in ("leftTrack", "rightTrack"):
                if chassis.find(f"armor/{name}") is None:
                    bad_required_fields[f"chassis[{chassis.tag}]/armor/{name}"] += 1
            for name in ("lodDist", "leftMaterial", "rightMaterial", "textureScale"):
                if chassis.find(f"tracks/{name}") is None:
                    bad_required_fields[f"chassis[{chassis.tag}]/tracks/{name}"] += 1
            for name in ("bufferPrefs", "textureSet", "size"):
                if chassis.find(f"traces/{name}") is None:
                    bad_required_fields[f"chassis[{chassis.tag}]/traces/{name}"] += 1
            track_thickness = chassis.find("trackThickness")
            try:
                thickness_value = float(track_thickness.text.strip()) if track_thickness is not None and track_thickness.text else math.nan
            except (TypeError, ValueError):
                thickness_value = math.nan
            if not math.isfinite(thickness_value):
                bad_required_fields[f"chassis[{chassis.tag}]/trackThickness"] += 1
            for wheel in list(chassis.findall("./wheels/wheel")):
                if wheel.find("radius") is None:
                    bad_required_fields[f"chassis[{chassis.tag}]/wheels/wheel/radius"] += 1
        for turret in root.findall("./turrets0/*"):
            for name in ("emblemSlots", "showEmblemsOnGun", "physicsShape"):
                if turret.find(name) is None:
                    bad_required_fields[f"turrets0[{turret.tag}]/{name}"] += 1
            for gun in turret.findall("./guns/*"):
                for xpath in ("armor/gun", "pitchLimits/minPitch", "pitchLimits/maxPitch"):
                    if gun.find(xpath) is None:
                        bad_required_fields[f"turrets0[{turret.tag}]/guns[{gun.tag}]/{xpath}"] += 1
        for physics_node in root.findall("./physics/detailed/chassis/*"):
            for surface in ("ground", "sand", "wood", "snow", "stone", "metal"):
                if physics_node.find(f"grounds/{surface}/medium/rollingFriction") is None:
                    bad_required_fields[f"physics/{physics_node.tag}/grounds/{surface}/medium/rollingFriction"] += 1

        actual_normalized_paths = {path for path, _node in _walk_paths(root, kind)}
        for required_path in schema.required_vehicle_paths:
            if required_path not in actual_normalized_paths:
                bad_required_fields[f"missing universal path: {'/'.join(required_path)}"] += 1

    if kind == "list":
        for entry in list(root):
            if entry.tag in {"xmlref", "xmlref_marker"}:
                continue
            for field_name in schema.required_list_entry_fields:
                if entry.find(field_name) is None:
                    bad_required_fields[f"{entry.tag}/{field_name}"] += 1

    if kind.startswith("components/") and not _component_kind_is_ids_only(kind):
        required_paths = schema.component_required_paths.get(kind, set())
        base = ("root", "*") if _component_kind_is_shells(kind) else ("root", "*", "*")
        records = _component_records_from_root(root, kind)
        for record in records:
            for required_path in required_paths:
                if required_path[:len(base)] != base:
                    continue
                suffix = required_path[len(base):]
                if suffix and not _component_path_present(record, suffix):
                    bad_required_fields[f"{record.tag}/{'/'.join(suffix)}"] += 1

    for path, node in _walk_paths(root, kind):
        if path not in schema.paths.get(kind, set()):
            bad_paths["/".join(path)] += 1
        allowed = schema.attributes.get(kind, {}).get(path, set())
        for attr in node.attrib:
            if attr not in allowed:
                bad_attrs[f"{'/'.join(path)}/@{attr}"] += 1
        if node.tag == "tags":
            allowed_values = schema.tag_values.get(kind, {}).get(path, set())
            for token in (node.text or "").split():
                if token not in allowed_values:
                    bad_tag_values[f"{'/'.join(path)}|{token}"] += 1
        if kind == "vehicle" and not list(node):
            value = (node.text or "").strip()
            leaf = path[-1] if path else node.tag
            is_vehicle_enum = (
                leaf in {"mud", "lodDist", "wwsoundPC", "wwsoundNPC"}
                or (leaf in {"notInShop", "rotationIsAroundCenter", "animateEmblemSlots"}
                    and value.casefold() in {"true", "false"})
            )
            if is_vehicle_enum and value:
                allowed_values = schema.vehicle_text_values.get(path, Counter())
                if value not in allowed_values and not (
                    leaf in {"notInShop", "rotationIsAroundCenter", "animateEmblemSlots"}
                    and value.casefold() in {"true", "false"}
                ):
                    bad_component_values[f"{'/'.join(path)}|{value}"] += 1
            component_path = _vehicle_component_enum_path(path)
            if component_path is not None:
                component_leaf = component_path[-1]
                is_gun_enum = (
                    component_leaf in _COMPONENT_ENUM_PATHS
                    or (len(component_path) >= 2 and component_path[-2:] == ("recoil", "recoilEffect"))
                )
                if is_gun_enum and value:
                    allowed_values = schema.component_text_values.get("components/guns.xml", {}).get(component_path, set())
                    bool_flag = component_leaf in {"notInShop", "isTracer"}
                    if value not in allowed_values and not (bool_flag and value.casefold() in {"true", "false"}):
                        bad_component_values[f"{'/'.join(path)}|{value}"] += 1
        if kind.startswith("components/") and not list(node):
            leaf = node.tag
            is_recoil_enum = len(path) >= 2 and path[-2:] == ("recoil", "recoilEffect")
            if leaf in _COMPONENT_ENUM_PATHS or is_recoil_enum:
                value = (node.text or "").strip()
                if value:
                    allowed_values = schema.component_text_values.get(kind, {}).get(path, set())
                    # Boolean false is legal for these flags even if the old
                    # corpus happens to contain only true instances.
                    bool_flag = leaf in {"notInShop", "isTracer", "hasStun"}
                    if value not in allowed_values and not (bool_flag and value.casefold() in {"true", "false"}):
                        bad_component_values[f"{'/'.join(path)}|{value}"] += 1


    return {
        "valid": not bad_paths and not bad_attrs and not bad_tag_values and not bad_vehicle_tag_values and not bad_component_values and not bad_required_fields,
        "bad_paths": dict(bad_paths),
        "bad_attributes": dict(bad_attrs),
        "bad_tag_values": dict(bad_tag_values),
        "bad_vehicle_tag_values": dict(bad_vehicle_tag_values),
        "bad_component_values": dict(bad_component_values),
        "bad_required_fields": dict(bad_required_fields),
    }



def transform_component_definition(node: ET.Element, category: str, nation: str,
                                    schema: LegacySchema) -> ET.Element:
    """Convert one module definition to the old 0.9.22 component schema.

    Shared catalogues wrap records in <root><shared><NAME>...</NAME></shared>;
    shells are direct root records. Chassis/turret catalogues in 0.9.22 store
    only numeric name registrations, so their full data stays in vehicle XML.
    """
    kind = _component_kind_for_category(category, schema)
    if kind is None:
        raise ValueError(f"No legacy component schema for category {category!r}")

    if _component_kind_is_ids_only(kind):
        result = ET.Element(node.tag)
        id_node = node.find("id")
        if id_node is not None and (id_node.text or "").strip():
            ET.SubElement(result, "id").text = id_node.text.strip()
        return result

    wrapper = ET.Element("root")
    if _component_kind_is_shells(kind):
        wrapper.append(deepcopy(node))
    else:
        shared = ET.SubElement(wrapper, "shared")
        shared.append(deepcopy(node))

    filename = kind.rsplit("/", 1)[-1]
    source_path = (
        f"scripts.pkg/scripts/item_defs/vehicles/{nation}/components/{filename}"
    )
    source_payload = ET.tostring(wrapper, encoding="utf-8", xml_declaration=True)

    # Component fragments inside Converted/VehicleRes are already converted.
    # Packaging may encounter them again; preserve an already-valid legacy
    # definition instead of applying the new-to-legacy filter a second time.
    # New shared guns also need the legacy armor subsection even when every
    # other field already matches the old XML schema.
    already_legacy_valid = validate_legacy_xml(source_payload, schema, source_path).get("valid")
    missing_gun_armor = kind.casefold() == "components/guns.xml" and node.find("armor/gun") is None
    if already_legacy_valid and not missing_gun_armor:
        return deepcopy(node)

    transformed = transform_vehicle_xml(source_payload, schema, source_path)
    validation = validate_legacy_xml(transformed.xml_bytes, schema, source_path)
    if not validation.get("valid"):
        raise ValueError(
            f"legacy validation failed for {category}/{node.tag}: "
            f"{validation.get('bad_required_fields', {})}; "
            f"paths={validation.get('bad_paths', {})}; "
            f"tag_values={validation.get('bad_tag_values', {})}; "
            f"component_values={validation.get('bad_component_values', {})}"
        )
    converted_root = _parse_xml(transformed.xml_bytes)
    if _component_kind_is_shells(kind):
        converted = next((child for child in list(converted_root) if child.tag == node.tag), None)
    else:
        shared = converted_root.find("shared")
        converted = next((child for child in list(shared or []) if child.tag == node.tag), None)
    if converted is None:
        raise ValueError(f"component record {node.tag!r} was removed by legacy conversion")
    return deepcopy(converted)


def clean_parts(name: str) -> tuple[str, ...]:
    """Normalize an archive member path without changing its components."""
    return tuple(part for part in name.replace("\\", "/").split("/") if part not in ("", "."))


VEHICLE_ID_RE = re.compile(r"^[A-Za-z]{1,4}\d{1,5}(?:[_-][A-Za-z0-9][A-Za-z0-9_-]*)?$")
GLOBAL_NON_VEHICLE_DIRS = {
    "maps", "map", "shared", "shared_textures", "3dst_shared_textures",
    "tracks", "inscriptions", "insignia", "environment", "gui", "interface",
    "scripts", "components", "list", "observer", "common",
}


def canonical_vehicle_id(value: str) -> Optional[str]:
    candidate = value.strip().strip("\ufeff")
    if not VEHICLE_ID_RE.fullmatch(candidate):
        return None
    if candidate.casefold() in GLOBAL_NON_VEHICLE_DIRS:
        return None
    return candidate



def vehicle_config_path_parts(member_name: str) -> Optional[tuple[str, PurePosixPath]]:
    """Recognize scripts/item_defs/vehicles/<nation>/<vehicle_id>.xml."""
    parts = clean_parts(member_name)
    lowered = tuple(part.casefold() for part in parts)
    for index in range(len(parts) - 4):
        if lowered[index:index + 3] != ("scripts", "item_defs", "vehicles"):
            continue
        nation = parts[index + 3]
        filename = parts[index + 4]
        rel = PurePosixPath(*parts[index:index + 5])
        if PurePosixPath(filename).suffix.casefold() != ".xml":
            continue
        model_id = canonical_vehicle_id(PurePosixPath(filename).stem)
        if model_id is None:
            continue
        return model_id, rel
    return None


def attach_vehicle_config_xml(groups: dict[str, dict], packages: list[Path], requested_ids: Optional[list[str]] = None) -> None:
    """Attach the standalone tank configuration XML to each matching vehicle.

    Vehicle config is stored outside the model resource tree, in
    scripts/item_defs/vehicles/<nation>/<ID>.xml. Preserve the package path and
    filename; only BigWorld Packed XML bytes are unpacked to readable XML.
    """
    groups_by_id: dict[str, list[dict]] = defaultdict(list)
    for group in groups.values():
        groups_by_id[group["model_id"].casefold()].append(group)
        group["config_candidates"] = {}
        group["config_resources"] = {}

    requested_low = {item.casefold() for item in (requested_ids or [])}
    if not groups_by_id and not requested_low:
        return

    for package in packages:
        try:
            with zipfile.ZipFile(package, "r") as archive:
                for info in archive.infolist():
                    if info.is_dir() or PurePosixPath(info.filename).suffix.casefold() != ".xml":
                        continue
                    match = vehicle_config_path_parts(info.filename)
                    if not match:
                        continue
                    model_id, rel = match
                    matching_groups = groups_by_id.get(model_id.casefold(), [])
                    if not matching_groups and model_id.casefold() in requested_low:
                        nation = rel.parts[-2]
                        config_only_group = {
                            "model_id": model_id,
                            "raw_root": PurePosixPath("vehicles", nation, model_id),
                            "resources": {},
                            "sources": [],
                            "config_candidates": {},
                            "config_resources": {},
                            "config_only": True,
                        }
                        groups["/".join(config_only_group["raw_root"].parts).casefold()] = config_only_group
                        groups_by_id[model_id.casefold()].append(config_only_group)
                        matching_groups = [config_only_group]

                    for group in matching_groups:
                        key = rel.as_posix().casefold()
                        if key in group["config_candidates"]:
                            continue
                        try:
                            payload = archive.read(info)
                        except (OSError, RuntimeError, zipfile.BadZipFile) as exc:
                            print(f"[WARN] Не удалось прочитать конфиг {package.name}::{info.filename}: {exc}", file=sys.stderr)
                            continue
                        group["config_candidates"][key] = (
                            rel, payload, f"{package.name}::{info.filename}"
                        )
                        if package.name not in group["sources"]:
                            group["sources"].append(package.name)
        except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
            print(f"[WARN] Не удалось просканировать конфиги {package}: {exc}", file=sys.stderr)

    # Prefer the config nation directory matching the vehicle resource root.
    # If only one candidate exists, accept it even when the asset/config nation
    # naming differs between client branches. Ambiguous alternatives are logged.
    for group in groups.values():
        candidates = list(group.get("config_candidates", {}).values())
        raw_parts = tuple(part.casefold() for part in group["raw_root"].parts)
        asset_nation = raw_parts[-2] if len(raw_parts) >= 2 else ""
        matching = [item for item in candidates if len(item[0].parts) >= 4
                    and item[0].parts[-2].casefold() == asset_nation]
        chosen_pool = matching if matching else candidates
        if chosen_pool:
            chosen_pool.sort(key=lambda item: (item[0].as_posix().casefold(), item[2].casefold()))
            rel, payload, source = chosen_pool[0]
            group["config_resources"] = {rel.as_posix().casefold(): (rel, payload, source)}
            group["config_ambiguous_candidates"] = [x[0].as_posix() for x in candidates if x[0] != rel]
        else:
            group["config_ambiguous_candidates"] = []


def write_vehicle_config_xml(group: dict, output_dir: Path, report: dict, legacy_schema) -> None:
    """Unpack, convert and validate the vehicle description XML as legacy XML."""
    config_resources = group.get("config_resources", {})
    report["config_xml_files"] = []
    report["config_xml_candidates"] = [
        rel.as_posix() for rel, _payload, _source in group.get("config_candidates", {}).values()
    ]
    report["config_only_vehicle"] = bool(group.get("config_only"))
    if group.get("config_only"):
        report.setdefault("warnings", []).append({
            "warning": "only the vehicle XML config was found; no new model-resource tree exists in the selected packages"
        })
    if not config_resources:
        report.setdefault("warnings", []).append({
            "warning": "vehicle config XML scripts/item_defs/vehicles/<nation>/<ID>.xml was not found in the selected packages"
        })
        return

    for rel, payload, source_name in config_resources.values():
        try:
            readable_payload, representation = unpack_xml_with_namespace_recovery(payload)
            schema_path = "scripts.pkg/" + rel.as_posix()
            transformed = transform_vehicle_xml(
                readable_payload, legacy_schema, schema_path,
                component_weight_index=group.get("component_weight_index", {}),
                component_definition_index=group.get("component_definition_index"),
            )
            validation = validate_legacy_xml(transformed.xml_bytes, legacy_schema, schema_path)
            if not validation.get("valid"):
                raise ValueError(f"legacy XML validation failed: {validation}")

            destination = output_dir.joinpath(*rel.parts)
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(transformed.xml_bytes)
            record = {
                "resource": rel.as_posix(),
                "source": source_name,
                "representation": representation,
                "source_bytes": len(payload),
                "unpacked_bytes": len(readable_payload),
                "output_bytes": len(transformed.xml_bytes),
                "legacy_transform_stats": transformed.stats,
                "legacy_validation": validation,
            }
            report["config_xml_files"].append(record)
            report.setdefault("converted", []).append({
                "resource": rel.as_posix(),
                "kind": "new_vehicle_xml_to_legacy",
                "source": source_name,
            })
        except Exception as exc:
            report.setdefault("omitted", []).append({
                "resource": rel.as_posix(),
                "reason": f"vehicle config XML conversion failed: {type(exc).__name__}: {exc}",
            })
            report.setdefault("errors", []).append({
                "resource": rel.as_posix(),
                "source": source_name,
                "error": f"vehicle config XML conversion failed: {type(exc).__name__}: {exc}",
            })
    if group.get("config_ambiguous_candidates"):
        report.setdefault("warnings", []).append({
            "warning": "multiple vehicle config XML candidates were found; selected one candidate",
            "selected": next(iter(report["config_xml_files"]), {}).get("resource"),
            "other_candidates": group["config_ambiguous_candidates"],
        })


def vehicle_list_path_parts(member_name: str) -> Optional[tuple[str, PurePosixPath]]:
    """Recognize scripts/item_defs/vehicles/<nation>/list.xml in a package."""
    parts = clean_parts(member_name)
    lowered = tuple(part.casefold() for part in parts)
    for index in range(max(0, len(parts) - 4)):
        if lowered[index:index + 3] != ("scripts", "item_defs", "vehicles"):
            continue
        nation = parts[index + 3]
        filename = parts[index + 4]
        if filename.casefold() != "list.xml":
            continue
        return nation, PurePosixPath(*parts[index:index + 5])
    return None


def _group_nation(group: dict) -> str:
    """Return the nation inferred from the model resource/config path."""
    configs = group.get("config_resources", {})
    for rel, _payload, _source in configs.values():
        if len(rel.parts) >= 2:
            return rel.parts[-2]
    parts = tuple(group.get("raw_root", PurePosixPath()).parts)
    if len(parts) >= 3 and parts[-3].casefold() == "vehicles":
        return parts[-2]
    if len(parts) >= 2:
        return parts[-2]
    return ""


def _xml_local_name(tag: object) -> str:
    """Return the local part of an ElementTree QName or a literal prefixed name."""
    value = str(tag)
    if value.startswith("{") and "}" in value:
        return value.rsplit("}", 1)[1]
    return value.rsplit(":", 1)[-1]


def _strip_recovered_list_namespaces(element: ET.Element) -> None:
    """Drop only synthetic namespace bindings from a recovered list fragment.

    An undeclared prefix has no source namespace URI to preserve. Once its local
    name has been identified, emit the legacy DataSection tag/attribute without
    that invalid prefix so the standalone fragment remains valid XML and can be
    merged into the national list.
    """
    marker = "{urn:bigworld:recovered-namespace:"
    if isinstance(element.tag, str) and element.tag.startswith(marker) and "}" in element.tag:
        element.tag = element.tag.rsplit("}", 1)[1]
    new_attrib = {}
    for key, value in element.attrib.items():
        if isinstance(key, str) and key.startswith(marker) and "}" in key:
            key = key.rsplit("}", 1)[1]
        new_attrib[key] = value
    element.attrib.clear()
    element.attrib.update(new_attrib)
    for child in list(element):
        _strip_recovered_list_namespaces(child)


def parse_xml_with_namespace_recovery(payload: bytes) -> tuple[ET.Element, list[str]]:
    """Parse XML and recover undeclared prefixes found in some WoT list.xml files.

    Several shipped list.xml resources contain prefixed element/attribute names
    without declaring their namespace on the document root. Expat reports these
    as ``unbound prefix`` and ElementTree rejects the entire national list. We
    retain each prefix and its lexical QName by injecting a deterministic
    namespace declaration on the root. Existing declarations are reused; a
    synthetic URI is used only when the source has no binding anywhere.
    """
    first_error_text = ""
    try:
        return ET.fromstring(payload), []
    except ET.ParseError as exc:
        first_error_text = str(exc)
        if "unbound prefix" not in first_error_text.casefold():
            raise

    # list.xml is UTF-8 in the client packages; tolerate a BOM. For UTF-16
    # plain XML, decode according to its BOM before applying the repair.
    if payload.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = payload.decode("utf-16")
        encoding = "utf-16"
    else:
        text = payload.decode("utf-8-sig")
        encoding = "utf-8"

    text = re.sub(r"(<\s*/?)xmlns:(?=[A-Za-z_])", r"\1_bw_xmlns:", text)
    markup_tokens = re.findall(r"<(?!!|\?)[^>]+>", text)
    used_prefixes: set[str] = set()
    declared_values: dict[str, str] = {}
    for token in markup_tokens:
        for match in re.finditer(r"\bxmlns:([A-Za-z_][\w.-]*)\s*=\s*(['\"])(.*?)\2", token, re.DOTALL):
            declared_values.setdefault(match.group(1), match.group(3))
        element_match = re.match(r"<\s*/?\s*([A-Za-z_][\w.-]*):[A-Za-z_][\w.-]*", token)
        if element_match:
            used_prefixes.add(element_match.group(1))
        for match in re.finditer(r"\s+([A-Za-z_][\w.-]*):[A-Za-z_][\w.-]*\s*=", token):
            used_prefixes.add(match.group(1))

    used_prefixes.difference_update({"xml", "xmlns"})
    if not used_prefixes:
        raise ET.ParseError(first_error_text)

    # Locate the document element's opening tag (skip declaration/comments/DTD).
    root_match = re.search(r"<(?![!?/])([A-Za-z_][\w:.-]*)(?=[\s/>])", text)
    if not root_match:
        raise ET.ParseError(first_error_text)
    insert_at = root_match.end()
    root_open_end = text.find(">", insert_at)
    root_open_text = text[insert_at:root_open_end if root_open_end >= 0 else insert_at]
    root_declared = set(re.findall(r"xmlns:([A-Za-z_][\w.-]*)\s*=", root_open_text))
    declarations = []
    recovered = []
    for prefix in sorted(used_prefixes):
        uri = declared_values.get(prefix)
        if not uri:
            uri = f"urn:bigworld:recovered-namespace:{prefix}"
            recovered.append("xmlns" if prefix == "_bw_xmlns" else prefix)
        try:
            ET.register_namespace(prefix, uri)
        except ValueError:
            # ElementTree reserves ns0/ns1/... for generated prefixes. The
            # declaration is still valid and the serializer can emit its own
            # generated prefix for this namespace URI.
            pass
        if prefix in root_declared:
            continue
        # Escape URI as an XML attribute value.
        escaped_uri = (uri.replace("&", "&amp;").replace('"', "&quot;")
                       .replace("<", "&lt;").replace(">", "&gt;"))
        declarations.append(f' xmlns:{prefix}="{escaped_uri}"')

    repaired = text[:insert_at] + "".join(declarations) + text[insert_at:]
    try:
        return ET.fromstring(repaired.encode(encoding)), recovered
    except ET.ParseError as repaired_error:
        raise ET.ParseError(
            f"XML namespace recovery failed ({repaired_error}); original error: {first_error_text}"
        ) from repaired_error


def parse_xml_document(payload: bytes) -> ET.Element:
    """Parse readable XML and recover undeclared BigWorld prefixes."""
    root, recovered = parse_xml_with_namespace_recovery(payload)
    if recovered:
        _strip_recovered_list_namespaces(root)
    return root


def unpack_xml_with_namespace_recovery(payload: bytes) -> tuple[bytes, str]:
    """Unpack BigWorld XML; also accept readable dumps with undeclared prefixes."""
    if len(payload) >= 4 and struct.unpack_from("<I", payload, 0)[0] == BIGWORLD_PACKED_MAGIC:
        return unpack_xml_bytes(payload)
    try:
        return unpack_xml_bytes(payload)
    except Exception as exc:
        if "unbound prefix" not in str(exc).casefold():
            raise
        root, recovered = parse_xml_with_namespace_recovery(payload)
        if recovered:
            _strip_recovered_list_namespaces(root)
        ET.indent(root, space="  ")
        import io
        stream = io.BytesIO()
        ET.ElementTree(root).write(
            stream, encoding="utf-8", xml_declaration=True,
            short_empty_elements=True,
        )
        return stream.getvalue(), "plain-xml-prefix-recovery"


def _extract_list_localization_refs(entry_xml: bytes) -> list[dict]:
    """Extract gettext domain/msgid references from the visible list fields."""
    try:
        root, _recovered = parse_xml_with_namespace_recovery(entry_xml)
    except (ET.ParseError, UnicodeError):
        return []
    fields = {"userstring", "description", "shortuserstring"}
    pattern = re.compile(r"#([A-Za-z0-9_.-]+):([^\s<]+)")
    result = []
    for node in root.iter():
        local_name = _xml_local_name(node.tag)
        if local_name.casefold() not in fields:
            continue
        text_value = (node.text or "").strip()
        for match in pattern.finditer(text_value):
            result.append({
                "field": local_name,
                "reference": match.group(0),
                "domain": match.group(1),
                "msgid": match.group(2),
            })
    return result


def attach_vehicle_list_entries(
    groups: dict[str, dict], packages: list[Path], requested_ids: list[str]
) -> None:
    """Extract only selected vehicle nodes from national list.xml resources."""
    requested = {item.casefold(): item for item in requested_ids}
    if not requested:
        return

    matches: dict[str, list[dict]] = defaultdict(list)
    for package in packages:
        try:
            with zipfile.ZipFile(package, "r") as archive:
                for info in archive.infolist():
                    if info.is_dir():
                        continue
                    path_match = vehicle_list_path_parts(info.filename)
                    if not path_match:
                        continue
                    nation, list_rel = path_match
                    try:
                        packed_payload = archive.read(info)
                        # National list.xml can be ordinary XML with undeclared
                        # prefixes. Do not send plain XML through the strict
                        # validator before the recovery parser gets a chance.
                        if (len(packed_payload) >= 4
                                and struct.unpack_from("<I", packed_payload, 0)[0] == BIGWORLD_PACKED_MAGIC):
                            readable_payload, representation = unpack_xml_bytes(packed_payload)
                        else:
                            readable_payload = packed_payload
                            representation = "plain-xml-prefix-recovery"
                        list_root, recovered_prefixes = parse_xml_with_namespace_recovery(readable_payload)
                    except Exception as exc:
                        print(
                            f"[WARN] Не удалось прочитать {package.name}::{info.filename}: "
                            f"{type(exc).__name__}: {exc}", file=sys.stderr
                        )
                        continue

                    for node in list_root.iter():
                        if not isinstance(node.tag, str):
                            continue
                        model_id = requested.get(_xml_local_name(node.tag).casefold())
                        if not model_id:
                            continue
                        # Keep the actual vehicle entry only, not descendants whose
                        # tag might coincidentally equal another vehicle ID.
                        entry_copy = ET.Element(node.tag, dict(node.attrib))
                        entry_copy.text = node.text
                        for child in list(node):
                            entry_copy.append(deepcopy(child))
                        if recovered_prefixes:
                            _strip_recovered_list_namespaces(entry_copy)
                        ET.indent(entry_copy, space="  ")
                        import io
                        stream = io.BytesIO()
                        ET.ElementTree(entry_copy).write(
                            stream, encoding="utf-8", xml_declaration=True,
                            short_empty_elements=True,
                        )
                        matches[model_id.casefold()].append({
                            "model_id": model_id,
                            "nation": nation,
                            "source_list": list_rel.as_posix(),
                            "source": f"{package.name}::{info.filename}",
                            "representation": representation,
                            "recovered_unbound_prefixes": recovered_prefixes,
                            "entry_xml": stream.getvalue(),
                        })
        except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
            print(f"[WARN] Не удалось просканировать list.xml в {package}: {exc}", file=sys.stderr)

    groups_by_id: dict[str, list[dict]] = defaultdict(list)
    for group in groups.values():
        group.setdefault("list_entry", None)
        groups_by_id[group["model_id"].casefold()].append(group)

    for id_key, candidates in matches.items():
        model_id = requested[id_key]
        existing = groups_by_id.get(id_key, [])
        if not existing:
            # The selected ID may have list/config metadata but no model tree.
            candidates.sort(key=lambda item: (item["nation"].casefold(), item["source"].casefold()))
            chosen = candidates[0]
            nation = chosen["nation"]
            raw_root = PurePosixPath("vehicles", nation, model_id)
            group = {
                "model_id": model_id,
                "raw_root": raw_root,
                "resources": {},
                "sources": [],
                "config_candidates": {},
                "config_resources": {},
                "metadata_only": True,
            }
            groups[raw_root.as_posix().casefold()] = group
            existing = [group]
            groups_by_id[id_key].append(group)

        for group in existing:
            preferred_nation = _group_nation(group).casefold()
            same_nation = [item for item in candidates if item["nation"].casefold() == preferred_nation]
            candidate_pool = same_nation if same_nation else candidates
            candidate_pool = sorted(
                candidate_pool,
                key=lambda item: (item["nation"].casefold(), item["source"].casefold()),
            )
            chosen = candidate_pool[0]
            output_rel = PurePosixPath(
                "scripts", "item_defs", "vehicles", chosen["nation"],
                f"{model_id}.list.xml",
            )
            group["list_entry"] = {
                **chosen,
                "output_resource": output_rel.as_posix(),
            }
            group.setdefault("sources", [])
            source_package = chosen["source"].split("::", 1)[0]
            if source_package not in group["sources"]:
                group["sources"].append(source_package)


def _read_gnu_mo_catalog(payload: bytes) -> dict[str, str]:
    """Read a GNU gettext .mo catalog into msgid -> msgstr mappings."""
    if len(payload) < 28:
        raise ValueError("GNU MO file is shorter than its 7-word header")
    magic_le = struct.unpack_from("<I", payload, 0)[0]
    if magic_le == 0x950412DE:
        endian = "<"
    elif magic_le == 0xDE120495:
        endian = ">"
    else:
        raise ValueError("Unsupported localization catalog: invalid GNU MO magic")

    _magic, revision, count, original_offset, translation_offset, _hash_size, _hash_offset = struct.unpack_from(
        endian + "7I", payload, 0
    )
    if revision >> 16 not in (0, 1):
        raise ValueError(f"Unsupported GNU MO revision: {revision}")
    if count > 2_000_000:
        raise ValueError(f"Unreasonable GNU MO message count: {count}")
    if original_offset + count * 8 > len(payload) or translation_offset + count * 8 > len(payload):
        raise ValueError("GNU MO string tables extend beyond file")

    def read_string(table_offset: int, index: int) -> bytes:
        length, offset = struct.unpack_from(endian + "2I", payload, table_offset + index * 8)
        if offset + length > len(payload):
            raise ValueError("GNU MO string extends beyond file")
        return payload[offset:offset + length]

    catalog: dict[str, str] = {}
    for index in range(count):
        original = read_string(original_offset, index)
        translated = read_string(translation_offset, index)
        # Plural entries use NUL-separated forms. The vehicle list fields use
        # singular keys, so retain the first translation form if present.
        original = original.split(b"\0", 1)[0]
        translated = translated.split(b"\0", 1)[0]
        if not original:
            continue  # GNU gettext metadata/header entry.
        msgid = original.decode("utf-8", errors="replace")
        msgstr = translated.decode("utf-8", errors="replace")
        catalog[msgid] = msgstr
    return catalog


def _register_component_weight(index: dict, category: str, identifier: str,
                               value: float, nation: Optional[str] = None) -> None:
    normalized_category = _component_category_key(category)
    normalized_id = str(identifier).strip().casefold()
    if not normalized_id:
        return
    # Current index layout is nation-scoped. Retain the legacy flat-map behavior
    # for direct helper calls and older integrations.
    if "__by_nation__" in index:
        nation_key = (nation or "common").casefold()
        bucket = index["__by_nation__"].setdefault(nation_key, {}).setdefault(normalized_category, {})
    else:
        bucket = index.setdefault(normalized_category, {})
    # Same IDs are reused by different nations, but within one nation/catalog
    # duplicate package variants should retain the larger mass.
    bucket[normalized_id] = max(float(value), float(bucket.get(normalized_id, 0.0)))


def build_component_weight_index(packages: list[Path]) -> dict[str, dict]:
    """Read component weights fresh from each nation's current component XML.

    No vehicle table is embedded in the code. Numeric module IDs are not global
    across nations, so this index preserves the nation namespace when reading
    scripts/item_defs/vehicles/<nation>/components/*.xml.
    """
    index: dict[str, dict] = {"__by_nation__": {}, "__global__": {}}
    for package in packages:
        try:
            with zipfile.ZipFile(package, "r") as archive:
                for info in archive.infolist():
                    if info.is_dir() or PurePosixPath(info.filename).suffix.casefold() != ".xml":
                        continue
                    parts = clean_parts(info.filename)
                    lowered = [part.casefold() for part in parts]
                    if "components" not in lowered:
                        continue
                    component_dir = max(i for i, part in enumerate(lowered) if part == "components")
                    # Only component catalogs, not arbitrary XML below a component subtree.
                    if component_dir + 1 >= len(parts):
                        continue
                    relative_after_dir = parts[component_dir + 1:]
                    if len(relative_after_dir) != 1:
                        continue
                    category = PurePosixPath(relative_after_dir[0]).stem
                    nation = None
                    vehicles_positions = [i for i, part in enumerate(lowered[:component_dir]) if part == "vehicles"]
                    if vehicles_positions:
                        nation_index = vehicles_positions[-1] + 1
                        if nation_index < component_dir:
                            nation = parts[nation_index].casefold()
                    if nation in {None, "common"}:
                        nation = "common"
                    try:
                        payload = archive.read(info)
                        readable, _representation = unpack_xml_with_namespace_recovery(payload)
                        root = _parse_xml(readable)
                    except Exception:
                        continue
                    for node in root.iter():
                        if node is root:
                            continue
                        weight_node = node.find("weight")
                        if weight_node is None or weight_node.text is None:
                            continue
                        weight = _safe_float(weight_node.text.strip(), -1.0)
                        if weight < 0:
                            continue
                        identifiers = {node.tag}
                        for value in (
                            node.attrib.get("id"), node.attrib.get("name"),
                            node.findtext("id"), node.findtext("name"),
                            node.findtext("userString"),
                        ):
                            if value and value.strip():
                                identifiers.add(value.strip())
                        for identifier in identifiers:
                            _register_component_weight(index, category, identifier, weight, nation=nation)
        except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
            print(f"[WARN] Не удалось просканировать веса компонентов {package}: {exc}", file=sys.stderr)
    return index



# Component definitions are exported separately from vehicle XML so that a
# user can merge them manually into the corresponding legacy components/*.xml
# catalog. The directories intentionally mirror the legacy catalog names.
_COMPONENT_ROOT_SECTIONS = {
    "chassis": "chassis",
    "engines": "engines",
    "radios": "radios",
    "fueltanks": "fueltanks",
    "suspensions": "suspensions",
}
_COMPONENT_CATALOG_ALIASES = {
    "fueltanks": ("fueltanks", "fuel_tanks", "fueltank", "fuels"),
    "turrets": ("turrets", "turret"),
    "guns": ("guns", "gun"),
    "shells": ("shells", "shell"),
}


def _component_catalog_member_identity(member_name: str):
    parts = clean_parts(member_name)
    lowered = tuple(part.casefold() for part in parts)
    for i in range(len(parts) - 5):
        if lowered[i:i + 3] != ("scripts", "item_defs", "vehicles"):
            continue
        nation = parts[i + 3].casefold()
        if parts[i + 4].casefold() != "components":
            continue
        if i + 5 != len(parts) - 1:
            continue
        filename = parts[i + 5]
        if PurePosixPath(filename).suffix.casefold() != ".xml":
            continue
        category = PurePosixPath(filename).stem.casefold()
        return nation, category, filename
    return None


def _component_candidate_score(node: ET.Element) -> tuple[int, int, int]:
    """Prefer actual module records over nested helper nodes with the same tag."""
    has_weight = 1 if node.find("weight") is not None else 0
    has_identity_fields = 1 if any(
        node.find(name) is not None
        for name in ("userString", "tags", "level", "price", "caliber", "kind", "damage", "piercing")
    ) else 0
    try:
        serialized_size = len(ET.tostring(node, encoding="utf-8"))
    except Exception:
        serialized_size = 0
    return has_weight * 100 + has_identity_fields * 20, len(list(node)), serialized_size


def _is_component_definition_candidate(node: ET.Element) -> bool:
    """Avoid indexing every nested XML node; keep definition-shaped entries only."""
    return node.find("weight") is not None or any(
        node.find(name) is not None
        for name in ("userString", "tags", "level", "price", "caliber", "kind", "damage", "piercing")
    )


def build_component_definition_index(packages: list[Path]) -> dict:
    """Index current-client module definitions from components/*.xml.

    This is generated from the installed new client at runtime; it is not a
    hard-coded table of vehicle IDs or components. Nation is part of the key
    because module identifiers may be reused by different nations.
    """
    index = {"__by_nation__": {}, "__catalog_count__": 0, "__definition_count__": 0}
    for package in packages:
        try:
            with zipfile.ZipFile(package, "r") as archive:
                for info in archive.infolist():
                    if info.is_dir() or PurePosixPath(info.filename).suffix.casefold() != ".xml":
                        continue
                    identity = _component_catalog_member_identity(info.filename)
                    if identity is None:
                        continue
                    nation, category, filename = identity
                    try:
                        payload = archive.read(info)
                        readable, _representation = unpack_xml_with_namespace_recovery(payload)
                        root = _parse_xml(readable)
                    except Exception as exc:
                        print(
                            f"[COMPONENT WARN] cannot parse {package.name}::{info.filename}: {exc}",
                            file=sys.stderr,
                        )
                        continue

                    index["__catalog_count__"] += 1
                    bucket = index["__by_nation__"].setdefault(nation, {}).setdefault(category, {})
                    for node in root.iter():
                        if node is root or not _is_component_definition_candidate(node):
                            continue
                        candidate_ids = {node.tag}
                        for value in (
                            node.attrib.get("id"), node.attrib.get("name"),
                            node.findtext("id"), node.findtext("name"),
                        ):
                            if value and value.strip():
                                candidate_ids.add(value.strip())
                        score = _component_candidate_score(node)
                        record = {
                            "node": deepcopy(node),
                            "source_category": category,
                            "source_filename": filename,
                            "source_member": info.filename,
                            "source_package": package.name,
                            "score": score,
                        }
                        for candidate_id in candidate_ids:
                            key = candidate_id.casefold()
                            previous = bucket.get(key)
                            if previous is None or score > previous["score"]:
                                bucket[key] = record
        except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
            print(f"[COMPONENT WARN] package scan failed for {package}: {exc}", file=sys.stderr)
    index["__definition_count__"] = sum(
        len(items)
        for nation_data in index["__by_nation__"].values()
        for items in nation_data.values()
    )
    return index


def _component_refs_from_vehicle_config(root: ET.Element) -> dict[str, dict[str, ET.Element]]:
    """Return module references by catalog type, preserving inline fallback nodes."""
    refs: dict[str, dict[str, ET.Element]] = defaultdict(dict)

    def add(category: str, node: ET.Element):
        refs[category.casefold()].setdefault(node.tag.casefold(), node)

    for section_name, category in _COMPONENT_ROOT_SECTIONS.items():
        # Preserve the actual XML section spelling (fuelTanks -> fueltanks).
        section = root.find(section_name)
        if section is None and category == "fueltanks":
            section = root.find("fuelTanks")
        if section is not None:
            for node in list(section):
                add(category, node)

    for section_name in ("turrets0", "turrets1", "turrets2", "turrets3"):
        section = root.find(section_name)
        if section is None:
            continue
        for turret in list(section):
            add("turrets", turret)
            for gun in turret.findall("./guns/*"):
                add("guns", gun)

    return refs


def _lookup_component_definition(index: dict, nation: str, category: str,
                                 component_id: str) -> Optional[dict]:
    by_nation = index.get("__by_nation__", {})
    normalized_category = _component_category_key(category)
    candidates = _COMPONENT_CATALOG_ALIASES.get(normalized_category, (normalized_category,))
    for nation_key in (nation.casefold(), "common"):
        nation_data = by_nation.get(nation_key, {})
        for category_key in candidates:
            record = nation_data.get(category_key, {}).get(component_id.casefold())
            if record is not None:
                return record
    # Some clients place shared module records in a catalog whose filename is
    # a legacy alias. Accept a cross-file match only when it is unambiguous.
    matches = []
    for category_data in by_nation.get(nation.casefold(), {}).values():
        record = category_data.get(component_id.casefold())
        if record is not None:
            matches.append(record)
    if len(matches) == 1:
        return matches[0]
    return None


def _shell_references_from_gun(gun: ET.Element) -> set[str]:
    """Best-effort extraction of shell IDs used by one gun component."""
    result: set[str] = set()
    container_names = {"shells", "shelllist", "ammo", "ammunition", "shots"}
    structural_names = {"shell", "shot", "item", "entry", "ammo", "ammunition"}

    def add_value(value: Optional[str]):
        if not value:
            return
        value = value.strip()
        if not value or value.casefold() in {"shared", "none", "null"}:
            return
        if len(value) > 160 or any(ch.isspace() for ch in value):
            return
        if re.fullmatch(r"[-+]?\d+(?:\.\d+)?", value):
            return
        result.add(value)

    for node in gun.iter():
        tag = node.tag.casefold()
        if tag in {"shell", "shellid", "shellname"}:
            add_value(node.text)
            add_value(node.attrib.get("id"))
            add_value(node.attrib.get("name"))
        if tag in container_names:
            for child in list(node):
                child_tag = child.tag.casefold()
                add_value(child.attrib.get("id"))
                add_value(child.attrib.get("name"))
                if child_tag in structural_names:
                    for nested in child.iter():
                        if nested is child:
                            continue
                        if nested.tag.casefold() in {"shell", "shellid", "shellname"}:
                            add_value(nested.text)
                            add_value(nested.attrib.get("id"))
                            add_value(nested.attrib.get("name"))
                else:
                    # In <shells><AP>shared</AP></shells> the child tag itself
                    # is the referenced shell ID. Do not treat generic <shot>
                    # or <item> wrappers as IDs.
                    if child_tag not in container_names and child_tag not in structural_names:
                        add_value(child.tag)
                        add_value(child.text if not list(child) else None)
    return result


def _raise_on_unresolved_combat_components(model_id: str, unresolved: list[str]) -> None:
    """Never emit a vehicle whose shared turret/gun references cannot be resolved."""
    critical = sorted(
        {
            item for item in unresolved
            if item.split(":", 1)[0].casefold() in {"guns", "turrets"}
        },
        key=str.casefold,
    )
    if critical:
        raise ValueError(
            f"{model_id}: cannot build a complete 0.9.22 vehicle catalogue; "
            "missing shared combat component definitions: " + ", ".join(critical)
        )


def write_vehicle_component_fragments(group: dict, component_index: dict,
                                       output_dir: Path,
                                       legacy_schema: LegacySchema) -> list[dict]:
    """Export only this vehicle's referenced module records into _<category>.

    Each output file is a small <root> document containing component records
    that can be manually merged into the matching legacy components catalog.
    New component records are filtered against that catalog's legacy schema.
    """
    config_resources = group.get("config_resources", {})
    if not config_resources:
        return []

    written: list[dict] = []
    model_id = group.get("model_id", "vehicle")
    for rel, payload, _source_name in config_resources.values():
        readable, _representation = unpack_xml_with_namespace_recovery(payload)
        vehicle_root = _parse_xml(readable)
        nation = rel.parts[-2].casefold() if len(rel.parts) >= 2 else "common"
        refs = _component_refs_from_vehicle_config(vehicle_root)
        resolved: dict[str, dict[str, ET.Element]] = {}
        unresolved: list[str] = []

        for category, category_refs in refs.items():
            for component_key, inline_node in category_refs.items():
                record = _lookup_component_definition(component_index, nation, category, component_key)
                if record is not None:
                    resolved.setdefault(category, {})[component_key] = deepcopy(record["node"])
                elif list(inline_node) and (inline_node.text or "").strip().casefold() != "shared":
                    # Some client branches inline a full component definition
                    # in the vehicle XML. Use it only when it has real fields.
                    resolved.setdefault(category, {})[component_key] = deepcopy(inline_node)
                    component_kind = _component_kind_for_category(category, legacy_schema)
                    if component_kind and _component_kind_is_ids_only(component_kind):
                        print(
                            f"[COMPONENT INLINE] {model_id}: {category}:{inline_node.tag} "
                            "is intentionally kept in vehicle XML; the legacy component "
                            "catalog stores IDs only"
                        )
                    else:
                        print(
                            f"[COMPONENT WARN] {model_id}: {category}:{inline_node.tag} "
                            "not found in component catalog; using inline vehicle definition",
                            file=sys.stderr,
                        )
                else:
                    unresolved.append(f"{category}:{inline_node.tag}")

        # Shell modules are referenced by the gun definitions rather than by a
        # top-level vehicle section. Resolve them after the gun catalog entries.
        for gun in resolved.get("guns", {}).values():
            for shell_id in sorted(_shell_references_from_gun(gun), key=str.casefold):
                record = _lookup_component_definition(component_index, nation, "shells", shell_id)
                if record is not None:
                    resolved.setdefault("shells", {})[shell_id.casefold()] = deepcopy(record["node"])
                else:
                    unresolved.append(f"shells:{shell_id}")

        for category, definitions in sorted(resolved.items()):
            if not definitions:
                continue
            wrapper = ET.Element("root")
            transformed_nodes: list[ET.Element] = []
            validation = {"valid": True, "bad_required_fields": {}, "bad_paths": {}, "bad_tag_values": {}}
            transform_stats: dict[str, dict] = {}
            failures: list[str] = []
            for component_key, source_node in sorted(definitions.items(), key=lambda item: item[0].casefold()):
                try:
                    converted_node = transform_component_definition(
                        source_node, category, nation, legacy_schema
                    )
                    transformed_nodes.append(converted_node)
                except Exception as exc:
                    failures.append(f"{component_key}: {type(exc).__name__}: {exc}")
                    validation["valid"] = False
            for converted_node in transformed_nodes:
                wrapper.append(converted_node)

            output_dir_name = "_" + category.casefold()
            relative_path = PurePosixPath(output_dir_name, f"{model_id}.xml")
            destination = output_dir.joinpath(*relative_path.parts)
            destination.parent.mkdir(parents=True, exist_ok=True)
            output_bytes = ET.tostring(wrapper, encoding="utf-8", xml_declaration=True)
            destination.write_bytes(output_bytes)
            written.append({
                "resource": relative_path.as_posix(),
                "category": category,
                "components": sorted(node.tag for node in transformed_nodes),
                "component_count": len(transformed_nodes),
                "legacy_validation": validation,
                "legacy_transform_stats": transform_stats,
                "errors": failures,
            })
            status = "legacy-valid" if validation.get("valid") and len(transformed_nodes) == len(definitions) else "needs-review"
            print(
                f"[COMPONENT XML] {relative_path.as_posix()} "
                f"({len(transformed_nodes)}/{len(definitions)} definitions; {status})"
            )
            for failure in failures:
                print(f"[COMPONENT ERROR] {model_id}/{category}: {failure}", file=sys.stderr)

        if unresolved:
            missing_items = sorted(set(unresolved), key=str.casefold)
            group.setdefault("component_resolution_errors", []).extend(
                f"{model_id}: no definition found for {missing}" for missing in missing_items
            )
            for missing in missing_items:
                print(f"[COMPONENT MISSING] {model_id}: no definition found for {missing}", file=sys.stderr)
            # Missing engine/radio metadata can be reviewed independently, but
            # unresolved guns/turrets leave the vehicle without combat data.
            # Fail this vehicle instead of writing a seemingly successful,
            # incomplete res_mods package.
            _raise_on_unresolved_combat_components(model_id, missing_items)
    return written

def _vehicle_mo_output_path(member_name: str, model_id: str) -> PurePosixPath:
    """Return the 0.9.22-compatible gettext location (language-neutral)."""
    # The source catalog in the new client can live at text/ru/lc_messages,
    # but the supplied legacy client expects per-vehicle catalogs at
    # res_mods/<version>/text/lc_messages/<VehicleID>.mo.
    return PurePosixPath("text", "lc_messages", f"{model_id}.mo")


def build_localization_catalog_index(
    packages: list[Path], groups: dict[str, dict],
    extracted_res_root: Optional[Path] = None,
) -> dict[str, tuple[Path, str, int]]:
    """Find referenced GNU MO catalogs in unpacked res/ first, then in *.pkg.

    Current clients commonly ship localized catalogs as unpacked files such as
    res/text/ru/lc_messages/ussr_vehicles.mo; package-only lookup misses them.
    A direct-file record is represented by (file_path, "", size).
    """
    wanted_domains: set[str] = set()
    for group in groups.values():
        entry = group.get("list_entry")
        if entry:
            wanted_domains.update(
                ref["domain"].casefold()
                for ref in _extract_list_localization_refs(entry["entry_xml"])
            )
    if not wanted_domains:
        return {}

    selected: dict[str, tuple[Path, str, int]] = {}

    # Prefer the Russian unpacked catalog explicitly. If several languages
    # are installed, lexical path order must not accidentally pick English or
    # another locale instead of the requested res/text/ru/lc_messages source.
    if extracted_res_root is not None and Path(extracted_res_root).is_dir():
        root = Path(extracted_res_root)
        direct_candidates: dict[str, list[tuple[int, int, Path]]] = defaultdict(list)
        for mo_path in root.rglob("*.mo"):
            parts = [part.casefold() for part in mo_path.relative_to(root).parts]
            if "text" not in parts or "lc_messages" not in parts:
                continue
            domain = mo_path.stem.casefold()
            if domain not in wanted_domains:
                continue
            lc_index = parts.index("lc_messages")
            locale = parts[lc_index - 1] if lc_index >= 2 and parts[lc_index - 2] == "text" else ""
            priority = 0 if locale == "ru" else (1 if not locale else 2)
            direct_candidates[domain].append((priority, -int(mo_path.stat().st_size), mo_path))
        for domain, records in direct_candidates.items():
            records.sort(key=lambda item: (item[0], item[1], item[2].as_posix().casefold()))
            if records:
                mo_path = records[0][2]
                selected[domain] = (mo_path, "", int(mo_path.stat().st_size))

    candidates: dict[str, list[tuple[Path, str, int]]] = defaultdict(list)
    for package in packages:
        try:
            with zipfile.ZipFile(package, "r") as archive:
                for info in archive.infolist():
                    if info.is_dir() or PurePosixPath(info.filename).suffix.casefold() != ".mo":
                        continue
                    parts = [part.casefold() for part in clean_parts(info.filename)]
                    if "lc_messages" not in parts or "text" not in parts:
                        continue
                    lc_index = parts.index("lc_messages")
                    text_index = max((i for i, part in enumerate(parts[:lc_index]) if part == "text"), default=-1)
                    if text_index < 0 or lc_index - text_index not in (1, 2):
                        continue
                    domain = PurePosixPath(info.filename).stem.casefold()
                    if domain in wanted_domains and domain not in selected:
                        candidates[domain].append((package, info.filename, int(info.file_size)))
        except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
            print(f"[WARN] Не удалось проиндексировать локализацию {package}: {exc}", file=sys.stderr)

    for domain, records in candidates.items():
        # Prefer the largest full catalog rather than a tiny stale/partial copy.
        records.sort(key=lambda item: (-item[2], item[0].as_posix().casefold(), item[1].casefold()))
        if records:
            selected[domain] = records[0]
    return selected


def _write_gnu_mo_catalog(messages: dict[str, str]) -> bytes:
    """Build a compact little-endian GNU gettext MO catalog."""
    header = (
        "Content-Type: text/plain; charset=UTF-8\n"
        "Content-Transfer-Encoding: 8bit\n"
        "Plural-Forms: nplurals=2; plural=(n != 1);\n"
    )
    pairs = [("", header)] + sorted(
        ((str(msgid), str(msgstr)) for msgid, msgstr in messages.items() if msgid),
        key=lambda item: item[0].encode('utf-8'),
    )
    count = len(pairs)
    originals = [msgid.encode('utf-8') for msgid, _ in pairs]
    translations = [msgstr.encode('utf-8') for _, msgstr in pairs]

    header_size = 7 * 4
    original_table = header_size
    translation_table = original_table + count * 8
    string_data = translation_table + count * 8

    original_descriptors = bytearray()
    translation_descriptors = bytearray()
    original_blob = bytearray()
    translation_blob = bytearray()

    cursor = string_data
    for value in originals:
        original_descriptors += struct.pack('<2I', len(value), cursor + len(original_blob))
        original_blob += value + b'\0'
    cursor += len(original_blob)
    for value in translations:
        translation_descriptors += struct.pack('<2I', len(value), cursor + len(translation_blob))
        translation_blob += value + b'\0'

    header_bytes = struct.pack(
        '<7I', 0x950412DE, 0, count, original_table,
        translation_table, 0, 0,
    )
    return bytes(
        header_bytes + original_descriptors + translation_descriptors
        + original_blob + translation_blob
    )


def _rewrite_list_vehicle_domain(entry_xml: bytes, model_id: str) -> tuple[bytes, list[dict]]:
    """Replace domains referenced by the vehicle entry with its private domain."""
    original_refs = _extract_list_localization_refs(entry_xml)
    domains = sorted({item['domain'] for item in original_refs}, key=str.casefold)
    rewritten = entry_xml
    for domain in domains:
        pattern = rb'#' + re.escape(domain.encode('utf-8')) + rb':'
        rewritten = re.sub(
            pattern,
            ('#' + model_id + ':').encode('utf-8'),
            rewritten,
            flags=re.IGNORECASE,
        )
    return rewritten, original_refs


def write_vehicle_list_and_localization(
    group: dict,
    output_dir: Path,
    report: dict,
    legacy_schema,
    localization_index: dict[str, tuple[Path, str, int]],
    localization_cache: dict[str, dict[str, str]],
    written_localization_domains: set[str],
) -> None:
    """Write a remapped per-vehicle list fragment and a per-vehicle MO catalog.

    The nation gettext domain (e.g. ``ussr_vehicles``) is replaced in the list
    block with the vehicle ID. A new ``<vehicle_id>.mo`` contains only strings
    referenced by that block, preserving their translations.
    """
    entry = group.get('list_entry')
    report['list_xml_entry'] = None
    report['vehicle_mo_catalog'] = None
    if not entry:
        report.setdefault('warnings', []).append({
            'warning': 'matching vehicle node was not found in scripts/item_defs/vehicles/<nation>/list.xml'
        })
        return

    model_id = group['model_id']
    rewritten_entry_xml, original_refs = _rewrite_list_vehicle_domain(entry['entry_xml'], model_id)
    # The source fragment is one vehicle node. Re-wrap it into the original
    # list root so the legacy list schema and per-vehicle tag rules are applied.
    entry_root = ET.fromstring(rewritten_entry_xml)
    list_root = ET.Element('root')
    list_root.append(entry_root)
    wrapped_list_xml = ET.tostring(list_root, encoding='utf-8', xml_declaration=True)
    source_list_path = 'scripts.pkg/scripts/item_defs/vehicles/' + entry['nation'] + '/list.xml'
    transformed_list = transform_vehicle_xml(wrapped_list_xml, legacy_schema, source_list_path)
    validation = validate_legacy_xml(transformed_list.xml_bytes, legacy_schema, source_list_path)
    if not validation.get('valid'):
        raise ValueError(f"legacy vehicle list validation failed for {model_id}: {validation}")

    list_rel = PurePosixPath('_lists', f'{model_id}.xml')
    list_destination = output_dir.joinpath(*list_rel.parts)
    list_destination.parent.mkdir(parents=True, exist_ok=True)
    list_destination.write_bytes(transformed_list.xml_bytes)
    report['list_xml_entry'] = {
        'resource': list_rel.as_posix(),
        'legacy_transform_stats': transformed_list.stats,
        'legacy_validation': validation,
        'source_list': entry['source_list'],
        'source': entry['source'],
        'representation': entry['representation'],
        'rewritten_domains': sorted({x['domain'] for x in original_refs}, key=str.casefold),
        'replacement_domain': model_id,
        'recovered_unbound_prefixes': entry.get('recovered_unbound_prefixes', []),
    }

    if not original_refs:
        report.setdefault('warnings', []).append({
            'warning': 'vehicle list block contains no gettext references in userString/description/shortUserString'
        })
        return

    messages: dict[str, str] = {}
    missing_keys: list[dict] = []
    loaded_domains: dict[str, dict] = {}
    for ref in original_refs:
        domain = ref['domain'].casefold()
        catalog = localization_cache.get(domain)
        source_name = None
        if catalog is None:
            source_record = localization_index.get(domain)
            if source_record:
                package, member, _size = source_record
                try:
                    if member:
                        with zipfile.ZipFile(package, 'r') as archive:
                            payload = archive.read(member)
                        source_name = f'{package.name}::{member}'
                    else:
                        payload = package.read_bytes()
                        source_name = str(package)
                    catalog = _read_gnu_mo_catalog(payload)
                    localization_cache[domain] = catalog
                    loaded_domains[domain] = {
                        'source_domain': domain,
                        'source': source_name,
                        'messages_in_source_catalog': len(catalog),
                    }
                except Exception as exc:
                    report.setdefault('warnings', []).append({
                        'warning': f'could not read source MO catalog {domain}.mo: {type(exc).__name__}: {exc}'
                    })
                    catalog = None
            else:
                catalog = None

        if catalog is not None and domain not in loaded_domains:
            source_record = localization_index.get(domain)
            if source_record:
                package, member, _size = source_record
                loaded_domains[domain] = {
                    'source_domain': domain,
                    'source': f'{package.name}::{member}' if member else str(package),
                    'messages_in_source_catalog': len(catalog),
                }

        msgid = ref['msgid']
        if catalog is not None and msgid in catalog:
            translated = catalog[msgid]
            messages[msgid] = translated
            if translated == '':
                missing_keys.append({
                    'domain': ref['domain'], 'msgid': msgid,
                    'reason': 'source translation is empty',
                })
        else:
            messages[msgid] = ''
            missing_keys.append({
                'domain': ref['domain'], 'msgid': msgid,
                'reason': 'source catalog or message key was not found',
            })

    source_mo_member = next((
        localization_index[ref['domain'].casefold()][1]
        or localization_index[ref['domain'].casefold()][0].as_posix()
        for ref in original_refs if ref['domain'].casefold() in localization_index
    ), 'text/lc_messages')
    mo_rel = _vehicle_mo_output_path(source_mo_member, model_id)
    mo_destination = output_dir.joinpath(*mo_rel.parts)
    mo_destination.parent.mkdir(parents=True, exist_ok=True)
    mo_destination.write_bytes(_write_gnu_mo_catalog(messages))
    written_localization_domains.add(model_id.casefold())
    report['vehicle_mo_catalog'] = {
        'resource': mo_rel.as_posix(),
        'gettext_domain': model_id,
        'messages_written': len(messages),
        'translated_messages': sum(1 for value in messages.values() if value),
        'missing_messages': missing_keys,
        'source_catalogs': list(loaded_domains.values()),
        'format': 'GNU gettext MO (per-vehicle subset)',
    }
    if missing_keys:
        report.setdefault('warnings', []).append({
            'warning': 'one or more list localization keys have no translation in the source vehicle catalog',
            'details': missing_keys,
        })


