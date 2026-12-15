# -*- coding: utf-8 -*-
"""New-client vehicle resource extraction and legacy model conversion.

The conversion algorithms are kept from the original model converter. XML
parsing/transformation is delegated to xml_converter.py.
"""
from __future__ import annotations

import base64
import csv
import json
import math
import os
import re
import struct
import sys
import zipfile
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from typing import Any, BinaryIO, Dict, Iterable, Optional, Set, Tuple

from modules.xml_converter import write_vehicle_config_xml, write_vehicle_list_and_localization


BIGWORLD_PACKED_MAGIC = 0x62A14E45

LEGACY_PRIMITIVES_MAGIC = 0x42A14E65

BSP2_MAGIC = 0x02505342
BSP2_PLANE_TOLERANCE = 0.01

def _encode_datasection_blob_text(payload: bytes) -> str:
    """Encode an opaque DataSection BLOB value, never a resource path."""
    return base64.b64encode(payload).decode("ascii")


def _decode_datasection_blob_text(value: str) -> bytes:
    """Decode an opaque DataSection BLOB value, never a resource path."""
    return base64.b64decode(value, validate=True)


# Stock 0.9.22 type-5 BLOB token for the generic vertices stream.
# The DataSection XML representation is literally "vertices"; its six-byte
# resource identifier belongs to the binary BLOB codec above, not path logic.
LEGACY_COLLISION_VERTEX_BLOB_TEXT = "vertices"
LEGACY_COLLISION_VERTEX_BLOB_DATA = _decode_datasection_blob_text(
    LEGACY_COLLISION_VERTEX_BLOB_TEXT
)

VEHICLE_BRANCHES = {"normal", "crash", "track", "collision", "collision_client"}

VEHICLE_ID_RE = re.compile(r"^[A-Za-z]{1,4}\d{1,5}(?:[_-][A-Za-z0-9][A-Za-z0-9_-]*)?$")

GLOBAL_NON_VEHICLE_DIRS = {"maps", "map", "shared", "shared_textures", "3dst_shared_textures", "tracks", "inscriptions", "insignia", "environment", "gui", "interface", "scripts", "components", "list", "observer", "common"}

SOURCE_EXTENSIONS = {
    ".model", ".visual_processed", ".primitives_processed", ".track",
    ".havok", ".dds",
}

MODEL_RESOURCE_SUFFIXES = {".model", ".visual_processed", ".primitives_processed"}

EXTERNAL_ASSET_EXTENSIONS = {".dds", ".track"}

RESOURCE_PATH_RE = re.compile(
    r"(?i)(vehicles/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+\.(?:dds|track))"
)

LEGACY_MODEL_ROOT_TAGS = {
    "tank", "nodefullVisual", "nodelessVisual", "parent", "extent",
    "materialNames", "visibilityBox", "projAreaCoeff",
}

LEGACY_VISUAL_ROOT_TAGS = {
    "node", "renderSet", "boundingBox", "geometrySize", "minUVDensity",
    "constraints", "customBsp", "missingBspMaterial",
}

LEGACY_EFFECTS = {
    "shaders/std_effects/lightonly.fx",
    "shaders/std_effects/PBS_tank.fx",
    "shaders/std_effects/PBS_tank_crash.fx",
    "shaders/std_effects/PBS_tank_skinned.fx",
    "shaders/std_effects/PBS_tank_skinned_ao.fx",
    "shaders/std_effects/PBS_tank_uvtransform_skinned_ao.fx",
    "shaders/std_effects/PBS_tank_tracks.fx",
}

LEGACY_PROPERTIES = {
    "normalMap", "metallicGlossMap", "metallicDetailMap", "g_useNormalPackDXT1",
    "g_useDetailMetallic", "g_maskBias", "g_detailUVTiling", "g_detailPowerGloss",
    "g_detailPowerAlbedo", "g_detailPower", "excludeMaskAndAOMap", "diffuseMap",
    "colorIdMap", "alphaTestEnable", "alphaReference", "doubleSided",
    "crashTileMap", "g_crashUVTiling", "crash_coefficient", "selfIllumination",
}

LEGACY_PROPERTY_VALUE_TAGS = {"Bool", "Int", "Float", "Vector4", "Texture"}

LEGACY_BPVT_FORMATS = {
    ("BPVTxyznuvtb", "set3/xyznuvtbpc"),
    ("BPVTxyznuviiiwwtb", "set3/xyznuviiiwwtbpc"),
}

LEGACY_PLAIN_VERTEX_FORMATS = {"xyznuv", "xyznuvi", "xyznuvtb"}


# Embedded Havok 2020.2 TAG0 parser

@dataclass
class Section:
    tag: bytes
    start: int
    end: int
@dataclass
class Item:
    type_index: int
    offset: int
    count: int
@dataclass
class ConvexPiece:
    vertices: list[tuple[float, float, float]]
    triangles: list[tuple[int, int, int]]
    kind: str = "convex_hull"
    source_item: int = -1
    label: str = ""
def be_u32(buf: bytes, off: int) -> Optional[int]:
    if off < 0 or off + 4 > len(buf):
        return None
    return struct.unpack_from(">I", buf, off)[0]
def le_f32(buf: bytes, off: int) -> Optional[float]:
    if off < 0 or off + 4 > len(buf):
        return None
    return struct.unpack_from("<f", buf, off)[0]
def walk_sections(buf: bytes, offset: int = 0, end: Optional[int] = None,
                  depth: int = 0) -> list[Section]:
    """Walk nested Havok Tagfile chunks; container chunks are TAG0/TYPE/INDX."""
    if end is None:
        end = len(buf)
    if depth > 12:
        return []
    sections: list[Section] = []
    off = offset
    containers = {b"TAG0", b"TYPE", b"INDX"}
    while off + 8 <= end:
        raw_size = be_u32(buf, off)
        if raw_size is None:
            break
        size = raw_size & 0x3FFFFFFF
        if size < 8 or off + size > end:
            break
        tag = buf[off + 4:off + 8]
        payload_start = off + 8
        payload_end = off + size
        sections.append(Section(tag, payload_start, payload_end))
        if tag in containers:
            sections.extend(walk_sections(buf, payload_start, payload_end, depth + 1))
        off = payload_end
    return sections
def path_has_target(path_text: str, target: str) -> bool:
    """Match a vehicle ID as a whole path component, never as a substring."""
    normalized = path_text.replace("\\", "/")
    return any(part.casefold() == target.casefold()
               for part in normalized.split("/") if part)
def path_is_skin(path_text: str) -> bool:
    """Skins are deliberately excluded from the conversion inventory."""
    return any(part.casefold() == "_skins" for part in path_text.replace("\\", "/").split("/"))
def read_packed_int(buf: bytes, pos: int) -> tuple[Optional[int], int]:
    """Havok packed integer: 1/2/3/5 byte big-endian prefix encoding."""
    if pos >= len(buf):
        return None, pos
    b0 = buf[pos]
    if b0 & 0x80 == 0:
        return b0, pos + 1
    if b0 & 0xC0 == 0x80:
        if pos + 2 > len(buf):
            return None, pos
        return ((b0 & 0x3F) << 8) | buf[pos + 1], pos + 2
    if b0 & 0xE0 == 0xC0:
        if pos + 3 > len(buf):
            return None, pos
        return ((b0 & 0x1F) << 16) | (buf[pos + 1] << 8) | buf[pos + 2], pos + 3
    # WoT's Tagfiles also use a 5-byte extended form: a prefix carrying
    # the upper bits followed by a big-endian uint32 payload.
    if pos + 5 > len(buf):
        return None, pos
    value = ((b0 & 0x07) << 24) | struct.unpack_from(">I", buf, pos + 1)[0]
    return value, pos + 5
def read_string_table(buf: bytes, start: int, end: int) -> list[str]:
    result: list[str] = []
    cursor = start
    current = bytearray()
    while cursor < end:
        byte = buf[cursor]
        cursor += 1
        if byte == 0:
            result.append(current.decode("utf-8", errors="replace"))
            current.clear()
        else:
            current.append(byte)
    return result
def parse_type_names(buf: bytes, tna: Section, tst: Section) -> list[str]:
    strings = read_string_table(buf, tst.start, tst.end)
    count, pos = read_packed_int(buf, tna.start)
    if count is None or count > 1_000_000:
        raise ValueError("Invalid TNA1 type count")
    names = [""]
    for _ in range(max(0, count - 1)):
        name_idx, pos = read_packed_int(buf, pos)
        num_members, pos = read_packed_int(buf, pos)
        if name_idx is None or num_members is None or num_members > 100_000:
            raise ValueError("Invalid TNA1 type entry")
        # Skip member-name/type-index pairs.
        valid = True
        for _ in range(num_members):
            _, pos = read_packed_int(buf, pos)
            _, pos = read_packed_int(buf, pos)
            if pos > tna.end:
                valid = False
                break
        if not valid:
            raise ValueError("Truncated TNA1 member table")
        names.append(strings[name_idx] if name_idx < len(strings) else "")
    return names
def parse_items(buf: bytes, item_section: Section) -> list[Item]:
    size = item_section.end - item_section.start
    if size % 12:
        raise ValueError(f"ITEM size {size} is not a multiple of 12")
    items: list[Item] = []
    for off in range(item_section.start, item_section.end, 12):
        type_flags, data_off, count = struct.unpack_from("<III", buf, off)
        items.append(Item(type_flags & 0x00FFFFFF, data_off, count))
    return items
def extract_convex_pieces(buf: bytes) -> tuple[list[ConvexPiece], dict]:
    if len(buf) < 16 or b"TAG0" not in buf[:16] or b"SDKV20200200" not in buf[:64]:
        raise ValueError("Not a supported Havok 2020.2 TAG0 file")

    sections = walk_sections(buf)
    # First matching sections are the top-level DATA and nested type/index data.
    by_tag: dict[bytes, list[Section]] = {}
    for sec in sections:
        by_tag.setdefault(sec.tag, []).append(sec)

    required = (b"DATA", b"TST1", b"TNA1", b"ITEM")
    missing = [tag.decode("ascii") for tag in required if tag not in by_tag]
    if missing:
        raise ValueError("Missing Tagfile section(s): " + ", ".join(missing))

    data = by_tag[b"DATA"][0]
    tst = by_tag[b"TST1"][0]
    tna = by_tag[b"TNA1"][0]
    item_sec = by_tag[b"ITEM"][0]

    type_names = parse_type_names(buf, tna, tst)
    items = parse_items(buf, item_sec)

    def item_name(item: Item) -> str:
        return type_names[item.type_index] if item.type_index < len(type_names) else ""

    pieces: list[ConvexPiece] = []
    signatures = 0
    invalid = 0
    i = 0
    while i < len(items):
        # Known Havok 2020.2 convex shape item run:
        # hkFloat3(V), hkVector4(F planes), Face(F), hkUint8(loop bytes).
        if (item_name(items[i]) == "hkFloat3" and i + 3 < len(items)
                and item_name(items[i + 1]) == "hkVector4"
                and item_name(items[i + 2]) == "hknpConvexHull::Face"
                and item_name(items[i + 3]) == "hkUint8"):
            signatures += 1
            vit, fit, uit = items[i], items[i + 2], items[i + 3]
            v_count = vit.count
            f_count = fit.count
            # A 3-vertex/1-face hull is a valid triangle primitive. The old
            # prototype incorrectly discarded all such small convex shapes.
            if v_count < 3 or v_count > 100_000 or f_count < 1 or f_count > 200_000:
                invalid += 1
                i += 4
                continue

            vertices: list[tuple[float, float, float]] = []
            valid = True
            for j in range(v_count):
                base = data.start + vit.offset + j * 12
                xyz = (le_f32(buf, base), le_f32(buf, base + 4), le_f32(buf, base + 8))
                if any(v is None or not math.isfinite(v) for v in xyz):
                    valid = False
                    break
                vertices.append((float(xyz[0]), float(xyz[1]), float(xyz[2])))

            triangles: list[tuple[int, int, int]] = []
            idx_lo = data.start + uit.offset
            idx_hi = idx_lo + uit.count
            if idx_lo < data.start or idx_hi > data.end:
                valid = False
            if valid:
                for face_index in range(f_count):
                    face_off = data.start + fit.offset + face_index * 4
                    if face_off < data.start or face_off + 4 > data.end:
                        valid = False
                        break
                    first_index, nverts, _flags = struct.unpack_from("<HBB", buf, face_off)
                    if nverts < 3 or idx_lo + first_index + nverts > idx_hi:
                        continue
                    loop = buf[idx_lo + first_index:idx_lo + first_index + nverts]
                    a = int(loop[0])
                    for k in range(1, nverts - 1):
                        b = int(loop[k])
                        c = int(loop[k + 1])
                        if max(a, b, c) >= len(vertices):
                            valid = False
                            break
                        triangles.append((a, b, c))
                    if not valid:
                        break

            if valid and vertices and triangles:
                pieces.append(ConvexPiece(
                    vertices, triangles, kind="convex_hull",
                    source_item=i, label=f"convex_hull_item_{i}",
                ))
            else:
                invalid += 1
            i += 4
        else:
            i += 1

    # Record static-mesh shape markers here; the WoT 2020.2 compressed mesh
    # arrays are decoded by extract_compressed_mesh_pieces() below.
    static_mesh_markers = sum(1 for name in type_names if "hkcdStaticMeshTree" in name)
    static_mesh_items: dict[str, int] = {}
    for item in items:
        name = item_name(item)
        if "hkcdStaticMeshTree" in name or "CompressedMeshShape" in name:
            static_mesh_items[name] = static_mesh_items.get(name, 0) + item.count
    material_names = extract_material_names(buf, data, items, type_names)
    item_type_counts = Counter(item_name(item) for item in items)
    metadata = {
        "file_bytes": len(buf),
        "havok_version": "2020.2.0",
        "tag_sections": {k.decode("ascii", errors="replace"): len(v) for k, v in by_tag.items()},
        "type_table_entries": len(type_names),
        "item_records": len(items),
        "item_type_counts": dict(sorted(item_type_counts.items())),
        "convex_signature_runs": signatures,
        "convex_pieces_decoded": len(pieces),
        "invalid_convex_runs": invalid,
        "static_mesh_tree_type_markers": static_mesh_markers,
        "static_mesh_tree_items": static_mesh_items,
        "legacy_material_names": material_names,
        "decoded_vertices": sum(len(p.vertices) for p in pieces),
        "decoded_triangles": sum(len(p.triangles) for p in pieces),
    }
    return pieces, metadata

def read_havok_packed_integer(buf: bytes, pos: int, end: int) -> tuple[int, int]:
    if pos >= end:
        raise ValueError("Packed integer exceeds Havok section")
    first = buf[pos]
    if first < 0x80:
        size, mask, skip = 1, 0x7F, 0
    elif first < 0xC0:
        size, mask, skip = 2, 0x3FFF, 0
    elif first < 0xE0:
        size, mask, skip = 3, 0x1FFFFF, 0
    elif first < 0xE8:
        size, mask, skip = 4, 0x0FFFFFFF, 0
    elif first < 0xF0:
        size, mask, skip = 5, 0x07FFFFFFFF, 0
    elif first < 0xF8:
        size, mask, skip = 8, 0x7FFFFFFFFFFFFFF, 0
    else:
        size, mask, skip = 9, 0xFFFFFFFFFFFFFFFF, 1
    if pos + size > end:
        raise ValueError("Truncated Havok packed integer")
    value = int.from_bytes(buf[pos + skip:pos + size], "big") & mask
    return value, pos + size


class HavokTag0Graph:
    """Small reflection-driven reader for WoT 2020.2 ITEM references."""

    def __init__(self, buf: bytes):
        self.buf = buf
        by_tag: dict[bytes, list[Section]] = defaultdict(list)
        for section in walk_sections(buf):
            by_tag[section.tag].append(section)
        required = (b"DATA", b"TST1", b"TNA1", b"FST1", b"TBDY", b"ITEM")
        missing = [tag.decode("ascii") for tag in required if tag not in by_tag]
        if missing:
            raise ValueError("Missing Havok graph section(s): " + ", ".join(missing))
        self.data = by_tag[b"DATA"][0]
        self.types = self._parse_types(by_tag)
        item_section = by_tag[b"ITEM"][0]
        if (item_section.end - item_section.start) % 12:
            raise ValueError("Invalid Havok ITEM table size")
        self.items = []
        for off in range(item_section.start, item_section.end, 12):
            type_flags, data_offset, count = struct.unpack_from("<III", buf, off)
            type_index = type_flags & 0x00FFFFFF
            if type_index >= len(self.types):
                raise ValueError("Havok ITEM references invalid TYPE index")
            type_info = self.types[type_index]
            stride = type_info.get("resolved_size")
            estimated = stride * count if isinstance(stride, int) else None
            self.items.append({
                "index": len(self.items),
                "type_index": type_index,
                "type": type_info["name"],
                "offset": data_offset,
                "count": count,
                "stride": stride,
                "estimated_bytes": estimated,
                "within_data": (
                    data_offset <= self.data.end - self.data.start
                    and (estimated is None or data_offset + estimated <= self.data.end - self.data.start)
                ),
            })
        self._cache: dict[int, list[Any]] = {}

    def _parse_types(self, by_tag: dict[bytes, list[Section]]) -> list[dict]:
        tst = self.buf[by_tag[b"TST1"][0].start:by_tag[b"TST1"][0].end]
        fst = self.buf[by_tag[b"FST1"][0].start:by_tag[b"FST1"][0].end]
        type_strings = [x.decode("utf-8", "replace") for x in tst.split(b"\0")[:-1]]
        field_strings = [x.decode("utf-8", "replace") for x in fst.split(b"\0")[:-1]]
        tna = by_tag[b"TNA1"][0]
        count, pos = read_havok_packed_integer(self.buf, tna.start, tna.end)
        if count < 1 or count > 1_000_000:
            raise ValueError("Invalid Havok type count")
        types: list[dict] = [{"index": 0, "name": "<void>", "members": [], "templates": []}]
        for index in range(1, count):
            name_index, pos = read_havok_packed_integer(self.buf, pos, tna.end)
            template_count, pos = read_havok_packed_integer(self.buf, pos, tna.end)
            if name_index >= len(type_strings) or template_count > 200:
                raise ValueError("Invalid Havok TNA1 entry")
            templates = []
            for _ in range(template_count):
                template_name, pos = read_havok_packed_integer(self.buf, pos, tna.end)
                template_value, pos = read_havok_packed_integer(self.buf, pos, tna.end)
                if template_name >= len(type_strings):
                    raise ValueError("Invalid Havok template name")
                templates.append({"name": type_strings[template_name], "value": template_value})
            types.append({
                "index": index,
                "name": type_strings[name_index],
                "members": [],
                "templates": templates,
            })

        tbdy = by_tag[b"TBDY"][0]
        pos = tbdy.start
        while pos < tbdy.end:
            type_index, pos = read_havok_packed_integer(self.buf, pos, tbdy.end)
            if type_index == 0:
                continue
            if type_index >= len(types):
                raise ValueError("Havok TBDY references invalid type")
            parent, pos = read_havok_packed_integer(self.buf, pos, tbdy.end)
            options, pos = read_havok_packed_integer(self.buf, pos, tbdy.end)
            if parent >= len(types):
                raise ValueError("Havok type parent is out of range")
            type_info = types[type_index]
            type_info["parent"] = parent
            if options & 1:
                type_info["format"], pos = read_havok_packed_integer(self.buf, pos, tbdy.end)
            if options & 2:
                type_info["subtype"], pos = read_havok_packed_integer(self.buf, pos, tbdy.end)
            if options & 4:
                type_info["version"], pos = read_havok_packed_integer(self.buf, pos, tbdy.end)
            if options & 8:
                type_info["size"], pos = read_havok_packed_integer(self.buf, pos, tbdy.end)
                type_info["align"], pos = read_havok_packed_integer(self.buf, pos, tbdy.end)
            if options & 16:
                type_info["flags"], pos = read_havok_packed_integer(self.buf, pos, tbdy.end)
            if options & 32:
                raw_member_count, pos = read_havok_packed_integer(self.buf, pos, tbdy.end)
                member_count = raw_member_count & 0xFFFF
                if member_count > 10000:
                    raise ValueError("Unreasonable Havok member count")
                for _ in range(member_count):
                    name_index, pos = read_havok_packed_integer(self.buf, pos, tbdy.end)
                    flags, pos = read_havok_packed_integer(self.buf, pos, tbdy.end)
                    if flags & 0x80:
                        _, pos = read_havok_packed_integer(self.buf, pos, tbdy.end)
                    offset, pos = read_havok_packed_integer(self.buf, pos, tbdy.end)
                    member_type, pos = read_havok_packed_integer(self.buf, pos, tbdy.end)
                    if name_index >= len(field_strings) or member_type >= len(types):
                        raise ValueError("Invalid Havok class member")
                    type_info["members"].append({
                        "name": field_strings[name_index],
                        "offset": offset,
                        "type_index": member_type,
                    })
            if options & 64:
                interface_count, pos = read_havok_packed_integer(self.buf, pos, tbdy.end)
                if interface_count > 10000:
                    raise ValueError("Unreasonable Havok interface count")
                for _ in range(interface_count):
                    _, pos = read_havok_packed_integer(self.buf, pos, tbdy.end)
                    _, pos = read_havok_packed_integer(self.buf, pos, tbdy.end)
            if options & 128:
                _, pos = read_havok_packed_integer(self.buf, pos, tbdy.end)

        def inherited(type_info: dict, key: str):
            current = type_info
            visited = set()
            while current is not None and current["index"] not in visited:
                visited.add(current["index"])
                if key in current and (key != "format" or current[key]):
                    return current[key]
                parent_index = current.get("parent", 0)
                current = types[parent_index] if parent_index and parent_index < len(types) else None
            return None

        for type_info in types[1:]:
            type_info["resolved_format"] = inherited(type_info, "format") or 0
            type_info["resolved_size"] = inherited(type_info, "size")
        return types

    def type_name(self, item_index: int) -> str:
        if not 0 <= item_index < len(self.items):
            return "<out-of-range>"
        return self.items[item_index]["type"]

    def item(self, item_index: int) -> dict:
        if not isinstance(item_index, int) or item_index <= 0 or item_index >= len(self.items):
            raise ValueError(f"Invalid Havok ITEM reference: {item_index!r}")
        item = self.items[item_index]
        if not item["within_data"]:
            raise ValueError(f"Havok ITEM {item_index} lies outside DATA")
        return item

    def _all_members(self, type_info: dict) -> list[dict]:
        chain = []
        visited = set()
        current = type_info
        while current is not None and current["index"] not in visited:
            visited.add(current["index"])
            chain.append(current)
            parent = current.get("parent", 0)
            current = self.types[parent] if parent and parent < len(self.types) else None
        members = []
        for row in reversed(chain):
            members.extend(row["members"])
        return members

    def _decode(self, offset: int, type_index: int, depth: int = 0):
        if depth > 8 or not 0 < type_index < len(self.types):
            return {}
        type_info = self.types[type_index]
        size = type_info.get("resolved_size")
        if not isinstance(size, int) or size <= 0 or size > 65536:
            return {}
        if offset < self.data.start or offset + size > self.data.end:
            raise ValueError("Havok field lies outside DATA")
        fmt = type_info.get("resolved_format", 0)
        kind = fmt & 0x1F
        name = type_info["name"]
        if name == "hkHalf16" and size == 2:
            raw = struct.unpack_from("<H", self.buf, offset)[0]
            return struct.unpack("<f", struct.pack("<I", raw << 16))[0]
        if kind == 2 and size == 1:
            return bool(self.buf[offset])
        if kind == 4 and size in (1, 2, 4, 8):
            return int.from_bytes(self.buf[offset:offset + size], "little", signed=bool(fmt & 0x200))
        if kind == 5 and size in (4, 8):
            value = struct.unpack_from("<f" if size == 4 else "<d", self.buf, offset)[0]
            return value if math.isfinite(value) else None
        if kind in (3, 6) or (kind == 8 and not (fmt & 0x20)):
            if size == 4:
                return {"item_ref": struct.unpack_from("<I", self.buf, offset)[0]}
        if kind in (8, 9) and (kind == 9 or (fmt & 0x20)):
            subtype = type_info.get("subtype")
            element_count = fmt >> 8
            if isinstance(subtype, int) and 0 < subtype < len(self.types) and 0 < element_count <= 32:
                element_size = self.types[subtype].get("resolved_size")
                if isinstance(element_size, int) and element_size > 0 and element_size * element_count <= size:
                    return [
                        self._decode(offset + i * element_size, subtype, depth + 1)
                        for i in range(element_count)
                    ]
        if kind == 7:
            fields = {}
            for member in self._all_members(type_info):
                member_type = member["type_index"]
                rel = member["offset"]
                if 0 < member_type < len(self.types):
                    member_size = self.types[member_type].get("resolved_size")
                    if isinstance(member_size, int) and 0 <= rel and rel + member_size <= size:
                        fields[member["name"]] = self._decode(offset + rel, member_type, depth + 1)
            if fields:
                return fields
        return {"raw_hex": self.buf[offset:offset + size].hex(), "undecoded": True}

    def read(self, item_index: int) -> list[Any]:
        if not item_index:
            return []
        if item_index not in self._cache:
            item = self.item(item_index)
            stride = item["stride"]
            if not isinstance(stride, int) or stride <= 0 or item["count"] > 100000:
                raise ValueError(f"Invalid Havok ITEM {item_index} array layout")
            start = self.data.start + item["offset"]
            end = start + stride * item["count"]
            if start < self.data.start or end > self.data.end:
                raise ValueError(f"Havok ITEM {item_index} exceeds DATA")
            self._cache[item_index] = [
                self._decode(start + index * stride, item["type_index"])
                for index in range(item["count"])
            ]
        return self._cache[item_index]

    @staticmethod
    def ref(obj: Any, field: str) -> int:
        value = obj.get(field) if isinstance(obj, dict) else None
        return value.get("item_ref", 0) if isinstance(value, dict) else 0

    def string(self, item_index: int) -> str:
        if not item_index:
            return ""
        item = self.item(item_index)
        stride = item["stride"] or 1
        start = self.data.start + item["offset"]
        raw = self.buf[start:start + item["count"] * stride].split(b"\0", 1)[0]
        return raw.decode("utf-8", "replace")

    def collision_inventory(self) -> dict:
        roots = [item["index"] for item in self.items if item["type"] == "hkRootLevelContainer"]
        if not roots:
            raise ValueError("No hkRootLevelContainer in Havok file")
        modules = []
        selected_data: set[int] = set()

        def reference_paths(value: Any, prefix: str = "") -> list[dict]:
            found = []
            if isinstance(value, dict):
                if "item_ref" in value:
                    found.append({"path": prefix, "item": value["item_ref"]})
                else:
                    for key, child in value.items():
                        found.extend(reference_paths(child, f"{prefix}.{key}" if prefix else key))
            elif isinstance(value, list):
                for index, child in enumerate(value):
                    found.extend(reference_paths(child, f"{prefix}[{index}]"))
            return found

        def walk_shape(shape_ref: int, body: dict, visited: set[int], out: set[int],
                       shape_rows: list[dict], instance_path: Optional[list[dict]] = None):
            if not shape_ref:
                return
            if shape_ref in visited:
                raise ValueError(
                    f"Havok collision shape graph contains a cycle at ITEM {shape_ref}"
                )
            if len(visited) > 48:
                raise ValueError(
                    f"Havok collision shape graph exceeds maximum depth of 49 at ITEM {shape_ref}"
                )
            visited = visited | {shape_ref}
            shape_item = self.item(shape_ref)
            entries = self.read(shape_ref)
            shape_row = {
                "item": shape_ref,
                "type": shape_item["type"],
                "item_refs": reference_paths(entries),
                "entries": entries,
                "first_entry": entries[0] if entries else {},
                "instance_path": list(instance_path or []),
            }
            shape_rows.append(shape_row)
            if shape_item["type"] == "hknpCompressedMeshShape":
                data_refs = []
                for entry in entries:
                    data_ref = self.ref(entry, "data")
                    if data_ref:
                        out.add(data_ref)
                        if data_ref not in data_refs:
                            data_refs.append(data_ref)
                    interior = entry.get("triangleIsInterior", {})
                    words_ref = self.ref(interior, "words")
                    num_bits = int(interior.get("numBits", 0) or 0)
                    words = self.read(words_ref) if words_ref else []
                    masked_words = []
                    remaining = num_bits
                    set_bits = 0
                    first_triangle_set_bits = 0
                    triangle_count = int(entry.get("numTriangles", 0) or 0)
                    triangle_bits_remaining = min(triangle_count, num_bits)
                    for word in words:
                        width = min(32, max(0, remaining))
                        mask = (1 << width) - 1 if width else 0
                        value = int(word) & mask
                        masked_words.append(value)
                        set_bits += value.bit_count()
                        triangle_width = min(32, max(0, triangle_bits_remaining))
                        triangle_mask = (1 << triangle_width) - 1 if triangle_width else 0
                        first_triangle_set_bits += (int(word) & triangle_mask).bit_count()
                        triangle_bits_remaining -= triangle_width
                        remaining -= width
                    shape_row["triangle_interior"] = {
                        "num_bits": num_bits,
                        "triangle_count": triangle_count,
                        "word_item": words_ref,
                        "word_count": len(words),
                        "set_bits": set_bits,
                        "clear_bits": max(num_bits - set_bits, 0),
                        "first_triangle_set_bits": first_triangle_set_bits,
                        "first_triangle_clear_bits": max(min(triangle_count, num_bits) - first_triangle_set_bits, 0),
                        "tail_set_bits": set_bits - first_triangle_set_bits,
                        "first_words": masked_words[:16],
                    }
                shape_row["data_items"] = data_refs
            elif shape_item["type"] == "hknpCompoundShape":
                shape_row["instances"] = []
                for entry in entries:
                    instances = self.ref(entry.get("instances", {}), "elements")
                    if not instances:
                        continue
                    for instance_index, instance in enumerate(self.read(instances)):
                        child_shape = self.ref(instance, "shape")
                        shape_row["instances"].append({
                            "element": instance_index,
                            "shape_item": child_shape,
                            "shape_type": self.type_name(child_shape) if child_shape else "",
                            "fields": instance,
                        })
                        walk_shape(
                            child_shape, body, visited, out, shape_rows,
                            (instance_path or []) + [instance],
                        )

        for root_index in roots:
            for variant in self.read(root_index)[0:1]:
                variants_ref = self.ref(variant, "namedVariants")
                for named_variant in self.read(variants_ref):
                    container_ref = self.ref(named_variant, "variant")
                    if not container_ref:
                        continue
                    container_rows = self.read(container_ref)
                    if not container_rows:
                        continue
                    container = container_rows[0]
                    handle_array = self.ref(container, "resourceHandles")
                    for handle_ptr in self.read(handle_array):
                        handle_index = handle_ptr.get("item_ref", 0) if isinstance(handle_ptr, dict) else 0
                        if not handle_index and isinstance(handle_ptr, dict):
                            handle_index = self.ref(handle_ptr, "$")
                        if not handle_index:
                            continue
                        handle_rows = self.read(handle_index)
                        if not handle_rows:
                            continue
                        handle = handle_rows[0]
                        resource_name = self.string(self.ref(handle, "name"))
                        resource_index = self.ref(handle, "variant")
                        resource_type = self.type_name(resource_index) if resource_index else ""
                        systems = []
                        if resource_type == "hknpPhysicsSystemData":
                            for system in self.read(resource_index):
                                body_array = self.ref(system, "bodyCinfos")
                                body_details = []
                                for body_index, body in enumerate(self.read(body_array)):
                                    body_shape = self.ref(body, "shape")
                                    body_data: set[int] = set()
                                    shape_rows: list[dict] = []
                                    walk_shape(body_shape, body, set(), body_data, shape_rows)
                                    body_details.append({
                                        "element": body_index,
                                        "name": self.string(self.ref(body, "name")),
                                        "motion_type": body.get("motionType"),
                                        "material_id": body.get("materialId"),
                                        "motion_properties_id": body.get("motionPropertiesId"),
                                        "field_names": sorted(body.keys()),
                                        "pose_fields": {
                                            name: body[name] for name in body
                                            if name.casefold() in {
                                                "position", "orientation", "rotation",
                                                "translation", "transform"
                                            }
                                        },
                                        "shape_item": body_shape,
                                        "shape_type": self.type_name(body_shape) if body_shape else "",
                                        "shape_graph": shape_rows,
                                        "shape_data_items": sorted(body_data),
                                    })
                                    if resource_name.casefold() == "collision physics data":
                                        selected_data.update(body_data)
                                systems.append({
                                    "item": resource_index,
                                    "body_array": body_array,
                                    "bodies": body_details,
                                })
                        resource_preview = []
                        body_flags = []
                        if resource_type != "hknpPhysicsSystemData" and resource_index:
                            resource_preview = self.read(resource_index)[:8]
                            if resource_type == "HKBodyFlagsData" and resource_preview:
                                flags_ref = self.ref(resource_preview[0], "flags_")
                                for flag in self.read(flags_ref):
                                    body_flags.append({
                                        "name": self.string(self.ref(flag, "name")),
                                        "collisionFlags": flag.get("collisionFlags"),
                                        "normalMatKind": flag.get("normalMatKind"),
                                        "destroyedMatKind": flag.get("destroyedMatKind"),
                                    })
                        modules.append({
                            "variant_name": self.string(self.ref(named_variant, "name")),
                            "resource_name": resource_name,
                            "resource_item": resource_index,
                            "resource_type": resource_type,
                            "resource_preview": resource_preview,
                            "body_flags": body_flags,
                            "systems": systems,
                        })
        return {
            "modules": modules,
            "collision_shape_data_items": sorted(selected_data),
        }

def extract_compressed_mesh_pieces(buf: bytes, selected_data_items: Optional[Set[int]] = None) -> tuple[list[ConvexPiece], dict]:
    """Decode WoT Havok 2020.2 hkcd compressed static-mesh shape data.

    This is based on the 2020.2 item-reference layout observed in WoT samples:
    hknpCompressedMeshShapeData -> Section/Primitive/shared-index/packed-vertex/
    shared-vertex/PrimitiveDataRun ITEM arrays. Local vertices use 11/11/10-bit
    quantization and shared vertices use 21/21/22-bit quantization.

    PrimitiveDataRun is retained losslessly as raw metadata for material mapping;
    it is not guessed into per-triangle material IDs here. Special custom/dead
    records are counted and retained in metadata rather than misread as triangles.
    """
    if len(buf) < 16 or b"TAG0" not in buf[:16] or b"SDKV20200200" not in buf[:64]:
        raise ValueError("Not a supported Havok 2020.2 TAG0 file")
    by_tag: dict[bytes, list[Section]] = {}
    for sec in walk_sections(buf):
        by_tag.setdefault(sec.tag, []).append(sec)
    required = (b"DATA", b"TST1", b"TNA1", b"ITEM")
    missing = [tag.decode("ascii") for tag in required if tag not in by_tag]
    if missing:
        raise ValueError("Missing Tagfile section(s): " + ", ".join(missing))
    data = by_tag[b"DATA"][0]
    type_names = parse_type_names(buf, by_tag[b"TNA1"][0], by_tag[b"TST1"][0])
    items = parse_items(buf, by_tag[b"ITEM"][0])

    def type_name(item_index: int) -> str:
        if item_index < 0 or item_index >= len(items):
            return "<out-of-range>"
        ti = items[item_index].type_index
        return type_names[ti] if ti < len(type_names) else "<invalid-type>"

    def unpack_array(item_index: int, code: str, expected_type: Optional[str] = None):
        if item_index < 0 or item_index >= len(items):
            raise ValueError(f"array ITEM reference {item_index} is out of range")
        item = items[item_index]
        if expected_type and item.count and type_name(item_index) != expected_type:
            raise ValueError(
                f"ITEM {item_index} expected {expected_type}, got {type_name(item_index)}"
            )
        size = struct.calcsize("<" + code)
        start = data.start + item.offset
        end = start + item.count * size
        if item.count < 0 or start < data.start or end > data.end:
            raise ValueError(f"ITEM {item_index} array lies outside DATA")
        return list(struct.unpack_from("<" + code, buf, start + i * size)[0]
                    for i in range(item.count))

    pieces: list[ConvexPiece] = []
    data_objects = 0
    sections_total = 0
    primitive_total = 0
    triangles_total = 0
    custom_total = 0
    dead_total = 0
    errors: list[dict] = []
    runs_summary: list[dict] = []
    section_layout_summary: list[dict] = []
    shape_data_summary: list[dict] = []

    for data_item_index, shape_item in enumerate(items):
        if type_name(data_item_index) != "hknpCompressedMeshShapeData":
            continue
        if selected_data_items is not None and data_item_index not in selected_data_items:
            continue
        data_objects += 1
        try:
            shape_off = data.start + shape_item.offset
            if shape_item.count != 1 or shape_off < data.start or shape_off + 0xD0 > data.end:
                raise ValueError("compressed shape data record has an invalid size/count")
            refs = {
                0x40: struct.unpack_from("<I", buf, shape_off + 0x40)[0],
                0x44: struct.unpack_from("<I", buf, shape_off + 0x44)[0],
                0x48: struct.unpack_from("<I", buf, shape_off + 0x48)[0],
                0x4C: struct.unpack_from("<I", buf, shape_off + 0x4C)[0],
                0x50: struct.unpack_from("<I", buf, shape_off + 0x50)[0],
                0x54: struct.unpack_from("<I", buf, shape_off + 0x54)[0],
            }
            section_item_index = refs[0x40]
            primitive_item_index = refs[0x44]
            shared_index_item_index = refs[0x48]
            packed_vertex_item_index = refs[0x4C]
            shared_vertex_item_index = refs[0x50]
            run_item_index = refs[0x54]
            if type_name(section_item_index) != "hkcdStaticMeshTree::Section":
                raise ValueError("Section reference does not point to hkcdStaticMeshTree::Section")
            if type_name(primitive_item_index) != "hkcdStaticMeshTree::Primitive":
                raise ValueError("Primitive reference does not point to hkcdStaticMeshTree::Primitive")
            if type_name(run_item_index) != "hkcdDefaultStaticMeshTree::PrimitiveDataRun":
                raise ValueError("PrimitiveDataRun reference has an unexpected type")

            section_item = items[section_item_index]
            primitive_item = items[primitive_item_index]
            shared_index_item = items[shared_index_item_index]
            packed_vertex_item = items[packed_vertex_item_index]
            shared_vertex_item = items[shared_vertex_item_index]
            run_item = items[run_item_index]
            shape_data_summary.append({
                "shape_data_item": data_item_index,
                "shape_data_offset": shape_item.offset,
                "section_item": section_item_index,
                "section_count": section_item.count,
                "primitive_item": primitive_item_index,
                "primitive_count": primitive_item.count,
                "shared_index_item": shared_index_item_index,
                "shared_index_count": shared_index_item.count,
                "packed_vertex_item": packed_vertex_item_index,
                "packed_vertex_count": packed_vertex_item.count,
                "shared_vertex_item": shared_vertex_item_index,
                "shared_vertex_count": shared_vertex_item.count,
                "run_item": run_item_index,
                "run_count": run_item.count,
            })
            if section_item.count * 0x60 > data.end - (data.start + section_item.offset):
                raise ValueError("section array exceeds DATA")
            if primitive_item.count * 4 > data.end - (data.start + primitive_item.offset):
                raise ValueError("primitive array exceeds DATA")
            if run_item.count * 16 > data.end - (data.start + run_item.offset):
                raise ValueError("PrimitiveDataRun array exceeds DATA")

            shared_indices = unpack_array(shared_index_item_index, "H", "hkUint16")
            packed_vertices = unpack_array(packed_vertex_item_index, "I", "unsigned int")
            shared_vertices = unpack_array(shared_vertex_item_index, "Q", "unsigned long long")
            primitive_start = data.start + primitive_item.offset
            primitive_records = [
                struct.unpack_from("<4B", buf, primitive_start + i * 4)
                for i in range(primitive_item.count)
            ]
            run_start = data.start + run_item.offset
            for run_index in range(run_item.count):
                raw_run = buf[run_start + run_index * 16:run_start + (run_index + 1) * 16]
                runs_summary.append({
                    "shape_data_item": data_item_index,
                    "run_index": run_index,
                    "raw_hex": raw_run.hex(),
                })

            domain_min = struct.unpack_from("<3f", buf, shape_off + 0x10)
            domain_max = struct.unpack_from("<3f", buf, shape_off + 0x20)
            if not all(math.isfinite(x) for x in (*domain_min, *domain_max)):
                raise ValueError("compressed mesh domain contains non-finite bounds")
            section_start = data.start + section_item.offset
            mesh_vertices: list[tuple[float, float, float]] = []
            vertex_lookup: dict[tuple[float, float, float], int] = {}
            mesh_triangles: list[tuple[int, int, int]] = []
            mesh_custom = 0
            mesh_dead = 0
            mesh_primitive_count = 0

            def add_vertex(point: tuple[float, float, float]) -> int:
                # Exact coordinates are deterministic; de-duplicate shared vertices
                # across sections inside the same shapeData object.
                key = tuple(0.0 if value == 0.0 else float(value) for value in point)
                found = vertex_lookup.get(key)
                if found is not None:
                    return found
                idx = len(mesh_vertices)
                mesh_vertices.append(key)
                vertex_lookup[key] = idx
                return idx

            for section_index in range(section_item.count):
                so = section_start + section_index * 0x60
                codec = struct.unpack_from("<6f", buf, so + 0x30)
                first_packed, first_shared, first_primitive, first_run = struct.unpack_from(
                    "<4I", buf, so + 0x48
                )
                num_packed, num_primitives = struct.unpack_from("<BB", buf, so + 0x58)
                page = struct.unpack_from("<H", buf, so + 0x5E)[0]
                next_shared = (
                    struct.unpack_from("<I", buf, section_start + (section_index + 1) * 0x60 + 0x4C)[0]
                    if section_index + 1 < section_item.count else shared_index_item.count
                )
                shared_count = next_shared - first_shared
                section_layout_summary.append({
                    "shape_data_item": data_item_index,
                    "section": section_index,
                    "raw_first_packed": first_packed,
                    "raw_first_shared": first_shared,
                    "raw_first_primitive": first_primitive,
                    "raw_first_run": first_run,
                    "num_packed": num_packed,
                    "num_primitives": num_primitives,
                    "next_shared": next_shared,
                    "shared_count": shared_count,
                    "page": page,
                })
                if shared_count < 0:
                    raise ValueError(f"section {section_index} has decreasing shared-vertex offsets")
                if first_packed + num_packed > len(packed_vertices):
                    raise ValueError(f"section {section_index} packed vertex range exceeds array")
                if first_shared + shared_count > len(shared_indices):
                    raise ValueError(f"section {section_index} shared-index range exceeds array")
                if first_primitive + num_primitives > len(primitive_records):
                    raise ValueError(f"section {section_index} primitive range exceeds array")
                if first_run > run_item.count:
                    raise ValueError(f"section {section_index} primitive-data-run index exceeds array")

                def decode_vertex(local_index: int) -> tuple[float, float, float]:
                    if local_index < 0 or local_index >= num_packed + shared_count:
                        raise ValueError(
                            f"section {section_index} local vertex {local_index} exceeds "
                            f"{num_packed}+{shared_count}"
                        )
                    if local_index < num_packed:
                        code = packed_vertices[first_packed + local_index]
                        xyz = (
                            codec[0] + (code & 0x7FF) * codec[3],
                            codec[1] + ((code >> 11) & 0x7FF) * codec[4],
                            codec[2] + ((code >> 22) & 0x3FF) * codec[5],
                        )
                    else:
                        shared_local = local_index - num_packed
                        entry = shared_indices[first_shared + shared_local]
                        global_index = page * 65536 + entry
                        if global_index >= len(shared_vertices):
                            raise ValueError(
                                f"shared vertex index {global_index} exceeds {len(shared_vertices)}"
                            )
                        code = shared_vertices[global_index]
                        span = tuple(domain_max[i] - domain_min[i] for i in range(3))
                        xyz = (
                            domain_min[0] + (code & 0x1FFFFF) / 2097151.0 * span[0],
                            domain_min[1] + ((code >> 21) & 0x1FFFFF) / 2097151.0 * span[1],
                            domain_min[2] + ((code >> 42) & 0x3FFFFF) / 4194303.0 * span[2],
                        )
                    if not all(math.isfinite(value) for value in xyz):
                        raise ValueError("decoded a non-finite vertex")
                    return tuple(float(value) for value in xyz)

                for primitive_index in range(first_primitive, first_primitive + num_primitives):
                    q = primitive_records[primitive_index]
                    mesh_primitive_count += 1
                    if q == (0xDE, 0xAD, 0xDE, 0xAD):
                        mesh_dead += 1
                        continue
                    # WoT stores non-triangle/custom records in the same 4-byte
                    # array; q1==q3 denotes these and must not be interpreted as
                    # vertex indices.
                    if q[1] == q[3]:
                        mesh_custom += 1
                        continue
                    a, b, c = (add_vertex(decode_vertex(v)) for v in q[:3])
                    mesh_triangles.append((a, b, c))
                    if q[2] != q[3]:
                        d = add_vertex(decode_vertex(q[3]))
                        mesh_triangles.append((a, c, d))

            sections_total += section_item.count
            primitive_total += mesh_primitive_count
            custom_total += mesh_custom
            dead_total += mesh_dead
            triangles_total += len(mesh_triangles)
            if mesh_triangles:
                pieces.append(ConvexPiece(
                    mesh_vertices, mesh_triangles,
                    kind="compressed_static_mesh",
                    source_item=data_item_index,
                    label=f"compressed_mesh_data_{data_item_index}",
                ))
        except Exception as exc:
            errors.append({
                "shape_data_item": data_item_index,
                "error": f"{type(exc).__name__}: {exc}",
            })

    metadata = {
        "compressed_mesh_data_objects": data_objects,
        "compressed_mesh_sections": sections_total,
        "compressed_mesh_primitive_records": primitive_total,
        "compressed_mesh_triangles": triangles_total,
        "compressed_mesh_custom_primitives": custom_total,
        "compressed_mesh_dead_primitives": dead_total,
        "compressed_mesh_decoded_objects": len(pieces),
        "compressed_mesh_errors": errors,
        "compressed_mesh_primitive_data_runs": runs_summary,
        "compressed_mesh_section_layout": section_layout_summary,
        "compressed_mesh_shape_data": shape_data_summary,
        "compressed_mesh_status": "decoded" if not errors else "partial",
    }
    return pieces, metadata

def extract_material_names(buf: bytes, data: Section, items: list[Item],
                           type_names: list[str]) -> list[str]:
    """Recover the material ID order used by legacy bsp2_materials XML.

    WoT Havok Tagfiles store these IDs as paired char items: ``s_<name>``
    entries followed by their plain ``<name>`` counterparts. Only pairs are
    accepted, which excludes similarly named body/shape labels such as
    ``s_rightTrack_dash``.
    """
    prefixed: list[str] = []
    plain: set[str] = set()
    for item in items:
        if item.type_index >= len(type_names) or type_names[item.type_index] != "char":
            continue
        if item.count < 2 or item.count > 256:
            continue
        start = data.start + item.offset
        end = start + item.count
        if start < data.start or end > data.end:
            continue
        raw = buf[start:end].split(b"\0", 1)[0]
        if not raw:
            continue
        try:
            value = raw.decode("utf-8", errors="strict").strip()
        except UnicodeDecodeError:
            continue
        if not value or any(ord(ch) < 32 or ord(ch) > 126 for ch in value):
            continue
        if value.startswith("s_"):
            prefixed.append(value[2:])
        else:
            plain.add(value)

    result: list[str] = []
    seen: set[str] = set()
    for name in prefixed:
        if name in plain and name not in seen:
            result.append(name)
            seen.add(name)
    return result


def extract_collision_shape_data_items(buf: bytes) -> dict:
    return HavokTag0Graph(buf).collision_inventory()


def load_havok_parser():
    """Return the bundled Havok parser API (no external sidecar required)."""
    return SimpleNamespace(
        extract_convex_pieces=extract_convex_pieces,
        extract_compressed_mesh_pieces=extract_compressed_mesh_pieces,
        extract_material_names=extract_material_names,
        extract_collision_shape_data_items=extract_collision_shape_data_items,
    )

def clean_parts(name: str) -> tuple[str, ...]:
    return tuple(p for p in name.replace("\\", "/").split("/") if p not in ("", "."))


def is_excluded_path(name: str) -> bool:
    return any(p.casefold() in {"_skins", "camouflage"} for p in clean_parts(name))


def canonical_vehicle_id(value: str) -> Optional[str]:
    candidate = value.strip().strip("\ufeff")
    if not VEHICLE_ID_RE.fullmatch(candidate):
        return None
    if candidate.casefold() in GLOBAL_NON_VEHICLE_DIRS:
        return None
    return candidate


def find_vehicle_root(parts: tuple[str, ...]) -> Optional[tuple[str, tuple[str, ...]]]:
    if not parts or any(p in {".."} for p in parts) or is_excluded_path("/".join(parts)):
        return None
    low = tuple(p.casefold() for p in parts)
    for i, part in enumerate(low[:-1]):
        if part not in VEHICLE_BRANCHES or i < 1:
            continue
        model_id = canonical_vehicle_id(parts[i - 1])
        if model_id is None:
            continue
        # For a canonical vehicles/<nation>/<ID>/<branch> tree, require both
        # the vehicles root and the nation component. Extracted test trees that
        # start directly at <ID>/<branch> are also accepted.
        vehicles_indexes = [n for n, token in enumerate(low[:i]) if token == "vehicles"]
        if vehicles_indexes:
            vehicles_index = vehicles_indexes[-1]
            if i - 1 < vehicles_index + 2:
                continue
            if low[i - 2] in GLOBAL_NON_VEHICLE_DIRS:
                continue
        root_parts = parts[:i]
        return model_id, root_parts
    return None


def is_excluded_vehicle_id(value: str) -> bool:
    """Return whether an ID is a training/story/onboarding or test variant."""
    lowered = value.casefold()
    return lowered.endswith("_t") or any(
        marker in lowered
        for marker in ("dummy", "mapstraining", "storymode", "newonboarding")
    )


def read_model_ids(path: Path) -> list[str]:
    if not path.is_file():
        raise FileNotFoundError(f"Не найден {path}. Создайте input.csv в корне проекта.")
    result, seen = [], set()
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        for row in csv.reader(stream):
            if not row:
                continue
            value = row[0].strip().strip("\ufeff")
            if not value or value.casefold() in {"model_id", "model", "id"}:
                continue
            if value.casefold().endswith(".xml"):
                value = value[:-4]
            normalized = canonical_vehicle_id(value)
            if normalized is None:
                print(f"[WARN] Пропущен некорректный vehicle ID в input.csv: {value!r}", file=sys.stderr)
                continue
            if is_excluded_vehicle_id(normalized):
                print(f"[INFO] Исключена служебная машина из input.csv: {normalized}", file=sys.stderr)
                continue
            key = normalized.casefold()
            if key not in seen:
                result.append(normalized)
                seen.add(key)
    return result


def _package_member_parts(package: Path, parts: tuple[str, ...]) -> tuple[str, ...]:
    """Normalize vehicle ZIPs whose member paths are relative to the tank root.

    Model example archives are often named after the vehicle and contain
    entries such as collision_client/Hull.havok or normal/lod0/Hull.model.
    Their paths must be rooted at vehicles/russian/<archive stem> before the
    regular vehicle-resource discovery logic is applied.
    """
    if find_vehicle_root(parts) is not None:
        return parts
    model_id = canonical_vehicle_id(package.stem)
    if model_id is None or not parts:
        return parts
    first_branch = next(
        (index for index, part in enumerate(parts) if part.casefold() in VEHICLE_BRANCHES),
        None,
    )
    if first_branch != 0:
        return parts
    return ("vehicles", "russian", model_id, *parts)


def index_group_resources_from_package_files(
    packages: list[Path], selected_ids: set[str]
) -> dict[str, dict]:
    """Index selected vehicle resources without retaining their payload bytes."""
    packages = sorted(
        (Path(path) for path in packages if Path(path).is_file()
         and Path(path).suffix.casefold() in {".pkg", ".zip"}),
        key=lambda path: path.as_posix().casefold(),
    )
    if not packages:
        raise FileNotFoundError("Не найдены исходные архивы .pkg/.zip.")

    selected_low = {item.casefold() for item in selected_ids}
    roots: dict[str, tuple[str, tuple[str, ...]]] = {}
    for package in packages:
        try:
            with zipfile.ZipFile(package, "r") as archive:
                for info in archive.infolist():
                    if info.is_dir():
                        continue
                    parts = _package_member_parts(package, clean_parts(info.filename))
                    found = find_vehicle_root(parts)
                    if found is None:
                        continue
                    model_id, root_parts = found
                    if model_id.casefold() in selected_low:
                        roots.setdefault(
                            "/".join(root_parts).casefold(), (model_id, root_parts)
                        )
        except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
            print(f"Не удалось просканировать {package}: {exc}", file=sys.stderr)

    groups: dict[str, dict] = {
        key: {
            "model_id": model_id,
            "raw_root": PurePosixPath(*parts),
            "resources": {},
            "resource_refs": {},
            "sources": [],
        }
        for key, (model_id, parts) in roots.items()
    }

    # Keep only path metadata. Large model and texture payloads are read for
    # one vehicle at a time by load_group_resources().
    for package in packages:
        try:
            with zipfile.ZipFile(package, "r") as archive:
                for info in archive.infolist():
                    if info.is_dir():
                        continue
                    parts = _package_member_parts(package, clean_parts(info.filename))
                    if is_excluded_path("/".join(parts)):
                        continue
                    if PurePosixPath(info.filename).suffix.casefold() not in SOURCE_EXTENSIONS:
                        continue

                    group = None
                    root_length = 0
                    for end in range(len(parts) - 1, 0, -1):
                        candidate = groups.get("/".join(parts[:end]).casefold())
                        if candidate is not None:
                            group = candidate
                            root_length = end
                            break
                    if group is None:
                        continue

                    relative_parts = parts[root_length:]
                    if not relative_parts or ".." in relative_parts:
                        continue
                    relative = PurePosixPath(*relative_parts)
                    resource_key = relative.as_posix().casefold()
                    refs = group["resource_refs"]
                    if resource_key in refs:
                        continue
                    refs[resource_key] = (
                        relative, package, info.filename,
                        f"{package.name}::{info.filename}",
                    )
                    if package.name not in group["sources"]:
                        group["sources"].append(package.name)
        except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
            print(f"Не удалось индексировать ресурсы в {package}: {exc}", file=sys.stderr)
    return groups


def load_group_resources(group: dict) -> dict:
    """Load resource bytes for only one indexed vehicle."""
    references = group.pop("resource_refs", {})
    resources: dict[str, tuple[PurePosixPath, bytes, str]] = {}
    by_package: dict[Path, list[tuple[str, PurePosixPath, str, str]]] = {}
    for key, (relative, package, member, source) in references.items():
        by_package.setdefault(Path(package), []).append(
            (key, relative, member, source)
        )

    for package, items in by_package.items():
        try:
            with zipfile.ZipFile(package, "r") as archive:
                for key, relative, member, source in items:
                    try:
                        resources[key] = (relative, archive.read(member), source)
                    except (OSError, RuntimeError, KeyError, zipfile.BadZipFile) as exc:
                        print(
                            f"Не удалось прочитать {package.name}::{member}: {exc}",
                            file=sys.stderr,
                        )
        except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
            print(f"Не удалось открыть архив {package}: {exc}", file=sys.stderr)
    group["resources"] = resources
    return resources


def load_groups_from_packages(packages_dir: Path, selected_ids: set[str]) -> dict[str, dict]:
    """Discover vehicle resources in a directory of .pkg/.zip source archives."""
    packages = sorted(
        (path for path in packages_dir.rglob("*")
         if path.is_file() and path.suffix.casefold() in {".pkg", ".zip"}),
        key=lambda path: path.as_posix().casefold(),
    )
    return load_groups_from_package_files(packages, selected_ids)


def load_groups_from_package_files(
    packages: list[Path], selected_ids: set[str]
) -> dict[str, dict]:
    """Discover vehicle resources in an explicit collection of source archives."""
    packages = sorted(
        (Path(path) for path in packages if Path(path).is_file()
         and Path(path).suffix.casefold() in {".pkg", ".zip"}),
        key=lambda path: path.as_posix().casefold(),
    )
    if not packages:
        raise FileNotFoundError("Не найдены исходные архивы .pkg/.zip.")
    selected_low = {x.casefold() for x in selected_ids}
    roots: dict[str, tuple[str, tuple[str, ...]]] = {}

    # Pass 1: identify each vehicle root from branch resources.
    for package in packages:
        try:
            with zipfile.ZipFile(package, "r") as archive:
                for info in archive.infolist():
                    if info.is_dir():
                        continue
                    parts = _package_member_parts(package, clean_parts(info.filename))
                    found = find_vehicle_root(parts)
                    if not found:
                        continue
                    model_id, root_parts = found
                    if model_id.casefold() in selected_low:
                        roots["/".join(root_parts).casefold()] = (model_id, root_parts)
        except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
            print(f"[WARN] Не удалось просканировать {package}: {exc}", file=sys.stderr)

    groups: dict[str, dict] = {
        k: {"model_id": model_id, "raw_root": PurePosixPath(*parts), "resources": {}, "sources": []}
        for k, (model_id, parts) in roots.items()
    }

    # Pass 2: collect only files under the selected vehicle roots. Root-level
    # vehicle DDS files are included; _skins and Camouflage are not.
    for package in packages:
        try:
            with zipfile.ZipFile(package, "r") as archive:
                for info in archive.infolist():
                    if info.is_dir():
                        continue
                    member_parts = _package_member_parts(package, clean_parts(info.filename))
                    member = "/".join(member_parts)
                    parts = member_parts
                    if is_excluded_path(member):
                        continue
                    suffix = PurePosixPath(member).suffix.casefold()
                    if suffix not in SOURCE_EXTENSIONS:
                        continue
                    low = member.casefold()
                    for root_key, group in groups.items():
                        prefix = root_key.rstrip("/") + "/"
                        if not low.startswith(prefix):
                            continue
                        rel_text = member[len(prefix):]
                        if not rel_text or ".." in clean_parts(rel_text):
                            continue
                        rel = PurePosixPath(rel_text)
                        key = rel.as_posix().casefold()
                        if key in group["resources"]:
                            continue
                        try:
                            payload = archive.read(info)
                        except (OSError, RuntimeError, zipfile.BadZipFile) as exc:
                            print(f"[WARN] Не удалось прочитать {package.name}::{member}: {exc}", file=sys.stderr)
                            continue
                        group["resources"][key] = (rel, payload, f"{package.name}::{member}")
                        group["sources"].append(package.name)
        except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
            print(f"[WARN] Не удалось прочитать {package}: {exc}", file=sys.stderr)
    return {k: g for k, g in groups.items() if g["resources"]}


class BigWorldDataSectionReader:
    def __init__(self, data: bytes, preserve_types: bool = False):
        self.data = data
        self.preserve_types = preserve_types
        self.pos = 0
        self.strings: list[str] = []

    def _read(self, n: int) -> bytes:
        if n < 0 or self.pos + n > len(self.data):
            raise ValueError(f"Truncated BigWorld DataSection at 0x{self.pos:X}")
        b = self.data[self.pos:self.pos + n]
        self.pos += n
        return b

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
            vals = struct.unpack("<" + "f" * (length // 4), raw) if raw else ()
            node.text = " ".join(format(x, ".9g") for x in vals)
        elif kind == 4:
            node.text = "1" if any(raw) else "0"
        elif kind in (5, 6):
            node.set("encoding", "base64" if kind == 5 else "encrypted-base64")
            node.text = _encode_datasection_blob_text(raw)
        else:
            raise ValueError(f"Unsupported DataSection value type {kind}")

    def _section(self, parent: ET.Element, depth: int = 0) -> None:
        if depth > 64:
            raise ValueError("DataSection nesting exceeds 64 levels")
        n = self._u16()
        own = self._u32()
        child_desc = [(self._u16(), self._u32()) for _ in range(n)]
        self._value(own, 0, parent, depth)
        previous = own & 0x0FFFFFFF
        for name_index, desc in child_desc:
            if name_index >= len(self.strings):
                raise ValueError("Invalid DataSection name index")
            child = ET.SubElement(parent, self.strings[name_index])
            self._value(desc, previous, child, depth)
            previous = desc & 0x0FFFFFFF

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


def decode_datasection(payload: bytes, preserve_types: bool = False) -> ET.Element:
    return BigWorldDataSectionReader(payload, preserve_types=preserve_types).decode()


def _leaf_type(node: ET.Element) -> int:
    try:
        return int(node.get("_bw_type", "1"))
    except ValueError:
        return 1


def _leaf_bytes(node: ET.Element) -> tuple[int, bytes]:
    kind = _leaf_type(node)
    text = node.text or ""
    if kind == 0:
        return 0, b""
    if kind == 1:
        return kind, text.encode("utf-8")
    if kind == 2:
        value = int(text.strip() or "0")
        if value == 0:
            return kind, b""
        for width in (1, 2, 4, 8):
            if -(1 << (width * 8 - 1)) <= value < (1 << (width * 8 - 1)):
                return kind, value.to_bytes(width, "little", signed=True)
        raise ValueError(f"DataSection int out of range: {value}")
    if kind == 3:
        vals = [float(x) for x in text.replace(",", " ").split()]
        return kind, struct.pack("<" + "f" * len(vals), *vals) if vals else b""
    if kind == 4:
        return kind, b"\x01" if text.strip().casefold() in {"1", "true", "yes"} else b""
    if kind in (5, 6):
        return kind, _decode_datasection_blob_text(text) if text else b""
    raise ValueError(f"Unsupported DataSection writer type {kind}")


def _collect_ds_names(root: ET.Element) -> list[str]:
    names: list[str] = []
    seen: set[str] = set()
    for node in root.iter():
        if node is root:
            continue
        if node.tag not in seen:
            names.append(node.tag)
            seen.add(node.tag)
    return names


def _encode_ds_section(parent: ET.Element, name_ids: dict[str, int]) -> bytes:
    children = list(parent)
    # Every DataSection has an own-value descriptor. Empty containers and empty
    # leaf sections use an empty string (type 1, length 0), not type 0. Type 0
    # is used only by the *parent's child descriptor* to signal a nested section.
    own_kind, own_raw = _leaf_bytes(parent)
    offset = len(own_raw)
    descriptors: list[tuple[int, int, bytes]] = []
    body = bytearray(own_raw)
    for child in children:
        if list(child):
            child_kind = 0
            payload = _encode_ds_section(child, name_ids)
        else:
            child_kind, payload = _leaf_bytes(child)
        # Parent descriptors store the cumulative end offset of each child.
        # Nested sections occupy bytes in the parent's body too; omitting their
        # size leaves subsequent descriptors pointing into the wrong location.
        offset += len(payload)
        desc = ((child_kind & 0xF) << 28) | offset
        descriptors.append((name_ids[child.tag], desc, payload))
        body.extend(payload)

    own_desc = ((own_kind & 0xF) << 28) | len(own_raw)
    header = bytearray(struct.pack("<HI", len(children), own_desc))
    for name_id, desc, _payload in descriptors:
        header.extend(struct.pack("<HI", name_id, desc))
    return bytes(header + body)


def _datasection_signature(node: ET.Element) -> tuple:
    """Return a typed, byte-level signature for a complete DataSection tree."""
    kind, raw = _leaf_bytes(node)
    return (
        node.tag,
        kind,
        raw,
        tuple(_datasection_signature(child) for child in list(node)),
    )


def encode_datasection(root: ET.Element) -> bytes:
    names = _collect_ds_names(root)
    if len(names) > 65535:
        raise ValueError("Too many DataSection names")
    ids = {name: index for index, name in enumerate(names)}
    string_table = b"".join(x.encode("utf-8") + b"\0" for x in names) + b"\0"
    body = _encode_ds_section(root, ids)
    payload = struct.pack("<IB", BIGWORLD_PACKED_MAGIC, 0) + string_table + body

    # Decode the complete output using the reader used for the 0.9.22 source
    # DataSections. Compare every node, leaf type and raw payload, not just tags.
    parsed = decode_datasection(payload, preserve_types=True)
    if _datasection_signature(parsed) != _datasection_signature(root):
        raise ValueError("BigWorld DataSection writer round-trip changed a value, type or child")
    return payload


def set_ds_type(node: ET.Element, kind: int) -> ET.Element:
    node.set("_bw_type", str(kind))
    return node


def make_node(parent: ET.Element, tag: str, text: Optional[str] = None,
              kind: Optional[int] = None) -> ET.Element:
    node = ET.SubElement(parent, tag)
    if text is not None:
        node.text = text
    if kind is not None:
        set_ds_type(node, kind)
    return node


def validate_model_payload(payload: bytes) -> ET.Element:
    root = decode_datasection(payload, preserve_types=True)
    unknown = sorted({n.tag for n in list(root)} - LEGACY_MODEL_ROOT_TAGS)
    if unknown:
        raise ValueError("model root fields not present in legacy client: " + ", ".join(unknown))

    material_names = root.find("materialNames")
    if (
        material_names is None
        or list(material_names)
        or _leaf_type(material_names) != 1
        or (material_names.text or "").strip()
    ):
        raise ValueError("collision model materialNames must be an empty string leaf")

    visibility_box = root.find("visibilityBox")
    if visibility_box is None:
        raise ValueError("collision model is missing visibilityBox")
    bounds = {}
    for name in ("min", "max"):
        node = visibility_box.find(name)
        if node is None:
            raise ValueError(f"collision model visibilityBox is missing {name}")
        if _leaf_type(node) != 1:
            raise ValueError(
                f"collision model visibilityBox/{name} must be a string DataSection value"
            )
        try:
            values = [float(value) for value in (node.text or "").split()]
        except ValueError as exc:
            raise ValueError(f"collision model visibilityBox/{name} is not a three-float string") from exc
        if len(values) != 3 or not all(math.isfinite(value) for value in values):
            raise ValueError(f"collision model visibilityBox/{name} must contain three finite floats")
        bounds[name] = values
    if any(bounds["min"][axis] > bounds["max"][axis] for axis in range(3)):
        raise ValueError("collision model visibilityBox minimum exceeds maximum")

    visual_link = root.find("nodelessVisual")
    if visual_link is None or _leaf_type(visual_link) != 1 or not (visual_link.text or "").strip():
        raise ValueError("collision model is missing a string nodelessVisual")
    return root


def validate_legacy_model_payload(payload: bytes) -> ET.Element:
    """Validate an ordinary legacy model without BSP-collision-only requirements."""
    root = decode_datasection(payload, preserve_types=True)
    unknown = sorted({node.tag for node in list(root)} - LEGACY_MODEL_ROOT_TAGS)
    if unknown:
        raise ValueError("model root fields not present in legacy client: " + ", ".join(unknown))

    for field in ("nodefullVisual", "nodelessVisual"):
        link = root.find(field)
        if link is None:
            continue
        if _leaf_type(link) != 1 or not (link.text or "").strip():
            raise ValueError(f"model {field} must be a non-empty string DataSection value")
    return root


def _repack_legacy_model_payload_with_root(
    payload: bytes,
) -> tuple[bytes, ET.Element]:
    """Pack and validate a model once, returning its validated normalized tree."""
    root = validate_legacy_model_payload(payload)
    packed = encode_datasection(root)
    normalized = validate_legacy_model_payload(packed)
    if _datasection_signature(root) != _datasection_signature(normalized):
        raise ValueError("model DataSection repack changed a value, type or child")
    return packed, normalized


def repack_legacy_model_payload(payload: bytes) -> bytes:
    """Pack an accepted model tree as a BigWorld DataSection for the legacy client."""
    packed, _normalized = _repack_legacy_model_payload_with_root(payload)
    return packed


def validate_visual_payload(payload: bytes) -> tuple[ET.Element, list[str], list[str]]:
    # Preserve BigWorld DataSection leaf types so BLOB references are not
    # mistaken for ordinary UTF-8 strings by downstream validation.
    root = decode_datasection(payload, preserve_types=True)
    unknown_tags = sorted({n.tag for n in list(root)} - LEGACY_VISUAL_ROOT_TAGS)
    if unknown_tags:
        raise ValueError("visual root fields not present in legacy client: " + ", ".join(unknown_tags))
    effects = sorted({(x.text or "").strip() for x in root.findall(".//fx") if (x.text or "").strip()})
    unknown_fx = sorted(set(effects) - LEGACY_EFFECTS)
    if unknown_fx:
        raise ValueError("visual effects not verified in legacy client: " + ", ".join(unknown_fx))
    props: set[str] = set()
    bad_value_types: set[str] = set()
    for prop in root.findall(".//property"):
        prop_name = (prop.text or "").strip()
        if prop_name:
            props.add(prop_name)
        for child in list(prop):
            if child.tag not in LEGACY_PROPERTY_VALUE_TAGS:
                bad_value_types.add(child.tag)
    unknown_props = sorted(props - LEGACY_PROPERTIES)
    if unknown_props:
        raise ValueError("visual material properties not verified in legacy client: " + ", ".join(unknown_props))
    if bad_value_types:
        raise ValueError("visual property value types not verified in legacy client: " + ", ".join(sorted(bad_value_types)))
    return root, effects, sorted(props)


def visual_geometry_refs(root: ET.Element, *, allow_opaque: bool = False) -> Optional[set[str]]:
    """Read named geometry references or report that a reference is opaque.

    Some vehicle visuals store the geometry reference in a type-5 BLOB that is
    not a UTF-8 section name. The caller can then resolve geometry only through
    the exact sibling .primitives_processed file. Returning None distinguishes
    this case from a visual that has no geometry references.
    """
    result: set[str] = set()
    opaque_reference = False
    for geometry in root.findall(".//geometry"):
        for tag in ("vertices", "primitive"):
            node = geometry.find(tag)
            if node is None:
                continue
            kind = _leaf_type(node)
            if kind == 5:
                raw = _leaf_bytes(node)[1]
                if tag == "vertices" and raw == LEGACY_COLLISION_VERTEX_BLOB_DATA:
                    value = "vertices"
                else:
                    try:
                        value = raw.decode("utf-8").strip()
                    except UnicodeDecodeError as exc:
                        if not allow_opaque:
                            raise ValueError(
                                f"geometry/{tag} BLOB is not a UTF-8 resource reference"
                            ) from exc
                        opaque_reference = True
                        continue
            elif kind == 6:
                raise ValueError(f"geometry/{tag} uses an encrypted DataSection value")
            else:
                value = (node.text or "").strip()
            if value:
                result.add(value)
    return None if opaque_reference else result


def visual_primitive_blob_aliases(root: ET.Element) -> list[tuple[str, str]]:
    """Return DataSection BLOB lookup keys, not filesystem resource paths."""
    aliases = []
    seen = set()
    for geometry in root.findall(".//geometry"):
        for tag, stream_name in (("vertices", "vertices"), ("primitive", "indices")):
            node = geometry.find(tag)
            if node is None or _leaf_type(node) != 5:
                continue
            try:
                raw = _leaf_bytes(node)[1]
                decoded_name = raw.decode("utf-8").strip()
            except (UnicodeDecodeError, ValueError):
                continue
            if decoded_name != stream_name:
                continue
            alias = _encode_datasection_blob_text(raw)
            pair = (alias, stream_name)
            if alias != stream_name and pair not in seen:
                aliases.append(pair)
                seen.add(pair)
    return aliases


def add_visual_primitive_blob_aliases(
    visual_root: ET.Element, sections: list
) -> list:
    """Add exact type-5 BLOB resource keys while retaining normal stream names."""
    result = list(sections)
    by_name = {section.name.casefold(): section for section in result}
    for alias, stream_name in visual_primitive_blob_aliases(visual_root):
        source = by_name.get(stream_name.casefold())
        if source is None:
            raise ValueError(
                f"visual BLOB lookup {alias!r} resolves to missing stream {stream_name!r}"
            )
        existing = by_name.get(alias.casefold())
        if existing is not None:
            if existing.data != source.data:
                raise ValueError(
                    f"primitive BLOB alias {alias!r} differs from {stream_name!r}"
                )
            continue
        section = PrimitiveSection(alias, source.data, source.table_unknown)
        result.append(section)
        by_name[alias.casefold()] = section
    return result


def visual_material_ids(root: ET.Element) -> list[str]:
    result = []
    for group in root.findall(".//primitiveGroup"):
        value = (group.findtext("material/identifier") or "").strip()
        if value:
            result.append(value)
    return result


@dataclass
class PrimitiveSection:
    name: str
    data: bytes
    table_unknown: bytes = b"\0" * 16


def parse_primitive_file(data: bytes) -> list[PrimitiveSection]:
    if len(data) < 8 or struct.unpack_from("<I", data, 0)[0] != LEGACY_PRIMITIVES_MAGIC:
        raise ValueError("Not a BigWorld .primitives_processed section table")
    table_length = struct.unpack_from("<I", data, len(data) - 4)[0]
    table_start = len(data) - 4 - table_length
    table_end = len(data) - 4
    if table_start < 4 or table_length <= 0:
        raise ValueError("Invalid primitive section table length")
    cursor, data_cursor = table_start, 4
    sections = []
    while cursor < table_end:
        if cursor + 24 > table_end:
            raise ValueError("Truncated primitive section table")
        size = struct.unpack_from("<I", data, cursor)[0]
        unknown = data[cursor + 4:cursor + 20]
        name_len = struct.unpack_from("<I", data, cursor + 20)[0]
        if name_len < 1 or name_len > 256:
            raise ValueError(f"Invalid primitive section name length {name_len}")
        padded = (name_len + 3) & ~3
        name_start = cursor + 24
        if name_start + padded > table_end:
            raise ValueError("Primitive section name extends beyond table")
        name = data[name_start:name_start + name_len].decode("ascii", errors="strict")
        end = data_cursor + size
        if end > table_start:
            raise ValueError(f"Primitive section {name} extends beyond payload")
        sections.append(PrimitiveSection(name, data[data_cursor:end], unknown))
        data_cursor += (size + 3) & ~3
        cursor = name_start + padded
    if cursor != table_end or data_cursor != table_start:
        raise ValueError("Primitive section directory/payload mismatch")
    return sections


def write_primitive_file(sections: list[PrimitiveSection]) -> bytes:
    body = bytearray(struct.pack("<I", LEGACY_PRIMITIVES_MAGIC))
    table = bytearray()
    names = set()
    for sec in sections:
        if sec.name in names:
            raise ValueError(f"Duplicate primitive section {sec.name}")
        names.add(sec.name)
        name = sec.name.encode("ascii", errors="strict")
        if not name or len(name) > 256:
            raise ValueError("Invalid primitive section name")
        body.extend(sec.data)
        body.extend(b"\0" * ((-len(sec.data)) & 3))
        unknown = sec.table_unknown if len(sec.table_unknown) == 16 else b"\0" * 16
        table.extend(struct.pack("<I", len(sec.data)))
        table.extend(unknown)
        table.extend(struct.pack("<I", len(name)))
        table.extend(name)
        table.extend(b"\0" * ((-len(name)) & 3))
    body.extend(table)
    body.extend(struct.pack("<I", len(table)))
    result = bytes(body)
    parsed = parse_primitive_file(result)
    if [(s.name, s.data) for s in parsed] != [(s.name, s.data) for s in sections]:
        raise ValueError("Primitive section writer round-trip failed")
    return result


def validate_vertex_section(data: bytes) -> tuple[str, str, int]:
    if len(data) < 68:
        raise ValueError("Vertex section too short")
    fmt = data[:64].split(b"\0", 1)[0].decode("ascii", errors="strict")
    subtype = ""
    if fmt.startswith("BPVT"):
        if len(data) < 136:
            raise ValueError("BPVT header truncated")
        subtype = data[68:132].split(b"\0", 1)[0].decode("ascii", errors="strict")
        if (fmt, subtype) not in LEGACY_BPVT_FORMATS:
            raise ValueError(f"BPVT layout not verified in old client: {fmt}/{subtype}")
        stride = 32 if fmt == "BPVTxyznuvtb" else 40
        count_offset = 132
    else:
        if fmt not in LEGACY_PLAIN_VERTEX_FORMATS:
            raise ValueError(f"Vertex layout not verified in old client: {fmt}")
        stride = {"xyznuv": 32, "xyznuvi": 36, "xyznuvtb": 48}[fmt]
        count_offset = 64
    count = struct.unpack_from("<I", data, count_offset)[0]
    body_offset = count_offset + 4
    if count > 20_000_000 or body_offset + count * stride > len(data):
        raise ValueError(f"Vertex payload truncated: {fmt}, count={count}, stride={stride}")
    return fmt, subtype, count


def validate_index_section(data: bytes) -> tuple[str, int, int, list[int]]:
    if len(data) < 72:
        raise ValueError("Index section too short")
    fmt = data[:64].split(b"\0", 1)[0].decode("ascii", errors="strict")
    if fmt not in {"list", "list32"}:
        raise ValueError(f"Index layout not verified in old client: {fmt}")
    count = struct.unpack_from("<I", data, 64)[0]
    group_count = struct.unpack_from("<H", data, 68)[0]
    width = 4 if fmt == "list32" else 2
    end = 72 + count * width + group_count * 16
    if count > 20_000_000 or group_count > 100_000 or end > len(data):
        raise ValueError("Index payload truncated or unreasonable")
    values = list(struct.unpack_from("<" + ("I" if width == 4 else "H") * count, data, 72)) if count else []
    return fmt, count, group_count, values


def validate_vertex_indices(vertex_data: bytes, index_data: bytes) -> None:
    _fmt, _subtype, vertices = validate_vertex_section(vertex_data)
    _ifmt, _count, _groups, indices = validate_index_section(index_data)
    if indices and max(indices) >= vertices:
        raise ValueError(f"Index {max(indices)} outside {vertices} vertices")


def section_suffix(name: str) -> Optional[tuple[str, str]]:
    low = name.casefold()
    for suffix in (".vertices", ".indices", ".uv2", ".colour", ".color"):
        if low.endswith(suffix):
            return name[:-len(suffix)], suffix[1:]
    if low in {"vertices", "indices", "uv2", "colour", "color"}:
        return "", low
    return None


def select_referenced_sections(
    source_sections: list[PrimitiveSection],
    required_refs: Optional[set[str]],
) -> tuple[list[PrimitiveSection], list[str]]:
    by_name = {s.name: s for s in source_sections}
    selected: list[PrimitiveSection] = []
    errors: list[str] = []
    vertex_counts: dict[str, int] = {}

    if required_refs is None:
        # Opaque visual BLOBs do not expose section names. Retain every geometry
        # pair from this exact sibling primitive file, never another module.
        required_refs = {
            section.name for section in source_sections
            if (info := section_suffix(section.name)) is not None
            and info[1] in {"vertices", "indices"}
        }
        if not required_refs:
            return [], ["sibling primitive resource contains no vertex/index geometry sections"]

    by_fold = {k.casefold(): v for k, v in by_name.items()}
    for ref in sorted(required_refs):
        sec = by_name.get(ref) or by_fold.get(ref.casefold())
        if sec is None:
            errors.append(f"missing visual section {ref}")
            continue
        suffix = section_suffix(sec.name)
        if suffix is None or suffix[1] not in {"vertices", "indices"}:
            errors.append(f"unknown geometry section {ref}")
            continue
        try:
            if suffix[1] == "vertices":
                _fmt, _subtype, count = validate_vertex_section(sec.data)
                vertex_counts[sec.name.casefold()] = count
            else:
                validate_index_section(sec.data)
        except Exception as exc:
            errors.append(f"{ref}: {type(exc).__name__}: {exc}")
        else:
            selected.append(sec)

    ref_kinds: dict[str, set[str]] = defaultdict(set)
    for ref in required_refs:
        info = section_suffix(ref)
        if info:
            ref_kinds[info[0].casefold()].add(info[1])
    for base, kinds in ref_kinds.items():
        if not {"vertices", "indices"}.issubset(kinds):
            errors.append(f"geometry {base or '<default>'} lacks vertices/indices pair")

    # Retain only old-client UV2/colour streams matching the chosen vertex buffer.
    selected_names = {s.name.casefold() for s in selected}
    for sec in source_sections:
        info = section_suffix(sec.name)
        if not info or info[1] not in {"uv2", "colour", "color"}:
            continue
        base, kind = info
        vertex_key = ((base + ".vertices") if base else "vertices").casefold()
        vcount = vertex_counts.get(vertex_key)
        if vcount is None:
            continue
        raw = sec.data
        if kind == "uv2":
            valid = any(off <= len(raw) and len(raw) - off == vcount * 8 for off in (136, 68))
        else:
            valid = any(off <= len(raw) and len(raw) - off == vcount * 4 for off in (136, 132, 68))
        if valid and sec.name.casefold() not in selected_names:
            selected.append(sec)
            selected_names.add(sec.name.casefold())

    # Validate every index array against its matching vertex array, not just its format.
    lookup = {s.name.casefold(): s for s in selected}
    for ref in required_refs:
        info = section_suffix(ref)
        if not info:
            continue
        base, kind = info
        if kind != "indices":
            continue
        vname = ((base + ".vertices") if base else "vertices").casefold()
        iname = ref.casefold()
        if vname not in lookup or iname not in lookup:
            continue
        try:
            validate_vertex_indices(lookup[vname].data, lookup[iname].data)
        except Exception as exc:
            errors.append(f"{ref}: {exc}")

    # Preserve source section order.
    order = {s.name.casefold(): i for i, s in enumerate(source_sections)}
    selected.sort(key=lambda s: order.get(s.name.casefold(), 1_000_000))
    return selected, errors


class DDSConversionError(ValueError):
    """Raised when a source DDS cannot be safely converted to legacy DXT1/5."""


def dds_is_legacy_supported(data: bytes) -> bool:
    """The old vehicle resource set uses classic DDS headers with DXT1/DXT5."""
    return len(data) >= 128 and data[:4] == b"DDS " and data[84:88] in {b"DXT1", b"DXT5"}


def _dds_rgb565(value: int) -> tuple[int, int, int]:
    r = (value >> 11) & 31
    g = (value >> 5) & 63
    b = value & 31
    return ((r * 255 + 15) // 31, (g * 255 + 31) // 63, (b * 255 + 15) // 31)


def _dds_color_palette(block: bytes, force_four: bool = False) -> list[tuple[int, int, int, int]]:
    c0, c1 = struct.unpack_from("<HH", block, 0)
    rgb0, rgb1 = _dds_rgb565(c0), _dds_rgb565(c1)
    palette = [(*rgb0, 255), (*rgb1, 255)]
    if c0 > c1 or force_four:
        palette.extend((
            tuple((2 * rgb0[i] + rgb1[i] + 1) // 3 for i in range(3)) + (255,),
            tuple((rgb0[i] + 2 * rgb1[i] + 1) // 3 for i in range(3)) + (255,),
        ))
    else:
        palette.extend((
            tuple((rgb0[i] + rgb1[i]) // 2 for i in range(3)) + (255,),
            (0, 0, 0, 0),
        ))
    return palette


def _decode_dxt_color_block(block: bytes, force_four: bool = False) -> list[tuple[int, int, int, int]]:
    if len(block) != 8:
        raise DDSConversionError("truncated DXT colour block")
    palette = _dds_color_palette(block, force_four)
    indices = struct.unpack_from("<I", block, 4)[0]
    return [palette[(indices >> (2 * i)) & 3] for i in range(16)]


def _bc4_palette(block: bytes, signed: bool = False) -> list[int]:
    if signed:
        a0, a1 = struct.unpack_from("<bb", block, 0)
        # BC4_SNORM uses -127 as the normalized minimum; -128 is clamped.
        a0, a1 = max(-127, a0), max(-127, a1)
        values = [a0, a1]
        if a0 > a1:
            values.extend((( (7 - i) * a0 + i * a1) // 7) for i in range(1, 7))
        else:
            values.extend((( (5 - i) * a0 + i * a1) // 5) for i in range(1, 5))
            values.extend((-127, 127))
        return [max(0, min(255, ((v + 127) * 255 + 127) // 254)) for v in values]
    a0, a1 = block[0], block[1]
    values = [a0, a1]
    if a0 > a1:
        values.extend((( (7 - i) * a0 + i * a1 + 3) // 7) for i in range(1, 7))
    else:
        values.extend((( (5 - i) * a0 + i * a1 + 2) // 5) for i in range(1, 5))
        values.extend((0, 255))
    return values


def _decode_bc4_block(block: bytes, signed: bool = False) -> list[int]:
    if len(block) != 8:
        raise DDSConversionError("truncated BC4 block")
    palette = _bc4_palette(block, signed)
    bits = int.from_bytes(block[2:8], "little")
    return [palette[(bits >> (3 * i)) & 7] for i in range(16)]


def _decode_bc7_mode6(block: bytes) -> list[tuple[int, int, int, int]]:
    """Decode BC7 mode 6 (the common one-subset, 7-bit endpoint mode)."""
    if len(block) != 16:
        raise DDSConversionError("truncated BC7 block")
    bitpos = 0

    def read_bits(count: int) -> int:
        nonlocal bitpos
        value = 0
        for i in range(count):
            byte_index = bitpos >> 3
            if byte_index >= len(block):
                raise DDSConversionError("truncated BC7 bitstream")
            value |= ((block[byte_index] >> (bitpos & 7)) & 1) << i
            bitpos += 1
        return value

    mode = 0
    while mode < 8 and read_bits(1) == 0:
        mode += 1
    if mode != 6:
        raise DDSConversionError(f"BC7 mode {mode} requires DirectXTex/texconv for decoding")

    # Mode 6 stores endpoint pairs per channel, then one p-bit per endpoint.
    endpoints = [[read_bits(7), read_bits(7)] for _ in range(4)]
    p0, p1 = read_bits(1), read_bits(1)
    endpoints8 = [
        [((endpoints[channel][endpoint] << 1) | (p0 if endpoint == 0 else p1))
         for endpoint in range(2)]
        for channel in range(4)
    ]
    # The anchor texel omits its high index bit.
    indices = [read_bits(3)] + [read_bits(4) for _ in range(15)]
    weights = (0, 4, 9, 13, 17, 21, 26, 30, 34, 38, 43, 47, 51, 55, 60, 64)
    output = []
    for index in indices:
        weight = weights[index]
        rgba = tuple(
            ((64 - weight) * endpoints8[channel][0] + weight * endpoints8[channel][1] + 32) >> 6
            for channel in range(4)
        )
        output.append(rgba)
    return output


def _parse_dds(data: bytes) -> dict:
    if len(data) < 128 or data[:4] != b"DDS ":
        raise DDSConversionError("invalid or truncated DDS header")
    header_size = struct.unpack_from("<I", data, 4)[0]
    if header_size != 124:
        raise DDSConversionError(f"unexpected DDS header size: {header_size}")
    flags = struct.unpack_from("<I", data, 8)[0]
    height, width = struct.unpack_from("<II", data, 12)
    pitch_or_linear = struct.unpack_from("<I", data, 20)[0]
    depth = struct.unpack_from("<I", data, 24)[0]
    mip_count = struct.unpack_from("<I", data, 28)[0] or 1
    pf_flags = struct.unpack_from("<I", data, 80)[0]
    fourcc = data[84:88]
    rgb_bits = struct.unpack_from("<I", data, 88)[0]
    masks = struct.unpack_from("<4I", data, 92)
    caps2 = struct.unpack_from("<I", data, 112)[0]
    if not width or not height or width > 32768 or height > 32768:
        raise DDSConversionError(f"invalid DDS dimensions: {width}x{height}")
    if depth > 1 or caps2 & 0x00200000:  # DDSCAPS2_VOLUME
        raise DDSConversionError("volume DDS textures are not supported by the vehicle converter")
    if caps2 & 0x0000FE00:  # cubemap and its six face bits
        raise DDSConversionError("cubemap DDS textures are not supported by the vehicle converter")

    payload_offset = 128
    fmt = ""
    signed = False
    if pf_flags & 0x4:  # DDPF_FOURCC
        code = fourcc.decode("ascii", errors="replace")
        aliases = {
            "DXT1": "BC1", "DXT2": "BC2_PREMULT", "DXT3": "BC2",
            "DXT4": "BC3_PREMULT", "DXT5": "BC3",
            "ATI1": "BC4", "BC4U": "BC4", "BC4S": "BC4S",
            "ATI2": "BC5", "BC5U": "BC5", "BC5S": "BC5S",
        }
        if code == "DX10":
            if len(data) < 148:
                raise DDSConversionError("truncated DDS DX10 header")
            dxgi, dimension, misc, array_size, _misc2 = struct.unpack_from("<5I", data, 128)
            if dimension != 3 or array_size != 1 or misc & 0x4:
                raise DDSConversionError("DDS DX10 arrays, cubes and non-2D resources are not supported")
            payload_offset = 148
            dxgi_formats = {
                2: "RGBA32F", 10: "RGBA16F", 11: "RGBA16",
                24: "MASKED_RGB", 28: "RGBA8", 29: "RGBA8",
                34: "RG16F", 35: "RG16", 41: "R32F", 49: "RG8",
                54: "R16F", 56: "R16", 61: "R8", 65: "A8",
                71: "BC1", 72: "BC1", 74: "BC2", 75: "BC2", 77: "BC3", 78: "BC3",
                80: "BC4", 81: "BC4S", 83: "BC5", 84: "BC5S",
                85: "MASKED_RGB", 86: "MASKED_RGB",
                87: "BGRA8", 88: "BGRX8", 91: "BGRA8", 93: "BGRX8",
                95: "BC6H", 96: "BC6H", 98: "BC7", 99: "BC7", 115: "MASKED_RGB",
            }
            fmt = dxgi_formats.get(dxgi, f"DXGI_{dxgi}")
            signed = fmt.endswith("S")
            if dxgi == 24:  # R10G10B10A2_UNORM
                rgb_bits, masks = 32, (0x000003FF, 0x000FFC00, 0x3FF00000, 0xC0000000)
            elif dxgi == 85:  # B5G6R5_UNORM
                rgb_bits, masks = 16, (0xF800, 0x07E0, 0x001F, 0)
            elif dxgi == 86:  # B5G5R5A1_UNORM
                rgb_bits, masks = 16, (0x7C00, 0x03E0, 0x001F, 0x8000)
            elif dxgi == 115:  # B4G4R4A4_UNORM
                rgb_bits, masks = 16, (0x0F00, 0x00F0, 0x000F, 0xF000)
        else:
            fmt = aliases.get(code, code)
            signed = fmt.endswith("S")
    elif pf_flags & 0x40:  # DDPF_RGB
        if rgb_bits not in (8, 16, 24, 32):
            raise DDSConversionError(f"unsupported uncompressed DDS pixel size: {rgb_bits}")
        fmt = "MASKED_RGB"
    else:
        raise DDSConversionError("unsupported DDS pixel format flags")

    if pf_flags & 0x40 and fmt not in {"MASKED_RGB"}:
        # DX10 uncompressed formats are handled by their explicit mapping.
        pass
    return {
        "width": width, "height": height, "mip_count": mip_count,
        "pitch_or_linear": pitch_or_linear, "flags": flags,
        "format": fmt, "signed": signed, "masks": masks, "rgb_bits": rgb_bits,
        "payload_offset": payload_offset,
    }


def _decode_masked_pixels(raw: bytes, width: int, height: int, bits: int,
                           masks: tuple[int, int, int, int], pitch: int) -> bytes:
    bytes_per_pixel = bits // 8
    row_min = width * bytes_per_pixel
    if pitch < row_min:
        pitch = row_min
    if len(raw) < pitch * height:
        raise DDSConversionError("truncated uncompressed DDS mip level")

    def extract(value: int, mask: int, default: int) -> int:
        if not mask:
            return default
        shift = (mask & -mask).bit_length() - 1
        maximum = mask >> shift
        component = (value & mask) >> shift
        return (component * 255 + maximum // 2) // maximum if maximum else default

    output = bytearray(width * height * 4)
    rmask, gmask, bmask, amask = masks
    for y in range(height):
        row = raw[y * pitch:y * pitch + row_min]
        for x in range(width):
            start = x * bytes_per_pixel
            value = int.from_bytes(row[start:start + bytes_per_pixel], "little")
            i = (y * width + x) * 4
            output[i:i + 4] = bytes((
                extract(value, rmask, 0), extract(value, gmask, 0),
                extract(value, bmask, 0), extract(value, amask, 255),
            ))
    return bytes(output)


def _decode_dds_mips(data: bytes) -> tuple[dict, list[tuple[int, int, bytes]]]:
    info = _parse_dds(data)
    width, height = info["width"], info["height"]
    cursor = info["payload_offset"]
    fmt = info["format"]
    mips: list[tuple[int, int, bytes]] = []
    for level in range(info["mip_count"]):
        w, h = max(1, width >> level), max(1, height >> level)
        if fmt in {"BC1", "BC2", "BC2_PREMULT", "BC3", "BC3_PREMULT", "BC4", "BC4S", "BC5", "BC5S", "BC7"}:
            block_bytes = 8 if fmt in {"BC1", "BC4", "BC4S"} else 16
            blocks_x, blocks_y = max(1, (w + 3) // 4), max(1, (h + 3) // 4)
            expected = blocks_x * blocks_y * block_bytes
            if cursor + expected > len(data):
                raise DDSConversionError(f"truncated {fmt} mip {level}")
            rgba = bytearray(w * h * 4)
            for by in range(blocks_y):
                for bx in range(blocks_x):
                    off = cursor + (by * blocks_x + bx) * block_bytes
                    block = data[off:off + block_bytes]
                    if fmt == "BC1":
                        pixels = _decode_dxt_color_block(block)
                    elif fmt in {"BC2", "BC2_PREMULT"}:
                        alpha_bits = int.from_bytes(block[:8], "little")
                        colors = _decode_dxt_color_block(block[8:16], force_four=True)
                        pixels = []
                        for i, pixel in enumerate(colors):
                            alpha = ((alpha_bits >> (4 * i)) & 15) * 17
                            if fmt == "BC2_PREMULT" and alpha:
                                pixel = tuple(min(255, (pixel[c] * 255 + alpha // 2) // alpha) for c in range(3)) + (alpha,)
                            else:
                                pixel = pixel[:3] + (alpha,)
                            pixels.append(pixel)
                    elif fmt in {"BC3", "BC3_PREMULT"}:
                        alpha_values = _decode_bc4_block(block[:8])
                        colors = _decode_dxt_color_block(block[8:16], force_four=True)
                        pixels = []
                        for i, pixel in enumerate(colors):
                            alpha = alpha_values[i]
                            if fmt == "BC3_PREMULT" and alpha:
                                pixel = tuple(min(255, (pixel[c] * 255 + alpha // 2) // alpha) for c in range(3)) + (alpha,)
                            else:
                                pixel = pixel[:3] + (alpha,)
                            pixels.append(pixel)
                    elif fmt in {"BC4", "BC4S"}:
                        values = _decode_bc4_block(block, signed=(fmt == "BC4S"))
                        pixels = [(v, v, v, 255) for v in values]
                    elif fmt in {"BC5", "BC5S"}:
                        red = _decode_bc4_block(block[:8], signed=(fmt == "BC5S"))
                        green = _decode_bc4_block(block[8:16], signed=(fmt == "BC5S"))
                        pixels = [(red[i], green[i], 128, 255) for i in range(16)]
                    else:  # BC7
                        pixels = _decode_bc7_mode6(block)
                    for py in range(4):
                        y = by * 4 + py
                        if y >= h:
                            continue
                        for px in range(4):
                            x = bx * 4 + px
                            if x >= w:
                                continue
                            rgba[(y * w + x) * 4:(y * w + x) * 4 + 4] = bytes(pixels[py * 4 + px])
            cursor += expected
        elif fmt in {"RGBA8", "BGRA8", "BGRX8", "RG8", "R8", "A8",
                      "RGBA16", "RG16", "R16", "RGBA16F", "RG16F", "R16F", "RGBA32F", "R32F"}:
            bpp = {
                "RGBA8": 4, "BGRA8": 4, "BGRX8": 4, "RG8": 2, "R8": 1, "A8": 1,
                "RGBA16": 8, "RG16": 4, "R16": 2,
                "RGBA16F": 8, "RG16F": 4, "R16F": 2, "RGBA32F": 16, "R32F": 4,
            }[fmt]
            row_pitch = w * bpp
            if level == 0 and info["flags"] & 0x8 and info["pitch_or_linear"] >= row_pitch:
                row_pitch = info["pitch_or_linear"]
            expected = row_pitch * h
            if cursor + expected > len(data):
                raise DDSConversionError(f"truncated {fmt} mip {level}")
            raw = data[cursor:cursor + expected]
            rgba = bytearray(w * h * 4)
            for y in range(h):
                for x in range(w):
                    source = y * row_pitch + x * bpp
                    target = (y * w + x) * 4
                    if fmt == "RGBA8":
                        rgba[target:target + 4] = raw[source:source + 4]
                    elif fmt == "BGRA8":
                        b, g, r, a = raw[source:source + 4]
                        rgba[target:target + 4] = bytes((r, g, b, a))
                    elif fmt == "BGRX8":
                        b, g, r, _x = raw[source:source + 4]
                        rgba[target:target + 4] = bytes((r, g, b, 255))
                    elif fmt == "RG8":
                        r, g = raw[source:source + 2]
                        rgba[target:target + 4] = bytes((r, g, 128, 255))
                    elif fmt == "R8":
                        r = raw[source]
                        rgba[target:target + 4] = bytes((r, r, r, 255))
                    elif fmt == "A8":
                        a = raw[source]
                        rgba[target:target + 4] = bytes((255, 255, 255, a))
                    elif fmt == "RGBA16":
                        channels = struct.unpack_from("<4H", raw, source)
                        rgba[target:target + 4] = bytes((c * 255 + 32767) // 65535 for c in channels)
                    elif fmt == "RG16":
                        r, g = struct.unpack_from("<2H", raw, source)
                        rgba[target:target + 4] = bytes(((r * 255 + 32767) // 65535, (g * 255 + 32767) // 65535, 128, 255))
                    elif fmt == "R16":
                        (r,) = struct.unpack_from("<H", raw, source)
                        value = (r * 255 + 32767) // 65535
                        rgba[target:target + 4] = bytes((value, value, value, 255))
                    elif fmt in {"RGBA16F", "RG16F", "R16F"}:
                        n = 4 if fmt == "RGBA16F" else 2 if fmt == "RG16F" else 1
                        channels = struct.unpack_from("<" + "e" * n, raw, source)
                        values = [max(0.0, min(1.0, float(c))) if math.isfinite(c) else 0.0 for c in channels]
                        if n == 4:
                            converted = [round(c * 255) for c in values]
                        elif n == 2:
                            converted = [round(values[0] * 255), round(values[1] * 255), 128, 255]
                        else:
                            value = round(values[0] * 255)
                            converted = [value, value, value, 255]
                        rgba[target:target + 4] = bytes(converted)
                    elif fmt in {"RGBA32F", "R32F"}:
                        n = 4 if fmt == "RGBA32F" else 1
                        channels = struct.unpack_from("<" + "f" * n, raw, source)
                        values = [max(0.0, min(1.0, float(c))) if math.isfinite(c) else 0.0 for c in channels]
                        if n == 4:
                            converted = [round(c * 255) for c in values]
                        else:
                            value = round(values[0] * 255)
                            converted = [value, value, value, 255]
                        rgba[target:target + 4] = bytes(converted)
            cursor += expected
        elif fmt == "MASKED_RGB":
            bpp = info["rgb_bits"] // 8
            row_pitch = w * bpp
            if level == 0 and info["flags"] & 0x8 and info["pitch_or_linear"] >= row_pitch:
                row_pitch = info["pitch_or_linear"]
            expected = row_pitch * h
            if cursor + expected > len(data):
                raise DDSConversionError(f"truncated uncompressed mip {level}")
            rgba = bytearray(_decode_masked_pixels(
                data[cursor:cursor + expected], w, h, info["rgb_bits"], info["masks"], row_pitch
            ))
            cursor += expected
        else:
            raise DDSConversionError(f"DDS format {fmt} is not handled by the built-in decoder")
        mips.append((w, h, bytes(rgba)))
    return info, mips


def _quantize_565(rgb: tuple[int, int, int]) -> int:
    r, g, b = rgb
    return ((r * 31 + 127) // 255 << 11) | ((g * 63 + 127) // 255 << 5) | ((b * 31 + 127) // 255)


def _encode_dxt_color_block(pixels: list[tuple[int, int, int, int]]) -> bytes:
    # Select a pair of well-separated source colours, then choose the closest
    # palette entry per texel. Endpoint ordering forces four-colour DXT mode.
    unique = [p[:3] for p in pixels]
    pair = max(((a, b) for a in unique for b in unique),
               key=lambda ab: sum((ab[0][i] - ab[1][i]) ** 2 for i in range(3)))
    c0, c1 = _quantize_565(pair[0]), _quantize_565(pair[1])
    if c0 < c1:
        c0, c1 = c1, c0
    if c0 == c1:
        if c0 < 0xFFFF:
            c0 += 1
        elif c1:
            c1 -= 1
    endpoints = struct.pack("<HH", c0, c1)
    palette = _dds_color_palette(endpoints, force_four=True)
    indices = 0
    for i, pixel in enumerate(pixels):
        best = min(range(4), key=lambda j: sum((pixel[k] - palette[j][k]) ** 2 for k in range(3)))
        indices |= best << (2 * i)
    return endpoints + struct.pack("<I", indices)


def _encode_dxt5_alpha_block(pixels: list[tuple[int, int, int, int]]) -> bytes:
    alphas = [p[3] for p in pixels]
    a0, a1 = max(alphas), min(alphas)
    block = bytes((a0, a1))
    palette = _bc4_palette(block)
    indices = 0
    for i, alpha in enumerate(alphas):
        best = min(range(8), key=lambda j: abs(alpha - palette[j]))
        indices |= best << (3 * i)
    return block + indices.to_bytes(6, "little")


def _encode_dds_from_mips(mips: list[tuple[int, int, bytes]]) -> tuple[bytes, str]:
    if not mips:
        raise DDSConversionError("DDS has no image levels")
    use_alpha = any(pixel[3] != 255 for _w, _h, rgba in mips
                    for pixel in (rgba[i:i + 4] for i in range(0, len(rgba), 4)))
    target_format = "DXT5" if use_alpha else "DXT1"
    output = bytearray()
    for width, height, rgba in mips:
        blocks_x, blocks_y = max(1, (width + 3) // 4), max(1, (height + 3) // 4)
        for by in range(blocks_y):
            for bx in range(blocks_x):
                pixels = []
                for py in range(4):
                    y = min(height - 1, by * 4 + py)
                    for px in range(4):
                        x = min(width - 1, bx * 4 + px)
                        start = (y * width + x) * 4
                        pixels.append(tuple(rgba[start:start + 4]))
                if use_alpha:
                    output.extend(_encode_dxt5_alpha_block(pixels))
                    output.extend(_encode_dxt_color_block(pixels))
                else:
                    output.extend(_encode_dxt_color_block(pixels))

    width, height = mips[0][0], mips[0][1]
    mip_count = len(mips)
    block_size = 16 if use_alpha else 8
    linear_size = max(1, (width + 3) // 4) * max(1, (height + 3) // 4) * block_size
    flags = 0x1 | 0x2 | 0x4 | 0x1000 | 0x80000  # CAPS, HEIGHT, WIDTH, PIXELFORMAT, LINEARSIZE
    if mip_count > 1:
        flags |= 0x20000
    caps = 0x1000
    if mip_count > 1:
        caps |= 0x8 | 0x400000
    pixel_format = struct.pack("<8I", 32, 0x4, int.from_bytes(target_format.encode("ascii"), "little"),
                               0, 0, 0, 0, 0)
    header = bytearray(b"DDS ")
    header.extend(struct.pack("<7I", 124, flags, height, width, linear_size, 0, mip_count))
    header.extend(b"\0" * 44)
    header.extend(pixel_format)
    header.extend(struct.pack("<5I", caps, 0, 0, 0, 0))
    if len(header) != 128:
        raise DDSConversionError(f"internal DDS header error ({len(header)} bytes)")
    return bytes(header + output), target_format


def _external_dds_transcode(data: bytes, source_format: str) -> Optional[tuple[bytes, dict]]:
    """Use DirectXTex (preferred) or ImageMagick when an exotic DDS mode is found."""
    import os
    import shutil
    import subprocess
    import tempfile

    script_dir = Path(__file__).resolve().parent
    texconv = shutil.which("texconv.exe") or shutil.which("texconv")
    if texconv is None:
        for candidate in (script_dir / "texconv.exe", script_dir / "texconv"):
            if candidate.is_file():
                texconv = str(candidate)
                break
    with tempfile.TemporaryDirectory(prefix="wot_dds_") as temp_name:
        temp = Path(temp_name)
        src = temp / "source.dds"
        src.write_bytes(data)
        if texconv:
            out_dir = temp / "out"
            out_dir.mkdir()
            cmd = [texconv, "-f", "BC3_UNORM", "-dx9", "-y", "-o", str(out_dir), str(src)]
            result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    text=True, errors="replace", timeout=180)
            candidates = list(out_dir.glob("*.dds"))
            if result.returncode == 0 and candidates:
                converted = candidates[0].read_bytes()
                if dds_is_legacy_supported(converted):
                    return converted, {"method": "DirectXTex/texconv", "source_format": source_format,
                                       "target_format": converted[84:88].decode("ascii"),
                                       "mipmaps_preserved_by_tool": True}

        magick = shutil.which("magick.exe") or shutil.which("magick")
        if magick:
            dest = temp / "converted.dds"
            cmd = [magick, str(src), "-define", "dds:compression=dxt5", str(dest)]
            result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    text=True, errors="replace", timeout=180)
            if result.returncode == 0 and dest.is_file():
                converted = dest.read_bytes()
                if dds_is_legacy_supported(converted):
                    return converted, {"method": "ImageMagick", "source_format": source_format,
                                       "target_format": converted[84:88].decode("ascii"),
                                       "mipmaps_preserved_by_tool": None}
    return None


def convert_dds_to_legacy(data: bytes) -> tuple[bytes, Optional[dict]]:
    """Convert unsupported DDS encodings to a classic DXT1 or DXT5 resource."""
    from time import perf_counter

    total_started = perf_counter()
    if dds_is_legacy_supported(data):
        return data, None

    parse_started = perf_counter()
    info = _parse_dds(data)
    parse_seconds = perf_counter() - parse_started
    source_format = info["format"]
    decode_seconds = 0.0
    encode_seconds = 0.0
    try:
        decode_started = perf_counter()
        _info, mips = _decode_dds_mips(data)
        decode_seconds = perf_counter() - decode_started

        encode_started = perf_counter()
        converted, target_format = _encode_dds_from_mips(mips)
        encode_seconds = perf_counter() - encode_started
        if not dds_is_legacy_supported(converted):
            raise DDSConversionError("internal encoder did not produce DXT1/DXT5")
        return converted, {
            "method": "built-in DDS decoder/encoder",
            "source_format": source_format,
            "target_format": target_format,
            "mip_levels": len(mips),
            "mipmaps_preserved": True,
            "parse_seconds": parse_seconds,
            "decode_seconds": decode_seconds,
            "encode_seconds": encode_seconds,
            "total_seconds": perf_counter() - total_started,
        }
    except DDSConversionError as internal_error:
        external_started = perf_counter()
        external = _external_dds_transcode(data, source_format)
        external_seconds = perf_counter() - external_started
        if external is not None:
            converted, details = external
            details.update({
                "parse_seconds": parse_seconds,
                "decode_seconds": decode_seconds,
                "encode_seconds": encode_seconds,
                "external_seconds": external_seconds,
                "total_seconds": perf_counter() - total_started,
            })
            return converted, details
        raise DDSConversionError(
            f"cannot transcode DDS format {source_format}: {internal_error}. "
            "For BC6/other BC7 modes, install DirectXTex texconv.exe beside the converter or add it to PATH."
        ) from internal_error


def bounds_from_legacy_vertex_section(data: bytes) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    """Compute XYZ bounds from a verified old-client vertex section."""
    fmt, _subtype, count = validate_vertex_section(data)
    if fmt.startswith("BPVT"):
        body_offset = 136
        stride = 32 if fmt == "BPVTxyznuvtb" else 40
    else:
        body_offset = 68
        stride = {"xyznuv": 32, "xyznuvi": 36, "xyznuvtb": 48}[fmt]
    if count < 1:
        raise ValueError("Vertex section contains no vertices")
    minimum = [float("inf")] * 3
    maximum = [float("-inf")] * 3
    for index in range(count):
        xyz = struct.unpack_from("<3f", data, body_offset + index * stride)
        if not all(math.isfinite(value) for value in xyz):
            raise ValueError("Vertex section contains non-finite position")
        for axis, value in enumerate(xyz):
            minimum[axis] = min(minimum[axis], value)
            maximum[axis] = max(maximum[axis], value)
    return tuple(minimum), tuple(maximum)


def make_nodeless_visual_model(
    canonical_root: PurePosixPath, visual_stem: PurePosixPath,
    bounds: Optional[tuple[tuple[float, float, float], tuple[float, float, float]]],
) -> bytes:
    """Generate a legacy model wrapper for a static track-segment visual."""
    root = ET.Element("root")
    ET.SubElement(root, "materialNames")
    if bounds is not None:
        box = ET.SubElement(root, "visibilityBox")
        lo, hi = bounds
        make_node(box, "min", " ".join(format(value, ".9g") for value in lo), 1)
        make_node(box, "max", " ".join(format(value, ".9g") for value in hi), 1)
    ET.SubElement(root, "nodelessVisual").text = (canonical_root / visual_stem).as_posix()
    payload = encode_datasection(root)
    validate_model_payload(payload)
    return payload


def calculate_bounds(vertices: Iterable[tuple[float, float, float]]) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    values = list(vertices)
    if not values:
        raise ValueError("Нельзя вычислить bounds пустой геометрии")
    lo = tuple(min(v[i] for v in values) for i in range(3))
    hi = tuple(max(v[i] for v in values) for i in range(3))
    return lo, hi


def unit(v: tuple[float, float, float], fallback=(0.0, 0.0, 1.0)) -> tuple[float, float, float]:
    n = math.sqrt(sum(x * x for x in v))
    if n <= 1e-12 or not math.isfinite(n):
        return fallback
    return (v[0] / n, v[1] / n, v[2] / n)


def cross(a, b) -> tuple[float, float, float]:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def pack_set3(v: tuple[float, float, float]) -> bytes:
    values = [max(0, min(255, int(round((x + 1.0) * 127.5)))) for x in v]
    return bytes((values[0], values[1], values[2], 0))


def make_legacy_vertex_section(triangles: list[tuple[tuple[float, float, float], ...]]) -> tuple[bytes, int]:
    # Old collision visuals use BPVTxyznuvtb / set3/xyznuvtbpc, 32 bytes per vertex.
    if not triangles:
        raise ValueError("Havok mesh contains no static-mesh triangles")
    vertex_count = len(triangles) * 3
    if vertex_count > 65535:
        raise ValueError(f"Legacy collision index format is 16-bit; {vertex_count} vertices exceed 65535")
    header = bytearray(136)
    header[:len(b"BPVTxyznuvtb")] = b"BPVTxyznuvtb"
    subtype = b"set3/xyznuvtbpc"
    header[68:68 + len(subtype)] = subtype
    struct.pack_into("<I", header, 132, vertex_count)
    data = bytearray(header)
    for tri in triangles:
        p0, p1, p2 = tri
        e1 = (p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2])
        e2 = (p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2])
        normal = unit(cross(e1, e2))
        axis = (1.0, 0.0, 0.0) if abs(normal[0]) < 0.85 else (0.0, 1.0, 0.0)
        tangent = unit(cross(axis, normal), fallback=(0.0, 1.0, 0.0))
        binormal = unit(cross(normal, tangent), fallback=(1.0, 0.0, 0.0))
        for point in tri:
            data.extend(struct.pack("<3f", *point))
            data.extend(pack_set3(normal))
            data.extend(struct.pack("<2f", 0.0, 0.0))
            data.extend(pack_set3(tangent))
            data.extend(pack_set3(binormal))
    if len(data) != 136 + vertex_count * 32:
        raise AssertionError("BPVT vertex writer stride mismatch")
    return bytes(data), vertex_count


def make_legacy_index_section(
    vertex_count: int,
    triangle_material_indices: list[int],
    material_count: int,
) -> tuple[bytes, int]:
    if vertex_count % 3:
        raise ValueError("Collision vertex count must be divisible by 3")
    if vertex_count != len(triangle_material_indices) * 3:
        raise ValueError("Collision index count does not match triangle-material table")
    if vertex_count > 65535:
        raise ValueError("Legacy collision index format is 16-bit; vertex count exceeds 65535")
    if material_count <= 0:
        raise ValueError("Legacy collision index section requires at least one material group")
    if any(index < 0 or index >= material_count for index in triangle_material_indices):
        raise ValueError("Collision triangle references an unknown material index")

    index_values: list[int] = []
    groups = bytearray()
    for material_index in range(material_count):
        start_index = len(index_values)
        for triangle_index, triangle_material in enumerate(triangle_material_indices):
            if triangle_material == material_index:
                first_vertex = triangle_index * 3
                index_values.extend((first_vertex, first_vertex + 1, first_vertex + 2))
        index_span = len(index_values) - start_index
        if index_span % 3:
            raise AssertionError("Collision material group is not triangle-aligned")
        # In legacy resources group triangles are defined by their index span;
        # startVertex and nVertices are both zero.
        groups.extend(struct.pack("<4I", start_index, index_span // 3, 0, 0))

    index_count = len(index_values)
    header = bytearray(72)
    header[:4] = b"list"
    struct.pack_into("<II", header, 64, index_count, material_count)
    indices = struct.pack("<" + "H" * index_count, *index_values)
    return bytes(header) + indices + bytes(groups), index_count


def build_bsp2_spatial_tree(
    triangles: list[tuple[tuple[float, float, float], ...]],
    max_leaf_triangles: int = 10,
) -> tuple[list[int], list[int], list[tuple]]:
    """Build the BigWorld BSP2 tree, including shared-triangle references.

    BigWorld stores each WorldTriangle once. If a triangle crosses a partition
    plane it is referenced by both children; the additional references are
    serialized in the shared-triangle-pointer array. Each branch plane comes
    from one of that node's own triangles, and leaves contain at most ten
    triangle references unless all candidate planes are degenerate.
    """
    if max_leaf_triangles < 1:
        raise ValueError("BSP2 maximum leaf triangle count must be positive")
    if not triangles:
        raise ValueError("Cannot build BSP2 tree without triangles")

    def f32(value: float) -> float:
        return struct.unpack("<f", struct.pack("<f", float(value)))[0]

    def subtract(a, b):
        return tuple(f32(a[axis] - b[axis]) for axis in range(3))

    def dot(a, b):
        first = f32(f32(a[0] * b[0]) + f32(a[1] * b[1]))
        return f32(first + f32(a[2] * b[2]))

    points_by_triangle = []
    for triangle_index, triangle in enumerate(triangles):
        if len(triangle) != 3:
            raise ValueError(f"BSP2 triangle {triangle_index} must contain 3 vertices")
        points = [tuple(f32(value) for value in point) for point in triangle]
        if any(len(point) != 3 for point in points):
            raise ValueError(f"BSP2 triangle {triangle_index} has an invalid vertex")
        if not all(math.isfinite(value) for point in points for value in point):
            raise ValueError(f"BSP2 triangle {triangle_index} has non-finite coordinates")
        points_by_triangle.append(tuple(points))

    sentinel = 0xFFFFFFFF
    dummy_plane = (1.0, 0.0, 0.0, 0.0)
    tolerance = 0.01
    max_nodes = max(100_000, len(triangles) * 256)

    def plane_from_triangle(triangle_index: int):
        p0, p1, p2 = points_by_triangle[triangle_index]
        edge1 = subtract(p1, p0)
        edge2 = subtract(p2, p0)
        normal = cross(edge1, edge2)
        normal = tuple(f32(value) for value in normal)
        length = math.sqrt(max(0.0, dot(normal, normal)))
        if not math.isfinite(length) or length <= 1e-12:
            return None
        normal = tuple(f32(value / length) for value in normal)
        distance = dot(normal, p0)
        return normal + (distance,)

    def plane_distance(plane, point):
        return f32(dot(plane[:3], point) - plane[3])

    def classify(points, plane) -> int:
        front = False
        back = False
        for point in points:
            distance = plane_distance(plane, point)
            if distance > tolerance:
                front = True
            if distance < -tolerance:
                back = True
        if front and back:
            return 3
        if front:
            return 1
        if back:
            return 2
        return 0

    def append_distinct(polygon, point):
        if not polygon:
            polygon.append(point)
            return
        delta = subtract(point, polygon[-1])
        if dot(delta, delta) > 1e-6:
            polygon.append(point)

    def compress_polygon(polygon):
        if len(polygon) < 3:
            polygon.clear()
            return
        delta = subtract(polygon[0], polygon[-1])
        if dot(delta, delta) <= 1e-6:
            polygon.pop()
        if len(polygon) < 3:
            polygon.clear()

    def split_polygon(polygon, plane):
        front_polygon = []
        back_polygon = []
        if not polygon:
            return front_polygon, back_polygon

        previous = polygon[-1]
        previous_distance = plane_distance(plane, previous)
        previous_front = previous_distance > 0.0

        for current in polygon:
            current_distance = plane_distance(plane, current)
            current_front = current_distance > 0.0
            if current_front != previous_front:
                denominator = f32(current_distance - previous_distance)
                ratio = abs(f32(previous_distance / denominator))
                cut_point = tuple(
                    f32(
                        previous[axis]
                        + f32(ratio * f32(current[axis] - previous[axis]))
                    )
                    for axis in range(3)
                )
                append_distinct(front_polygon, cut_point)
                append_distinct(back_polygon, cut_point)

            if current_front:
                append_distinct(front_polygon, current)
            else:
                append_distinct(back_polygon, current)

            previous = current
            previous_distance = current_distance
            previous_front = current_front

        compress_polygon(front_polygon)
        compress_polygon(back_polygon)
        return front_polygon, back_polygon

    # Node IDs are allocated breadth-first, matching BSPTreeTool's node order.
    # A reference is (source triangle index, clipped polygon or None).
    nodes = [{
        "refs": [(index, None) for index in range(len(points_by_triangle))],
        "front": sentinel,
        "back": sentinel,
        "plane": dummy_plane,
        "triangles": [],
    }]
    current_node = 0

    while current_node < len(nodes):
        node = nodes[current_node]
        refs = node.pop("refs")
        if len(refs) <= max_leaf_triangles:
            node["triangles"] = refs
            node["plane"] = dummy_plane
            current_node += 1
            continue

        # The native constructor evaluates up to fifteen triangle planes.
        # Candidate indices are sampled deterministically from the full
        # node so each conversion is reproducible and avoids input-order bias.
        candidate_count = min(15, len(refs))
        if candidate_count == len(refs):
            candidate_positions = list(range(len(refs)))
        else:
            # BigWorld samples fifteen candidate triangles from the whole
            # current node. Use a node-specific deterministic PRNG so the
            # spatial tree is reproducible without biasing every node toward
            # the same positions in the incoming triangle sequence.
            state = (
                0x9E3779B9
                ^ ((current_node + 1) * 0x85EBCA6B)
                ^ (len(refs) * 0xC2B2AE35)
            ) & 0xFFFFFFFF
            selected_positions = set()
            while len(selected_positions) < candidate_count:
                state = (1664525 * state + 1013904223) & 0xFFFFFFFF
                selected_positions.add(state % len(refs))
            candidate_positions = sorted(selected_positions)

        best_plane = None
        best_plane_triangle = None
        best_both = len(refs)
        for candidate_position in candidate_positions:
            candidate_triangle = refs[candidate_position][0]
            candidate_plane = plane_from_triangle(candidate_triangle)
            if candidate_plane is None:
                continue
            both_count = 0
            for triangle_index, polygon in refs:
                # The candidate triangle defines this plane and therefore
                # belongs to the node even if float32 clipping introduced a
                # tiny distance error in its carried polygon fragment.
                if triangle_index == candidate_triangle:
                    continue
                candidate_points = polygon if polygon else points_by_triangle[triangle_index]
                if classify(candidate_points, candidate_plane) == 3:
                    both_count += 1
                    if both_count >= best_both:
                        break
            if both_count < best_both:
                best_both = both_count
                best_plane = candidate_plane
                best_plane_triangle = candidate_triangle

        if best_plane is None:
            node["triangles"] = refs
            node["plane"] = dummy_plane
            current_node += 1
            continue

        front_refs = []
        back_refs = []
        on_refs = []
        for triangle_index, polygon in refs:
            candidate_points = polygon if polygon else points_by_triangle[triangle_index]
            side = (
                0 if triangle_index == best_plane_triangle
                else classify(candidate_points, best_plane)
            )
            if side == 0:
                on_refs.append((triangle_index, polygon))
            elif side == 1:
                front_refs.append((triangle_index, polygon))
            elif side == 2:
                back_refs.append((triangle_index, polygon))
            else:
                source_polygon = polygon if polygon else list(points_by_triangle[triangle_index])
                front_polygon, back_polygon = split_polygon(source_polygon, best_plane)
                front_refs.append((triangle_index, front_polygon))
                back_refs.append((triangle_index, back_polygon))

        if not front_refs and not back_refs:
            node["triangles"] = on_refs
            node["plane"] = dummy_plane
            current_node += 1
            continue

        # Native BSP validation requires a partitioned node to own at least
        # one triangle on its own plane (the candidate triangle normally does).
        if not on_refs:
            # Do not emit a structurally invalid branch if a degenerate or
            # numerically unstable input prevented the split-plane triangle
            # from remaining in the parent.
            node["triangles"] = refs
            node["plane"] = dummy_plane
            current_node += 1
            continue

        node["triangles"] = on_refs
        node["plane"] = best_plane
        if front_refs:
            if len(nodes) >= max_nodes:
                raise ValueError("BSP2 construction exceeded the node safety limit")
            node["front"] = len(nodes)
            nodes.append({
                "refs": front_refs,
                "front": sentinel,
                "back": sentinel,
                "plane": dummy_plane,
                "triangles": [],
            })
        if back_refs:
            if len(nodes) >= max_nodes:
                raise ValueError("BSP2 construction exceeded the node safety limit")
            node["back"] = len(nodes)
            nodes.append({
                "refs": back_refs,
                "front": sentinel,
                "back": sentinel,
                "plane": dummy_plane,
                "triangles": [],
            })
        current_node += 1

    triangle_nodes: list[list[int]] = [[] for _ in points_by_triangle]
    for node_index, node in enumerate(nodes):
        for triangle_index, _polygon in node["triangles"]:
            triangle_nodes[triangle_index].append(node_index)

    if any(not owners for owners in triangle_nodes):
        raise ValueError("BSP2 tree left one or more triangles unreferenced")

    # BigWorld sorts WorldTriangleRef records by their owning node sequence.
    # The first owner receives the triangle itself; subsequent owners receive
    # entries in the global shared-triangle-pointer table.
    triangle_order = sorted(
        range(len(points_by_triangle)),
        key=lambda index: (tuple(triangle_nodes[index]), index),
    )
    output_index_by_source = {
        source_index: output_index
        for output_index, source_index in enumerate(triangle_order)
    }

    direct_by_node = [[] for _ in nodes]
    shared_by_node = [[] for _ in nodes]
    for source_index in triangle_order:
        owners = triangle_nodes[source_index]
        output_index = output_index_by_source[source_index]
        direct_by_node[owners[0]].append(output_index)
        for owner in owners[1:]:
            shared_by_node[owner].append(output_index)

    shared_triangle_order = []
    serialized_nodes = []
    for node_index, node in enumerate(nodes):
        direct = direct_by_node[node_index]
        shared = shared_by_node[node_index]
        if direct and direct != list(range(direct[0], direct[0] + len(direct))):
            raise AssertionError("BSP2 direct triangles are not contiguous by owner")

        direct_offset = direct[0] if direct else sentinel
        shared_offset = len(shared_triangle_order) if shared else sentinel
        shared_triangle_order.extend(shared)
        normal_x, normal_y, normal_z, distance = node["plane"]
        serialized_nodes.append((
            node["front"], node["back"],
            normal_x, normal_y, normal_z, distance,
            direct_offset, len(direct),
            shared_offset, len(shared),
        ))

    return triangle_order, shared_triangle_order, serialized_nodes


def make_bsp2_v2(triangles: list[tuple[tuple[float, float, float], ...]],
                 bounds: tuple[tuple[float, float, float], tuple[float, float, float]],
                 triangle_material_indices: Optional[list[int]] = None) -> bytes:
    """Write the native BigWorld BSP v2 record layout used by WoT 0.9.22.

    On disk, each WorldTriangle.flags field is a material-table index, not
    the final packed collisionFlags/materialKind value. BigWorld resolves
    that index through bsp2_materials and the matching visual material when
    WGBspCollisionModel loads the BSP2 tree.
    """
    if not triangles:
        raise ValueError("Cannot write BSP2 with zero triangles")
    triangle_count = len(triangles)
    if triangle_material_indices is None:
        triangle_material_indices = [0] * triangle_count
    if len(triangle_material_indices) != triangle_count:
        raise ValueError("BSP2 triangle-material index count does not match triangle count")
    if any(index < 0 or index > 0xFFFF for index in triangle_material_indices):
        raise ValueError("BSP2 material index is outside uint16 range")

    triangle_order, shared_triangle_order, nodes = build_bsp2_spatial_tree(triangles)
    body = bytearray(struct.pack(
        "<7I",
        BSP2_MAGIC, 16, 40, 40,
        triangle_count, len(nodes), len(shared_triangle_order),
    ))
    lo, hi = bounds
    body.extend(struct.pack("<8f", *lo, *hi, 0.0, 0.0))

    for triangle_index in triangle_order:
        triangle = triangles[triangle_index]
        material_index = triangle_material_indices[triangle_index]
        flat = tuple(float(value) for point in triangle for value in point)
        if not all(math.isfinite(value) for value in flat):
            raise ValueError("Non-finite Havok triangle coordinate")
        body.extend(struct.pack("<9fHH", *flat, material_index, 0))

    for triangle_index in shared_triangle_order:
        body.extend(struct.pack("<I", triangle_index))
    for node in nodes:
        body.extend(struct.pack("<II4fIIII", *node))

    expected = (
        60
        + triangle_count * 40
        + len(shared_triangle_order) * 4
        + len(nodes) * 40
    )
    if len(body) != expected:
        raise AssertionError(f"BSP2 v2 writer size mismatch: {len(body)} != {expected}")
    validate_bsp2_v2(bytes(body))
    return bytes(body)


def validate_bsp2_v2(
    data: bytes, *, strict_partition_planes: bool = False
) -> dict:
    if len(data) < 100:
        raise ValueError("BSP2 v2 too short")
    magic, plane_size, triangle_size, node_size, triangle_count, node_count, shared_count = struct.unpack_from(
        "<7I", data
    )
    if magic != BSP2_MAGIC or (plane_size, triangle_size, node_size) != (16, 40, 40):
        raise ValueError("Not a legacy BSP\\x02 v2 payload")
    if node_count < 1:
        raise ValueError("BSP2 must contain a root node")
    if (
        triangle_count > 20_000_000
        or node_count > 20_000_000
        or shared_count > 100_000_000
    ):
        raise ValueError("BSP2 record counts are unreasonable")
    expected = 60 + triangle_count * 40 + shared_count * 4 + node_count * 40
    if expected != len(data):
        raise ValueError(f"BSP2 v2 length mismatch: {len(data)} != {expected}")

    triangles = []
    for triangle_index in range(triangle_count):
        values = struct.unpack_from("<9fHH", data, 60 + triangle_index * 40)
        if values[10] != 0:
            raise ValueError(f"BSP2 triangle {triangle_index}: non-zero padding")
        if not all(math.isfinite(value) for value in values[:9]):
            raise ValueError(f"BSP2 triangle {triangle_index}: non-finite vertex")
        triangles.append((
            tuple(values[0:3]),
            tuple(values[3:6]),
            tuple(values[6:9]),
        ))

    shared_start = 60 + triangle_count * 40
    shared_triangles = (
        list(struct.unpack_from("<" + "I" * shared_count, data, shared_start))
        if shared_count else []
    )
    if any(index >= triangle_count for index in shared_triangles):
        raise ValueError("BSP2 shared-triangle pointer is outside the triangle array")

    node_start = shared_start + shared_count * 4
    nodes = []
    direct_ranges = []
    shared_ranges = []
    parent_counts = [0] * node_count
    for node_index in range(node_count):
        node = struct.unpack_from("<II4fIIII", data, node_start + node_index * 40)
        front, back = node[:2]
        plane = node[2:6]
        direct_offset, direct_count, shared_offset, node_shared_count = node[6:10]

        if not all(math.isfinite(value) for value in plane):
            raise ValueError(f"BSP2 node {node_index}: non-finite plane")
        if front != 0xFFFFFFFF:
            if front >= node_count or front == node_index:
                raise ValueError(f"BSP2 node {node_index}: invalid front child {front}")
            parent_counts[front] += 1
        if back != 0xFFFFFFFF:
            if back >= node_count or back == node_index:
                raise ValueError(f"BSP2 node {node_index}: invalid back child {back}")
            parent_counts[back] += 1

        if direct_offset == 0xFFFFFFFF:
            if direct_count:
                raise ValueError(f"BSP2 node {node_index}: null direct-triangle offset has a count")
        elif direct_count == 0 or direct_offset + direct_count > triangle_count:
            raise ValueError(f"BSP2 node {node_index}: direct-triangle range is invalid")
        else:
            direct_ranges.append((direct_offset, direct_offset + direct_count))

        if shared_offset == 0xFFFFFFFF:
            if node_shared_count:
                raise ValueError(f"BSP2 node {node_index}: null shared offset has a count")
        elif node_shared_count == 0 or shared_offset + node_shared_count > shared_count:
            raise ValueError(f"BSP2 node {node_index}: shared-triangle range is invalid")
        else:
            shared_ranges.append((shared_offset, shared_offset + node_shared_count))

        if front != 0xFFFFFFFF or back != 0xFFFFFFFF:
            normal_length = math.sqrt(sum(value * value for value in plane[:3]))
            if abs(normal_length - 1.0) > 1e-3:
                raise ValueError(f"BSP2 node {node_index}: partition normal is not normalized")
            referenced_triangles = []
            direct_references = []
            shared_references = []
            if direct_offset != 0xFFFFFFFF:
                direct_references = list(
                    range(direct_offset, direct_offset + direct_count)
                )
                referenced_triangles.extend(direct_references)
            if shared_offset != 0xFFFFFFFF:
                shared_references = shared_triangles[
                    shared_offset:shared_offset + node_shared_count
                ]
                referenced_triangles.extend(shared_references)
            if not referenced_triangles:
                raise ValueError(f"BSP2 node {node_index}: branch has no triangle references")
            has_plane_triangle = False
            for triangle_index in referenced_triangles:
                triangle = triangles[triangle_index]
                distances = [
                    sum(plane[axis] * point[axis] for axis in range(3)) - plane[3]
                    for point in triangle
                ]
                max_distance = max(abs(value) for value in distances)
                if strict_partition_planes and max_distance > BSP2_PLANE_TOLERANCE + 1e-4:
                    reference_kind = (
                        "shared" if triangle_index in shared_references else "direct"
                    )
                    raise ValueError(
                        f"BSP2 node {node_index}: {reference_kind} triangle "
                        f"{triangle_index} is {max_distance:.6g} m from its "
                        f"partition plane {tuple(plane)}; direct={direct_references}, "
                        f"shared={shared_references}, triangle={triangle}"
                    )
                if max_distance <= 1e-3:
                    has_plane_triangle = True
            if not has_plane_triangle:
                raise ValueError(
                    f"BSP2 node {node_index}: no direct or shared triangle lies on its partition plane"
                )
        nodes.append(node)

    if parent_counts[0] != 0 or any(count != 1 for count in parent_counts[1:]):
        raise ValueError("BSP2 node graph does not have exactly one root and one parent per child")

    def verify_complete_ranges(ranges, total, name):
        ranges.sort()
        cursor = 0
        for start, end in ranges:
            if start != cursor:
                raise ValueError(f"BSP2 {name} ranges overlap or leave gaps")
            cursor = end
        if cursor != total:
            raise ValueError(f"BSP2 {name} ranges do not cover the serialized array")

    verify_complete_ranges(direct_ranges, triangle_count, "direct-triangle")
    verify_complete_ranges(shared_ranges, shared_count, "shared-triangle")

    for node_index, node in enumerate(nodes):
        shared_offset, node_shared_count = node[8:10]
        if shared_offset != 0xFFFFFFFF:
            direct_offset, direct_count = node[6:8]
            direct = set(range(direct_offset, direct_offset + direct_count))
            for triangle_index in shared_triangles[shared_offset:shared_offset + node_shared_count]:
                if triangle_index in direct:
                    raise ValueError(f"BSP2 node {node_index}: triangle is both direct and shared")

    visited = set()
    pending = [0]
    while pending:
        node_index = pending.pop()
        if node_index in visited:
            raise ValueError("BSP2 node graph contains a cycle or shared child")
        visited.add(node_index)
        pending.extend(child for child in nodes[node_index][:2] if child != 0xFFFFFFFF)
    if len(visited) != node_count:
        raise ValueError("BSP2 node tree contains unreachable nodes")

    return {
        "triangles": triangle_count,
        "nodes": node_count,
        "shared_triangle_pointers": shared_count,
        "bytes": len(data),
    }

def normalize_collision_material_names(material_names: Iterable[str]) -> list[str]:
    names = []
    seen = set()
    for item in material_names:
        value = str(item).strip()
        if value and value not in seen:
            names.append(value)
            seen.add(value)
    if not names:
        raise ValueError("Havok collision material-name table is empty")
    return names


def append_collision_material_ids(parent: ET.Element, material_names: Iterable[str]) -> None:
    for name in normalize_collision_material_names(material_names):
        ET.SubElement(parent, "id").text = f"\t{name}\t"


def make_bsp2_materials(material_names: list[str]) -> bytes:
    root = ET.Element("temp_bsp_materials.xml")
    append_collision_material_ids(root, material_names)
    ET.indent(root, space="\t")
    return ET.tostring(root, encoding="utf-8", xml_declaration=False)


def make_collision_model(
    bounds,
    canonical_root: PurePosixPath,
    rel_stem: PurePosixPath,
    material_names: list[str],
) -> bytes:
    root = ET.Element("root")
    # The legacy collision .model stores an empty materialNames string.
    # Per-triangle IDs are resolved through bsp2_materials and visual_processed.
    make_node(root, "materialNames", "", 1)
    box = ET.SubElement(root, "visibilityBox")
    lo, hi = bounds
    # Legacy visibilityBox bounds are textual DataSection strings.
    make_node(box, "min", " ".join(format(x, ".9g") for x in lo), 1)
    make_node(box, "max", " ".join(format(x, ".9g") for x in hi), 1)
    visual_path = (canonical_root / rel_stem).as_posix()
    ET.SubElement(root, "nodelessVisual").text = visual_path
    payload = encode_datasection(root)
    validate_model_payload(payload)
    return payload


def extract_collision_material_properties(collision_graph: dict,
                                         material_names: list[str]) -> dict[str, dict[str, int]]:
    """Resolve legacy BSP material IDs to the Havok collision flags and material kinds.

    BSP2 stores a material-table index per triangle. BigWorld then resolves that
    table entry through the visual material identifier and reads collisionFlags
    plus materialKind from the matching visual material. Havok's
    HKBodyFlagsData.normalMatKind is that materialKind for the current,
    undamaged collision body.
    """
    flags_by_name = {}
    for module in collision_graph.get("modules", []):
        if str(module.get("resource_type", "")).casefold() != "hkbodyflagsdata":
            continue
        for flag in module.get("body_flags", []):
            name = str(flag.get("name") or "").strip()
            key = name.casefold()
            if not key:
                continue
            collision_flags = flag.get("collisionFlags")
            material_kind = flag.get("normalMatKind")
            if collision_flags is None or material_kind is None:
                continue
            try:
                values = {
                    "collisionFlags": int(collision_flags),
                    "materialKind": int(material_kind),
                }
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Invalid HKBodyFlagsData values for material {name!r}") from exc
            if any(value < 0 or value > 0xFF for value in values.values()):
                raise ValueError(f"HKBodyFlagsData values are outside uint8 range for material {name!r}")
            previous = flags_by_name.get(key)
            if previous is not None and previous != values:
                raise ValueError(f"Conflicting HKBodyFlagsData entries for material {name!r}")
            flags_by_name[key] = values

    result = {}
    missing = []
    for name in material_names:
        values = flags_by_name.get(str(name).strip().casefold())
        if values is None:
            missing.append(name)
        else:
            result[name] = dict(values)
    if missing:
        raise ValueError(
            "Missing HKBodyFlagsData collisionFlags/normalMatKind for BSP2 materials: "
            + ", ".join(missing)
        )
    return result


def make_collision_visual(bounds, vertex_count: int, index_count: int,
                          material_ids: list[str],
                          material_properties: dict[str, dict[str, int]],
                          bounds_type: int = 3) -> bytes:
    root = ET.Element("root")
    node = ET.SubElement(root, "node")
    ET.SubElement(node, "identifier").text = "Scene Root"
    # WoT 0.9.22 collision visuals store the complete 4x3 transform as one float array.
    make_node(node, "transform", "1 0 0 0 1 0 0 0 1 0 0 0", 3)

    render_set = ET.SubElement(root, "renderSet")
    # The original 0.9.22 DataSection uses a boolean leaf here, not an integer.
    make_node(render_set, "treatAsWorldSpaceObject", "0", 4)
    ET.SubElement(render_set, "node").text = "Scene Root"
    geometry = ET.SubElement(render_set, "geometry")
    # Type-5 DataSection values are Base64-encoded in the XML representation.
    # The stock 0.9.22 token is already the literal text "vertices"; encoding
    # that word again changes the six-byte resource ID and breaks VisualLoader.
    make_node(geometry, "vertices", LEGACY_COLLISION_VERTEX_BLOB_TEXT, 5)
    ET.SubElement(geometry, "primitive").text = "indices"
    if not material_ids:
        raise ValueError("Collision visual requires at least one material")
    for group_index, material_id in enumerate(material_ids):
        group = ET.SubElement(geometry, "primitiveGroup")
        group.text = str(group_index)
        set_ds_type(group, 2)
        material = ET.SubElement(group, "material")
        ET.SubElement(material, "identifier").text = material_id
        ET.SubElement(material, "fx").text = "shaders/std_effects/lightonly.fx"
        properties = material_properties.get(material_id)
        if properties is None:
            raise ValueError(f"Missing collision properties for visual material {material_id!r}")
        make_node(material, "collisionFlags", str(properties["collisionFlags"]), 2)
        make_node(material, "materialKind", str(properties["materialKind"]), 2)
        diffuse = ET.SubElement(material, "property")
        diffuse.text = "diffuseMap"
        ET.SubElement(diffuse, "Texture").text = f"objects/misc/collisions_mat/{material_id}.dds"

        # Stock 0.9.22 collision visuals use doubleSided for armor and the
        # surveying-device surface, but not for gun or track collision groups.
        material_key = material_id.casefold()
        if material_key.startswith("armor_") or material_key == "surveyingdevice":
            double_sided = ET.SubElement(material, "property")
            double_sided.text = "doubleSided"
            make_node(double_sided, "Bool", "1", 4)
        make_node(group, "groupOrigin", "0 0 0", 3)

    box = ET.SubElement(root, "boundingBox")
    lo, hi = bounds
    make_node(box, "min", " ".join(format(x, ".9g") for x in lo), bounds_type)
    make_node(box, "max", " ".join(format(x, ".9g") for x in hi), bounds_type)
    # geometrySize uses the legacy 32-byte vertex, 16-bit index, and 16-byte group records.
    geometry_size = vertex_count * 32 + index_count * 2 + len(material_ids) * 16
    make_node(root, "geometrySize", str(geometry_size), 2)
    make_node(root, "minUVDensity", "0", 3)
    payload = encode_datasection(root)
    typed_root, _effects, _props = validate_visual_payload(payload)

    # Verify the exact stock 0.9.22 type-5 BLOB resource ID. Its textual form
    # is "vertices" and its decoded payload is six bytes, not ASCII "vertices".
    geometry_node = typed_root.find("renderSet/geometry")
    vertices_node = geometry_node.find("vertices") if geometry_node is not None else None
    world_space_node = typed_root.find("renderSet/treatAsWorldSpaceObject")
    expected_vertex_blob = LEGACY_COLLISION_VERTEX_BLOB_TEXT
    if vertices_node is None or _leaf_type(vertices_node) != 5:
        raise ValueError("Legacy collision visual geometry/vertices must be a BLOB (type 5)")
    if (vertices_node.text or "").strip() != expected_vertex_blob:
        raise ValueError("Legacy collision visual geometry/vertices has an invalid 0.9.22 BLOB token")
    if _leaf_bytes(vertices_node)[1] != LEGACY_COLLISION_VERTEX_BLOB_DATA:
        raise ValueError("Legacy collision visual geometry/vertices has an invalid six-byte resource ID")
    if world_space_node is None or _leaf_type(world_space_node) != 4:
        raise ValueError("Legacy collision visual treatAsWorldSpaceObject must be a boolean (type 4)")
    if visual_geometry_refs(typed_root, allow_opaque=True) != {"vertices", "indices"}:
        raise ValueError("Legacy collision visual geometry references do not resolve to vertices/indices")
    return payload


def _transform_havok_point(point, fields):
    scale = fields.get("scale") or {}
    translation = fields.get("translation") or {}
    rotation = fields.get("rotation") or {}
    x, y, z = (float(point[i]) for i in range(3))
    sx, sy, sz = (float(scale.get(k, 1.0)) for k in ("x", "y", "z"))
    x, y, z = x * sx, y * sy, z * sz
    raw_hex = rotation.get("raw_hex") if isinstance(rotation, dict) else None
    if raw_hex:
        qx, qy, qz, qw = struct.unpack("<4f", bytes.fromhex(raw_hex))
        tx = 2.0 * (qy * z - qz * y)
        ty = 2.0 * (qz * x - qx * z)
        tz = 2.0 * (qx * y - qy * x)
        x = x + qw * tx + (qy * tz - qz * ty)
        y = y + qw * ty + (qz * tx - qx * tz)
        z = z + qw * tz + (qx * ty - qy * tx)
    x += float(translation.get("x", 0.0))
    y += float(translation.get("y", 0.0))
    z += float(translation.get("z", 0.0))
    return (x, y, z)


def _havok_body_pose_transform(body: dict) -> dict:
    pose = body.get("pose_fields") or {}
    transform = {"scale": {"x": 1.0, "y": 1.0, "z": 1.0}}
    position = pose.get("position") if isinstance(pose, dict) else None
    if isinstance(position, dict) and position.get("raw_hex"):
        raw = bytes.fromhex(position["raw_hex"])
        if len(raw) >= 12:
            x, y, z = struct.unpack_from("<3f", raw)
            if all(math.isfinite(value) for value in (x, y, z)):
                transform["translation"] = {"x": x, "y": y, "z": z}
    orientation = pose.get("orientation") if isinstance(pose, dict) else None
    if isinstance(orientation, dict) and orientation.get("raw_hex"):
        raw = bytes.fromhex(orientation["raw_hex"])
        if len(raw) >= 16:
            quaternion = struct.unpack_from("<4f", raw)
            if all(math.isfinite(value) for value in quaternion):
                transform["rotation"] = {"raw_hex": raw[:16].hex()}
    return transform


def collision_body_geometry_candidates(collision_graph, compressed_pieces, convex_pieces):
    """Build world-space triangle candidates from Havok rigid-body shapes."""
    compressed_by_item = {piece.source_item: piece for piece in compressed_pieces}
    convex_by_vertices = {piece.source_item: piece for piece in convex_pieces}
    flags_by_name = {}
    for module in collision_graph.get("modules", []):
        if module.get("resource_type") == "HKBodyFlagsData":
            for flag in module.get("body_flags", []):
                flags_by_name[flag.get("name", "").casefold()] = flag

    candidates = []
    for module in collision_graph.get("modules", []):
        if module.get("resource_type") != "hknpPhysicsSystemData":
            continue
        for system in module.get("systems", []):
            for body in system.get("bodies", []):
                body_name = body.get("name", "")
                flag_name = body_name[2:] if body_name.startswith("s_") else body_name
                flag = flags_by_name.get(flag_name.casefold(), {})
                transforms = {}
                body_transform = _havok_body_pose_transform(body)
                for shape in body.get("shape_graph", []):
                    for instance in shape.get("instances", []):
                        child_id = instance.get("shape_item")
                        if child_id:
                            transforms[child_id] = instance.get("fields", {})
                triangles = []
                source_pieces = []
                for shape in body.get("shape_graph", []):
                    shape_type = shape.get("type", "")
                    first = shape.get("first_entry", {})
                    piece = None
                    if shape_type == "hknpCompressedMeshShape":
                        data_id = first.get("data", {}).get("item_ref", 0)
                        piece = compressed_by_item.get(data_id)
                    elif shape_type in ("hknpConvexShape", "hknpTriangleShape"):
                        vertices_id = first.get("hull", {}).get("vertices", {}).get("item_ref", 0)
                        piece = convex_by_vertices.get(vertices_id)
                    if piece is None or not piece.triangles:
                        continue
                    fields = transforms.get(shape.get("item"), {})
                    for face in piece.triangles:
                        points = [_transform_havok_point(piece.vertices[index], fields) for index in face]
                        points = [_transform_havok_point(point, body_transform) for point in points]
                        triangles.append(tuple(points))
                    source_pieces.append({
                        "shape_item": shape.get("item"),
                        "shape_type": shape_type,
                        "source_item": piece.source_item,
                        "triangles": len(piece.triangles),
                    })
                if not triangles:
                    continue
                candidates.append({
                    "key": f'{module.get("resource_name")}/{body_name}',
                    "resource": module.get("resource_name"),
                    "body": body_name,
                    "normalMatKind": flag.get("normalMatKind"),
                    "material_name": flag.get("name") or flag_name,
                    "collisionFlags": flag.get("collisionFlags"),
                    "source_pieces": source_pieces,
                    "triangles": triangles,
                })
    return candidates


def _collision_candidate_material_index(candidate: dict, material_names: list[str]) -> Optional[int]:
    """Resolve a Havok body to the legacy BSP material by its semantic name."""
    lookup = {name.casefold(): index for index, name in enumerate(material_names)}
    values = [
        str(candidate.get("material_name") or ""),
        str(candidate.get("body") or ""),
    ]
    for value in values:
        key = value.strip().casefold()
        if key.startswith("s_"):
            key = key[2:]
        if key in lookup:
            return lookup[key]
        # Some Havok versions name the physical gun body gun_01/gun_02,
        # while the legacy collision material is simply "gun".
        if key.startswith("gun_") and "gun" in lookup:
            return lookup["gun"]
    return None


def _collision_candidate_bounds(candidate: dict):
    points = [point for triangle in candidate.get("triangles", []) for point in triangle]
    if not points:
        return None
    return (
        tuple(min(point[axis] for point in points) for axis in range(3)),
        tuple(max(point[axis] for point in points) for axis in range(3)),
    )


def _collision_candidate_bounds_delta(left: dict, right: dict) -> float:
    left_bounds = _collision_candidate_bounds(left)
    right_bounds = _collision_candidate_bounds(right)
    if left_bounds is None or right_bounds is None:
        return float("inf")
    return max(
        abs(left_bounds[corner][axis] - right_bounds[corner][axis])
        for corner in range(2) for axis in range(3)
    )


def select_legacy_collision_bodies(candidates: list[dict],
                                   material_names: list[str]) -> list[dict]:
    """Select new-Havok body geometry that represents the legacy collision.

    Collision Physics Data is the primary source. For the gun material only,
    prefer a matching Physics Physics Data body when it is at least 3x simpler;
    audit fixtures show that this is the legacy gun proxy in several vehicles.
    """
    primary = [
        item for item in candidates
        if str(item.get("resource", "")).casefold() == "collision physics data"
        and item.get("triangles")
    ]
    physics = [
        item for item in candidates
        if str(item.get("resource", "")).casefold() == "physics physics data"
        and item.get("triangles")
    ]
    selected = []
    for source in primary:
        material_index = _collision_candidate_material_index(source, material_names)
        if material_index is None:
            raise ValueError(
                f"Cannot map Havok collision body {source.get('key')} "
                f"to legacy materials {material_names}"
            )
        chosen = source
        if material_names[material_index].casefold() == "gun":
            alternatives = [
                item for item in physics
                if _collision_candidate_material_index(item, material_names) == material_index
            ]
            if alternatives:
                alternative = min(alternatives, key=lambda item: len(item["triangles"]))
                if (
                    len(alternative["triangles"]) * 3 <= len(source["triangles"])
                    and _collision_candidate_bounds_delta(source, alternative) <= 0.05
                ):
                    chosen = alternative
        selected.append({
            "candidate": chosen,
            "material_index": material_index,
            "material_name": material_names[material_index],
        })
    return selected


def generate_collision_resources(havok_payload: bytes, source_name: str,
                                 rel_havok: PurePosixPath, output_vehicle: Path,
                                 canonical_root: PurePosixPath, havok_parser=None) -> dict:
    """Generate client collision resources with the independent collision builder."""
    from modules.collision_builder import build_collision_resources

    return build_collision_resources(
        havok_payload,
        source_name,
        rel_havok,
        output_vehicle,
        canonical_root,
        havok_parser=havok_parser,
    )


def output_vehicle_resource_root(group: dict) -> PurePosixPath:
    """Return the physical output directory belonging to this source archive.

    A vehicle variant may intentionally point its model descriptors at another
    vehicle's shared visual/collision resource root. That must not redirect
    its own output directory or allow it to erase the referenced base vehicle.
    """
    raw_root = group.get("raw_root")
    if raw_root is None:
        raise ValueError(f"{group.get('model_id', '<unknown>')}: source archive has no raw vehicle root")
    root = PurePosixPath(str(raw_root).replace("\\", "/"))
    if not root.parts or any(part in {"", ".", ".."} for part in root.parts):
        raise ValueError(f"{group.get('model_id', '<unknown>')}: invalid source vehicle root {root}")
    return root


def infer_canonical_root(group: dict) -> PurePosixPath:
    for rel, payload, _source in group["resources"].values():
        if rel.suffix.casefold() != ".model":
            continue
        try:
            root = decode_datasection(payload)
        except Exception:
            continue
        rel_stem = rel.with_suffix("").parts
        for field in ("nodefullVisual", "nodelessVisual"):
            value = (root.findtext(field) or "").strip().replace("\\", "/")
            parts = tuple(p for p in value.split("/") if p)
            if len(parts) > len(rel_stem) and tuple(p.casefold() for p in parts[-len(rel_stem):]) == tuple(p.casefold() for p in rel_stem):
                prefix = parts[:-len(rel_stem)]
                if prefix:
                    return PurePosixPath(*prefix)
    raw = tuple(p for p in group["raw_root"].parts if p.casefold() not in {"new", "old", "res"})
    return PurePosixPath(*raw) if raw else PurePosixPath("vehicles/unknown") / group["model_id"]


def lod_number(path: PurePosixPath) -> int:
    for part in path.parts:
        match = re.fullmatch(r"lod(\d+)", part, re.IGNORECASE)
        if match:
            return int(match.group(1))
    return 99


def find_primitive_source(
    resources: dict,
    visual_rel: PurePosixPath,
    required_refs: Optional[set[str]],
) -> tuple[Optional[PurePosixPath], Optional[list[PrimitiveSection]]]:
    # BigWorld resolves a visual's geometry from the exact sibling primitive
    # resource. Never search another LOD/module/folder: repeated stems such as
    # Hull or Chassis do not make those geometry streams interchangeable.
    target = visual_rel.with_suffix(".primitives_processed")
    resource = resources.get(target.as_posix().casefold())
    if resource is None:
        return None, None

    rel, payload, _source = resource
    if rel.as_posix().casefold() != target.as_posix().casefold():
        return None, None
    try:
        sections = parse_primitive_file(payload)
    except Exception:
        return None, None

    names = {section.name.casefold() for section in sections}
    if required_refs is None:
        required = {
            section.name.casefold()
            for section in sections
            if (info := section_suffix(section.name)) is not None
            and info[1] in {"vertices", "indices"}
        }
        if not required:
            return None, None
    else:
        required = {reference.casefold() for reference in required_refs}
    if not required.issubset(names):
        return None, None
    return rel, sections


def validate_vehicle_resource_module_completeness(
    source_resources: dict,
    output_vehicle: Path,
    output_files: Optional[list[Path]] = None,
) -> tuple[dict, list[str]]:
    """Require each source model module to export a local model/visual/primitive trio.

    A module is keyed by its complete relative parent path and stem. This is
    deliberate: normal/lod0/Chassis and crash/lod0/Chassis are different
    modules and must never satisfy each other's resource requirements.
    """
    source_modules: dict[tuple[str, str], dict] = {}
    for rel, _payload, _source in source_resources.values():
        suffix = rel.suffix.casefold()
        is_collision_havok = (
            suffix == ".havok"
            and "collision_client" in {part.casefold() for part in rel.parts[:-1]}
        )
        if suffix not in MODEL_RESOURCE_SUFFIXES and not is_collision_havok:
            continue

        key = (rel.parent.as_posix().casefold(), rel.stem.casefold())
        entry = source_modules.setdefault(key, {
            "parent": rel.parent,
            "stem": rel.stem,
            "source_suffixes": set(),
            "collision_havok": False,
        })
        if is_collision_havok:
            entry["collision_havok"] = True
        else:
            entry["source_suffixes"].add(suffix)

    errors: list[str] = []
    output_modules: dict[tuple[str, str], set[str]] = {}
    candidate_files = (
        output_files if output_files is not None
        else [path for path in output_vehicle.rglob("*") if path.is_file()]
    )
    for path in candidate_files:
        if path.suffix.casefold() not in MODEL_RESOURCE_SUFFIXES:
            continue
        rel = PurePosixPath(path.relative_to(output_vehicle).as_posix())
        key = (rel.parent.as_posix().casefold(), rel.stem.casefold())
        output_modules.setdefault(key, set()).add(rel.suffix.casefold())

    expected_suffixes = set(MODEL_RESOURCE_SUFFIXES)
    for key, entry in sorted(source_modules.items()):
        source_suffixes = entry["source_suffixes"]
        parent = entry["parent"]
        stem = entry["stem"]
        if not entry["collision_havok"]:
            missing_source = sorted(expected_suffixes - source_suffixes)
            if missing_source:
                errors.append(
                    f"source module {parent.as_posix()}/{stem} is incomplete; "
                    f"missing {', '.join(missing_source)}"
                )

        missing_output = sorted(expected_suffixes - output_modules.get(key, set()))
        if missing_output:
            errors.append(
                f"output module {parent.as_posix()}/{stem} is incomplete; "
                f"missing {', '.join(missing_output)}"
            )

    expected_keys = set(source_modules)
    for key, suffixes in sorted(output_modules.items()):
        if key not in expected_keys:
            errors.append(
                f"output contains an untracked model module {key[0]}/{key[1]}"
            )
        missing = sorted(expected_suffixes - suffixes)
        if missing:
            errors.append(
                f"output module {key[0]}/{key[1]} is incomplete; "
                f"missing {', '.join(missing)}"
            )

    source_native_count = sum(
        1 for entry in source_modules.values() if not entry["collision_havok"]
    )
    source_havok_count = sum(
        1 for entry in source_modules.values() if entry["collision_havok"]
    )
    summary = {
        "source_modules": len(source_modules),
        "source_native_modules": source_native_count,
        "source_collision_havok_modules": source_havok_count,
        "output_modules": len(output_modules),
        "complete": not errors,
    }
    return summary, errors


def resource_link_relative(value: str, canonical_root: PurePosixPath) -> Optional[PurePosixPath]:
    # Resource links remain literal path strings. The DataSection BLOB codec
    # must never be applied to this value, even if a segment looks Base64-like.
    value = value.strip().replace("\\", "/")
    parts = tuple(p for p in value.split("/") if p)
    pref = tuple(p.casefold() for p in canonical_root.parts)
    low = tuple(p.casefold() for p in parts)
    if len(parts) <= len(pref) or low[:len(pref)] != pref:
        return None
    rel = PurePosixPath(*parts[len(pref):])
    if any(p in {"", ".", ".."} for p in rel.parts):
        return None
    return rel


def _collision_vector(node: Optional[ET.Element], label: str) -> tuple[float, float, float]:
    if node is None or not (node.text or "").strip():
        raise ValueError(f"collision visual is missing {label}")
    try:
        values = tuple(float(value) for value in (node.text or "").replace(",", " ").split())
    except ValueError as exc:
        raise ValueError(f"collision visual {label} is not a numeric vector") from exc
    if len(values) != 3 or not all(math.isfinite(value) for value in values):
        raise ValueError(f"collision visual {label} must contain three finite floats")
    return values


def validate_collision_model_resource_chain(
    model_payload: bytes,
    vehicle_root: Path,
    canonical_root: PurePosixPath,
    *,
    geometry_size_tolerance_bytes: int = 0,
    allow_legacy_material_root: bool = False,
    validate_geometry_size: bool = True,
    validate_visual_bsp2_bounds_match: bool = True,
    validate_bsp2_index_triangle_count: bool = True,
) -> dict:
    """Validate the exact Model -> visual_processed -> primitives_processed -> BSP2 chain.

    WGBspCollisionModel::setModelName succeeds only when Model::get returns a
    model whose decompose() supplies a non-empty BSP tree. A present .model by
    itself is therefore not sufficient: its visual must resolve to a primitive
    file containing a readable BSP2 tree.
    """
    model_root = validate_model_payload(model_payload)
    visual_link = (model_root.findtext("nodelessVisual") or "").strip().replace("\\", "/")
    visual_relative = resource_link_relative(visual_link, canonical_root)
    if visual_relative is None:
        raise ValueError("collision .model nodelessVisual does not resolve inside its vehicle resource root")
    if PurePosixPath(visual_link).suffix:
        raise ValueError("collision .model nodelessVisual must be a suffix-free BigWorld visual name")

    visual_relative = visual_relative.with_suffix(".visual_processed")
    visual_path = vehicle_root.joinpath(*visual_relative.parts)
    if not visual_path.is_file():
        raise FileNotFoundError("collision .model visual is missing: " + visual_relative.as_posix())
    visual_root, _effects, _properties = validate_visual_payload(visual_path.read_bytes())
    geometry_refs = visual_geometry_refs(visual_root, allow_opaque=True)
    if geometry_refs is None:
        geometry = visual_root.find("renderSet/geometry")
        vertices_node = geometry.find("vertices") if geometry is not None else None
        primitive_node = geometry.find("primitive") if geometry is not None else None
        if (
            vertices_node is not None
            and _leaf_type(vertices_node) == 5
            and (vertices_node.text or "").strip() == "vertices"
            and primitive_node is not None
            and _leaf_type(primitive_node) == 1
            and (primitive_node.text or "").strip() == "indices"
        ):
            geometry_refs = {"vertices", "indices"}
    if geometry_refs != {"vertices", "indices"}:
        raise ValueError(
            "collision visual must reference the legacy vertices and indices streams; "
            f"found {sorted(geometry_refs) if geometry_refs is not None else 'opaque/invalid'}"
        )

    visual_min = _collision_vector(visual_root.find("boundingBox/min"), "boundingBox/min")
    visual_max = _collision_vector(visual_root.find("boundingBox/max"), "boundingBox/max")
    if any(visual_min[axis] > visual_max[axis] for axis in range(3)):
        raise ValueError("collision visual boundingBox minimum exceeds maximum")

    groups = visual_root.findall(".//primitiveGroup")
    material_ids = visual_material_ids(visual_root)
    if not groups or len(groups) != len(material_ids):
        raise ValueError("collision visual primitiveGroup/material table is empty or inconsistent")
    for group_index, group in enumerate(groups):
        try:
            actual_index = int((group.text or "").strip())
        except ValueError as exc:
            raise ValueError(f"collision visual primitiveGroup {group_index} has no numeric index") from exc
        if actual_index != group_index:
            raise ValueError("collision visual primitiveGroup indices are not contiguous")
        material = group.find("material")
        if material is None:
            raise ValueError(f"collision visual primitiveGroup {group_index} has no material")
        for field in ("collisionFlags", "materialKind"):
            value = material.findtext(field)
            try:
                numeric = int((value or "").strip())
            except ValueError as exc:
                raise ValueError(f"collision visual material {material_ids[group_index]} has invalid {field}") from exc
            if not 0 <= numeric <= 255:
                raise ValueError(f"collision visual material {material_ids[group_index]} {field} is outside uint8 range")

    primitive_relative = visual_relative.with_suffix(".primitives_processed")
    primitive_path = vehicle_root.joinpath(*primitive_relative.parts)
    if not primitive_path.is_file():
        raise FileNotFoundError("collision visual primitives resource is missing: " + primitive_relative.as_posix())
    sections = parse_primitive_file(primitive_path.read_bytes())
    by_name = {}
    for section in sections:
        key = section.name.casefold()
        if key in by_name:
            raise ValueError("collision primitives file contains duplicate section: " + section.name)
        by_name[key] = section
    blob_aliases = visual_primitive_blob_aliases(visual_root)
    for alias, target in blob_aliases:
        alias_section = by_name.get(alias.casefold())
        target_section = by_name.get(target.casefold())
        if alias_section is None:
            raise ValueError(
                "collision primitives file is missing type-5 BLOB lookup alias: " + alias
            )
        if target_section is None or alias_section.data != target_section.data:
            raise ValueError(
                "collision primitive BLOB alias does not match its stream: " + alias
            )
    missing = sorted(name for name in (*geometry_refs, "bsp2", "bsp2_materials") if name.casefold() not in by_name)
    if missing:
        raise ValueError("collision primitives file is missing sections: " + ", ".join(missing))

    vertex_data = by_name["vertices"].data
    index_data = by_name["indices"].data
    vertex_format, _subtype, vertex_count = validate_vertex_section(vertex_data)
    index_format, index_count, group_count, indices = validate_index_section(index_data)
    validate_vertex_indices(vertex_data, index_data)
    if vertex_count == 0 or index_count == 0 or index_count % 3:
        raise ValueError("collision primitive geometry has no complete indexed triangles")
    if group_count != len(groups) or group_count != len(material_ids):
        raise ValueError(
            "collision visual, index-group and material-table counts differ: "
            f"visual={len(groups)} indices={group_count} materials={len(material_ids)}"
        )

    index_width = 4 if index_format == "list32" else 2
    group_table = 72 + index_count * index_width
    for group_index in range(group_count):
        start_index, triangle_count, _start_vertex, _vertex_count = struct.unpack_from(
            "<4I", index_data, group_table + group_index * 16
        )
        if start_index + triangle_count * 3 > index_count:
            raise ValueError(f"collision index group {group_index} exceeds the index stream")

    vertex_stride = (
        32 if vertex_format == "BPVTxyznuvtb"
        else 40 if vertex_format == "BPVTxyznuviiiwwtb"
        else {"xyznuv": 32, "xyznuvi": 36, "xyznuvtb": 48}[vertex_format]
    )
    expected_geometry_size = vertex_count * vertex_stride + index_count * index_width + group_count * 16
    geometry_size_node = visual_root.find("geometrySize")
    try:
        geometry_size = int((geometry_size_node.text or "").strip()) if geometry_size_node is not None else -1
    except ValueError:
        geometry_size = -1
    geometry_size_delta = geometry_size - expected_geometry_size
    if geometry_size <= 0:
        raise ValueError("collision visual geometrySize is missing or non-positive")
    if validate_geometry_size and abs(geometry_size_delta) > geometry_size_tolerance_bytes:
        raise ValueError(
            f"collision visual geometrySize mismatch: {geometry_size} != "
            f"{expected_geometry_size} (tolerance "
            f"{geometry_size_tolerance_bytes} bytes)"
        )

    try:
        bsp_material_root = ET.fromstring(by_name["bsp2_materials"].data.split(b"\0", 1)[0])
    except ET.ParseError as exc:
        raise ValueError("collision BSP2 material table is not valid XML") from exc
    if bsp_material_root.tag != "temp_bsp_materials.xml" and not allow_legacy_material_root:
        raise ValueError("collision BSP2 material table has an unexpected root")
    bsp_material_ids = [
        (node.text or "").strip() for node in bsp_material_root.findall("id")
    ]
    if not bsp_material_ids or any(not name for name in bsp_material_ids):
        raise ValueError("collision BSP2 material table contains no usable IDs")
    if bsp_material_ids != material_ids:
        raise ValueError(
            "collision BSP2 material IDs do not match visual primitiveGroup order: "
            f"bsp2={bsp_material_ids} visual={material_ids}"
        )

    bsp_data = by_name["bsp2"].data
    bsp_summary = validate_bsp2_v2(bsp_data)
    if bsp_summary["triangles"] == 0 or bsp_summary["nodes"] == 0:
        raise ValueError("collision BSP2 does not contain a decomposable triangle tree")
    index_triangles = index_count // 3
    triangle_count_matches = index_triangles == bsp_summary["triangles"]
    if validate_bsp2_index_triangle_count and not triangle_count_matches:
        raise ValueError(
            "collision BSP2 and render index triangle counts differ: "
            f"bsp2={bsp_summary['triangles']} indices={index_triangles}"
        )
    for triangle_index in range(bsp_summary["triangles"]):
        material_index = struct.unpack_from("<H", bsp_data, 60 + triangle_index * 40 + 36)[0]
        if material_index >= len(bsp_material_ids):
            raise ValueError(
                f"collision BSP2 triangle {triangle_index} references material "
                f"{material_index}, but only {len(bsp_material_ids)} IDs exist"
            )

    bsp_bounds = struct.unpack_from("<6f", bsp_data, 28)
    bounds_delta = tuple(
        bsp_bounds[index] - (visual_min[index] if index < 3 else visual_max[index - 3])
        for index in range(6)
    )
    bounds_match = all(abs(delta) <= 1e-3 for delta in bounds_delta)
    if validate_visual_bsp2_bounds_match and not bounds_match:
        raise ValueError("collision visual bounds differ from the BSP2 bounds")

    return {
        "visual": visual_relative.as_posix(),
        "primitives": primitive_relative.as_posix(),
        "geometry_refs": sorted(geometry_refs),
        "primitive_blob_aliases": [alias for alias, _target in blob_aliases],
        "vertices": vertex_count,
        "indices": index_count,
        "geometry_size": geometry_size,
        "expected_geometry_size": expected_geometry_size,
        "geometry_size_matches": geometry_size_delta == 0,
        "geometry_size_delta": geometry_size_delta,
        "materials": bsp_material_ids,
        "bsp2_material_root": bsp_material_root.tag,
        "bounds_match": bounds_match,
        "bounds_delta": bounds_delta,
        "index_triangles": index_triangles,
        "triangle_count_matches": triangle_count_matches,
        "bsp2": bsp_summary,
    }


def remove_hit_testers_without_source_collision(
    config_path: Path,
    group: dict,
    raw_root: PurePosixPath,
    report: dict,
) -> list[str]:
    """Remove only hitTester blocks whose same-vehicle collision source is absent.

    No geometry is synthesized. Links to an explicitly different canonical
    vehicle root are left untouched and are validated later against that
    selected vehicle's actual output.
    """
    if not config_path.is_file():
        return []
    try:
        root = ET.fromstring(config_path.read_bytes())
    except ET.ParseError as exc:
        raise ValueError(f"cannot inspect hitTester entries in {config_path}: {exc}") from exc

    source_paths = {
        rel.as_posix().casefold()
        for rel, _payload, _source in group.get("resources", {}).values()
    }
    parents = {child: parent for parent in root.iter() for child in list(parent)}
    removed = []
    for hit_tester in list(root.iter()):
        tag = str(hit_tester.tag).rsplit("}", 1)[-1].casefold()
        if tag != "hittester":
            continue
        client_refs = [
            (node.text or "").strip()
            for node in hit_tester.iter()
            if str(node.tag).rsplit("}", 1)[-1].casefold() == "collisionmodelclient"
        ]
        if not client_refs:
            continue
        missing_local_refs = []
        for reference in client_refs:
            normalized = reference.replace("\\", "/").strip()
            relative = resource_link_relative(normalized, raw_root)
            if relative is None or relative.suffix.casefold() != ".model":
                continue
            if "collision_client" not in {part.casefold() for part in relative.parts}:
                continue
            havok_relative = relative.with_suffix(".havok").as_posix().casefold()
            model_relative = relative.as_posix().casefold()
            if havok_relative not in source_paths and model_relative not in source_paths:
                missing_local_refs.append(normalized)
        if not missing_local_refs:
            continue
        parent = parents.get(hit_tester)
        if parent is None:
            continue
        parent.remove(hit_tester)
        removed.extend(missing_local_refs)
        report.setdefault("warnings", []).append({
            "warning": "removed hitTester with no collision source in this vehicle archive; no fallback geometry was generated",
            "references": missing_local_refs,
        })

    if removed:
        config_path.write_bytes(ET.tostring(root, encoding="utf-8", xml_declaration=True))
        detail = (
            "vehicle hitTester set is incomplete because collisionModelClient "
            "sources are missing; refusing to report this vehicle as a complete "
            "conversion"
        )
        report.setdefault("errors", []).append({
            "resource": config_path.name,
            "error": detail,
            "references": sorted(set(removed)),
        })
        report.setdefault("collision_model_client_validation_errors", []).append(
            detail + ": " + ", ".join(sorted(set(removed)))
        )
    return removed


def validate_collision_model_client_references(
    config_payload: bytes,
    vehicle_root: Path,
    canonical_root: PurePosixPath,
    *,
    require_local: bool = False,
    allowed_vehicle_roots: Optional[dict[str, tuple[Path, PurePosixPath]]] = None,
) -> tuple[list[dict], list[str]]:
    """Check all local hitTester/collisionModelClient resources in a vehicle XML."""
    try:
        config_root = ET.fromstring(config_payload)
    except ET.ParseError as exc:
        return [], [f"vehicle config XML cannot be parsed for collisionModelClient checks: {exc}"]

    records = []
    errors = []
    hit_testers = [
        node for node in config_root.iter()
        if str(node.tag).rsplit("}", 1)[-1].casefold() == "hittester"
    ]
    if require_local:
        for index, hit_tester in enumerate(hit_testers, start=1):
            client_nodes = [
                node for node in hit_tester.iter()
                if str(node.tag).rsplit("}", 1)[-1].casefold() == "collisionmodelclient"
            ]
            if not client_nodes:
                errors.append(
                    f"hitTester[{index}] has no collisionModelClient reference"
                )
    references = [
        (node.text or "").strip()
        for node in config_root.iter()
        if str(node.tag).rsplit("}", 1)[-1].casefold() == "collisionmodelclient"
    ]
    seen = set()
    if require_local and not references:
        errors.append("vehicle config has no hitTester/collisionModelClient reference")
    for reference in references:
        if not reference:
            errors.append("hitTester/collisionModelClient is empty")
            continue
        normalized = reference.replace("\\", "/").strip()
        if normalized.casefold().startswith("res/"):
            normalized = normalized[4:]
        key = normalized.casefold()
        if key in seen:
            continue
        seen.add(key)
        target_vehicle_root = vehicle_root
        target_canonical_root = canonical_root
        relative = resource_link_relative(normalized, canonical_root)
        if relative is None and allowed_vehicle_roots:
            for _root_key, (candidate_path, candidate_canonical_root) in sorted(
                allowed_vehicle_roots.items(), key=lambda item: item[0].casefold()
            ):
                candidate_relative = resource_link_relative(normalized, candidate_canonical_root)
                if candidate_relative is not None:
                    relative = candidate_relative
                    target_vehicle_root = candidate_path
                    target_canonical_root = candidate_canonical_root
                    break
        if relative is None:
            if require_local:
                errors.append(
                    "collisionModelClient does not resolve inside this or another explicitly selected "
                    "vehicle resource root: " + normalized
                )
                records.append({"resource": normalized, "status": "external-not-self-contained"})
            else:
                records.append({"resource": normalized, "status": "external-not-copied-by-this-vehicle"})
            continue
        if relative.suffix.casefold() != ".model":
            errors.append(f"collisionModelClient must reference a .model file: {normalized}")
            continue
        model_path = target_vehicle_root.joinpath(*relative.parts)
        if not model_path.is_file():
            errors.append(f"collisionModelClient model is missing: {relative.as_posix()}")
            records.append({"resource": normalized, "status": "missing"})
            continue
        try:
            chain = validate_collision_model_resource_chain(
                model_path.read_bytes(), target_vehicle_root, target_canonical_root
            )
            records.append({
                "resource": normalized,
                "status": "ok",
                "model": relative.as_posix(),
                "model_root": target_canonical_root.as_posix(),
                **chain,
            })
        except Exception as exc:
            detail = f"{relative.as_posix()}: {type(exc).__name__}: {exc}"
            errors.append(detail)
            records.append({"resource": normalized, "status": "invalid", "error": detail})
    return records, errors


def collect_collision_model_server_references(config_payload: bytes) -> list[dict]:
    """Record original server-side links without treating them as client assets.

    Legacy vehicle XML has two independent hit-tester links:
    collisionModelServer -> collision/ and collisionModelClient -> collision_client/.
    This converter generates client-readable BSP resources from the new
    collision_client Havok source. It preserves the server link verbatim, but
    does not require or fabricate the separate server collision tree.
    """
    try:
        config_root = ET.fromstring(config_payload)
    except ET.ParseError as exc:
        raise ValueError(
            "vehicle config XML cannot be parsed for collisionModelServer "
            "reporting: %s" % exc
        ) from exc

    records = []
    hit_testers = [
        node for node in config_root.iter()
        if str(node.tag).rsplit("}", 1)[-1].casefold() == "hittester"
    ]
    for index, hit_tester in enumerate(hit_testers, start=1):
        server_refs = [
            (node.text or "").strip()
            for node in hit_tester.iter()
            if str(node.tag).rsplit("}", 1)[-1].casefold() == "collisionmodelserver"
        ]
        client_refs = [
            (node.text or "").strip()
            for node in hit_tester.iter()
            if str(node.tag).rsplit("}", 1)[-1].casefold() == "collisionmodelclient"
        ]
        for server_ref in server_refs:
            records.append({
                "hit_tester": index,
                "resource": server_ref,
                "status": "preserved_server_reference_not_generated_by_client_converter",
                "paired_client_resources": list(client_refs),
            })
    return records


def _resource_lookup_keys(member_name: str) -> set[str]:
    """Index packaged resources by full vehicles path and tracks-relative alias."""
    parts = tuple(p for p in member_name.replace("\\", "/").lstrip("/").split("/") if p)
    lowered = tuple(p.casefold() for p in parts)
    keys: set[str] = set()
    for index, part in enumerate(lowered):
        if part == "vehicles":
            keys.add("/".join(parts[index:]).casefold())
            break
    for index, part in enumerate(lowered):
        if part == "tracks" and index + 1 < len(parts):
            keys.add("tracks/" + "/".join(parts[index + 1:]).casefold())
    if lowered and lowered[0] == "tracks":
        keys.add("/".join(parts).casefold())
    return keys


def build_external_resource_index(packages: list[Path]) -> dict[str, tuple[Path, str]]:
    """Index external package resources without eagerly loading their payloads."""
    index: dict[str, tuple[Path, str]] = {}
    for package in packages:
        try:
            with zipfile.ZipFile(package, "r") as archive:
                for info in archive.infolist():
                    if info.is_dir():
                        continue
                    suffix = PurePosixPath(info.filename).suffix.casefold()
                    if suffix not in EXTERNAL_ASSET_EXTENSIONS:
                        continue
                    for key in _resource_lookup_keys(info.filename):
                        # Keep the first package entry consistently. The selected
                        # vehicle's own file always takes precedence in its tree.
                        index.setdefault(key, (package, info.filename))
        except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
            print(f"[WARN] Не удалось проиндексировать зависимости {package}: {exc}", file=sys.stderr)
    return index


def external_references_from_datasections(resources: dict) -> set[str]:
    """Read texture/track references from visual and COLLADA-style track DataSections."""
    references: set[str] = set()
    for rel, payload, _source in resources.values():
        if rel.suffix.casefold() not in {".visual_processed", ".track"}:
            continue
        try:
            root = decode_datasection(payload)
        except Exception:
            continue
        for node in root.iter():
            value = (node.text or "").strip().replace("\\", "/")
            if not value:
                continue
            for match in RESOURCE_PATH_RE.findall(value):
                clean = match.rstrip(".,;:)").replace("\\", "/")
                clean_parts = PurePosixPath(clean).parts
                suffix = PurePosixPath(clean).suffix.casefold()
                if suffix not in EXTERNAL_ASSET_EXTENSIONS:
                    continue
                if not clean_parts or any(part in {"", ".", ".."} for part in clean_parts):
                    continue
                if any(part.casefold() in {"_skins", "skin", "skins", "camouflage"}
                       for part in clean_parts):
                    continue
                references.add(clean)
    return references


def copy_external_dependencies(
    group: dict, output_dir: Path, resource_index: dict[str, tuple[Path, str]],
    written: set[str], report: dict,
) -> None:
    """Copy referenced old-compatible shared track textures/track DataSections.

    Shared track textures often live outside the vehicle directory, e.g.
    vehicles/chinese/tracks/*.dds. They are required by the visual's original
    resource path, so copy them at that exact resource path when found in .pkg.
    No old-reference files are consulted.
    """
    for reference in sorted(external_references_from_datasections(group["resources"]), key=str.casefold):
        key = reference.casefold()
        report.setdefault("external_dependencies", [])
        if key in written:
            report["external_dependencies"].append({"resource": reference, "status": "already-copied"})
            continue
        lookup_keys = [key]
        ref_parts = reference.split("/")
        if "tracks" in [x.casefold() for x in ref_parts]:
            track_index = next(i for i, x in enumerate(ref_parts) if x.casefold() == "tracks")
            lookup_keys.append("tracks/" + "/".join(ref_parts[track_index + 1:]).casefold())
        source = next((resource_index[k] for k in lookup_keys if k in resource_index), None)
        if source is None:
            report["external_dependencies"].append({"resource": reference, "status": "not-found-in-new-packages"})
            report.setdefault("warnings", []).append({
                "warning": f"Referenced external resource is absent from new packages: {reference}"
            })
            continue
        package, member = source
        try:
            with zipfile.ZipFile(package, "r") as archive:
                payload = archive.read(member)
            suffix = PurePosixPath(reference).suffix.casefold()
            dds_details = None
            if suffix == ".dds":
                payload, dds_details = convert_dds_to_legacy(payload)
                if dds_details:
                    dds_record = {"resource": reference, **dds_details, "source": f"{package.name}::{member}"}
                    report.setdefault("dds_conversions", []).append(dds_record)
            if suffix == ".track":
                decode_datasection(payload)
            destination = output_dir.joinpath(*PurePosixPath(reference).parts)
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(payload)
            written.add(key)
            report["external_dependencies"].append({
                "resource": reference,
                "status": "converted-to-legacy-dds" if dds_details else "copied",
                "source": f"{package.name}::{member}",
                "dds_conversion": dds_details,
            })
        except Exception as exc:
            error_text = f"{type(exc).__name__}: {exc}"
            is_dds = PurePosixPath(reference).suffix.casefold() == ".dds"
            report["external_dependencies"].append({
                "resource": reference,
                "status": "dds-conversion-failed" if is_dds else "read-or-validation-error",
                "error": error_text,
            })
            if is_dds:
                report.setdefault("omitted", []).append({
                    "resource": reference,
                    "reason": f"DDS conversion to legacy DXT1/DXT5 failed: {error_text}",
                })
            report.setdefault("warnings", []).append({
                "warning": f"Could not copy referenced resource {reference}: {error_text}"
            })


def _vehicle_icon_stem_matches(stem: str, model_id: str) -> bool:
    low_stem = stem.casefold()
    low_id = model_id.casefold()
    return low_stem == low_id or low_stem.endswith('-' + low_id) or low_stem.endswith('_' + low_id)


def build_vehicle_icon_index(
    packages: list[Path], model_ids: list[str]
) -> dict[str, list[tuple[Path, str, str]]]:
    """Find PNG vehicle icons in root, small and contour directories."""

    wanted = {item.casefold(): item for item in model_ids}
    image_suffixes = {'.png'}
    found: dict[str, dict[str, tuple[Path, str, str]]] = defaultdict(dict)
    for package in packages:
        try:
            with zipfile.ZipFile(package, 'r') as archive:
                for info in archive.infolist():
                    if info.is_dir():
                        continue
                    rel_parts = list(clean_parts(info.filename))
                    low_parts = [part.casefold() for part in rel_parts]
                    suffix = PurePosixPath(info.filename).suffix.casefold()
                    if suffix not in image_suffixes:
                        continue
                    # Only vehicle icon resources, not unrelated GUI images.
                    vehicle_index = None
                    for index in range(len(low_parts) - 3):
                        if low_parts[index:index + 4] == ['gui', 'maps', 'icons', 'vehicle']:
                            vehicle_index = index + 3
                            break
                    if vehicle_index is None:
                        continue
                    stem = PurePosixPath(rel_parts[-1]).stem
                    matched_id = next(
                        (key for key, original in wanted.items()
                         if _vehicle_icon_stem_matches(stem, original)),
                        None,
                    )
                    if matched_id is None:
                        continue
                    # Strip only a virtual leading res/ prefix. Keep gui/... below
                    # the res_mods version root, with the original relative path.
                    if rel_parts and rel_parts[0].casefold() == 'res':
                        rel_parts = rel_parts[1:]
                    rel_name = PurePosixPath(*rel_parts).as_posix()
                    kind_parts = [part.casefold() for part in rel_parts]
                    if 'contour' in kind_parts:
                        kind = 'contour'
                    elif 'small' in kind_parts:
                        kind = 'small'
                    else:
                        kind = 'interface'
                    found[matched_id].setdefault(
                        rel_name.casefold(), (package, info.filename, kind)
                    )
        except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
            print(f'[WARN] Не удалось просканировать иконки в {package}: {exc}', file=sys.stderr)
    return {
        model_id: sorted(records.values(), key=lambda item: item[1].casefold())
        for model_id, records in found.items()
    }


def write_vehicle_icons(
    model_id: str,
    output_dir: Path,
    icon_index: dict[str, list[tuple[Path, str, str]]],
    report: dict,
) -> None:
    """Copy only PNG vehicle icon resources."""
    report['vehicle_icons'] = []
    records = icon_index.get(model_id.casefold(), [])
    for package, member, kind in records:
        if PurePosixPath(member).suffix.casefold() != '.png':
            continue
        try:
            with zipfile.ZipFile(package, 'r') as archive:
                payload = archive.read(member)
            parts = list(clean_parts(member))
            if parts and parts[0].casefold() == 'res':
                parts = parts[1:]
            # Keep the exported extension canonical even when the source
            # package spells it as .PNG.
            parts[-1] = PurePosixPath(parts[-1]).stem + '.png'
            destination = output_dir.joinpath(*parts)
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(payload)
            report['vehicle_icons'].append({
                'resource': PurePosixPath(*parts).as_posix(),
                'kind': kind,
                'source': f'{package.name}::{member}',
                'bytes': len(payload),
            })
        except Exception as exc:
            report.setdefault('warnings', []).append({
                'warning': f'could not extract vehicle icon {member}: {type(exc).__name__}: {exc}'
            })
    if not records:
        report.setdefault('warnings', []).append({
            'warning': f'no separately named GUI vehicle icons found for {model_id}'
        })




def write_vehicle(
    group: dict, output_dir: Path, havok_parser, legacy_schema,
    resource_index: Optional[dict[str, tuple[Path, str]]] = None,
    written_external_dependencies: Optional[set[str]] = None,
    localization_index: Optional[dict[str, tuple[Path, str, int]]] = None,
    localization_cache: Optional[dict[str, dict[str, str]]] = None,
    written_localization_domains: Optional[set[str]] = None,
    vehicle_icon_index: Optional[dict[str, list[tuple[Path, str, str]]]] = None,
) -> dict:
    from time import perf_counter
    vehicle_started = perf_counter()
    phase_timings = {}
    model_id = group["model_id"]
    canonical_root = infer_canonical_root(group)
    raw_root = output_vehicle_resource_root(group)
    output_vehicle = output_dir.joinpath(*raw_root.parts)
    if output_vehicle.exists():
        # This folder is the converter's exact target resource root.
        import shutil
        shutil.rmtree(output_vehicle)
    output_vehicle.mkdir(parents=True, exist_ok=True)

    resources = group["resources"]
    source_track_files = sorted(
        rel.as_posix() for rel, _payload, _source in resources.values()
        if rel.suffix.casefold() == ".track"
    )
    report = {
        "model_id": model_id,
        "canonical_root": canonical_root.as_posix(),
        "source_resources": len(resources),
        "source_track_files": source_track_files,
        "converted_track_files": [],
        "dds_conversions": [],
        "external_dependencies": [],
        "source_archives": sorted(set(group["sources"])),
        "converted": [],
        "omitted": [],
        "warnings": [],
        "errors": [],
        "havok_conversions": [],
        "collision_model_server_references": [],
        "collision_model_reference_policy": {
            "server": "preserve collisionModelServer links; collision/ is not generated or required by this client-resource conversion",
            "client": "generate and validate collisionModelClient links under collision_client",
        },
        "visual_primitive_links": [],
        "vehicle_icons": [],
        "model_performance": [],
        "dds_performance": [],
        "track_performance": [],
    }

    # Tank configuration lives outside vehicles/<nation>/<ID>; export it at
    # its original scripts/item_defs path, unpacking only BigWorld Packed XML.
    write_vehicle_config_xml(group, output_dir, report, legacy_schema)
    write_vehicle_list_and_localization(
        group, output_dir, report,
        legacy_schema,
        localization_index or {},
        localization_cache if localization_cache is not None else {},
        written_localization_domains if written_localization_domains is not None else set(),
    )
    write_vehicle_icons(model_id, output_dir, vehicle_icon_index or {}, report)
    phase_timings["config_export_seconds"] = perf_counter() - vehicle_started
    visual_started = perf_counter()

    # First build native primitive resources referenced by new visuals.
    accepted_visuals: set[str] = set()
    validated_visual_refs: dict[str, Optional[set[str]]] = {}
    primitive_outputs: dict[str, set[str]] = {}
    visual_records = []
    for key, (rel, payload, source_name) in sorted(resources.items(), key=lambda x: x[1][0].as_posix().casefold()):
        if rel.suffix.casefold() != ".visual_processed":
            continue
        try:
            root, effects, properties = validate_visual_payload(payload)
            refs = visual_geometry_refs(root, allow_opaque=True)
            visual_records.append((rel, payload, source_name, root, refs))
        except Exception as exc:
            report["omitted"].append({"resource": rel.as_posix(), "reason": f"visual not supported by old client: {type(exc).__name__}: {exc}"})

    for rel, visual_payload, source_name, visual_root, refs in visual_records:
        selected_sections: list[PrimitiveSection] = []
        source_primitive_rel = None
        if refs is None or refs:
            source_primitive_rel, candidates = find_primitive_source(resources, rel, refs)
            if candidates is None:
                report["omitted"].append({
                    "resource": rel.as_posix(),
                    "reason": "no exact sibling .primitives_processed contains the visual geometry",
                    "required_sections": sorted(refs) if refs is not None else "all sibling geometry sections",
                })
                continue
            selected_sections, section_errors = select_referenced_sections(candidates, refs)
            if section_errors:
                report["omitted"].append({
                    "resource": rel.as_posix(), "reason": "new primitive sections failed old-client validation",
                    "primitive_source": source_primitive_rel.as_posix(), "details": section_errors,
                })
                continue
            try:
                selected_sections = add_visual_primitive_blob_aliases(
                    visual_root, selected_sections
                )
            except Exception as exc:
                report["omitted"].append({
                    "resource": rel.as_posix(),
                    "reason": f"visual BLOB primitive alias failed: {type(exc).__name__}: {exc}",
                    "primitive_source": source_primitive_rel.as_posix(),
                })
                continue
            if not selected_sections:
                report["omitted"].append({
                    "resource": rel.as_posix(),
                    "reason": "sibling .primitives_processed has no validated geometry sections",
                    "primitive_source": source_primitive_rel.as_posix(),
                })
                continue
            primitive_rel = rel.with_suffix(".primitives_processed")
            primitive_payload = write_primitive_file(selected_sections)
            destination = output_vehicle.joinpath(*primitive_rel.parts)
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(primitive_payload)
            primitive_outputs[primitive_rel.as_posix().casefold()] = {s.name.casefold() for s in selected_sections}
            report["converted"].append({
                "resource": primitive_rel.as_posix(), "kind": "legacy_primitives_processed",
                "source_geometry": source_primitive_rel.as_posix(),
                "sections": [s.name for s in selected_sections], "bytes": len(primitive_payload),
            })
        # Visual is copied byte-for-byte only after confirming old-client schema,
        # effect/property identifiers, and all referenced native geometry.
        destination = output_vehicle.joinpath(*rel.parts)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(visual_payload)
        visual_key = rel.as_posix().casefold()
        accepted_visuals.add(visual_key)
        validated_visual_refs[visual_key] = refs
        report["converted"].append({
            "resource": rel.as_posix(), "kind": "legacy_bigworld_visual_processed",
            "source": source_name, "effects": effects, "material_properties": properties,
        })
        report["visual_primitive_links"].append({
            "visual": rel.as_posix(),
            "primitive_source": source_primitive_rel.as_posix() if source_primitive_rel else None,
            "required_sections": sorted(refs) if refs is not None else "all sibling geometry sections",
            "geometry_reference_mode": "opaque-binary-sibling" if refs is None else "named-sections",
        })

    phase_timings["visual_conversion_seconds"] = perf_counter() - visual_started
    # Then model DataSections. Model roots are validated against old EXE schema;
    # internal visual links must resolve to converted visuals.
    accepted_models: set[str] = set()
    model_started = perf_counter()
    for key, (rel, payload, source_name) in sorted(resources.items(), key=lambda x: x[1][0].as_posix().casefold()):
        if rel.suffix.casefold() != ".model":
            continue
        item_started = perf_counter()
        try:
            source_model_encoding = (
                "packed" if len(payload) >= 4
                and struct.unpack_from("<I", payload, 0)[0] == BIGWORLD_PACKED_MAGIC
                else "xml"
            )
            legacy_model_payload, model_root = _repack_legacy_model_payload_with_root(payload)
            missing_links = []
            for field in ("nodefullVisual", "nodelessVisual"):
                link = (model_root.findtext(field) or "").strip()
                if not link:
                    continue
                relative = resource_link_relative(link, canonical_root)
                if relative is not None:
                    visual_rel = relative.with_suffix(".visual_processed")
                    if visual_rel.as_posix().casefold() not in accepted_visuals:
                        missing_links.append(visual_rel.as_posix())
            if missing_links:
                report["omitted"].append({"resource": rel.as_posix(), "reason": "model visual link was not converted", "missing_visuals": missing_links})
                continue
            dst = output_vehicle.joinpath(*rel.parts)
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(legacy_model_payload)
            accepted_models.add(rel.as_posix().casefold())
            report["converted"].append({
                "resource": rel.as_posix(),
                "kind": "repacked_legacy_bigworld_model",
                "source": source_name,
                "source_encoding": source_model_encoding,
            })
        except Exception as exc:
            report["omitted"].append({"resource": rel.as_posix(), "reason": f"model not supported by old client: {type(exc).__name__}: {exc}"})
        finally:
            report["model_performance"].append({
                "resource": rel.as_posix(),
                "seconds": perf_counter() - item_started,
                "source_bytes": len(payload),
            })
    phase_timings["model_conversion_seconds"] = perf_counter() - model_started
    report["model_performance"].sort(
        key=lambda item: item["seconds"], reverse=True
    )

    # Some new packages ship a legacy-compatible static track visual and its
    # primitive geometry but omit the trivial same-stem .model wrapper. The old
    # format uses a nodelessVisual wrapper for track/segment.model; synthesize
    # that wrapper only when the new visual + valid primitive geometry exist.
    generated_track_models = []
    visual_rel_by_key = {
        rel.as_posix().casefold(): rel
        for rel, _payload, _src in resources.values()
        if rel.suffix.casefold() == ".visual_processed"
    }
    track_model_started = perf_counter()
    for visual_key in sorted(accepted_visuals):
        visual_rel = visual_rel_by_key[visual_key]
        if "track" not in {part.casefold() for part in visual_rel.parts[:-1]}:
            continue
        model_rel = visual_rel.with_suffix(".model")
        if model_rel.as_posix().casefold() in accepted_models:
            continue
        primitive_rel = visual_rel.with_suffix(".primitives_processed")
        primitive_path = output_vehicle.joinpath(*primitive_rel.parts)
        if not primitive_path.is_file():
            continue
        try:
            primitive_sections = parse_primitive_file(primitive_path.read_bytes())
            vertex_sections = [section for section in primitive_sections
                               if section_suffix(section.name)
                               and section_suffix(section.name)[1] == "vertices"]
            if not vertex_sections:
                raise ValueError("track primitive resource contains no vertex section")
            bounds_values = [bounds_from_legacy_vertex_section(section.data)
                             for section in vertex_sections]
            combined_min = tuple(min(value[0][axis] for value in bounds_values) for axis in range(3))
            combined_max = tuple(max(value[1][axis] for value in bounds_values) for axis in range(3))
            model_payload = make_nodeless_visual_model(
                canonical_root, visual_rel.with_suffix(""), (combined_min, combined_max)
            )
            model_path = output_vehicle.joinpath(*model_rel.parts)
            model_path.parent.mkdir(parents=True, exist_ok=True)
            model_path.write_bytes(model_payload)
            accepted_models.add(model_rel.as_posix().casefold())
            generated_track_models.append(model_rel.as_posix())
            report["converted"].append({
                "resource": model_rel.as_posix(),
                "kind": "generated_legacy_nodeless_track_model",
                "source_visual": visual_rel.as_posix(),
                "source_primitive": primitive_rel.as_posix(),
            })
        except Exception as exc:
            report["omitted"].append({
                "resource": model_rel.as_posix(),
                "reason": f"could not build legacy track model wrapper: {type(exc).__name__}: {exc}",
            })
    report["generated_track_segment_models"] = generated_track_models
    phase_timings["track_model_generation_seconds"] = (
        perf_counter() - track_model_started
    )

    # Other old-client resource types: track DataSections and legacy DDS textures.
    resource_conversion_started = perf_counter()
    track_seconds_total = 0.0
    dds_seconds_total = 0.0
    dds_bytes_total = 0
    for key, (rel, payload, source_name) in sorted(resources.items(), key=lambda x: x[1][0].as_posix().casefold()):
        suffix = rel.suffix.casefold()
        if suffix == ".track":
            item_started = perf_counter()
            try:
                decode_datasection(payload)
                dst = output_vehicle.joinpath(*rel.parts)
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(payload)
                report["converted"].append({"resource": rel.as_posix(), "kind": "legacy_bigworld_track", "source": source_name})
                report["converted_track_files"].append(rel.as_posix())
            except Exception as exc:
                report["omitted"].append({"resource": rel.as_posix(), "reason": f"track DataSection invalid: {exc}"})
            finally:
                elapsed = perf_counter() - item_started
                track_seconds_total += elapsed
                report["track_performance"].append({
                    "resource": rel.as_posix(),
                    "seconds": elapsed,
                    "source_bytes": len(payload),
                })
        elif suffix == ".dds":
            item_started = perf_counter()
            dds_details = None
            legacy_payload = None
            dds_success = False
            try:
                legacy_payload, dds_details = convert_dds_to_legacy(payload)
                dst = output_vehicle.joinpath(*rel.parts)
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(legacy_payload)
                dds_success = True
                if dds_details:
                    report["dds_conversions"].append({
                        "resource": rel.as_posix(), "source": source_name, **dds_details,
                    })
                report["converted"].append({
                    "resource": rel.as_posix(),
                    "kind": "legacy_DDS_DXT1_DXT5",
                    "source": source_name,
                    "dds_conversion": dds_details,
                })
            except Exception as exc:
                report["omitted"].append({
                    "resource": rel.as_posix(),
                    "reason": f"DDS conversion to legacy DXT1/DXT5 failed: {type(exc).__name__}: {exc}",
                })
            finally:
                elapsed = perf_counter() - item_started
                dds_seconds_total += elapsed
                dds_bytes_total += len(payload)
                report["dds_performance"].append({
                    "resource": rel.as_posix(),
                    "seconds": elapsed,
                    "source_bytes": len(payload),
                    "output_bytes": len(legacy_payload) if legacy_payload is not None else 0,
                    "success": dds_success,
                    "parse_seconds": (
                        float(dds_details.get("parse_seconds", 0.0))
                        if isinstance(dds_details, dict) else 0.0
                    ),
                    "decode_seconds": (
                        float(dds_details.get("decode_seconds", 0.0))
                        if isinstance(dds_details, dict) else 0.0
                    ),
                    "encode_seconds": (
                        float(dds_details.get("encode_seconds", 0.0))
                        if isinstance(dds_details, dict) else 0.0
                    ),
                    "external_seconds": (
                        float(dds_details.get("external_seconds", 0.0))
                        if isinstance(dds_details, dict) else 0.0
                    ),
                    "source_format": (
                        str(dds_details.get("source_format", ""))
                        if isinstance(dds_details, dict)
                        else payload[84:88].decode("ascii", errors="replace")
                        if len(payload) >= 88 else "unknown"
                    ),
                    "method": (
                        dds_details.get("method", "copied")
                        if isinstance(dds_details, dict)
                        else "copied" if dds_success else "failed"
                    ),
                })
    phase_timings["resource_conversion_loop_seconds"] = (
        perf_counter() - resource_conversion_started
    )
    phase_timings["track_conversion_seconds"] = track_seconds_total
    phase_timings["dds_conversion_seconds"] = dds_seconds_total
    report["dds_performance"].sort(
        key=lambda item: item["seconds"], reverse=True
    )
    report["track_performance"].sort(
        key=lambda item: item["seconds"], reverse=True
    )
    report["performance_counts"] = {
        "source_resources": len(resources),
        "visual_resources": len(visual_records),
        "model_resources": len(report["model_performance"]),
        "track_resources": len(report["track_performance"]),
        "dds_resources": len(report["dds_performance"]),
        "dds_source_bytes": dds_bytes_total,
    }

    phase_started = perf_counter()
    if resource_index is not None:
        copy_external_dependencies(
            group, output_dir, resource_index,
            written_external_dependencies if written_external_dependencies is not None else set(),
            report,
        )
    phase_timings["external_dependencies_seconds"] = perf_counter() - phase_started

    if not report["source_track_files"]:
        report["warnings"].append({
            "warning": "no .track DataSection was found in the selected new vehicle resources; track animation/drive data cannot be created without it"
        })
    elif len(report["converted_track_files"]) != len(report["source_track_files"]):
        report["warnings"].append({
            "warning": "one or more source .track resources failed legacy DataSection validation; see omitted[]"
        })

    # Havok is converted only from the selected new source. No reference vehicle
    # is opened, read, copied, or used to synthesize missing resources.
    havok_files = [(rel, payload, source) for rel, payload, source in resources.values() if rel.suffix.casefold() == ".havok"]
    collision_havok_files = [
        item for item in havok_files
        if "collision_client" in {p.casefold() for p in item[0].parts}
    ]
    if not collision_havok_files:
        report["warnings"].append({
            "warning": "no .havok resource under collision_client in the selected new source; no legacy collision files were fabricated"
        })
    phase_started = perf_counter()
    for rel, payload, source in sorted(havok_files, key=lambda x: x[0].as_posix().casefold()):
        if "collision_client" not in {p.casefold() for p in rel.parts}:
            report["omitted"].append({"resource": rel.as_posix(), "reason": "Havok file is not located under collision_client"})
            continue
        try:
            converted = generate_collision_resources(payload, source, rel, output_vehicle, canonical_root, havok_parser)
            report["havok_conversions"].append(converted)
            if converted["material_mapping_warning"]:
                report["warnings"].append({
                    "resource": rel.as_posix(),
                    "warning": converted["material_mapping_warning"],
                })
            for generated in converted["generated"]:
                report["converted"].append({"resource": generated, "kind": "havok_to_legacy_collision_resource"})
        except Exception as exc:
            report["errors"].append({"resource": rel.as_posix(), "source": source, "error": f"{type(exc).__name__}: {exc}"})

    # Validate the exact models the 0.9.22 hit tester will request. A missing
    # collisionModelClient file otherwise survives as a warning and the client
    # repeatedly raises ModelHitTester.loadBspModel("wrong collision model").
    report["collision_model_client_resources"] = []
    report["collision_model_client_validation_errors"] = []
    phase_started = perf_counter()
    for config_record in report.get("config_xml_files", []):
        config_relative = PurePosixPath(config_record["resource"])
        config_path = output_dir.joinpath(*config_relative.parts)
        try:
            if not config_path.is_file():
                raise FileNotFoundError("converted vehicle config is missing: " + config_relative.as_posix())
            report["collision_model_server_references"].extend(
                collect_collision_model_server_references(config_path.read_bytes())
            )
            if canonical_root != raw_root:
                report["warnings"].append({
                    "warning": "collisionModelClient uses an explicitly linked shared vehicle root; final validation resolves the link against selected vehicle outputs",
                    "canonical_root": canonical_root.as_posix(),
                })
                continue
            remove_hit_testers_without_source_collision(
                config_path, group, raw_root, report
            )
            records, errors = validate_collision_model_client_references(
                config_path.read_bytes(), output_vehicle, canonical_root,
                require_local=True,
            )
            report["collision_model_client_resources"].extend(records)
            for detail in errors:
                report["collision_model_client_validation_errors"].append(detail)
                report["errors"].append({
                    "resource": config_relative.as_posix(),
                    "error": "collisionModelClient validation failed: " + detail,
                })
        except Exception as exc:
            detail = f"{type(exc).__name__}: {exc}"
            report["collision_model_client_validation_errors"].append(detail)
            report["errors"].append({
                "resource": config_relative.as_posix(),
                "error": "collisionModelClient validation failed: " + detail,
            })
    phase_timings["collision_reference_validation_seconds"] = perf_counter() - phase_started

    # One tree walk supplies visual validation, module completeness, and output audit.
    output_scan_started = perf_counter()
    files = [path for path in output_vehicle.rglob("*") if path.is_file()]
    visual_paths = sorted(
        (path for path in files if path.suffix.casefold() == ".visual_processed"),
        key=lambda path: path.as_posix().casefold(),
    )
    phase_timings["output_tree_scan_seconds"] = perf_counter() - output_scan_started

    # Verify generated / copied native resources and every model -> visual -> primitive link.
    validation_started = perf_counter()
    primitive_validation_cache: dict[Path, list[PrimitiveSection]] = {}
    for visual_path in visual_paths:
        rel = PurePosixPath(visual_path.relative_to(output_vehicle).as_posix())
        try:
            visual_key = rel.as_posix().casefold()
            refs = validated_visual_refs.get(visual_key)
            if visual_key not in validated_visual_refs:
                root, _effects, _props = validate_visual_payload(visual_path.read_bytes())
                refs = visual_geometry_refs(root, allow_opaque=True)
            if refs is None or refs:
                prim_path = visual_path.with_suffix(".primitives_processed")
                if not prim_path.is_file():
                    raise ValueError("matching .primitives_processed is missing")
                sections = primitive_validation_cache.get(prim_path)
                if sections is None:
                    sections = parse_primitive_file(prim_path.read_bytes())
                    primitive_validation_cache[prim_path] = sections
                selected, section_errors = select_referenced_sections(sections, refs)
                if section_errors:
                    raise ValueError("invalid sibling primitive geometry: " + "; ".join(section_errors))
                if not selected:
                    raise ValueError("matching .primitives_processed has no validated geometry sections")
        except Exception as exc:
            validation_errors.append({"visual": rel.as_posix(), "error": f"{type(exc).__name__}: {exc}"})
    report["visual_primitive_validation_errors"] = validation_errors
    phase_timings["visual_validation_seconds"] = perf_counter() - validation_started

    # Ensure no skin/new-only resources leaked into the game resource tree.
    audit_started = perf_counter()
    report["output_files"] = len(files)
    report["output_bytes"] = sum(path.stat().st_size for path in files)
    module_summary, module_errors = validate_vehicle_resource_module_completeness(
        resources, output_vehicle, output_files=files
    )
    phase_timings["output_module_audit_seconds"] = perf_counter() - audit_started
    report["resource_module_validation"] = module_summary
    for detail in module_errors:
        report["errors"].append({
            "error": "model/visual/primitives completeness validation failed: " + detail
        })
    report["output_contains_skins"] = any(is_excluded_path(p.relative_to(output_vehicle).as_posix()) for p in files)
    report["output_contains_havok_or_vt"] = any(p.suffix.casefold() in {".havok", ".vt", ".texformat"} for p in files)
    report["legacy_collision_resources"] = [
        p.relative_to(output_vehicle).as_posix() for p in files
        if "collision_client" in {x.casefold() for x in p.parts}
    ]
    if report["output_contains_skins"] or report["output_contains_havok_or_vt"]:
        report["errors"].append({"error": "new-only skin/Havok/VT files leaked into output"})
    if report["visual_primitive_validation_errors"]:
        report["warnings"].append({"warning": "some emitted visual links failed final validation"})
    if report["errors"]:
        report["status"] = "failed"
    elif report["omitted"] or report["warnings"]:
        report["status"] = "partial"
    else:
        report["status"] = "complete"
    phase_timings["write_vehicle_total_seconds"] = perf_counter() - vehicle_started
    report["timings_seconds"] = phase_timings
    report["output_directory"] = str(output_vehicle)
    report["note_no_fallback"] = "Models, visuals, primitives, textures and Havok are built only from selected Extracted resources. Legacy compatibility uses embedded 0.9.22 schema rules; no old-client packages or vehicle records are read or copied."
    return report
