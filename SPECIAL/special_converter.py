# -*- coding: utf-8 -*-
"""Convert and install SPECIAL vehicle resources for World of Tanks 0.9.22.0.1.

The conversion stage writes isolated per-vehicle bundles under SPECIAL/res_mods.
The command-line entry point then replaces the active SPECIAL overlay and installs
the generated bundles into the client's versioned res_mods catalogues.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import logging
import math
import re
import shutil
import struct
import subprocess
import zipfile
import xml.etree.ElementTree as ET
from collections import defaultdict
from copy import deepcopy
from pathlib import Path, PurePosixPath
from typing import Optional


SCRIPT_DIR = Path(__file__).resolve().parent
CLIENT_DIR = Path(r"C:\Tanki0922\Client")
TARGET_VERSION = "0.9.22.0.1"
# Historical archives are deliberately isolated from the target client's res/packages.
# Keep 0.9.50 first so it wins when the same resource exists in both snapshots.
SOURCE_PACKAGE_DIRS = (
    CLIENT_DIR / "res" / "packages0950",
    CLIENT_DIR / "res" / "packages0900",
)
SOURCE_LOCALIZATION_DIRS = (
    CLIENT_DIR / "res" / "lc_messages0950",
    CLIENT_DIR / "res" / "lc_messages0900",
)
LEGACY_AUDIO_FILES = {
    "packages0900": (
        "explosions_standard.fsb",
        "friction.fsb",
        "gui.fev",
        "gui_button_arrows.fsb",
        "gui_button_coins.fsb",
        "gui_button_grey_button.fsb",
        "explosions.fev",
        "explosions_ammo.fsb",
    ),
    "packages0950": (
        "ambient_birds_eagle.fsb",
        "ambient_birds_forest_birds.fsb",
        "ambient_birds_seagulls.fsb",
    ),
}
BIGWORLD_PACKED_MAGIC = 0x62A14E45
PRIMITIVES_MAGIC = 0x42A14E65
VEHICLE_XML_ROOT = PurePosixPath("scripts/item_defs/vehicles")
SKIP_SPECIAL_DIRS = {"vehicles0900", "vehicles0950", "__pycache__", "output", "res_mods"}


def normalize_path(value: str) -> str:
    """Normalize a package path while preventing traversal."""
    normalized = value.replace("\\", "/").lstrip("/")
    parts = [part for part in normalized.split("/") if part not in {"", "."}]
    if any(part == ".." for part in parts):
        raise ValueError(f"Unsafe resource path: {value}")
    return "/".join(parts)


def normalize_collision_client_path(value: str) -> str:
    """Map legacy vehicle collision resources to the client's collision_client path."""
    parts = normalize_path(value).split("/")
    return "/".join(
        "collision_client" if part.casefold() == "collision" else part
        for part in parts
    )


def normalize_0922_sound_fields(root: ET.Element) -> int:
    """Convert split 0.9.50 soundPC/soundNPC fields to the 0.9.22 sound field."""
    converted = 0
    for parent in list(root.iter()):
        sound_pc = next(
            (child for child in list(parent) if child.tag.casefold() == "soundpc"),
            None,
        )
        sound_npc = next(
            (child for child in list(parent) if child.tag.casefold() == "soundnpc"),
            None,
        )
        if sound_pc is None and sound_npc is None:
            continue

        sound = next(
            (child for child in list(parent) if child.tag.casefold() == "sound"),
            None,
        )
        first_index = min(
            list(parent).index(child)
            for child in (sound_pc, sound_npc)
            if child is not None
        )
        if sound is None:
            sound = ET.Element("sound")
            parent.insert(first_index, sound)
        sound.text = (
            sound_pc.text if sound_pc is not None else sound_npc.text
        )
        for child in (sound_pc, sound_npc):
            if child is not None:
                parent.remove(child)
        converted += 1
    return converted


def rewrite_collision_client_references(root: ET.Element) -> int:
    """Keep XML resource references aligned with converted collision_client paths."""
    pattern = re.compile(r"(^|[\\/])collision(?=$|[\\/])", re.IGNORECASE)
    rewritten = 0
    for node in root.iter():
        if node.text:
            updated = pattern.sub(
                lambda match: match.group(1) + "collision_client", node.text
            )
            if updated != node.text:
                node.text = updated
                rewritten += 1
        for key, value in list(node.attrib.items()):
            updated = pattern.sub(
                lambda match: match.group(1) + "collision_client", value
            )
            if updated != value:
                node.set(key, updated)
                rewritten += 1
    return rewritten

def normalize_key(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.casefold())


def atomic_write(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".special_tmp")
    temporary.write_bytes(payload)
    temporary.replace(path)


def sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def encode_blob(payload: bytes) -> str:
    import base64
    return base64.b64encode(payload).decode("ascii")


def decode_blob(value: str) -> bytes:
    import base64
    return base64.b64decode(value, validate=True)


class BigWorldDataSectionReader:
    """Reader/writer counterpart for the packed DataSection used by WoT."""

    def __init__(self, data: bytes, preserve_types: bool = False):
        self.data = data
        self.preserve_types = preserve_types
        self.pos = 0
        self.strings: list[str] = []

    def _read(self, size: int) -> bytes:
        if size < 0 or self.pos + size > len(self.data):
            raise ValueError(f"Truncated BigWorld DataSection at 0x{self.pos:X}")
        value = self.data[self.pos:self.pos + size]
        self.pos += size
        return value

    def _u8(self) -> int:
        return self._read(1)[0]

    def _u16(self) -> int:
        return struct.unpack("<H", self._read(2))[0]

    def _u32(self) -> int:
        return struct.unpack("<I", self._read(4))[0]

    def _cstring(self) -> str:
        end = self.data.find(b"\0", self.pos)
        if end < 0:
            raise ValueError("Unterminated DataSection string table")
        value = self.data[self.pos:end].decode("utf-8", errors="replace")
        self.pos = end + 1
        return value

    @staticmethod
    def _decode_int(raw: bytes) -> int:
        if len(raw) not in (0, 1, 2, 4, 8):
            raise ValueError(f"Invalid BigWorld integer width {len(raw)}")
        return int.from_bytes(raw, "little", signed=True) if raw else 0

    def _value(self, descriptor: int, previous: int, node: ET.Element, depth: int) -> None:
        kind = (descriptor >> 28) & 0xF
        end = descriptor & 0x0FFFFFFF
        length = end - previous
        if length < 0:
            raise ValueError("Non-monotonic DataSection offsets")
        if kind == 0:
            self._section(node, depth + 1)
            return
        raw = self._read(length)
        if self.preserve_types:
            node.set("_bw_type", str(kind))
        if kind == 1:
            node.text = raw.decode("utf-8", errors="replace")
        elif kind == 2:
            node.text = str(self._decode_int(raw))
        elif kind == 3:
            if length % 4:
                raise ValueError("Invalid DataSection float-array size")
            values = struct.unpack("<" + "f" * (length // 4), raw) if raw else ()
            node.text = " ".join(format(value, ".9g") for value in values)
        elif kind == 4:
            node.text = "1" if any(raw) else "0"
        elif kind in (5, 6):
            node.set("encoding", "base64" if kind == 5 else "encrypted-base64")
            node.text = encode_blob(raw)
        else:
            raise ValueError(f"Unsupported DataSection value type {kind}")

    def _section(self, parent: ET.Element, depth: int = 0) -> None:
        if depth > 64:
            raise ValueError("DataSection nesting exceeds 64 levels")
        child_count = self._u16()
        own_descriptor = self._u32()
        descriptors = [(self._u16(), self._u32()) for _ in range(child_count)]
        self._value(own_descriptor, 0, parent, depth)
        previous = own_descriptor & 0x0FFFFFFF
        for name_index, descriptor in descriptors:
            if name_index >= len(self.strings):
                raise ValueError("Invalid DataSection name index")
            child = ET.SubElement(parent, self.strings[name_index])
            self._value(descriptor, previous, child, depth)
            previous = descriptor & 0x0FFFFFFF

    def decode(self) -> ET.Element:
        if len(self.data) < 6 or struct.unpack_from("<I", self.data)[0] != BIGWORLD_PACKED_MAGIC:
            return ET.fromstring(self.data)
        self._read(4)
        version = self._u8()
        if version != 0:
            raise ValueError(f"Unsupported DataSection version {version}")
        while True:
            name = self._cstring()
            if not name:
                break
            self.strings.append(name)
        root = ET.Element("root")
        self._section(root)
        if self.pos != len(self.data):
            raise ValueError(f"DataSection has {len(self.data) - self.pos} trailing bytes")
        return root


class PackedXmlReader(BigWorldDataSectionReader):
    """Decode BigWorld Packed XML with the XML-specific value conventions."""

    def _value(self, descriptor: int, previous: int, node: ET.Element, depth: int) -> None:
        kind = (descriptor >> 28) & 0xF
        end = descriptor & 0x0FFFFFFF
        length = end - previous
        if length < 0:
            raise ValueError("Non-monotonic Packed XML offsets")
        if kind == 0:
            self._section(node, depth + 1)
            return
        raw = self._read(length)
        if self.preserve_types:
            node.set("_bw_type", str(kind))
        if kind == 1:
            node.text = raw.decode("utf-8")
        elif kind == 2:
            node.text = str(self._decode_int(raw))
        elif kind == 3:
            if length % 4:
                raise ValueError("Packed XML float-array size is not divisible by 4")
            values = struct.unpack("<" + "f" * (length // 4), raw) if raw else ()
            if not all(math.isfinite(value) for value in values):
                raise ValueError("Packed XML contains a non-finite float")
            if len(values) == 12:
                for row_index in range(4):
                    row = ET.SubElement(node, f"row{row_index}")
                    row.text = " ".join(
                        format(value, ".9g")
                        for value in values[row_index * 3:row_index * 3 + 3]
                    )
            else:
                node.text = " ".join(format(value, ".9g") for value in values)
        elif kind == 4:
            if length not in (0, 1):
                raise ValueError(f"Packed XML boolean payload must be 0 or 1 byte, got {length}")
            node.text = "true" if raw and raw[0] == 1 else "false"
        elif kind == 5:
            node.text = base64.b64encode(raw).decode("ascii")
        elif kind == 6:
            node.set("encoding", "encrypted-base64")
            node.text = base64.b64encode(raw).decode("ascii")
        else:
            raise ValueError(f"Unsupported Packed XML value type {kind}")


def decode_datasection(payload: bytes, preserve_types: bool = False) -> ET.Element:
    return BigWorldDataSectionReader(payload, preserve_types=preserve_types).decode()


def _leaf_type(node: ET.Element) -> int:
    try:
        return int(node.get("_bw_type", "1"))
    except ValueError:
        return 1


def _leaf_bytes(node: ET.Element) -> tuple[int, bytes]:
    kind = _leaf_type(node)
    value = node.text or ""
    if kind == 0:
        return 0, b""
    if kind == 1:
        return kind, value.encode("utf-8")
    if kind == 2:
        number = int(value.strip() or "0")
        if number == 0:
            return kind, b""
        for width in (1, 2, 4, 8):
            if -(1 << (width * 8 - 1)) <= number < (1 << (width * 8 - 1)):
                return kind, number.to_bytes(width, "little", signed=True)
        raise ValueError(f"DataSection integer out of range: {number}")
    if kind == 3:
        values = [float(item) for item in value.replace(",", " ").split()]
        return kind, struct.pack("<" + "f" * len(values), *values) if values else b""
    if kind == 4:
        return kind, b"\x01" if value.strip().casefold() in {"1", "true", "yes"} else b""
    if kind in (5, 6):
        return kind, decode_blob(value) if value else b""
    raise ValueError(f"Unsupported DataSection writer type {kind}")


def _collect_names(root: ET.Element) -> list[str]:
    names: list[str] = []
    seen: set[str] = set()
    for node in root.iter():
        if node is root:
            continue
        if node.tag not in seen:
            names.append(node.tag)
            seen.add(node.tag)
    return names


def _encode_section(parent: ET.Element, name_ids: dict[str, int]) -> bytes:
    body = bytearray()
    own_kind, own_payload = _leaf_bytes(parent)
    body.extend(own_payload)
    offset = len(own_payload)
    descriptors = []
    for child in list(parent):
        if list(child):
            child_kind = 0
            payload = _encode_section(child, name_ids)
        else:
            child_kind, payload = _leaf_bytes(child)
        offset += len(payload)
        descriptors.append((name_ids[child.tag], (child_kind << 28) | offset))
        body.extend(payload)
    header = bytearray(struct.pack("<HI", len(descriptors), (own_kind << 28) | len(own_payload)))
    for name_id, descriptor in descriptors:
        header.extend(struct.pack("<HI", name_id, descriptor))
    return bytes(header + body)


def _tree_signature(node: ET.Element) -> tuple:
    kind, raw = _leaf_bytes(node)
    return node.tag, kind, raw, tuple(_tree_signature(child) for child in list(node))


def encode_datasection(root: ET.Element) -> bytes:
    names = _collect_names(root)
    if len(names) > 65535:
        raise ValueError("Too many DataSection names")
    ids = {name: index for index, name in enumerate(names)}
    strings = b"".join(name.encode("utf-8") + b"\0" for name in names) + b"\0"
    payload = struct.pack("<IB", BIGWORLD_PACKED_MAGIC, 0) + strings + _encode_section(root, ids)
    decoded = decode_datasection(payload, preserve_types=True)
    if _tree_signature(decoded) != _tree_signature(root):
        raise ValueError("DataSection writer round-trip changed a value, type or child")
    return payload


def parse_primitive_file(payload: bytes) -> list[tuple[str, bytes, bytes]]:
    if len(payload) < 8 or struct.unpack_from("<I", payload, 0)[0] != PRIMITIVES_MAGIC:
        raise ValueError("Not a BigWorld .primitives file")
    table_length = struct.unpack_from("<I", payload, len(payload) - 4)[0]
    table_start = len(payload) - 4 - table_length
    table_end = len(payload) - 4
    if table_start < 4 or table_length <= 0:
        raise ValueError("Invalid primitive section table length")
    cursor, data_cursor = table_start, 4
    sections: list[tuple[str, bytes, bytes]] = []
    while cursor < table_end:
        if cursor + 24 > table_end:
            raise ValueError("Truncated primitive section table")
        size = struct.unpack_from("<I", payload, cursor)[0]
        unknown = payload[cursor + 4:cursor + 20]
        name_length = struct.unpack_from("<I", payload, cursor + 20)[0]
        if name_length < 1 or name_length > 256:
            raise ValueError(f"Invalid primitive section name length {name_length}")
        padded = (name_length + 3) & ~3
        name_start = cursor + 24
        if name_start + padded > table_end:
            raise ValueError("Primitive section name extends beyond table")
        name = payload[name_start:name_start + name_length].decode("ascii", errors="strict")
        data_end = data_cursor + size
        if data_end > table_start:
            raise ValueError(f"Primitive section {name} extends beyond payload")
        sections.append((name, payload[data_cursor:data_end], unknown))
        data_cursor += (size + 3) & ~3
        cursor = name_start + padded
    if cursor != table_end or data_cursor != table_start:
        raise ValueError("Primitive section directory/payload mismatch")
    return sections


def write_primitive_file(sections: list[tuple[str, bytes, bytes]]) -> bytes:
    body = bytearray(struct.pack("<I", PRIMITIVES_MAGIC))
    table = bytearray()
    seen: set[str] = set()
    for name, payload, unknown in sections:
        if name.casefold() in seen:
            raise ValueError(f"Duplicate primitive section {name}")
        seen.add(name.casefold())
        encoded_name = name.encode("ascii", errors="strict")
        if not encoded_name or len(encoded_name) > 256:
            raise ValueError("Invalid primitive section name")
        body.extend(payload)
        body.extend(b"\0" * ((-len(payload)) & 3))
        table.extend(struct.pack("<I", len(payload)))
        table.extend(unknown if len(unknown) == 16 else b"\0" * 16)
        table.extend(struct.pack("<I", len(encoded_name)))
        table.extend(encoded_name)
        table.extend(b"\0" * ((-len(encoded_name)) & 3))
    body.extend(table)
    body.extend(struct.pack("<I", len(table)))
    result = bytes(body)
    parsed = parse_primitive_file(result)
    if [(n, p) for n, p, _ in parsed] != [(n, p) for n, p, _ in sections]:
        raise ValueError("Primitive section writer round-trip failed")
    return result


def decode_vehicle_xml(payload: bytes) -> ET.Element:
    return PackedXmlReader(payload, preserve_types=True).decode()


def xml_bytes(root: ET.Element) -> bytes:
    for node in root.iter():
        node.attrib.pop("_bw_type", None)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _node_identity(node: ET.Element) -> Optional[str]:
    for key in ("identifier", "name", "id", "userString"):
        child = node.find(key)
        if child is not None and (child.text or "").strip():
            return (child.text or "").strip().casefold()
    return None


def overlay_tree(target: ET.Element, incoming: ET.Element) -> ET.Element:
    """Overlay old tank values on the 0.9.22 base without dropping newer fields."""
    result = deepcopy(target)
    result.attrib.update({k: v for k, v in incoming.attrib.items() if k != "_bw_type"})
    if not list(incoming):
        result.text = incoming.text
        return result
    matched_by_tag: dict[str, set[int]] = defaultdict(set)
    for new_child in list(incoming):
        tag_key = new_child.tag.casefold()
        candidates = [child for child in list(result) if child.tag.casefold() == tag_key]
        identity = _node_identity(new_child)
        match = next(
            (
                child for child in candidates
                if id(child) not in matched_by_tag[tag_key]
                and identity and _node_identity(child) == identity
            ),
            None,
        )
        if match is None:
            match = next(
                (child for child in candidates if id(child) not in matched_by_tag[tag_key]),
                None,
            )
        if match is None:
            replacement = deepcopy(new_child)
            result.append(replacement)
            matched_by_tag[tag_key].add(id(replacement))
        elif list(new_child):
            replacement = overlay_tree(match, new_child)
            position = list(result).index(match)
            result.remove(match)
            result.insert(position, replacement)
            matched_by_tag[tag_key].add(id(replacement))
        else:
            replacement = deepcopy(new_child)
            position = list(result).index(match)
            result.remove(match)
            result.insert(position, replacement)
            matched_by_tag[tag_key].add(id(replacement))
    return result


def direct_text(node: ET.Element, name: str) -> Optional[str]:
    child = node.find(name)
    return (child.text or "").strip() if child is not None and child.text else None


def merge_list_entry(target: ET.Element, incoming: ET.Element) -> tuple[str, Optional[int]]:
    key = incoming.tag
    existing = next(
        (node for node in list(target) if node.tag.casefold() == key.casefold()),
        None,
    )
    used: set[int] = set()
    maximum = -1
    for entry in list(target):
        if not isinstance(entry.tag, str):
            continue
        value = direct_text(entry, "id")
        try:
            number = int(value) if value is not None else None
        except ValueError:
            number = None
        if number is not None:
            used.add(number)
            maximum = max(maximum, number)
    if existing is not None:
        old_id = direct_text(existing, "id")
        try:
            assigned = int(old_id) if old_id is not None else None
        except ValueError:
            assigned = None
    else:
        source_id = direct_text(incoming, "id")
        try:
            assigned = int(source_id) if source_id is not None else None
        except ValueError:
            assigned = None
    if assigned is None or (existing is None and assigned in used):
        assigned = maximum + 1
        while assigned in used:
            assigned += 1
    id_node = incoming.find("id")
    if id_node is None:
        id_node = ET.SubElement(incoming, "id")
    id_node.text = str(assigned)
    if existing is not None:
        position = list(target).index(existing)
        target.remove(existing)
        target.insert(position, deepcopy(incoming))
        return "updated", assigned
    target.append(deepcopy(incoming))
    return "added", assigned


def find_matching_child(root: ET.Element, identifiers: list[str]) -> Optional[ET.Element]:
    wanted = [normalize_key(value) for value in identifiers if value]
    ranked: list[tuple[int, ET.Element]] = []
    for child in list(root):
        if not isinstance(child.tag, str):
            continue
        candidate = normalize_key(child.tag)
        if candidate in wanted:
            ranked.append((3, child))
        elif any(candidate and key and (key.endswith(candidate) or candidate.endswith(key)) for key in wanted):
            ranked.append((2, child))
    if not ranked:
        return None
    ranked.sort(key=lambda item: item[0], reverse=True)
    if len(ranked) > 1 and ranked[0][0] == ranked[1][0]:
        return None
    return ranked[0][1]


COMPONENT_FILES = {
    "chassis": "chassis.xml",
    "turrets": "turrets.xml",
    "engines": "engines.xml",
    "guns": "guns.xml",
    "radios": "radios.xml",
    "fueltanks": "fuelTanks.xml",
    "shells": "shells.xml",
}
ID_ONLY_COMPONENTS = {"chassis", "turrets"}


def component_references(config_root: ET.Element) -> dict[str, dict[str, ET.Element]]:
    """Collect module names used by this vehicle, including turret-mounted guns."""
    references: dict[str, dict[str, ET.Element]] = defaultdict(dict)

    def add(category: str, node: ET.Element) -> None:
        references[category].setdefault(node.tag.casefold(), node)

    for section_name, category in (
        ("chassis", "chassis"),
        ("engines", "engines"),
        ("fuelTanks", "fueltanks"),
        ("fueltanks", "fueltanks"),
        ("radios", "radios"),
    ):
        section = config_root.find(section_name)
        if section is not None:
            for node in list(section):
                add(category, node)

    for section_name in ("turrets0", "turrets1", "turrets2", "turrets3"):
        section = config_root.find(section_name)
        if section is None:
            continue
        for turret in list(section):
            add("turrets", turret)
            guns = turret.find("guns")
            if guns is not None:
                for gun in list(guns):
                    add("guns", gun)
    return references


def shell_references(gun: ET.Element) -> set[str]:
    """Extract shell keys used in the referenced gun's shell/shot containers."""
    result: set[str] = set()
    containers = {"shells", "shelllist", "ammo", "ammunition", "shots"}
    wrappers = {"shell", "shot", "item", "entry", "ammo", "ammunition"}
    for node in gun.iter():
        if node.tag.casefold() not in containers:
            continue
        for child in list(node):
            for attr in ("id", "name"):
                value = child.attrib.get(attr)
                if value and not any(ch.isspace() for ch in value):
                    result.add(value.casefold())
            if child.tag.casefold() not in wrappers and child.tag.casefold() not in containers:
                result.add(child.tag.casefold())
    return result


def _catalog_node_map(root: ET.Element, category: str) -> dict[str, ET.Element]:
    if category == "shells":
        parent = root
    else:
        parent = root.find("shared")
    if parent is None:
        return {}
    return {
        child.tag.casefold(): child
        for child in list(parent)
        if child.tag.casefold() not in {"icons", "ids", "shared", "xmlref"}
    }


def _numeric_id(value: Optional[str]) -> Optional[int]:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _merge_component_records(
    target_root: ET.Element,
    category: str,
    source_nodes: list[ET.Element],
) -> dict:
    """Merge a small set of referenced modules into the current 0.9.22 catalogue."""
    if category == "shells":
        if target_root.find("icons") is None:
            target_root.append(ET.Element("icons"))
        used_ids = {
            value for child in list(target_root)
            if child.tag.casefold() != "icons"
            if (value := _numeric_id(direct_text(child, "id"))) is not None
        }
        next_id = max(used_ids, default=-1) + 1
        added = updated = 0
        for source in source_nodes:
            incoming = deepcopy(source)
            key = incoming.tag.casefold()
            existing = next((node for node in list(target_root) if node.tag.casefold() == key), None)
            old_id = _numeric_id(direct_text(existing, "id")) if existing is not None else None
            wanted_id = _numeric_id(direct_text(incoming, "id"))
            if old_id is not None:
                assigned = old_id
            elif wanted_id is not None and wanted_id not in used_ids:
                assigned = wanted_id
            else:
                while next_id in used_ids:
                    next_id += 1
                assigned = next_id
                next_id += 1
            id_node = incoming.find("id")
            if id_node is None:
                id_node = ET.SubElement(incoming, "id")
            id_node.text = str(assigned)
            used_ids.add(assigned)
            if existing is None:
                target_root.append(incoming)
                added += 1
            else:
                index = list(target_root).index(existing)
                target_root.remove(existing)
                target_root.insert(index, incoming)
                updated += 1
        return {"added": added, "updated": updated, "unchanged": 0}

    ids_section = target_root.find("ids")
    if ids_section is None:
        ids_section = ET.SubElement(target_root, "ids")
    shared_section = target_root.find("shared")
    if shared_section is None:
        shared_section = ET.SubElement(target_root, "shared")
    used_ids = {
        value for node in list(ids_section)
        if (value := _numeric_id(node.text.strip() if node.text else None)) is not None
    }
    next_id = max(used_ids, default=-1) + 1
    added = updated = unchanged = 0
    for source in source_nodes:
        key = source.tag
        old_id_node = next((node for node in list(ids_section) if node.tag.casefold() == key.casefold()), None)
        existing = next((node for node in list(shared_section) if node.tag.casefold() == key.casefold()), None)
        assigned = _numeric_id(old_id_node.text.strip() if old_id_node is not None and old_id_node.text else None)
        incoming_id = _numeric_id(direct_text(source, "id"))
        was_present = old_id_node is not None or existing is not None
        if assigned is None:
            assigned = incoming_id if incoming_id is not None and incoming_id not in used_ids else next_id
            while assigned in used_ids:
                assigned += 1
            next_id = max(next_id, assigned + 1)
        used_ids.add(assigned)
        if old_id_node is None:
            old_id_node = ET.SubElement(ids_section, key)
        old_id_node.text = str(assigned)
        if category not in ID_ONLY_COMPONENTS:
            incoming = deepcopy(source)
            id_child = incoming.find("id")
            if id_child is not None:
                incoming.remove(id_child)
            if existing is None:
                shared_section.append(incoming)
                added += 1
            else:
                index = list(shared_section).index(existing)
                shared_section.remove(existing)
                shared_section.insert(index, incoming)
                updated += 1
        elif not was_present:
            added += 1
        else:
            unchanged += 1
    return {"added": added, "updated": updated, "unchanged": unchanged}


def merge_component_catalogues(
    special_dir: Path,
    discovered: dict,
    vehicle_config: ET.Element,
    source_index: "PackageIndex",
    target_index: "PackageIndex",
    bundle_root: Path,
    logger: logging.Logger,
    dry_run: bool = False,
) -> dict:
    """Store only this vehicle's referenced modules inside its isolated bundle."""
    nation = discovered["nation"]
    version = discovered["version"]
    source_components = special_dir / version / nation / "components"
    refs = component_references(vehicle_config)
    selected: dict[str, dict[str, ET.Element]] = {}
    errors: list[str] = []
    warnings: list[str] = []

    def load_source_map(category: str, source_name: str) -> dict[str, ET.Element]:
        source_member = (
            VEHICLE_XML_ROOT / nation / "components" / source_name
        ).as_posix()
        preferred_directory = (
            "packages" + version[len("vehicles"):]
            if version.casefold().startswith("vehicles") else None
        )
        preferred_index = (
            source_index.directory_index(preferred_directory)
            if preferred_directory else None
        )
        source_map: dict[str, ET.Element] = {}
        fallback_path = source_components / source_name
        fallback_payload = fallback_path.read_bytes() if fallback_path.is_file() else None
        fallback_added = False

        def add_catalogue(payload: Optional[bytes], source_label: str) -> None:
            if not payload:
                return
            try:
                candidate_map = _catalog_node_map(
                    decode_vehicle_xml(payload), category
                )
            except Exception as exc:
                warnings.append(
                    f"{category}: cannot read {source_label} component catalogue: {exc}"
                )
                return
            for key, node in candidate_map.items():
                source_map.setdefault(key, node)

        for directory_index, payload in source_index.read_all(
            source_member, preferred_directory
        ):
            if not fallback_added and (
                preferred_index is None or directory_index != preferred_index
            ):
                add_catalogue(fallback_payload, str(fallback_path))
                fallback_added = True
            add_catalogue(payload, f"source index {directory_index}")

        if not fallback_added:
            add_catalogue(fallback_payload, str(fallback_path))
        return source_map

    for category, inline_nodes in refs.items():
        if category not in COMPONENT_FILES:
            continue
        source_name = (
            "fueltanks.xml" if category == "fueltanks"
            else COMPONENT_FILES[category]
        )
        source_map = load_source_map(category, source_name)

        selected_nodes: dict[str, ET.Element] = {}
        for key, inline in inline_nodes.items():
            source_node = source_map.get(key)
            if source_node is not None:
                selected_nodes[key] = deepcopy(source_node)
            elif category in ID_ONLY_COMPONENTS and list(inline):
                selected_nodes[key] = deepcopy(inline)
            elif list(inline) and (inline.text or "").strip().casefold() != "shared":
                selected_nodes[key] = deepcopy(inline)
                warnings.append(f"{category}:{inline.tag}: using inline module definition")
            else:
                errors.append(f"{category}:{inline.tag}: no source module definition")
        if selected_nodes:
            selected[category] = selected_nodes

    shells: set[str] = set()
    for gun in selected.get("guns", {}).values():
        shells.update(shell_references(gun))
    if shells:
        shell_map = load_source_map("shells", "shells.xml")
        missing = sorted(shells - set(shell_map), key=str.casefold)
        errors.extend(f"shells:{key}: no source shell definition" for key in missing)
        if shells.intersection(shell_map):
            selected["shells"] = {
                key: deepcopy(shell_map[key])
                for key in sorted(shells, key=str.casefold)
                if key in shell_map
            }

    for nodes in selected.values():
        for node in nodes.values():
            normalize_0922_sound_fields(node)

    bundle_root = Path(bundle_root)
    result = {
        "nation": nation,
        "source_version": version,
        "bundle_dir": bundle_root.relative_to(special_dir / "res_mods").as_posix(),
        "catalogues": {},
        "errors": errors,
        "warnings": warnings,
    }
    for category, nodes in sorted(selected.items()):
        isolated = ET.Element("root")
        if category == "shells":
            ET.SubElement(isolated, "icons")
            for node in nodes.values():
                isolated.append(deepcopy(node))
        else:
            ids_section = ET.SubElement(isolated, "ids")
            shared_section = ET.SubElement(isolated, "shared")
            for node in nodes.values():
                source_id = direct_text(node, "id")
                if source_id is not None:
                    ET.SubElement(ids_section, node.tag).text = source_id
                if category not in ID_ONLY_COMPONENTS:
                    incoming = deepcopy(node)
                    id_node = incoming.find("id")
                    if id_node is not None:
                        incoming.remove(id_node)
                    shared_section.append(incoming)

        relative_storage = PurePosixPath("components") / f"{category}.xml"
        destination = bundle_root.joinpath(*relative_storage.parts)
        if not dry_run:
            atomic_write(destination, xml_bytes(isolated))
        result["catalogues"][category] = {
            "path": relative_storage.as_posix(),
            "modules": sorted(nodes, key=str.casefold),
        }

    return result

class PackageIndex:
    """Lazy reader for only the vehicle resources/configuration in .pkg archives."""

    def __init__(
        self,
        directories: tuple[Path, ...] | list[Path],
        logger: logging.Logger,
        *,
        top_level_pkg_only: bool = False,
        loose_script_dirs: tuple[Path, ...] | list[Path] = (),
    ):
        self.directories = tuple(Path(directory) for directory in directories)
        self.entries: dict[str, list[tuple[int, int, Path, str]]] = defaultdict(list)
        self.member_names: dict[str, str] = {}
        self.logger = logger
        for directory_index, directory in enumerate(self.directories):
            if not directory.is_dir():
                self.logger.warning("PACKAGE_DIRECTORY_MISSING path=%s", directory)
                continue
            if top_level_pkg_only:
                # The historical snapshots store archives directly in these
                # folders, e.g. res/packages0950/vehicles_american.pkg.
                candidates = (
                    path for path in directory.iterdir()
                    if path.is_file() and path.suffix.casefold() == ".pkg"
                )
            else:
                # Preserve the target client's existing recursive .pkg/.zip search.
                candidates = (
                    path for path in directory.rglob("*")
                    if path.is_file() and path.suffix.casefold() in {".pkg", ".zip"}
                )
            archives = sorted(candidates, key=lambda path: path.as_posix().casefold())
            for package in archives:
                try:
                    with zipfile.ZipFile(package, "r") as archive:
                        for info in archive.infolist():
                            if info.is_dir():
                                continue
                            try:
                                member = normalize_path(info.filename)
                            except ValueError as exc:
                                self.logger.warning("PACKAGE_MEMBER_SKIPPED package=%s member=%s error=%s", package, info.filename, exc)
                                continue
                            if member.casefold().startswith("res/"):
                                member = member[4:]
                            low = member.casefold()
                            if low.startswith("vehicles/") or low.startswith("scripts/item_defs/vehicles/"):
                                self.entries[low].append((directory_index, 1, package, info.filename))
                                self.member_names.setdefault(low, member)
                except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
                    self.logger.warning("PACKAGE_SCAN_FAILED package=%s error=%s", package, exc)

        # Loose scripts directories mirror the package snapshots. Keep their
        # version priority aligned with directories (0950 before 0900).
        for directory_index, directory in enumerate(loose_script_dirs):
            if not directory.is_dir():
                continue
            for path in sorted(directory.rglob("*"), key=lambda item: item.as_posix().casefold()):
                if not path.is_file():
                    continue
                try:
                    member = normalize_path(
                        f"scripts/{path.relative_to(directory).as_posix()}"
                    )
                except ValueError as exc:
                    self.logger.warning("SCRIPT_MEMBER_SKIPPED path=%s error=%s", path, exc)
                    continue
                low = member.casefold()
                if not low.startswith("scripts/item_defs/vehicles/"):
                    continue
                self.entries[low].append((directory_index, 0, path, ""))
                self.member_names.setdefault(low, member)

    def read(self, member_path: str) -> Optional[bytes]:
        key = normalize_path(member_path).casefold()
        entries = sorted(
            self.entries.get(key, []),
            key=lambda item: (item[0], item[1], item[2].as_posix().casefold()),
        )
        for _directory_index, source_kind, source, inner_name in entries:
            try:
                if source_kind == 0:
                    return source.read_bytes()
                with zipfile.ZipFile(source, "r") as archive:
                    return archive.read(inner_name)
            except (OSError, KeyError, zipfile.BadZipFile, RuntimeError) as exc:
                self.logger.warning(
                    "PACKAGE_READ_FAILED package=%s member=%s error=%s",
                    source, inner_name or member_path, exc,
                )
        return None

    def directory_index(self, directory_name: str) -> Optional[int]:
        return next(
            (
                index for index, directory in enumerate(self.directories)
                if directory.name.casefold() == directory_name.casefold()
            ),
            None,
        )

    def read_all(
        self,
        member_path: str,
        preferred_directory_name: Optional[str] = None,
    ) -> list[tuple[int, bytes]]:
        """Read every matching member in version priority, preserving per-file fallbacks."""
        key = normalize_path(member_path).casefold()
        entries = list(self.entries.get(key, []))
        preferred_index = (
            self.directory_index(preferred_directory_name)
            if preferred_directory_name else None
        )
        if preferred_index is None:
            entries.sort(
                key=lambda item: (item[0], item[1], item[2].as_posix().casefold())
            )
        else:
            entries.sort(
                key=lambda item: (
                    item[0] != preferred_index,
                    item[0],
                    item[1],
                    item[2].as_posix().casefold(),
                )
            )

        payloads = []
        for directory_index, source_kind, source, inner_name in entries:
            try:
                if source_kind == 0:
                    payload = source.read_bytes()
                else:
                    with zipfile.ZipFile(source, "r") as archive:
                        payload = archive.read(inner_name)
                if payload:
                    payloads.append((directory_index, payload))
            except (OSError, KeyError, zipfile.BadZipFile, RuntimeError) as exc:
                self.logger.warning(
                    "PACKAGE_READ_FAILED package=%s member=%s error=%s",
                    source, inner_name or member_path, exc,
                )
        return payloads

    def members_with_prefix(self, prefix: str) -> list[str]:
        key = normalize_path(prefix).casefold().rstrip("/") + "/"
        return sorted(
            (
                self.member_names.get(member, member)
                for member in self.entries
                if member.startswith(key)
            ),
            key=str.casefold,
        )


def source_package_files(directories: tuple[Path, ...] | list[Path], logger: logging.Logger) -> list[Path]:
    """Return .pkg files directly inside the explicitly configured source folders."""
    packages: list[Path] = []
    for directory in directories:
        if not directory.is_dir():
            logger.warning("SOURCE_PACKAGE_DIRECTORY_MISSING path=%s", directory)
            continue
        packages.extend(sorted(
            (path for path in directory.iterdir()
             if path.is_file() and path.suffix.casefold() == ".pkg"),
            key=lambda path: path.name.casefold(),
        ))
    return packages


def vehicle_icon_stem_matches(stem: str, vehicle_id: str) -> bool:
    stem = stem.casefold()
    vehicle_id = vehicle_id.casefold()
    return (
        stem == vehicle_id
        or stem.endswith("-" + vehicle_id)
        or stem.endswith("_" + vehicle_id)
    )


def extract_vehicle_icons(
    vehicle_ids: list[str],
    package_dirs: tuple[Path, ...] | list[Path],
    target_root: Path,
    logger: logging.Logger,
    dry_run: bool = False,
) -> dict:
    """Extract normal/small/contour PNG icons from the historical .pkg archives."""
    wanted = {vehicle_id.casefold(): vehicle_id for vehicle_id in vehicle_ids}
    found: dict[str, dict[str, tuple[Path, str, str]]] = defaultdict(dict)
    packages = source_package_files(package_dirs, logger)

    for package in packages:
        try:
            with zipfile.ZipFile(package, "r") as archive:
                for info in archive.infolist():
                    if info.is_dir() or PurePosixPath(info.filename).suffix.casefold() != ".png":
                        continue
                    try:
                        member = normalize_path(info.filename)
                    except ValueError as exc:
                        logger.warning("ICON_MEMBER_SKIPPED package=%s member=%s error=%s", package, info.filename, exc)
                        continue
                    parts = list(PurePosixPath(member).parts)
                    low_parts = [part.casefold() for part in parts]
                    icon_root = None
                    for index in range(len(low_parts) - 3):
                        if low_parts[index:index + 4] == ["gui", "maps", "icons", "vehicle"]:
                            icon_root = index
                            break
                    if icon_root is None:
                        continue
                    if parts and parts[0].casefold() == "res":
                        parts = parts[1:]
                        low_parts = low_parts[1:]
                    stem = PurePosixPath(parts[-1]).stem
                    vehicle_key = next(
                        (key for key, original in wanted.items()
                         if vehicle_icon_stem_matches(stem, original)),
                        None,
                    )
                    if vehicle_key is None:
                        continue
                    parts[-1] = PurePosixPath(parts[-1]).stem + ".png"
                    relative = PurePosixPath(*parts).as_posix()
                    kinds = {part.casefold() for part in parts}
                    kind = "contour" if "contour" in kinds else "small" if "small" in kinds else "interface"
                    # 0.9.50 has precedence over 0.9.00 for duplicate relative icon paths.
                    found[vehicle_key].setdefault(
                        relative.casefold(), (package, info.filename, relative, kind)
                    )
        except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
            logger.warning("ICON_PACKAGE_SCAN_FAILED package=%s error=%s", package, exc)

    reports = {}
    created = replaced = unchanged = 0
    for vehicle_id in vehicle_ids:
        records = sorted(
            found.get(vehicle_id.casefold(), {}).values(),
            key=lambda item: item[2].casefold(),
        )
        vehicle_report = []
        for package, inner_name, relative, kind in records:
            try:
                with zipfile.ZipFile(package, "r") as archive:
                    payload = archive.read(inner_name)
                destination = target_root.joinpath(*PurePosixPath(relative).parts)
                status = "created"
                if not dry_run:
                    if destination.is_file():
                        if destination.read_bytes() == payload:
                            status = "unchanged"
                            unchanged += 1
                        else:
                            atomic_write(destination, payload)
                            status = "replaced"
                            replaced += 1
                    else:
                        atomic_write(destination, payload)
                        created += 1
                else:
                    status = "dry-run"
                vehicle_report.append({
                    "resource": relative,
                    "kind": kind,
                    "source": f"{package.name}::{inner_name}",
                    "bytes": len(payload),
                    "sha256": sha256(payload),
                    "status": status,
                })
            except Exception as exc:
                logger.warning(
                    "ICON_EXTRACTION_FAILED vehicle=%s member=%s error=%s",
                    vehicle_id, inner_name, exc,
                )
        if not vehicle_report:
            logger.warning("VEHICLE_ICONS_NOT_FOUND vehicle=%s source_dirs=%s",
                           vehicle_id, [str(path) for path in package_dirs])
        reports[vehicle_id] = vehicle_report

    total = sum(len(records) for records in reports.values())
    logger.info(
        "ICON_EXTRACTION_SUMMARY packages=%d icons=%d created=%d replaced=%d unchanged=%d",
        len(packages), total, created, replaced, unchanged,
    )
    return {
        "packages_scanned": [str(path) for path in packages],
        "created": created,
        "replaced": replaced,
        "unchanged": unchanged,
        "count": total,
        "vehicles": reports,
    }


def read_mo(payload: bytes) -> dict[str, str]:
    """Read GNU gettext MO while retaining plural/context keys and values."""
    if len(payload) < 28:
        raise ValueError("truncated GNU MO file")
    magic_le = struct.unpack_from("<I", payload, 0)[0]
    if magic_le == 0x950412DE:
        endian = "<"
    elif magic_le == 0xDE120495:
        endian = ">"
    else:
        raise ValueError("invalid GNU MO magic")
    _magic, revision, count, original_offset, translation_offset, _hash_size, _hash_offset = struct.unpack_from(
        endian + "7I", payload, 0
    )
    if revision >> 16 not in (0, 1):
        raise ValueError(f"unsupported GNU MO revision: {revision}")
    if count > 2_000_000:
        raise ValueError(f"unreasonable GNU MO message count: {count}")
    if original_offset + count * 8 > len(payload) or translation_offset + count * 8 > len(payload):
        raise ValueError("GNU MO tables extend beyond file")

    def read_string(table_offset: int, index: int) -> bytes:
        length, offset = struct.unpack_from(endian + "2I", payload, table_offset + index * 8)
        if offset + length > len(payload):
            raise ValueError("GNU MO string extends beyond file")
        return payload[offset:offset + length]

    messages: dict[str, str] = {}
    for index in range(count):
        original = read_string(original_offset, index).decode("utf-8", errors="replace")
        translated = read_string(translation_offset, index).decode("utf-8", errors="replace")
        messages[original] = translated
    return messages


def write_mo(messages: dict[str, str]) -> bytes:
    """Write a deterministic little-endian GNU MO file."""
    default_header = (
        "Content-Type: text/plain; charset=UTF-8\\n"
        "Content-Transfer-Encoding: 8bit\\n"
        "Plural-Forms: nplurals=2; plural=(n != 1);\\n"
    )
    header = str(messages.get("", default_header))
    pairs = [("", header)] + sorted(
        ((str(key), str(value)) for key, value in messages.items() if key),
        key=lambda item: item[0].encode("utf-8"),
    )
    count = len(pairs)
    originals = [key.encode("utf-8") for key, _value in pairs]
    translations = [value.encode("utf-8") for _key, value in pairs]
    original_table = 7 * 4
    translation_table = original_table + count * 8
    string_data = translation_table + count * 8
    original_descriptors = bytearray()
    translation_descriptors = bytearray()
    original_blob = bytearray()
    translation_blob = bytearray()
    for value in originals:
        original_descriptors.extend(struct.pack("<2I", len(value), string_data + len(original_blob)))
        original_blob.extend(value + b"\\0")
    translation_start = string_data + len(original_blob)
    for value in translations:
        translation_descriptors.extend(struct.pack("<2I", len(value), translation_start + len(translation_blob)))
        translation_blob.extend(value + b"\\0")
    header_bytes = struct.pack("<7I", 0x950412DE, 0, count, original_table, translation_table, 0, 0)
    return bytes(
        header_bytes + original_descriptors + translation_descriptors
        + original_blob + translation_blob
    )


def merge_pixel_localization(
    directories: tuple[Path, ...] | list[Path],
    target_root: Path,
    logger: logging.Logger,
    dry_run: bool = False,
) -> dict:
    """Merge all historical message catalogues into a single pixel.mo.

    Directories are processed in caller-specified order (0950 before 0900), so
    the later 0.9.50 translations override duplicate msgids from 0.9.00.
    """
    messages: dict[str, str] = {}
    source_files: list[str] = []
    unreadable: list[str] = []
    overwritten = 0

    # The folder tuple is in priority order (0950, then 0900). Process it
    # backwards so the newer 0.9.50 catalogue wins for duplicate msgids.
    for directory in reversed(directories):
        if not directory.is_dir():
            logger.warning("LOCALIZATION_DIRECTORY_MISSING path=%s", directory)
            continue
        for path in sorted(directory.rglob("*.mo"), key=lambda item: item.as_posix().casefold()):
            try:
                catalog = read_mo(path.read_bytes())
                source_files.append(str(path))
                for key, value in catalog.items():
                    if key in messages and messages[key] != value:
                        overwritten += 1
                    messages[key] = value
            except Exception as exc:
                unreadable.append(str(path))
                logger.warning("LOCALIZATION_CATALOGUE_SKIPPED path=%s error=%s", path, exc)

    destination = target_root / "text" / "lc_messages" / "pixel.mo"
    existing_count = 0
    if destination.is_file():
        try:
            existing = read_mo(destination.read_bytes())
            existing_count = len(existing)
            existing.update(messages)
            messages = existing
        except Exception as exc:
            logger.warning("EXISTING_PIXEL_MO_UNREADABLE path=%s error=%s", destination, exc)

    payload = write_mo(messages)
    if not dry_run:
        atomic_write(destination, payload)
    logger.info(
        "PIXEL_MO_MERGE source_files=%d messages=%d overwritten=%d existing=%d target=%s",
        len(source_files), len(messages), overwritten, existing_count, destination,
    )
    return {
        "target": str(destination),
        "source_directories": [str(path) for path in directories],
        "source_files": source_files,
        "source_file_count": len(source_files),
        "messages": sum(1 for key in messages if key),
        "overwritten": overwritten,
        "existing_messages": existing_count,
        "unreadable_files": unreadable,
        "written": not dry_run,
    }


def discover_vehicle_directories(special_dir: Path) -> list[Path]:
    return sorted(
        (
            path for path in special_dir.iterdir()
            if path.is_dir() and path.name.casefold() not in SKIP_SPECIAL_DIRS
            and not path.name.startswith(".")
        ),
        key=lambda path: path.name.casefold(),
    )


def discover_config_source(special_dir: Path, vehicle_id: str) -> Optional[dict]:
    wanted = normalize_key(vehicle_id)
    candidates = []
    for version in ("vehicles0950", "vehicles0900"):
        version_dir = special_dir / version
        if not version_dir.is_dir():
            continue
        for nation_dir in sorted((path for path in version_dir.iterdir() if path.is_dir()), key=lambda p: p.name.casefold()):
            for config in sorted(nation_dir.glob("*.xml"), key=lambda p: p.name.casefold()):
                if config.stem.casefold() in {"list", "customization", "observer"}:
                    continue
                candidate = normalize_key(config.stem)
                if candidate == wanted:
                    score = 3
                elif candidate and wanted.endswith(candidate):
                    score = 2
                elif wanted and candidate.endswith(wanted):
                    score = 1
                else:
                    continue
                candidates.append({
                    "version": version,
                    "nation": nation_dir.name,
                    "path": config,
                    "score": score,
                    "stem": config.stem,
                })
    if not candidates:
        return None
    priority = {"vehicles0950": 2, "vehicles0900": 1}
    candidates.sort(
        key=lambda item: (item["score"], priority[item["version"]], item["path"].as_posix().casefold()),
        reverse=True,
    )
    best = candidates[0]
    same_rank = [
        item for item in candidates
        if (item["score"], priority[item["version"]]) == (best["score"], priority[best["version"]])
    ]
    if len(same_rank) > 1:
        return None
    return best


def convert_resource(payload: bytes, relative_path: str) -> tuple[bytes, str]:
    suffix = PurePosixPath(relative_path).suffix.casefold()
    if suffix in {".model", ".visual"}:
        root = decode_datasection(payload, preserve_types=True)
        if suffix == ".model":
            for field in ("nodefullVisual", "nodelessVisual"):
                link = root.find(field)
                if link is None or not link.text:
                    continue
                parts = link.text.replace("\\", "/").split("/")
                link.text = "/".join(
                    "collision_client" if part.casefold() == "collision" else part
                    for part in parts
                )
        return encode_datasection(root), "datasection-repacked"
    if suffix == ".primitives":
        sections = parse_primitive_file(payload)
        return write_primitive_file(sections), "primitives-repacked"
    if suffix == ".dds":
        if len(payload) < 128 or payload[:4] != b"DDS ":
            raise ValueError("Invalid DDS header")
        return payload, "dds-preserved"
    return payload, "copied"


def infer_resource_root(vehicle_dir: Path) -> PurePosixPath:
    """Infer vehicles/<nation>/<vehicle> from the tank's own model links."""
    roots: set[PurePosixPath] = set()
    for model_path in sorted(vehicle_dir.rglob("*.model"), key=lambda path: path.as_posix().casefold()):
        relative_stem = PurePosixPath(model_path.relative_to(vehicle_dir).with_suffix("").as_posix())
        try:
            model = decode_datasection(model_path.read_bytes(), preserve_types=True)
        except Exception:
            continue
        for field in ("nodefullVisual", "nodelessVisual"):
            value = direct_text(model, field)
            if not value:
                continue
            linked_path = PurePosixPath(value.replace("\\", "/"))
            if linked_path.suffix.casefold() in {".visual", ".visual_processed"}:
                linked_path = linked_path.with_suffix("")
            linked_parts = linked_path.parts
            tail = tuple(part.casefold() for part in linked_parts[-len(relative_stem.parts):])
            expected = tuple(part.casefold() for part in relative_stem.parts)
            if tail != expected:
                continue
            prefix = linked_parts[:-len(relative_stem.parts)]
            if (
                len(prefix) >= 3
                and prefix[0].casefold() == "vehicles"
                and prefix[-1].casefold() == vehicle_dir.name.casefold()
            ):
                roots.add(PurePosixPath(*prefix))
    if not roots:
        raise ValueError(
            f"{vehicle_dir.name}: cannot infer canonical vehicles/<nation>/<vehicle> "
            "root from this tank's own .model links"
        )
    if len(roots) != 1:
        raise ValueError(
            f"{vehicle_dir.name}: conflicting resource roots: "
            + ", ".join(sorted(root.as_posix() for root in roots))
        )
    return next(iter(roots))


def validate_vehicle_resources(resource_root: PurePosixPath, resources: dict[str, bytes]) -> list[str]:
    errors: list[str] = []
    keys = {normalize_path(key).casefold() for key in resources}
    prefix = resource_root.as_posix()
    for relative, payload in resources.items():
        suffix = PurePosixPath(relative).suffix.casefold()
        if suffix == ".model":
            try:
                root = decode_datasection(payload, preserve_types=True)
                for field in ("nodefullVisual", "nodelessVisual"):
                    value = direct_text(root, field)
                    if not value:
                        continue
                    linked = normalize_path(value)
                    if not linked.casefold().startswith("vehicles/"):
                        linked = normalize_path(f"{prefix}/{linked}")
                    candidates = {
                        linked.casefold(),
                        (linked + ".visual").casefold(),
                        (linked + ".visual_processed").casefold(),
                    }
                    if not candidates.intersection(keys):
                        errors.append(f"{relative}: model visual link is missing: {value}")
            except Exception as exc:
                errors.append(f"{relative}: model validation failed: {type(exc).__name__}: {exc}")
        elif suffix == ".visual":
            try:
                root = decode_datasection(payload, preserve_types=True)
                if root.findall(".//geometry"):
                    primitive = str(PurePosixPath(relative).with_suffix(".primitives"))
                    if primitive.casefold() not in keys:
                        errors.append(f"{relative}: matching primitive file is missing")
            except Exception as exc:
                errors.append(f"{relative}: visual validation failed: {type(exc).__name__}: {exc}")
        elif suffix == ".primitives":
            try:
                parse_primitive_file(payload)
            except Exception as exc:
                errors.append(f"{relative}: primitive validation failed: {type(exc).__name__}: {exc}")
    return errors


def convert_vehicle(
    vehicle_dir: Path,
    source_index: PackageIndex,
    target_root: Path,
    logger: logging.Logger,
    dry_run: bool = False,
) -> dict:
    vehicle_id = vehicle_dir.name
    report = {
        "vehicle_id": vehicle_id,
        "resource_root": None,
        "source_resources": 0,
        "written_resources": [],
        "errors": [],
        "warnings": [],
    }
    try:
        resource_root = infer_resource_root(vehicle_dir)
    except Exception as exc:
        report["errors"].append(f"{type(exc).__name__}: {exc}")
        report["status"] = "failed"
        return report

    prefix = resource_root.as_posix()
    report["resource_root"] = prefix
    resource_payloads: dict[str, bytes] = {}

    # Checked-in SPECIAL files take precedence. packages0950 is searched before
    # packages0900, so later archives fill only resources absent from SPECIAL.
    for path in sorted((item for item in vehicle_dir.rglob("*") if item.is_file()), key=lambda p: p.as_posix().casefold()):
        relative = normalize_collision_client_path(
            f"{prefix}/{path.relative_to(vehicle_dir).as_posix()}"
        )
        resource_payloads[relative] = path.read_bytes()
    existing_resource_keys = {
        normalize_path(path).casefold() for path in resource_payloads
    }
    for member in source_index.members_with_prefix(prefix):
        relative = normalize_collision_client_path(member)
        member_key = normalize_path(relative).casefold()
        if member_key not in existing_resource_keys:
            payload = source_index.read(member)
            if payload is not None:
                resource_payloads[relative] = payload
                existing_resource_keys.add(member_key)
    report["source_resources"] = len(resource_payloads)

    converted_payloads: dict[str, bytes] = {}
    for relative, source_payload in sorted(resource_payloads.items(), key=lambda item: item[0].casefold()):
        try:
            converted, method = convert_resource(source_payload, relative)
            converted_payloads[relative] = converted
            destination = target_root.joinpath(*PurePosixPath(relative).parts)
            report["written_resources"].append({
                "path": relative,
                "method": method,
                "bytes": len(converted),
                "sha256": sha256(converted),
            })
            if not dry_run:
                atomic_write(destination, converted)
        except Exception as exc:
            detail = f"{relative}: {type(exc).__name__}: {exc}"
            report["errors"].append(detail)
            logger.exception("RESOURCE_CONVERSION_FAILED vehicle=%s resource=%s", vehicle_id, relative)

    validation_errors = validate_vehicle_resources(resource_root, converted_payloads)
    report["errors"].extend(validation_errors)
    report["status"] = "failed" if report["errors"] else "complete"
    logger.info(
        "VEHICLE_RESOURCES vehicle=%s resources=%d converted=%d errors=%d",
        vehicle_id, len(resource_payloads), len(report["written_resources"]), len(report["errors"]),
    )
    return report


def install_vehicle_config_and_list(
    special_dir: Path,
    vehicle_id: str,
    source_index: PackageIndex,
    target_index: PackageIndex,
    target_root: Path,
    logger: logging.Logger,
    dry_run: bool = False,
) -> dict:
    discovered = discover_config_source(special_dir, vehicle_id)
    if discovered is None:
        return {"vehicle_id": vehicle_id, "status": "not-found", "reason": "No unambiguous old vehicle XML source"}

    nation = discovered["nation"]
    stem = discovered["stem"]
    config_relative = (VEHICLE_XML_ROOT / nation / f"{stem}.xml").as_posix()
    list_relative = (VEHICLE_XML_ROOT / nation / "list.xml").as_posix()

    source_config = discovered["path"].read_bytes()
    if not source_config:
        source_config = source_index.read(config_relative) or b""
    if not source_config:
        return {"vehicle_id": vehicle_id, "status": "failed", "reason": "Source vehicle XML is missing"}

    try:
        incoming_config = decode_vehicle_xml(source_config)
    except Exception as exc:
        return {"vehicle_id": vehicle_id, "status": "failed", "reason": f"Cannot decode source config: {exc}"}

    discovered = dict(discovered)
    discovered["vehicle_id"] = vehicle_id
    bundle_root = special_dir / "res_mods" / "_special_data" / vehicle_id
    component_report = merge_component_catalogues(
        special_dir, discovered, incoming_config, source_index, target_index,
        bundle_root, logger, dry_run=dry_run
    )
    metadata = {
        "vehicle_id": vehicle_id,
        "nation": nation,
        "stem": stem,
        "source_version": discovered["version"],
        "list_relative": (VEHICLE_XML_ROOT / nation / "list.xml").as_posix(),
        "overlay_files": [],
    }
    if not dry_run:
        atomic_write(
            bundle_root / "bundle.json",
            json.dumps(metadata, ensure_ascii=False, indent=2).encode("utf-8"),
        )

    target_config_path = target_root.joinpath(*PurePosixPath(config_relative).parts)
    target_config = target_config_path.read_bytes() if target_config_path.is_file() else target_index.read(config_relative)
    if target_config:
        try:
            base_config = decode_vehicle_xml(target_config)
            merged_config = overlay_tree(base_config, incoming_config)
            config_action = "merged-with-0.9.22-base"
        except Exception as exc:
            logger.warning("CONFIG_BASE_UNREADABLE vehicle=%s error=%s; using source config", vehicle_id, exc)
            merged_config = incoming_config
            config_action = "source-only"
    else:
        merged_config = incoming_config
        config_action = "source-only"
    sound_fields_converted = normalize_0922_sound_fields(merged_config)
    collision_paths_rewritten = rewrite_collision_client_references(merged_config)
    if sound_fields_converted or collision_paths_rewritten:
        logger.info(
            "CONFIG_0922_COMPAT vehicle=%s sound_fields=%d collision_paths=%d",
            vehicle_id, sound_fields_converted, collision_paths_rewritten,
        )
    if not dry_run:
        atomic_write(target_config_path, xml_bytes(merged_config))

    local_list = discovered["path"].parent / "list.xml"
    source_list = local_list.read_bytes() if local_list.is_file() else source_index.read(list_relative)
    bundle_list_path = bundle_root / "list_entry.xml"
    list_action = "skipped"
    if source_list:
        try:
            source_list_root = decode_vehicle_xml(source_list)
            source_entry = find_matching_child(source_list_root, [vehicle_id, stem])
            if source_entry is None:
                logger.warning("LIST_ENTRY_NOT_FOUND vehicle=%s nation=%s", vehicle_id, nation)
                list_action = "entry-not-found"
            else:
                if not dry_run:
                    atomic_write(bundle_list_path, ET.tostring(source_entry, encoding="utf-8", xml_declaration=True))
                list_action = f"stored:{source_entry.tag}"
        except Exception as exc:
            logger.warning("LIST_EXTRACT_FAILED vehicle=%s error=%s", vehicle_id, exc)
            list_action = f"failed:{type(exc).__name__}"
    else:
        list_action = "no-old-source-list"

    logger.info(
        "VEHICLE_CONFIG vehicle=%s nation=%s source=%s config=%s list=%s",
        vehicle_id, nation, discovered["version"], config_action, list_action,
    )
    config_status = "complete" if config_action == "merged-with-0.9.22-base" else "partial"
    if component_report["errors"]:
        config_status = "partial"
    if not list_action.startswith("stored:"):
        config_status = "partial"
    return {
        "vehicle_id": vehicle_id,
        "nation": nation,
        "source_version": discovered["version"],
        "config": config_action,
        "list": list_action,
        "components": component_report,
        "status": config_status,
    }


def vehicle_xml_error_count(report: dict) -> int:
    """Count blocking XML conversion errors, not an intentional source-only config."""
    vehicle_xml = report.get("vehicle_xml") or {}
    components = vehicle_xml.get("components") or {}
    errors = len(components.get("errors", []))
    status = vehicle_xml.get("status")
    if status in {"failed", "not-found"}:
        errors += 1
    elif not str(vehicle_xml.get("list", "")).startswith("stored:"):
        errors += 1
    return errors


def run(
    client_dir: Path,
    special_dir: Path,
    dry_run: bool = False,
    vehicle_filter: Optional[str] = None,
) -> int:
    res_mods_root = special_dir / "res_mods"
    shared_root = res_mods_root / "_shared" / TARGET_VERSION
    source_dirs = tuple(client_dir / "res" / path.name for path in SOURCE_PACKAGE_DIRS)
    source_script_dirs = tuple(
        client_dir / "res" / directory.name.replace("packages", "scripts", 1)
        for directory in source_dirs
    )
    localization_dirs = tuple(client_dir / "res" / path.name for path in SOURCE_LOCALIZATION_DIRS)
    target_packages = client_dir / "res" / "packages"
    target_script_dir = client_dir / "res" / "scripts"
    log_path = special_dir / "special_converter.log"
    logger = logging.getLogger("wot-special-converter")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()
    formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
    file_handler = logging.FileHandler(log_path, encoding="utf-8")
    file_handler.setFormatter(formatter)
    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)
    logger.addHandler(file_handler)
    logger.addHandler(console_handler)

    logger.info("SPECIAL_CONVERT_START source=%s target=%s", special_dir, res_mods_root)
    logger.info("SOURCE_PACKAGE_DIRS %s", [str(path) for path in source_dirs])
    logger.info("SOURCE_SCRIPT_DIRS %s", [str(path) for path in source_script_dirs])
    logger.info("SOURCE_LOCALIZATION_DIRS %s", [str(path) for path in localization_dirs])
    source_index = PackageIndex(
        source_dirs, logger, top_level_pkg_only=True,
        loose_script_dirs=source_script_dirs,
    )
    target_index = PackageIndex(
        (target_packages,), logger, loose_script_dirs=(target_script_dir,)
    )
    vehicles = discover_vehicle_directories(special_dir)
    if vehicle_filter:
        wanted_vehicle = normalize_key(vehicle_filter)
        vehicles = [vehicle for vehicle in vehicles if normalize_key(vehicle.name) == wanted_vehicle]
    if not vehicles:
        logger.error("No vehicle directories found under %s", special_dir)
        return 2

    activation_state_path = (
        res_mods_root / "_special_state" / TARGET_VERSION / "activation.json"
    )
    if activation_state_path.is_file():
        try:
            active_state = json.loads(activation_state_path.read_text(encoding="utf-8"))
            active_ids = {
                normalize_key(str(item))
                for item in active_state.get("active_vehicles", [])
            }
            rebuilding_active = [
                vehicle.name for vehicle in vehicles
                if normalize_key(vehicle.name) in active_ids
            ]
            if rebuilding_active:
                logger.error(
                    "Disable these SPECIAL vehicles before rebuilding their bundles: %s",
                    rebuilding_active,
                )
                return 2
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            logger.error("Cannot read SPECIAL activation state: %s", exc)
            return 2

    reports = []
    icon_reports = {}
    for index, vehicle_dir in enumerate(vehicles, 1):
        vehicle_id = vehicle_dir.name
        bundle_root = res_mods_root / "_special_data" / vehicle_id
        vehicle_files_root = bundle_root / "files"
        if not dry_run:
            if bundle_root.exists():
                shutil.rmtree(bundle_root)
            vehicle_files_root.mkdir(parents=True, exist_ok=True)

        logger.info(
            "VEHICLE_START index=%d total=%d id=%s bundle=%s",
            index, len(vehicles), vehicle_id, bundle_root,
        )
        resource_report = convert_vehicle(
            vehicle_dir, source_index, vehicle_files_root, logger, dry_run=dry_run
        )
        config_report = install_vehicle_config_and_list(
            special_dir, vehicle_id, source_index, target_index,
            vehicle_files_root, logger, dry_run=dry_run,
        )
        icon_report = extract_vehicle_icons(
            [vehicle_id], source_dirs, vehicle_files_root, logger, dry_run=dry_run,
        )
        icon_reports.update(icon_report.get("vehicles", {}))

        metadata_path = bundle_root / "bundle.json"
        if not dry_run and metadata_path.is_file():
            try:
                metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
                metadata["overlay_files"] = sorted(
                    path.relative_to(vehicle_files_root).as_posix()
                    for path in vehicle_files_root.rglob("*")
                    if path.is_file()
                )
                atomic_write(
                    metadata_path,
                    json.dumps(metadata, ensure_ascii=False, indent=2).encode("utf-8"),
                )
            except (OSError, ValueError, json.JSONDecodeError) as exc:
                logger.error("BUNDLE_MANIFEST_FAILED vehicle=%s error=%s", vehicle_id, exc)
                config_report["status"] = "partial"
                config_report.setdefault("components", {}).setdefault("errors", []).append(
                    f"bundle manifest: {exc}"
                )

        reports.append({"resources": resource_report, "vehicle_xml": config_report})

    icon_count = sum(len(records) for records in icon_reports.values())
    icon_report = {
        "count": icon_count,
        "vehicles": icon_reports,
    }
    localization_report = merge_pixel_localization(
        localization_dirs, shared_root, logger, dry_run=dry_run,
    )
    audio_report = extract_legacy_audio_sources(
        source_dirs, special_dir, logger, dry_run=dry_run,
    )
    wwise_inventory = inventory_target_wwise(client_dir, special_dir, dry_run=dry_run)

    summary = {
        "client_dir": str(client_dir),
        "special_dir": str(special_dir),
        "target_dir": str(res_mods_root),
        "shared_target_dir": str(shared_root),
        "vehicle_bundles_dir": str(res_mods_root / "_special_data"),
        "source_package_dirs": [str(path) for path in source_dirs],
        "source_localization_dirs": [str(path) for path in localization_dirs],
        "target_package_dir": str(target_packages),
        "icon_report": icon_report,
        "pixel_localization": localization_report,
        "legacy_audio_sources": audio_report,
        "target_wwise_inventory": wwise_inventory,
        "dry_run": dry_run,
        "vehicles": len(reports),
        "resource_errors": sum(len(item["resources"]["errors"]) for item in reports),
        "vehicle_xml_errors": sum(
            vehicle_xml_error_count(item) for item in reports
        ),
        "vehicle_xml_partial": sum(
            1 for item in reports
            if item["vehicle_xml"].get("status") != "complete"
        ),
        "resources_written": sum(len(item["resources"]["written_resources"]) for item in reports),
        "icons_extracted": icon_count,
        "pixel_mo_messages": localization_report["messages"],
        "legacy_audio_archives": audio_report["count"],
        "target_wwise_banks": wwise_inventory["bnk_count"] + wwise_inventory["pck_count"],
        "target_wwise_wems": wwise_inventory["wem_count"],
        "vehicle_reports": reports,
    }
    report_path = special_dir / "special_converter_report.json"
    if not dry_run:
        report_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    partial = sum(
        1 for item in reports
        if item["resources"].get("status") != "complete"
        or item["vehicle_xml"].get("status") != "complete"
    )
    logger.info(
        "SPECIAL_CONVERT_END vehicles=%d errors=%d partial=%d resources=%d icons=%d pixel_messages=%d audio_sources=%d",
        len(reports), summary["resource_errors"] + summary["vehicle_xml_errors"],
        partial, summary["resources_written"], icon_count,
        localization_report["messages"], audio_report["count"],
    )
    return 1 if summary["resource_errors"] or summary["vehicle_xml_errors"] else 0

def _run_audio_command(command: list[str], cwd: Path) -> tuple[int, str]:
    try:
        process = subprocess.run(
            command,
            cwd=cwd,
            capture_output=True,
            text=True,
            check=False,
        )
        return process.returncode, (process.stderr or process.stdout or "").strip()[:1000]
    except OSError as exc:
        return 127, str(exc)


def _extract_fsb_samples(
    source: Path,
    samples_dir: Path,
    audscan: Optional[Path],
    fsbext: Optional[Path],
) -> tuple[int, str]:
    """Prefer audscan, then retry with fsbext when the FSB version is unsupported."""
    attempts = []
    if audscan:
        attempts.append((
            [str(audscan), "extract", str(source), "-d", str(samples_dir), "--split"],
            "audscan",
        ))
    if fsbext:
        attempts.append((
            [str(fsbext), "-d", str(samples_dir), str(source)],
            "fsbext",
        ))

    last_error = "no FSB extractor is installed"
    for command, tool_name in attempts:
        if samples_dir.exists():
            shutil.rmtree(samples_dir)
        samples_dir.mkdir(parents=True, exist_ok=True)
        return_code, error = _run_audio_command(command, samples_dir)
        if return_code == 0:
            count = sum(1 for path in samples_dir.rglob("*") if path.is_file())
            if count or tool_name == attempts[-1][1]:
                return count, f"complete:{tool_name}"
        last_error = f"{tool_name} exit {return_code}: {error}"
    return 0, f"failed: {last_error}"


def _extract_wwise_media(
    source: Path,
    extraction_root: Path,
    audscan: Optional[Path],
    bnkextr: Optional[Path],
) -> tuple[int, str, str]:
    """Prefer audscan and fall back to bnkextr if a bank/package is rejected."""
    attempts = []
    if audscan:
        attempts.append((
            [
                str(audscan), "extract", str(source),
                "-d", str(extraction_root), "--split",
            ],
            "audscan",
        ))
    if bnkextr:
        attempts.append((
            [str(bnkextr), str(source), "/obj"],
            "bnkextr",
        ))

    last_error = "no Wwise extractor is installed"
    for command, tool_name in attempts:
        if extraction_root.exists():
            shutil.rmtree(extraction_root)
        extraction_root.mkdir(parents=True, exist_ok=True)
        return_code, error = _run_audio_command(command, extraction_root)
        if return_code == 0:
            count = sum(
                1 for path in extraction_root.rglob("*.wem") if path.is_file()
            )
            if count or tool_name == attempts[-1][1]:
                return count, f"complete:{tool_name}", ""
        last_error = f"{tool_name} exit {return_code}: {error}"
    return 0, f"failed: {last_error}", last_error


def extract_legacy_audio_sources(
    package_dirs: tuple[Path, ...],
    special_dir: Path,
    logger: logging.Logger,
    dry_run: bool = False,
) -> dict:
    """Copy the listed legacy FMOD banks out of historical .pkg archives.

    FSB sample splitting is optional and uses fsbext.exe beside this script or
    an fsbext executable on PATH. The extracted material is stored outside the
    active version overlay because FMOD FSB/FEV files are not Wwise banks.
    """
    wanted_by_directory = {
        directory: {name.casefold() for name in names}
        for directory, names in LEGACY_AUDIO_FILES.items()
    }
    audscan = SCRIPT_DIR / "audscan.exe"
    if not audscan.is_file():
        located = shutil.which("audscan")
        audscan = Path(located) if located else None
    fsbext = SCRIPT_DIR / "fsbext.exe"
    if not fsbext.is_file():
        located = shutil.which("fsbext")
        fsbext = Path(located) if located else None

    output_root = special_dir / "res_mods" / "_special_sources" / "audio"
    report = {
        "output": output_root.as_posix(),
        "count": 0,
        "sample_extractor": str(audscan or fsbext) if (audscan or fsbext) else None,
        "sample_extractor_note": (
            "audscan.exe extracts FSB4/FSB5 tracks; fsbext.exe is used as a fallback for older FSB versions."
            if audscan else
            "fsbext.exe extracts FSB1-FSB5. audscan.exe is an alternative for FSB4/FSB5."
            if fsbext else
            "FSB containers are preserved intact; place audscan.exe or fsbext.exe beside special_converter.py to split their samples."
        ),
        "files": [],
        "not_for_runtime": True,
    }

    for directory in package_dirs:
        wanted = wanted_by_directory.get(directory.name)
        if not wanted or not directory.is_dir():
            continue
        found: set[str] = set()
        loose_audio = directory / "audio"
        for filename in sorted(wanted):
            loose_file = next(
                (
                    path for path in loose_audio.glob("*")
                    if path.is_file() and path.name.casefold() == filename
                ),
                None,
            ) if loose_audio.is_dir() else None
            if loose_file is None:
                continue
            found.add(filename)
            destination = output_root / directory.name / "audio" / loose_file.name
            payload = loose_file.read_bytes()
            item = {
                "source_directory": directory.name,
                "package": "(loose file)",
                "member": f"audio/{loose_file.name}",
                "path": destination.relative_to(special_dir / "res_mods").as_posix(),
                "format": destination.suffix.casefold().lstrip("."),
                "bytes": len(payload),
                "sample_count": 0,
                "sample_extract_status": "not-applicable",
            }
            if not dry_run:
                atomic_write(destination, payload)
                if destination.suffix.casefold() == ".fsb":
                    if audscan or fsbext:
                        samples_dir = destination.parent / (destination.stem + "_samples")
                        sample_count, extract_status = _extract_fsb_samples(
                            destination, samples_dir, audscan, fsbext
                        )
                        item["sample_count"] = sample_count
                        item["sample_extract_status"] = extract_status
                        if extract_status.startswith("failed:"):
                            logger.warning(
                                "FSB_SPLIT_FAILED file=%s error=%s",
                                destination, extract_status,
                            )
                    else:
                        item["sample_extract_status"] = "extractor-not-installed"
            report["files"].append(item)

        archives = sorted(
            (
                path for path in directory.iterdir()
                if path.is_file() and path.suffix.casefold() == ".pkg"
            ),
            key=lambda path: path.name.casefold(),
        )
        for package in archives:
            try:
                with zipfile.ZipFile(package, "r") as archive:
                    for info in archive.infolist():
                        if info.is_dir():
                            continue
                        try:
                            member = normalize_path(info.filename)
                        except ValueError:
                            continue
                        if member.casefold().startswith("res/"):
                            member = member[4:]
                        parts = PurePosixPath(member).parts
                        if len(parts) < 2 or parts[-2].casefold() != "audio":
                            continue
                        filename = parts[-1].casefold()
                        if filename not in wanted or filename in found:
                            continue
                        found.add(filename)
                        destination = output_root / directory.name / "audio" / parts[-1]
                        try:
                            payload = archive.read(info.filename)
                        except (KeyError, RuntimeError, zipfile.BadZipFile) as exc:
                            report["files"].append({
                                "source_directory": directory.name,
                                "package": package.name,
                                "member": info.filename,
                                "status": f"read-failed: {exc}",
                            })
                            continue

                        item = {
                            "source_directory": directory.name,
                            "package": package.name,
                            "member": info.filename,
                            "path": destination.relative_to(special_dir / "res_mods").as_posix(),
                            "format": destination.suffix.casefold().lstrip("."),
                            "bytes": len(payload),
                            "sample_count": 0,
                            "sample_extract_status": "not-applicable",
                        }
                        if not dry_run:
                            atomic_write(destination, payload)
                            if destination.suffix.casefold() == ".fsb":
                                if audscan or fsbext:
                                    samples_dir = destination.parent / (destination.stem + "_samples")
                                    sample_count, extract_status = _extract_fsb_samples(
                                        destination, samples_dir, audscan, fsbext
                                    )
                                    item["sample_count"] = sample_count
                                    item["sample_extract_status"] = extract_status
                                    if extract_status.startswith("failed:"):
                                        logger.warning(
                                            "FSB_SPLIT_FAILED file=%s error=%s",
                                            destination, extract_status,
                                        )
                                else:
                                    item["sample_extract_status"] = "extractor-not-installed"
                        report["files"].append(item)
            except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
                logger.warning("AUDIO_PACKAGE_SCAN_FAILED package=%s error=%s", package, exc)

    report["count"] = sum(1 for item in report["files"] if "path" in item)
    if report["count"] == 0:
        logger.warning("LEGACY_AUDIO_NOT_FOUND: listed FSB/FEV files were not present in the historical .pkg archives")
    else:
        logger.info(
            "LEGACY_AUDIO_EXTRACTED files=%d split_samples=%d",
            report["count"], sum(item.get("sample_count", 0) for item in report["files"]),
        )
    return report


def inventory_target_wwise(client_dir: Path, special_dir: Path, dry_run: bool = False) -> dict:
    """Copy target Wwise BNK/PCK files and unpack embedded WEM media when bnkextr is available."""
    package_path = client_dir / "res" / "packages" / "audioww.pkg"
    output_root = special_dir / "res_mods" / "_special_sources" / "audio" / "0.9.22"
    audscan = SCRIPT_DIR / "audscan.exe"
    if not audscan.is_file():
        located = shutil.which("audscan")
        audscan = Path(located) if located else None
    bnkextr = SCRIPT_DIR / "bnkextr.exe"
    if not bnkextr.is_file():
        located = shutil.which("bnkextr")
        bnkextr = Path(located) if located else None
    extractor = audscan or bnkextr

    inventory = {
        "package": str(package_path),
        "output": str(output_root),
        "bnk_count": 0,
        "pck_count": 0,
        "wem_count": 0,
        "extractor": str(extractor) if extractor else None,
        "extractor_note": (
            "audscan.exe unpacks BNK/PCK files and splits their embedded WEMs."
            if audscan else
            "bnkextr.exe unpacks BNK/PCK files and extracts embedded WEMs."
            if bnkextr else
            "BNK/PCK containers are copied intact. Place audscan.exe or bnkextr.exe beside special_converter.py to extract embedded WEM files."
        ),
        "files": [],
    }

    def store_container(relative: str, payload: bytes) -> None:
        safe_relative = normalize_path(relative)
        destination = output_root.joinpath(*PurePosixPath(safe_relative).parts)
        suffix = destination.suffix.casefold()
        signature = payload[:4].decode("ascii", errors="replace")
        item = {
            "path": safe_relative,
            "bytes": len(payload),
            "signature": signature,
            "format": suffix.lstrip("."),
            "wem_count": 0,
            "extract_status": "not-run" if suffix in {".bnk", ".pck"} else "not-applicable",
        }

        if not dry_run:
            atomic_write(destination, payload)
            if suffix in {".bnk", ".pck"} and extractor:
                # Give each bank its own working directory: WEM IDs can repeat
                # between banks and must not overwrite one another.
                extraction_root = (
                    output_root / "_extracted"
                    / PurePosixPath(safe_relative).parent
                    / (destination.name + "_files")
                )
                if extraction_root.exists():
                    shutil.rmtree(extraction_root)
                extraction_root.mkdir(parents=True, exist_ok=True)
                item["wem_count"], item["extract_status"], item["extract_error"] = (
                    _extract_wwise_media(destination, extraction_root, audscan, bnkextr)
                )
                if item["extract_status"].startswith("failed:"):
                    logging.warning(
                        "WWISE_UNPACK_FAILED bank=%s error=%s",
                        destination, item["extract_error"],
                    )

        inventory["files"].append(item)

    if package_path.is_file():
        try:
            with zipfile.ZipFile(package_path, "r") as archive:
                for info in archive.infolist():
                    if info.is_dir():
                        continue
                    try:
                        member = normalize_path(info.filename)
                    except ValueError as exc:
                        inventory["files"].append({
                            "path": info.filename,
                            "extract_status": f"unsafe-path: {exc}",
                        })
                        continue
                    if member.casefold().startswith("res/"):
                        member = member[4:]
                    if not member.casefold().startswith("audioww/"):
                        continue
                    suffix = PurePosixPath(member).suffix.casefold()
                    if suffix not in {".bnk", ".pck"}:
                        continue
                    try:
                        payload = archive.read(info.filename)
                    except (KeyError, RuntimeError, zipfile.BadZipFile) as exc:
                        inventory["files"].append({
                            "path": member,
                            "extract_status": f"read-failed: {exc}",
                        })
                        continue
                    store_container(member, payload)
        except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
            inventory["error"] = f"{type(exc).__name__}: {exc}"
    else:
        audio_root = package_path / "audioww"
        if audio_root.is_dir():
            for path in sorted(audio_root.rglob("*"), key=lambda item: item.as_posix().casefold()):
                if not path.is_file() or path.suffix.casefold() not in {".bnk", ".pck"}:
                    continue
                try:
                    store_container(path.relative_to(package_path).as_posix(), path.read_bytes())
                except (OSError, ValueError) as exc:
                    inventory["files"].append({
                        "path": str(path),
                        "extract_status": f"read-failed: {exc}",
                    })

    inventory["bnk_count"] = sum(
        1 for item in inventory["files"] if PurePosixPath(item["path"]).suffix.casefold() == ".bnk"
    )
    inventory["pck_count"] = sum(
        1 for item in inventory["files"] if PurePosixPath(item["path"]).suffix.casefold() == ".pck"
    )
    inventory["wem_count"] = sum(item.get("wem_count", 0) for item in inventory["files"])
    if not dry_run:
        output = output_root / "wwise_inventory.json"
        atomic_write(output, json.dumps(inventory, ensure_ascii=False, indent=2).encode("utf-8"))
    return inventory

def _write_activation_state(state_path: Path, state: dict) -> None:
    atomic_write(state_path, json.dumps(state, ensure_ascii=False, indent=2).encode("utf-8"))


def _safe_version(version: str) -> str:
    value = normalize_path(version)
    if not value or "/" in value:
        raise ValueError(f"Invalid target version: {version}")
    return value


def _load_vehicle_bundle(data_root: Path, vehicle_id: str) -> tuple[Path, dict]:
    wanted = normalize_key(vehicle_id)
    matches = []
    for bundle_dir in data_root.iterdir() if data_root.is_dir() else ():
        if not bundle_dir.is_dir():
            continue
        metadata_path = bundle_dir / "bundle.json"
        if not metadata_path.is_file():
            continue
        try:
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if normalize_key(str(metadata.get("vehicle_id", bundle_dir.name))) == wanted:
            matches.append((bundle_dir, metadata))
    if len(matches) != 1:
        raise FileNotFoundError(
            f"Expected one isolated SPECIAL bundle for {vehicle_id}, found {len(matches)}"
        )
    bundle_dir, metadata = matches[0]
    files_root = bundle_dir / "files"
    overlay_files = metadata.get("overlay_files")
    if not isinstance(overlay_files, list):
        raise ValueError(f"Vehicle bundle has no per-vehicle file manifest: {bundle_dir}")
    for relative in overlay_files:
        safe = normalize_path(str(relative))
        source = files_root.joinpath(*PurePosixPath(safe).parts)
        if not source.is_file():
            raise FileNotFoundError(f"Vehicle file listed in manifest is missing: {source}")
    return bundle_dir, metadata


def _bundle_catalogue_requests(bundle_dir: Path, metadata: dict) -> list[dict]:
    requests = []
    list_relative = normalize_path(str(metadata["list_relative"]))
    list_entry_path = bundle_dir / "list_entry.xml"
    if list_entry_path.is_file():
        requests.append({
            "kind": "list",
            "relative": list_relative,
            "source": list_entry_path,
        })

    components_dir = bundle_dir / "components"
    if components_dir.is_dir():
        nation = str(metadata["nation"])
        for component_path in sorted(components_dir.glob("*.xml"), key=lambda path: path.name.casefold()):
            category = component_path.stem.casefold()
            if category not in COMPONENT_FILES:
                continue
            relative = (
                VEHICLE_XML_ROOT / nation / "components" / COMPONENT_FILES[category]
            ).as_posix()
            requests.append({
                "kind": "component",
                "category": category,
                "relative": relative,
                "source": component_path,
            })
    return requests


def _component_nodes_from_isolated(category: str, payload: bytes) -> list[ET.Element]:
    isolated = decode_vehicle_xml(payload)
    if category == "shells":
        return [
            deepcopy(node) for node in list(isolated)
            if node.tag.casefold() != "icons"
        ]
    if category in ID_ONLY_COMPONENTS:
        nodes = []
        ids_section = isolated.find("ids")
        if ids_section is not None:
            for id_node in list(ids_section):
                node = ET.Element(id_node.tag)
                ET.SubElement(node, "id").text = (id_node.text or "").strip()
                nodes.append(node)
        return nodes

    ids_section = isolated.find("ids")
    source_ids = {
        node.tag.casefold(): (node.text or "").strip()
        for node in list(ids_section)
    } if ids_section is not None else {}
    shared_section = isolated.find("shared")
    nodes = []
    if shared_section is not None:
        for item in list(shared_section):
            node = deepcopy(item)
            source_id = source_ids.get(node.tag.casefold())
            if source_id:
                ET.SubElement(node, "id").text = source_id
            nodes.append(node)
    return nodes


def _ensure_asset_base(
    relative: str,
    target: Path,
    state_root: Path,
    state: dict,
) -> dict:
    record = state["asset_files"].get(relative)
    if record is not None:
        return record
    existed = target.is_file()
    backup_relative = None
    if existed:
        backup_relative = (PurePosixPath("asset_bases") / relative).as_posix()
        backup = state_root.joinpath(*PurePosixPath(backup_relative).parts)
        backup.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(backup, target.read_bytes())
    record = {
        "existed": existed,
        "backup": backup_relative,
        "installed_sha256": None,
    }
    state["asset_files"][relative] = record
    return record


def _restore_asset_base(
    relative: str,
    target: Path,
    state_root: Path,
    record: dict,
) -> None:
    if record.get("existed"):
        backup_relative = record.get("backup")
        if not backup_relative:
            raise FileNotFoundError(f"Asset backup path missing for {relative}")
        backup = state_root.joinpath(*PurePosixPath(normalize_path(backup_relative)).parts)
        if not backup.is_file():
            raise FileNotFoundError(f"Asset backup file missing: {backup}")
        atomic_write(target, backup.read_bytes())
    elif target.is_file():
        target.unlink()


def _ensure_catalogue_base(
    relative: str,
    target: Path,
    package_index: "PackageIndex",
    state_root: Path,
    state: dict,
) -> dict:
    record = state["catalogues"].get(relative)
    if record is not None:
        return record

    existed_override = target.is_file()
    payload = target.read_bytes() if existed_override else package_index.read(relative)
    if payload is None:
        raise FileNotFoundError(f"Target 0.9.22 catalogue not found: {relative}")

    backup_relative = (PurePosixPath("catalogue_bases") / relative).as_posix()
    backup = state_root.joinpath(*PurePosixPath(backup_relative).parts)
    atomic_write(backup, payload)
    record = {
        "existed_override": existed_override,
        "base_backup": backup_relative,
        "installed_sha256": None,
    }
    state["catalogues"][relative] = record
    return record


def _catalogue_base_payload(relative: str, state_root: Path, record: dict) -> bytes:
    backup_relative = record.get("base_backup")
    if not backup_relative:
        raise FileNotFoundError(f"Base catalogue backup path missing for {relative}")
    backup = state_root.joinpath(*PurePosixPath(normalize_path(backup_relative)).parts)
    if not backup.is_file():
        raise FileNotFoundError(f"Base catalogue backup missing: {backup}")
    return backup.read_bytes()


def _rebuild_vehicle_assets(
    active_bundles: dict[str, tuple[Path, dict]],
    game_root: Path,
    state_root: Path,
    state: dict,
) -> tuple[int, list[str]]:
    owners_by_path: dict[str, dict[str, Path]] = defaultdict(dict)
    for vehicle_id, (bundle_dir, metadata) in active_bundles.items():
        files_root = bundle_dir / "files"
        for item in metadata["overlay_files"]:
            relative = normalize_path(str(item))
            owners_by_path[relative][vehicle_id] = (
                files_root.joinpath(*PurePosixPath(relative).parts)
            )

    copied = 0
    errors = []
    for relative in sorted(set(state["asset_files"]) | set(owners_by_path), key=str.casefold):
        target = game_root.joinpath(*PurePosixPath(relative).parts)
        record = _ensure_asset_base(relative, target, state_root, state)
        owners = owners_by_path.get(relative, {})

        if not owners:
            try:
                if (
                    target.is_file()
                    and record.get("installed_sha256")
                    and sha256(target.read_bytes()) != record["installed_sha256"]
                ):
                    errors.append(
                        f"{relative}: changed after SPECIAL activation; left untouched"
                    )
                else:
                    _restore_asset_base(relative, target, state_root, record)
                state["asset_files"].pop(relative, None)
            except Exception as exc:
                errors.append(f"{relative}: cannot restore original asset: {exc}")
            continue

        if (
            target.is_file()
            and record.get("installed_sha256")
            and sha256(target.read_bytes()) != record["installed_sha256"]
        ):
            errors.append(f"{relative}: changed after SPECIAL activation; left untouched")
            continue

        # Collisions are deterministic: the case-insensitively last active
        # vehicle owns the resulting override. Removing it reveals the next.
        owner = sorted(owners, key=str.casefold)[-1]
        source = owners[owner]
        if not source.is_file():
            errors.append(f"{relative}: source asset for {owner} is missing: {source}")
            continue
        payload = source.read_bytes()
        atomic_write(target, payload)
        record["installed_sha256"] = sha256(payload)
        copied += 1
    return copied, errors


def _rebuild_vehicle_catalogues(
    active_bundles: dict[str, tuple[Path, dict]],
    client_dir: Path,
    game_root: Path,
    package_index: "PackageIndex",
    state_root: Path,
    state: dict,
) -> tuple[int, int, list[str]]:
    requests_by_path: dict[str, list[tuple[str, dict]]] = defaultdict(list)
    for vehicle_id, (bundle_dir, metadata) in active_bundles.items():
        for request in _bundle_catalogue_requests(bundle_dir, metadata):
            requests_by_path[request["relative"]].append((vehicle_id, request))

    lists_written = 0
    modules_written = 0
    errors = []

    for relative in sorted(set(state["catalogues"]) | set(requests_by_path), key=str.casefold):
        target = game_root.joinpath(*PurePosixPath(relative).parts)
        requests = requests_by_path.get(relative, [])
        record = state["catalogues"].get(relative)

        if not requests:
            if record is None:
                continue
            try:
                if (
                    target.is_file()
                    and record.get("installed_sha256")
                    and sha256(target.read_bytes()) != record["installed_sha256"]
                ):
                    errors.append(
                        f"{relative}: changed after SPECIAL activation; left untouched"
                    )
                elif record.get("existed_override"):
                    atomic_write(
                        target,
                        _catalogue_base_payload(relative, state_root, record),
                    )
                elif target.is_file():
                    target.unlink()
                state["catalogues"].pop(relative, None)
            except Exception as exc:
                errors.append(f"{relative}: cannot restore original catalogue: {exc}")
            continue

        try:
            record = _ensure_catalogue_base(relative, target, package_index, state_root, state)
            if (
                target.is_file()
                and record.get("installed_sha256")
                and sha256(target.read_bytes()) != record["installed_sha256"]
            ):
                errors.append(f"{relative}: changed after SPECIAL activation; left untouched")
                continue

            catalogue = decode_vehicle_xml(
                _catalogue_base_payload(relative, state_root, record)
            )
            for vehicle_id, request in sorted(
                requests, key=lambda item: item[0].casefold()
            ):
                if request["kind"] == "list":
                    incoming = ET.fromstring(request["source"].read_bytes())
                    merge_list_entry(catalogue, deepcopy(incoming))
                    lists_written += 1
                else:
                    nodes = _component_nodes_from_isolated(
                        request["category"], request["source"].read_bytes()
                    )
                    if nodes:
                        _merge_component_records(catalogue, request["category"], nodes)
                        modules_written += len(nodes)

            payload = xml_bytes(catalogue)
            atomic_write(target, payload)
            record["installed_sha256"] = sha256(payload)
        except Exception as exc:
            errors.append(f"{relative}: {type(exc).__name__}: {exc}")

    return lists_written, modules_written, errors


def _discover_vehicle_bundle_ids(data_root: Path) -> list[str]:
    """Return every vehicle that has a completed isolated bundle."""
    if not data_root.is_dir():
        return []

    vehicle_ids = []
    seen = {}
    for bundle_dir in sorted(data_root.iterdir(), key=lambda path: path.name.casefold()):
        if not bundle_dir.is_dir():
            continue
        metadata_path = bundle_dir / "bundle.json"
        if not metadata_path.is_file():
            continue
        try:
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"Cannot read SPECIAL bundle manifest {metadata_path}: {exc}") from exc

        vehicle_id = str(metadata.get("vehicle_id", bundle_dir.name)).strip()
        key = normalize_key(vehicle_id)
        if not key:
            raise ValueError(f"Invalid vehicle ID in SPECIAL bundle: {metadata_path}")
        if key in seen:
            raise ValueError(
                f"Duplicate SPECIAL vehicle bundle IDs: {seen[key]} and {vehicle_id}"
            )
        seen[key] = vehicle_id
        vehicle_ids.append(vehicle_id)

    return sorted(vehicle_ids, key=str.casefold)


def activate_res_mods(
    client_dir: Path = CLIENT_DIR,
    special_dir: Path = SCRIPT_DIR,
    version: str = TARGET_VERSION,
    vehicle_id: Optional[str] = None,
) -> int:
    """Enable the selected vehicle or every completed bundle, preserving active vehicles."""
    client_dir = Path(client_dir).resolve()
    special_dir = Path(special_dir).resolve()
    version = _safe_version(version)
    res_mods_root = special_dir / "res_mods"
    data_root = res_mods_root / "_special_data"
    state_root = res_mods_root / "_special_state" / version
    state_path = state_root / "activation.json"
    game_root = client_dir / "res_mods" / version

    logger = logging.getLogger("special-res-mods-enable")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()
    logger.addHandler(logging.StreamHandler())

    try:
        requested_ids = [vehicle_id] if vehicle_id else _discover_vehicle_bundle_ids(data_root)
        if not requested_ids:
            logger.error("No completed SPECIAL vehicle bundles found under %s", data_root)
            return 2
        requested_bundles = {}
        for requested_id in requested_ids:
            bundle_dir, metadata = _load_vehicle_bundle(data_root, requested_id)
            canonical_id = str(metadata.get("vehicle_id", bundle_dir.name))
            requested_bundles[canonical_id] = (bundle_dir, metadata)
    except Exception as exc:
        logger.error("SPECIAL_ENABLE_FAILED vehicle=%s error=%s", vehicle_id or "all", exc)
        return 2

    if state_path.is_file():
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            logger.error("Activation state is unreadable: %s", exc)
            return 2
        if state.get("schema") != 2:
            logger.error("Unsupported activation state schema. Disable old SPECIAL installation first.")
            return 2
        if Path(state.get("client_dir", "")).resolve() != client_dir:
            logger.error("Activation state belongs to another client directory.")
            return 2
    else:
        state = {
            "schema": 2,
            "version": version,
            "client_dir": str(client_dir),
            "active_vehicles": [],
            "asset_files": {},
            "catalogues": {},
        }

    state.setdefault("active_vehicles", [])
    state.setdefault("asset_files", {})
    state.setdefault("catalogues", {})
    state_root.mkdir(parents=True, exist_ok=True)

    active_ids = {
        str(item) for item in state["active_vehicles"]
    }
    active_ids.update(requested_bundles)
    active_bundles: dict[str, tuple[Path, dict]] = {}
    try:
        for active_id in sorted(active_ids, key=str.casefold):
            active_bundles[active_id] = (
                requested_bundles[active_id]
                if active_id in requested_bundles
                else _load_vehicle_bundle(data_root, active_id)
            )
    except Exception as exc:
        logger.error("Cannot load active SPECIAL vehicle bundle: %s", exc)
        return 2

    package_index = PackageIndex((client_dir / "res" / "packages",), logger)
    state["active_vehicles"] = sorted(active_ids, key=str.casefold)
    _write_activation_state(state_path, state)

    copied, asset_errors = _rebuild_vehicle_assets(
        active_bundles, game_root, state_root, state
    )
    lists_written, modules_written, catalogue_errors = _rebuild_vehicle_catalogues(
        active_bundles, client_dir, game_root, package_index, state_root, state
    )
    errors = asset_errors + catalogue_errors
    _write_activation_state(state_path, state)

    logger.info(
        "SPECIAL_ENABLE_END vehicles=%s active_vehicles=%d files=%d lists=%d modules=%d errors=%d",
        ",".join(sorted(requested_bundles, key=str.casefold)), len(active_ids), copied, lists_written, modules_written, len(errors),
    )
    for error in errors:
        logger.error("SPECIAL_ENABLE_CONFLICT %s", error)
    return 1 if errors else 0


def deactivate_res_mods(
    client_dir: Path = CLIENT_DIR,
    special_dir: Path = SCRIPT_DIR,
    version: str = TARGET_VERSION,
    vehicle_id: Optional[str] = None,
) -> int:
    """Disable the selected vehicle or every active vehicle and rebuild shared catalogues."""
    client_dir = Path(client_dir).resolve()
    special_dir = Path(special_dir).resolve()
    version = _safe_version(version)
    res_mods_root = special_dir / "res_mods"
    data_root = res_mods_root / "_special_data"
    state_root = res_mods_root / "_special_state" / version
    state_path = state_root / "activation.json"
    game_root = client_dir / "res_mods" / version

    logger = logging.getLogger("special-res-mods-disable")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()
    logger.addHandler(logging.StreamHandler())

    if not state_path.is_file():
        print("SPECIAL is not enabled for this client/version.")
        return 0
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.error("Activation state is unreadable: %s", exc)
        return 2
    if state.get("schema") != 2:
        logger.error("Unsupported activation state schema.")
        return 2
    if Path(state.get("client_dir", "")).resolve() != client_dir:
        logger.error("Activation state belongs to another client directory.")
        return 2

    active_ids = {str(item) for item in state.get("active_vehicles", [])}
    if vehicle_id:
        matched = next(
            (item for item in active_ids if normalize_key(item) == normalize_key(vehicle_id)),
            None,
        )
        if matched is None:
            print(f"SPECIAL vehicle is not enabled: {vehicle_id}")
            return 0
        removed_ids = {matched}
    else:
        removed_ids = set(active_ids)
        if not removed_ids:
            print("No SPECIAL vehicles are enabled for this client/version.")
            return 0

    active_ids.difference_update(removed_ids)
    active_bundles: dict[str, tuple[Path, dict]] = {}
    try:
        for active_id in sorted(active_ids, key=str.casefold):
            active_bundles[active_id] = _load_vehicle_bundle(data_root, active_id)
    except Exception as exc:
        logger.error("Cannot load remaining active SPECIAL vehicle bundle: %s", exc)
        return 2

    package_index = PackageIndex((client_dir / "res" / "packages",), logger)
    state["active_vehicles"] = sorted(active_ids, key=str.casefold)
    copied, asset_errors = _rebuild_vehicle_assets(
        active_bundles, game_root, state_root, state
    )
    lists_written, modules_written, catalogue_errors = _rebuild_vehicle_catalogues(
        active_bundles, client_dir, game_root, package_index, state_root, state
    )
    errors = asset_errors + catalogue_errors
    _write_activation_state(state_path, state)

    logger.info(
        "SPECIAL_DISABLE_END vehicles=%s remaining=%d files_refreshed=%d lists=%d modules=%d errors=%d",
        ",".join(sorted(removed_ids, key=str.casefold)), len(active_ids), copied, lists_written, modules_written, len(errors),
    )
    for error in errors:
        logger.error("SPECIAL_DISABLE_CONFLICT %s", error)

    if not active_ids and not state["asset_files"] and not state["catalogues"]:
        shutil.rmtree(state_root, ignore_errors=True)
    return 1 if errors else 0

def convert_and_activate(
    client_dir: Path,
    special_dir: Path,
    vehicle_filter: Optional[str] = None,
) -> int:
    """Rebuild and install SPECIAL in one operation.

    The converter's bundles are not visible to the game until activation writes
    their vehicle resources and component catalogues into the client's
    versioned res_mods directory. Replacing an active bundle must therefore be
    done in this order: disable the previous overlay, convert, then activate
    the newly generated bundles.
    """
    disabled = deactivate_res_mods(
        client_dir, special_dir, TARGET_VERSION, vehicle_filter
    )
    if disabled:
        return disabled

    converted = run(
        client_dir, special_dir, dry_run=False, vehicle_filter=vehicle_filter
    )
    if converted:
        return converted

    return activate_res_mods(
        client_dir, special_dir, TARGET_VERSION, vehicle_filter
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Convert and install SPECIAL event tanks for WoT 0.9.22")
    parser.add_argument("--client-dir", type=Path, default=CLIENT_DIR)
    parser.add_argument("--special-dir", type=Path, default=SCRIPT_DIR)
    parser.add_argument("--dry-run", action="store_true", help="Validate and report without writing game files")
    parser.add_argument("--no-activate", action="store_true", help="Build isolated bundles without installing them in the client")
    parser.add_argument("--vehicle", help="Convert only this vehicle directory name")
    args = parser.parse_args()
    if args.dry_run or args.no_activate:
        return run(
            args.client_dir, args.special_dir,
            dry_run=args.dry_run, vehicle_filter=args.vehicle,
        )
    return convert_and_activate(
        args.client_dir, args.special_dir, vehicle_filter=args.vehicle
    )


if __name__ == "__main__":
    raise SystemExit(main())
