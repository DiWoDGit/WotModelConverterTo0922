# -*- coding: utf-8 -*-
"""Audit the new/old collision model example archives and compare generated legacy resources."""
from __future__ import annotations

import argparse
import json
import math
import struct
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path, PurePosixPath
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from model_converter import (
    decode_datasection,
    generate_collision_resources,
    load_havok_parser,
    parse_primitive_file,
    walk_sections,
    parse_type_names,
    parse_items,
    read_string_table,
    read_packed_int,
)

COLLISION_SUFFIXES = {".havok", ".model", ".visual_processed", ".primitives_processed"}


def extract_archive(archive: Path, destination: Path) -> None:
    result = subprocess.run(
        ["7z", "x", str(archive), f"-o{destination}", "-y"],
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    if result.returncode not in (0, 1):
        raise RuntimeError(f"7z failed for {archive}: {result.stdout[-3000:]}")


def vehicle_roots(root: Path) -> dict[str, Path]:
    found = {}
    for file_path in root.rglob("*"):
        if not file_path.is_file():
            continue
        parts = file_path.relative_to(root).parts
        collision_index = next(
            (index for index, part in enumerate(parts) if part.casefold() == "collision_client"),
            None,
        )
        if collision_index is None or collision_index < 1:
            continue
        vehicle_parts = parts[:collision_index]
        model_tag = vehicle_parts[-1]
        key = model_tag.casefold()
        found.setdefault(key, root.joinpath(*vehicle_parts))
    return found


def collision_inventory(vehicle_root: Path) -> dict[str, Path]:
    result = {}
    for path in vehicle_root.rglob("*"):
        if not path.is_file() or path.suffix.casefold() not in COLLISION_SUFFIXES:
            continue
        if "collision_client" not in {part.casefold() for part in path.relative_to(vehicle_root).parts}:
            continue
        result[path.relative_to(vehicle_root).as_posix().casefold()] = path
    return result


def normalized_xml(node: ET.Element):
    return (
        node.tag,
        tuple(sorted(node.attrib.items())),
        (node.text or "").strip(),
        tuple(normalized_xml(child) for child in list(node)),
    )


def parse_bsp2(data: bytes) -> dict:
    if len(data) < 60:
        raise ValueError("BSP2 payload is shorter than its 60-byte header")
    magic, plane_size, triangle_size, node_size, triangle_count, node_count, shared_count = struct.unpack_from(
        "<7I", data
    )
    if magic != 0x02505342:
        raise ValueError(f"Unexpected BSP2 magic: 0x{magic:08x}")
    if (plane_size, triangle_size, node_size) != (16, 40, 40):
        raise ValueError(
            f"Unsupported BSP2 record sizes: {(plane_size, triangle_size, node_size)!r}"
        )
    if node_count == 0:
        raise ValueError("BSP2 payload has no root node")
    if (
        triangle_count > 20_000_000
        or node_count > 20_000_000
        or shared_count > 100_000_000
    ):
        raise ValueError("BSP2 record counts are unreasonable")
    expected = 60 + triangle_count * 40 + shared_count * 4 + node_count * 40
    if expected != len(data):
        raise ValueError(
            f"BSP2 record payload length mismatch: actual={len(data)}, expected={expected}, "
            f"triangles={triangle_count}, shared_triangle_pointers={shared_count}, nodes={node_count}"
        )

    triangles = []
    for index in range(triangle_count):
        values = struct.unpack_from("<9fHH", data, 60 + index * 40)
        if values[10] != 0:
            raise ValueError(f"BSP2 triangle {index} has non-zero material padding")
        coords = tuple(
            tuple(float(values[vertex * 3 + axis]) for axis in range(3))
            for vertex in range(3)
        )
        triangles.append((coords, int(values[9])))

    bounds_values = struct.unpack_from("<8f", data, 28)
    shared_start = 60 + triangle_count * 40
    shared_triangles = (
        list(struct.unpack_from("<" + "I" * shared_count, data, shared_start))
        if shared_count else []
    )
    node_start = shared_start + shared_count * 4
    nodes = [
        struct.unpack_from("<II4fIIII", data, node_start + index * 40)
        for index in range(node_count)
    ]
    return {
        "triangles": triangles,
        "nodes": nodes,
        "shared_triangle_pointers": shared_triangles,
        "bounds": (tuple(bounds_values[:3]), tuple(bounds_values[3:6])),
        "header": {
            "plane_record_size": plane_size,
            "triangle_record_size": triangle_size,
            "node_record_size": node_size,
            "triangles": triangle_count,
            "nodes": node_count,
            "shared_triangle_pointers": shared_count,
        },
    }


def bsp2_tree_summary(mesh: dict) -> dict:
    nodes = mesh["nodes"]
    shared_triangles = mesh["shared_triangle_pointers"]
    leaves = [node for node in nodes if node[0] == 0xFFFFFFFF and node[1] == 0xFFFFFFFF]
    branches = [node for node in nodes if node[0] != 0xFFFFFFFF or node[1] != 0xFFFFFFFF]
    invalid_children = sum(
        1 for node in nodes for child in node[:2]
        if child != 0xFFFFFFFF and child >= len(nodes)
    )
    invalid_triangle_ranges = sum(
        1 for node in nodes
        if (
            (node[6] == 0xFFFFFFFF and node[7] != 0)
            or (
                node[6] != 0xFFFFFFFF
                and (node[7] == 0 or node[6] + node[7] > len(mesh["triangles"]))
            )
        )
    )
    invalid_shared_ranges = sum(
        1 for node in nodes
        if (
            (node[8] == 0xFFFFFFFF and node[9] != 0)
            or (
                node[8] != 0xFFFFFFFF
                and (node[9] == 0 or node[8] + node[9] > len(shared_triangles))
            )
        )
    )
    invalid_shared_targets = sum(
        1 for triangle_index in shared_triangles
        if triangle_index >= len(mesh["triangles"])
    )
    leaf_triangle_counts = [node[7] + node[9] for node in leaves]
    root = nodes[0] if nodes else None
    return {
        "node_count": len(nodes),
        "leaf_count": len(leaves),
        "branch_count": len(branches),
        "shared_triangle_pointer_count": len(shared_triangles),
        "root": root,
        "first_nodes": nodes[:5],
        "max_leaf_triangles": max(leaf_triangle_counts, default=0),
        "total_leaf_triangles": sum(leaf_triangle_counts),
        "leaves_with_shared_triangles": sum(
            1 for node in leaves if node[8] != 0xFFFFFFFF and node[9]
        ),
        "invalid_children": invalid_children,
        "invalid_triangle_ranges": invalid_triangle_ranges,
        "invalid_shared_ranges": invalid_shared_ranges,
        "invalid_shared_targets": invalid_shared_targets,
    }


def point_cloud_metrics(old_triangles, new_triangles) -> dict:
    def unique_points(triangles):
        return sorted({
            tuple(float(value) for value in point)
            for coords, _material in triangles for point in coords
        })

    old_points, new_points = unique_points(old_triangles), unique_points(new_triangles)

    def directed(points, targets, tolerance):
        cell_size = tolerance
        buckets = {}
        for point in targets:
            cell = tuple(math.floor(value / cell_size) for value in point)
            buckets.setdefault(cell, []).append(point)
        matched = 0
        distances = []
        for point in points:
            cell = tuple(math.floor(value / cell_size) for value in point)
            best = None
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for dz in (-1, 0, 1):
                        for candidate in buckets.get((cell[0] + dx, cell[1] + dy, cell[2] + dz), ()):
                            distance = math.sqrt(sum((point[i] - candidate[i]) ** 2 for i in range(3)))
                            if best is None or distance < best:
                                best = distance
            if best is not None:
                distances.append(best)
                if best <= tolerance:
                    matched += 1
        return matched / max(len(points), 1), distances

    result = {"old_unique_vertices": len(old_points), "new_unique_vertices": len(new_points)}
    for tolerance in (0.001, 0.01, 0.05):
        old_coverage, old_distances = directed(old_points, new_points, tolerance)
        new_coverage, new_distances = directed(new_points, old_points, tolerance)
        result[f"vertex_coverage_{tolerance:g}"] = round(min(old_coverage, new_coverage), 6)
        result[f"old_to_new_mean_nearest_{tolerance:g}"] = (
            round(sum(old_distances) / len(old_distances), 6) if old_distances else None
        )
        result[f"new_to_old_mean_nearest_{tolerance:g}"] = (
            round(sum(new_distances) / len(new_distances), 6) if new_distances else None
        )
    return result


def triangle_key(coords, precision: int):
    points = [tuple(round(float(value), precision) for value in point) for point in coords]
    return tuple(sorted(points))


def material_names_from_section(data: bytes) -> list[str]:
    root = ET.fromstring(data)
    return [(node.text or "").strip() for node in root.findall("./id")]


def point_triangle_distance_sq(point, triangle):
    p = tuple(float(x) for x in point)
    a, b, c = triangle
    ab = tuple(b[i] - a[i] for i in range(3))
    ac = tuple(c[i] - a[i] for i in range(3))
    ap = tuple(p[i] - a[i] for i in range(3))

    def dot(u, v):
        return sum(u[i] * v[i] for i in range(3))

    def dist_sq(u, v):
        return sum((u[i] - v[i]) ** 2 for i in range(3))

    d1, d2 = dot(ab, ap), dot(ac, ap)
    if d1 <= 0.0 and d2 <= 0.0:
        return dist_sq(p, a)

    bp = tuple(p[i] - b[i] for i in range(3))
    d3, d4 = dot(ab, bp), dot(ac, bp)
    if d3 >= 0.0 and d4 <= d3:
        return dist_sq(p, b)

    vc = d1 * d4 - d3 * d2
    if vc <= 0.0 and d1 >= 0.0 and d3 <= 0.0:
        v = d1 / (d1 - d3)
        q = tuple(a[i] + v * ab[i] for i in range(3))
        return dist_sq(p, q)

    cp = tuple(p[i] - c[i] for i in range(3))
    d5, d6 = dot(ab, cp), dot(ac, cp)
    if d6 >= 0.0 and d5 <= d6:
        return dist_sq(p, c)

    vb = d5 * d2 - d1 * d6
    if vb <= 0.0 and d2 >= 0.0 and d6 <= 0.0:
        w = d2 / (d2 - d6)
        q = tuple(a[i] + w * ac[i] for i in range(3))
        return dist_sq(p, q)

    va = d3 * d6 - d5 * d4
    if va <= 0.0 and (d4 - d3) >= 0.0 and (d5 - d6) >= 0.0:
        w = (d4 - d3) / ((d4 - d3) + (d5 - d6))
        q = tuple(b[i] + w * (c[i] - b[i]) for i in range(3))
        return dist_sq(p, q)

    denominator = va + vb + vc
    if abs(denominator) < 1e-20:
        return min(dist_sq(p, a), dist_sq(p, b), dist_sq(p, c))
    inverse = 1.0 / denominator
    v, w = vb * inverse, vc * inverse
    q = tuple(a[i] + ab[i] * v + ac[i] * w for i in range(3))
    return dist_sq(p, q)


def directed_surface_coverage(source_points, target_triangles, tolerances=(0.001, 0.01, 0.05)):
    if not source_points or not target_triangles:
        return {f"{tolerance:g}": 0.0 for tolerance in tolerances}

    prepared = []
    for triangle in target_triangles:
        lo = tuple(min(point[axis] for point in triangle) for axis in range(3))
        hi = tuple(max(point[axis] for point in triangle) for axis in range(3))
        prepared.append((triangle, lo, hi))

    max_tolerance = max(tolerances)
    max_sq = max_tolerance * max_tolerance
    nearest_distances_sq = []
    for point in source_points:
        best = float("inf")
        for triangle, lo, hi in prepared:
            box_distance_sq = 0.0
            for axis in range(3):
                if point[axis] < lo[axis]:
                    delta = lo[axis] - point[axis]
                    box_distance_sq += delta * delta
                elif point[axis] > hi[axis]:
                    delta = point[axis] - hi[axis]
                    box_distance_sq += delta * delta
            if box_distance_sq > min(best, max_sq):
                continue
            distance_sq = point_triangle_distance_sq(point, triangle)
            if distance_sq < best:
                best = distance_sq
                if best <= tolerances[0] * tolerances[0]:
                    break
        nearest_distances_sq.append(best)

    return {
        f"{tolerance:g}": round(
            sum(1 for distance_sq in nearest_distances_sq
                if distance_sq <= tolerance * tolerance) / len(nearest_distances_sq),
            6,
        )
        for tolerance in tolerances
    }


def surface_coverage_metrics(old_triangles, new_triangles):
    def unique_vertices(triangles):
        return sorted({
            tuple(float(value) for value in point)
            for coords, _material in triangles for point in coords
        })

    old_points = unique_vertices(old_triangles)
    new_points = unique_vertices(new_triangles)
    old_to_new = directed_surface_coverage(
        old_points, [coords for coords, _material in new_triangles]
    )
    new_to_old = directed_surface_coverage(
        new_points, [coords for coords, _material in old_triangles]
    )
    return {
        "old_vertices_to_new_surface": old_to_new,
        "new_vertices_to_old_surface": new_to_old,
        "symmetric": {
            key: round(min(old_to_new[key], new_to_old[key]), 6)
            for key in old_to_new
        },
    }


def compare_geometry(old_sections, new_sections) -> dict:
    old_by_name = {section.name.casefold(): section.data for section in old_sections}
    new_by_name = {section.name.casefold(): section.data for section in new_sections}
    result = {
        "old_sections": sorted(old_by_name),
        "new_sections": sorted(new_by_name),
        "section_set_equal": set(old_by_name) == set(new_by_name),
    }
    if "bsp2" not in old_by_name or "bsp2" not in new_by_name:
        result["geometry_error"] = "BSP2 section missing"
        return result

    old_mesh, new_mesh = parse_bsp2(old_by_name["bsp2"]), parse_bsp2(new_by_name["bsp2"])
    old_materials = material_names_from_section(old_by_name["bsp2_materials"]) if "bsp2_materials" in old_by_name else []
    new_materials = material_names_from_section(new_by_name["bsp2_materials"]) if "bsp2_materials" in new_by_name else []

    def make_counter(mesh, materials, precision, with_material):
        counter = Counter()
        for coords, material_index in mesh["triangles"]:
            material = materials[material_index] if 0 <= material_index < len(materials) else f"#{material_index}"
            key = triangle_key(coords, precision)
            counter[(material, key) if with_material else key] += 1
        return counter

    geometry = {}
    for precision in (4, 3, 2):
        old_counter = make_counter(old_mesh, old_materials, precision, False)
        new_counter = make_counter(new_mesh, new_materials, precision, False)
        common = sum((old_counter & new_counter).values())
        geometry[f"triangle_overlap_{precision}dp"] = round(
            common / max(len(old_mesh["triangles"]), len(new_mesh["triangles"]), 1), 6
        )
        old_mat_counter = make_counter(old_mesh, old_materials, precision, True)
        new_mat_counter = make_counter(new_mesh, new_materials, precision, True)
        material_common = sum((old_mat_counter & new_mat_counter).values())
        geometry[f"triangle_material_overlap_{precision}dp"] = round(
            material_common / max(len(old_mesh["triangles"]), len(new_mesh["triangles"]), 1), 6
        )
    geometry["old_triangle_count"] = len(old_mesh["triangles"])
    geometry["new_triangle_count"] = len(new_mesh["triangles"])
    geometry["old_bsp2_header"] = old_mesh["header"]
    geometry["new_bsp2_header"] = new_mesh["header"]
    geometry["point_cloud"] = point_cloud_metrics(old_mesh["triangles"], new_mesh["triangles"])
    geometry["surface_coverage"] = surface_coverage_metrics(
        old_mesh["triangles"], new_mesh["triangles"]
    )
    geometry["triangle_count_ratio"] = round(
        min(len(old_mesh["triangles"]), len(new_mesh["triangles"])) /
        max(len(old_mesh["triangles"]), len(new_mesh["triangles"]), 1), 6
    )
    geometry["old_materials"] = old_materials
    geometry["new_materials"] = new_materials
    geometry["material_lists_equal"] = old_materials == new_materials
    old_material_counts = Counter(
        old_materials[material_index] if 0 <= material_index < len(old_materials) else f"#{material_index}"
        for _coords, material_index in old_mesh["triangles"]
    )
    geometry["old_material_triangle_counts"] = dict(sorted(old_material_counts.items()))
    geometry["max_abs_bounds_delta"] = max(
        abs(old_mesh["bounds"][corner][axis] - new_mesh["bounds"][corner][axis])
        for corner in range(2) for axis in range(3)
    )
    result["geometry"] = geometry
    return result


def compare_data_section(old_payload: bytes, new_payload: bytes) -> bool:
    return (
        normalized_xml(decode_datasection(old_payload, preserve_types=True))
        == normalized_xml(decode_datasection(new_payload, preserve_types=True))
    )


def data_section_leaf_fields(payload: bytes) -> dict[str, dict[str, str | int]]:
    root = decode_datasection(payload, preserve_types=True)
    result = {}

    def visit(node: ET.Element, prefix: str = "") -> None:
        totals = Counter(child.tag for child in list(node))
        seen = Counter()
        for child in list(node):
            seen[child.tag] += 1
            suffix = f"[{seen[child.tag]}]" if totals[child.tag] > 1 else ""
            path = f"{prefix}/{child.tag}{suffix}"
            if list(child):
                visit(child, path)
            else:
                result[path] = {
                    "type": int(child.get("_bw_type", "1")),
                    "value": (child.text or "").strip(),
                }

    visit(root)
    return result


def type_member_inventory(payload: bytes) -> dict:
    by_tag = {}
    for section in walk_sections(payload):
        by_tag.setdefault(section.tag, []).append(section)
    strings = read_string_table(payload, by_tag[b"TST1"][0].start, by_tag[b"TST1"][0].end)
    tna = by_tag[b"TNA1"][0]
    count, pos = read_packed_int(payload, tna.start)
    names = [""]
    pending = []
    for _ in range(max(0, (count or 1) - 1)):
        name_idx, pos = read_packed_int(payload, pos)
        member_count, pos = read_packed_int(payload, pos)
        members = []
        for _ in range(member_count or 0):
            member_name_idx, pos = read_packed_int(payload, pos)
            member_type_idx, pos = read_packed_int(payload, pos)
            members.append((member_name_idx, member_type_idx))
        names.append(strings[name_idx] if name_idx is not None and name_idx < len(strings) else "")
        pending.append(members)
    out = {}
    wanted = (
        "hknpPhysicsSystemData", "hknpPhysicsSceneData", "hkRootLevelContainer",
        "hkRootLevelContainer::NamedVariant", "hknpCompoundShape",
        "hknpCompressedMeshShape", "hknpCompressedMeshShapeData",
        "hknpShapeInstance", "hknpPhysicsSystemData::ExtendedBodyCinfo",
        "HKBodyFlagsData", "HKBodyFlagsData::Info",
        "hkFreeListArrayElement<hknpShapeInstance>",
    )
    for index, name in enumerate(names):
        if name not in wanted:
            continue
        members = []
        for member_name_idx, member_type_idx in pending[index - 1] if index > 0 else []:
            member_name = strings[member_name_idx] if member_name_idx < len(strings) else f"#{member_name_idx}"
            member_type = names[member_type_idx] if member_type_idx < len(names) else f"#{member_type_idx}"
            members.append({"name": member_name, "type": member_type})
        out[name] = members
    return out


def item_reference_graph(payload: bytes) -> dict:
    by_tag = {}
    for section in walk_sections(payload):
        by_tag.setdefault(section.tag, []).append(section)
    data = by_tag[b"DATA"][0]
    type_names = parse_type_names(payload, by_tag[b"TNA1"][0], by_tag[b"TST1"][0])
    items = parse_items(payload, by_tag[b"ITEM"][0])

    def type_name(index):
        if index < 0 or index >= len(items):
            return "<out-of-range>"
        item = items[index]
        return type_names[item.type_index] if item.type_index < len(type_names) else "<invalid-type>"

    interesting = lambda name: (
        name in {
            "hknpCompressedMeshShapeData", "hknpCompressedMeshShape",
            "hknpCompoundShape", "hknpPhysicsSystemData::ExtendedBodyCinfo",
            "HKBodyFlagsData::Info", "hknpPhysicsSystemData",
            "hknpPhysicsSceneData", "hkRootLevelContainer",
            "hkRootLevelContainer::NamedVariant", "hknpShapeInstance",
            "hkFreeListArrayElement<hknpShapeInstance>",
        } or "hknpShapeInstance" in name or "hknpPhysicsSystem" in name
        or "hkRootLevelContainer" in name
    )
    targets = {index for index in range(len(items)) if interesting(type_name(index))}
    relevant = []
    for index, item in enumerate(items):
        name = type_name(index)
        if not interesting(name):
            continue
        start = data.start + item.offset
        if start < data.start or start >= data.end:
            continue
        next_offsets = [
            data.start + other.offset
            for other in items
            if other.offset > item.offset and data.start + other.offset > start
        ]
        end = min(next_offsets) if next_offsets else data.end
        end = min(end, data.end, start + 0x400)
        raw = payload[start:end]
        matches = []
        for offset in range(0, max(0, len(raw) - 3), 4):
            value = struct.unpack_from("<I", raw, offset)[0]
            if value in targets:
                matches.append({
                    "byte_offset": offset,
                    "target_item": value,
                    "target_type": type_name(value),
                })
        relevant.append({
            "item": index,
            "type": name,
            "offset": item.offset,
            "count": item.count,
            "size_scanned": len(raw),
            "ref_matches": matches,
            "raw_prefix": raw[:128].hex(),
        })
    root_items = []
    strings = read_string_table(payload, by_tag[b"TST1"][0].start, by_tag[b"TST1"][0].end)
    for index in range(min(32, len(items))):
        item = items[index]
        start = data.start + item.offset
        raw = payload[start:min(data.end, start + 96)]
        root_items.append({
            "item": index,
            "type": type_name(index),
            "offset": item.offset,
            "count": item.count,
            "raw": raw.hex(),
        })
    return {
        "relevant_item_count": len(relevant),
        "items": relevant,
        "type_names": sorted({x["type"] for x in relevant}),
        "type_members": type_member_inventory(payload),
        "root_items": root_items,
        "tst1_first_strings": strings[:16],
    }


def transform_point(point, fields):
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


def havok_body_pose_transform(body):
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


def body_geometry_candidates(collision_graph, compressed_pieces, convex_pieces):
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
                body_transform = havok_body_pose_transform(body)
                for shape in body.get("shape_graph", []):
                    for instance in shape.get("instances", []):
                        child_id = instance.get("shape_item")
                        if child_id:
                            transforms[child_id] = instance.get("fields", {})
                triangles = []
                local_triangles = []
                source_pieces = []
                source_piece_geometries = []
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
                    piece_local_triangles = []
                    piece_world_triangles = []
                    for face in piece.triangles:
                        local_points = [transform_point(piece.vertices[index], fields) for index in face]
                        local_triangle = tuple(local_points)
                        local_triangles.append(local_triangle)
                        piece_local_triangles.append(local_triangle)
                        points = [transform_point(point, body_transform) for point in local_points]
                        world_triangle = tuple(points)
                        triangles.append(world_triangle)
                        piece_world_triangles.append(world_triangle)
                    source_piece_geometries.append({
                        "shape_item": shape.get("item"),
                        "shape_type": shape_type,
                        "source_item": piece.source_item,
                        "local_triangles": piece_local_triangles,
                        "world_triangles": piece_world_triangles,
                    })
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
                    "source_piece_geometries": source_piece_geometries,
                    "triangles": triangles,
                    "local_triangles": local_triangles,
                    "counter": Counter(triangle_key(coords, 2) for coords in triangles),
                })
    return candidates


def best_per_material(old_triangles, old_materials, candidates):
    old_by_material = {}
    for (coords, material_index) in old_triangles:
        name = old_materials[material_index] if 0 <= material_index < len(old_materials) else f"#{material_index}"
        old_by_material.setdefault(name.casefold(), Counter())[triangle_key(coords, 2)] += 1
    results = {}
    for material_key, old_counter in old_by_material.items():
        old_count = sum(old_counter.values())
        rows = []
        for candidate in candidates:
            counter = candidate["counter"]
            matched = sum((old_counter & counter).values())
            new_count = sum(counter.values())
            if matched == 0:
                continue
            rows.append({
                "body": candidate["key"],
                "body_material": candidate.get("material_name"),
                "old_triangles": old_count,
                "candidate_triangles": new_count,
                "matched": matched,
                "old_coverage": round(matched / max(old_count, 1), 6),
                "candidate_precision": round(matched / max(new_count, 1), 6),
                "extra": new_count - matched,
                "missing": old_count - matched,
            })
        rows.sort(key=lambda row: (
            row["matched"],
            -row["extra"],
            -abs(row["candidate_triangles"] - row["old_triangles"]),
        ), reverse=True)
        results[material_key] = rows
    return results


def best_per_material_surface(old_triangles, old_materials, candidates):
    old_by_material = {}
    for coordinates, material_index in old_triangles:
        name = (
            old_materials[material_index]
            if 0 <= material_index < len(old_materials)
            else f"#{material_index}"
        )
        old_by_material.setdefault(name.casefold(), []).append((coordinates, 0))

    results = {}
    for material_key, old_rows in old_by_material.items():
        candidate_rows = []
        for candidate in candidates:
            candidate_name = str(candidate.get("material_name") or "").casefold()
            body_name = str(candidate.get("body") or "").casefold()
            aliases = {candidate_name, body_name.removeprefix("s_")}
            if material_key == "gun" and any(name.startswith("gun_") for name in aliases):
                matches_material = True
            else:
                matches_material = material_key in aliases
            if not matches_material:
                continue
            local_rows = [
                (triangle, 0)
                for triangle in candidate.get("local_triangles", candidate.get("triangles", []))
            ]
            if not local_rows:
                continue
            metrics = surface_coverage_metrics(old_rows, local_rows)
            candidate_rows.append({
                "body": candidate.get("key"),
                "triangles": len(local_rows),
                "coverage_001": metrics["symmetric"]["0.001"],
                "coverage_01": metrics["symmetric"]["0.01"],
                "coverage_05": metrics["symmetric"]["0.05"],
                "old_to_new_01": metrics["old_vertices_to_new_surface"]["0.01"],
                "new_to_old_01": metrics["new_vertices_to_old_surface"]["0.01"],
            })
        candidate_rows.sort(
            key=lambda row: (row["coverage_01"], row["coverage_05"], -abs(row["triangles"] - len(old_rows))),
            reverse=True,
        )
        results[material_key] = candidate_rows
    return results


def best_body_combinations(old_triangles, candidates, beam_width=96):
    old_counter = Counter(triangle_key(coords, 2) for coords, _material in old_triangles)
    old_count = len(old_triangles)
    states = [((), Counter())]

    def score(state):
        selected, counter = state
        matched = sum((old_counter & counter).values())
        total = sum(counter.values())
        extra = total - matched
        missing = old_count - matched
        return (matched, -extra, -missing, -len(selected))

    for index, candidate in enumerate(candidates):
        expanded = list(states)
        for selected, counter in states:
            merged = counter.copy()
            merged.update(candidate["counter"])
            expanded.append((selected + (index,), merged))
        unique = {}
        for state in expanded:
            selected, counter = state
            signature = tuple(sorted(counter.items()))
            old = unique.get(signature)
            if old is None or len(selected) < len(old[0]):
                unique[signature] = state
        states = sorted(unique.values(), key=score, reverse=True)[:beam_width]

    results = []
    seen = set()
    for selected, counter in sorted(states, key=score, reverse=True):
        if selected in seen:
            continue
        seen.add(selected)
        matched = sum((old_counter & counter).values())
        total = sum(counter.values())
        extra = total - matched
        results.append({
            "bodies": [candidates[i]["key"] for i in selected],
            "triangle_count": total,
            "matched_old_triangles": matched,
            "old_coverage": round(matched / max(old_count, 1), 6),
            "new_precision": round(matched / max(total, 1), 6),
            "extra_triangles": extra,
            "missing_old_triangles": old_count - matched,
        })
        if len(results) >= 8:
            break
    return results


def old_material_geometry_summary(old_triangles, material_names):
    grouped = {}
    for coordinates, material_index in old_triangles:
        name = (
            material_names[material_index]
            if 0 <= material_index < len(material_names)
            else f"#{material_index}"
        )
        grouped.setdefault(name, []).append(coordinates)
    result = {}
    for name, triangles in grouped.items():
        points = [point for triangle in triangles for point in triangle]
        result[name] = {
            "triangle_count": len(triangles),
            "bounds": {
                "min": [min(point[axis] for point in points) for axis in range(3)],
                "max": [max(point[axis] for point in points) for axis in range(3)],
            },
        }
    return result


def geometry_candidate_summary(candidate):
    points = [point for triangle in candidate.get("triangles", []) for point in triangle]
    def bounds_for(rows):
        points = [point for triangle in rows for point in triangle]
        if not points:
            return None
        return {
            "min": [min(point[axis] for point in points) for axis in range(3)],
            "max": [max(point[axis] for point in points) for axis in range(3)],
        }

    return {
        "key": candidate["key"],
        "material_name": candidate.get("material_name"),
        "normalMatKind": candidate.get("normalMatKind"),
        "collisionFlags": candidate.get("collisionFlags"),
        "triangle_count": len(candidate.get("triangles", [])),
        "bounds": bounds_for(candidate.get("triangles", [])),
        "body_local_bounds": bounds_for(candidate.get("local_triangles", [])),
        "source_pieces": candidate.get("source_pieces", []),
    }


def audit_vehicle(key, new_root, old_root, parser, work_dir):
    new_inventory = collision_inventory(new_root)
    old_inventory = collision_inventory(old_root)
    havok_paths = [
        (relative, path) for relative, path in new_inventory.items()
        if path.suffix.casefold() == ".havok"
    ]
    results = []
    model_tag = new_root.name

    for _relative_text, havok_path in sorted(havok_paths):
        relative = PurePosixPath(havok_path.relative_to(new_root).as_posix())
        old_model_path = old_inventory.get(relative.with_suffix(".model").as_posix().casefold())
        if old_model_path is None:
            canonical_root = PurePosixPath("vehicles", "unknown", model_tag)
        else:
            old_model_root = decode_datasection(old_model_path.read_bytes())
            visual_link = (old_model_root.findtext("nodelessVisual") or old_model_root.findtext("nodefullVisual") or "").strip().replace("\\\\", "/")
            link_parts = tuple(part for part in visual_link.split("/") if part)
            stem_parts = relative.with_suffix("").parts
            if len(link_parts) <= len(stem_parts) or tuple(x.casefold() for x in link_parts[-len(stem_parts):]) != tuple(x.casefold() for x in stem_parts):
                raise ValueError(f"{old_model_path}: cannot infer canonical resource root from {visual_link!r}")
            canonical_root = PurePosixPath(*link_parts[:-len(stem_parts)])
        output_root = work_dir / model_tag / relative.stem.replace("/", "_")
        output_root.mkdir(parents=True, exist_ok=True)
        record = {"vehicle": key, "havok": relative.as_posix()}
        try:
            havok_payload = havok_path.read_bytes()
            collision_graph = parser.extract_collision_shape_data_items(havok_payload)
            record["collision_graph"] = collision_graph
            convex_pieces, convex_metadata = parser.extract_convex_pieces(havok_payload)
            record["convex_inventory"] = {
                "metadata": {
                    "decoded": convex_metadata.get("convex_pieces_decoded"),
                    "triangles": convex_metadata.get("decoded_triangles"),
                    "invalid": convex_metadata.get("invalid_convex_runs"),
                },
                "pieces": [
                    {"source_item": piece.source_item, "vertices": len(piece.vertices), "triangles": len(piece.triangles)}
                    for piece in convex_pieces
                ],
            }
            selected_data_items = set(collision_graph.get("collision_shape_data_items", []))
            decoded_pieces, decode_meta = parser.extract_compressed_mesh_pieces(
                havok_payload, selected_data_items=selected_data_items
            )
            all_pieces, all_decode_meta = parser.extract_compressed_mesh_pieces(havok_payload)
            all_piece_triangles = {piece.source_item: len(piece.triangles) for piece in all_pieces}
            record["all_mesh_data_triangles"] = all_piece_triangles
            convex_triangles = {piece.source_item: len(piece.triangles) for piece in convex_pieces}
            record["convex_data_triangles"] = convex_triangles
            for module in collision_graph.get("modules", []):
                for system in module.get("systems", []):
                    for body in system.get("bodies", []):
                        body["shape_data_triangles"] = {
                            str(item_id): all_piece_triangles.get(item_id, 0)
                            for item_id in body.get("shape_data_items", [])
                        }
                        hull_refs = []
                        for shape in body.get("shape_graph", []):
                            hull = shape.get("first_entry", {}).get("hull", {})
                            vertex_ref = hull.get("vertices", {}).get("item_ref", 0) if isinstance(hull, dict) else 0
                            if vertex_ref:
                                hull_refs.append(vertex_ref)
                        body["hull_vertex_items"] = hull_refs
                        body["hull_triangle_counts"] = {
                            str(item_id): convex_triangles.get(item_id, 0)
                            for item_id in hull_refs
                        }
                        body["compressed_mesh_triangles"] = sum(body["shape_data_triangles"].values())
                        body["hull_triangles"] = sum(body["hull_triangle_counts"].values())
            if key.casefold() == "ch29_type_62c_prot":
                _convex_pieces, convex_meta = parser.extract_convex_pieces(havok_payload)
                record["item_reference_graph"] = item_reference_graph(havok_payload)
                record["decode_inventory"] = {
                    "data_objects": decode_meta.get("compressed_mesh_data_objects"),
                    "sections": decode_meta.get("compressed_mesh_sections"),
                    "primitive_records": decode_meta.get("compressed_mesh_primitive_records"),
                    "triangles": decode_meta.get("compressed_mesh_triangles"),
                    "custom_primitives": decode_meta.get("compressed_mesh_custom_primitives"),
                    "errors": decode_meta.get("compressed_mesh_errors"),
                    "pieces": [
                        {"source_item": piece.source_item, "vertices": len(piece.vertices), "triangles": len(piece.triangles)}
                        for piece in decoded_pieces
                    ],
                    "shape_data": decode_meta.get("compressed_mesh_shape_data", [])[:40],
                    "section_layout": decode_meta.get("compressed_mesh_section_layout", [])[:40],
                    "primitive_data_runs": decode_meta.get("compressed_mesh_primitive_data_runs", [])[:40],
                    "item_type_counts": {
                        k: v for k, v in convex_meta.get("item_type_counts", {}).items()
                        if "shape" in k.lower() or "compound" in k.lower() or "material" in k.lower()
                        or "primitive" in k.lower() or "body" in k.lower()
                    },
                }
            generated = generate_collision_resources(
                havok_payload, str(havok_path), relative,
                output_root, canonical_root, parser,
            )
            record["generated_triangles"] = generated["compressed_mesh_triangles"]
            record["material_ids"] = generated["material_ids"]
            record["material_mapping"] = generated["triangle_material_assignment"]
            record["material_mapping_warning"] = generated["material_mapping_warning"]
            record["selected_body_sources"] = generated.get("selected_body_sources", [])
            comparisons = {}
            for suffix in (".model", ".visual_processed", ".primitives_processed"):
                resource_relative = relative.with_suffix(suffix)
                output_path = output_root.joinpath(*resource_relative.parts)
                old_path = old_inventory.get(resource_relative.as_posix().casefold())
                if old_path is None:
                    comparisons[suffix] = {"status": "missing_old_reference"}
                    continue
                if not output_path.is_file():
                    comparisons[suffix] = {"status": "missing_generated"}
                    continue
                old_payload, new_payload = old_path.read_bytes(), output_path.read_bytes()
                if suffix in (".model", ".visual_processed"):
                    comparisons[suffix] = {
                        "status": "compared",
                        "semantic_xml_equal": compare_data_section(old_payload, new_payload),
                        "old_bytes": len(old_payload),
                        "new_bytes": len(new_payload),
                    }
                    old_fields = data_section_leaf_fields(old_payload)
                    new_fields = data_section_leaf_fields(new_payload)
                    old_schema = {path: value["type"] for path, value in old_fields.items()}
                    new_schema = {path: value["type"] for path, value in new_fields.items()}
                    comparisons[suffix].update({
                        "old_leaf_schema": old_schema,
                        "new_leaf_schema": new_schema,
                        "missing_leaf_paths": sorted(set(old_schema) - set(new_schema)),
                        "extra_leaf_paths": sorted(set(new_schema) - set(old_schema)),
                        "changed_leaf_types": {
                            path: {"old": old_schema[path], "new": new_schema[path]}
                            for path in sorted(set(old_schema) & set(new_schema))
                            if old_schema[path] != new_schema[path]
                        },
                    })
                    if suffix == ".model":
                        comparisons[suffix]["old_leaf_fields"] = old_fields
                        comparisons[suffix]["new_leaf_fields"] = new_fields
                else:
                    old_sections = parse_primitive_file(old_payload)
                    new_sections = parse_primitive_file(new_payload)
                    old_bsp = next(section.data for section in old_sections if section.name.casefold() == "bsp2")
                    new_bsp = next(section.data for section in new_sections if section.name.casefold() == "bsp2")
                    old_mesh = parse_bsp2(old_bsp)
                    new_mesh = parse_bsp2(new_bsp)
                    record.setdefault("bsp2_tree", {})[suffix] = {
                        "old": bsp2_tree_summary(old_mesh),
                        "new": bsp2_tree_summary(new_mesh),
                    }
                    comparisons[suffix] = {
                        "status": "compared",
                        **compare_geometry(old_sections, new_sections),
                        "old_bytes": len(old_payload),
                        "new_bytes": len(new_payload),
                    }
                    if key.casefold() == "ch29_type_62c_prot" and relative.stem.casefold() == "gun_02":
                        old_bsp = next(section.data for section in old_sections if section.name.casefold() == "bsp2")
                        old_mesh = parse_bsp2(old_bsp)
                        old_counter = Counter(
                            triangle_key(coords, 2) for coords, _material in old_mesh["triangles"]
                        )
                        piece_counters = []
                        piece_report = []
                        for piece in decoded_pieces:
                            coords_list = [
                                tuple(tuple(float(v) for v in piece.vertices[index]) for index in face)
                                for face in piece.triangles
                            ]
                            counter = Counter(triangle_key(coords, 2) for coords in coords_list)
                            common_count = sum((old_counter & counter).values())
                            piece_counters.append((piece.source_item, counter, len(coords_list)))
                            piece_report.append({
                                "data_item": piece.source_item,
                                "triangles": len(coords_list),
                                "old_triangle_coverage": round(common_count / max(len(old_mesh["triangles"]), 1), 6),
                                "piece_triangle_coverage": round(common_count / max(len(coords_list), 1), 6),
                            })
                        subset_matches = []
                        for mask in range(1, 1 << len(piece_counters)):
                            merged = Counter()
                            selected_ids = []
                            selected_count = 0
                            for piece_index, (data_item, counter, tri_count) in enumerate(piece_counters):
                                if mask & (1 << piece_index):
                                    merged.update(counter)
                                    selected_ids.append(data_item)
                                    selected_count += tri_count
                            common_count = sum((old_counter & merged).values())
                            subset_matches.append({
                                "data_items": selected_ids,
                                "triangles": selected_count,
                                "matched_triangles": common_count,
                                "old_coverage": round(common_count / max(len(old_mesh["triangles"]), 1), 6),
                                "new_coverage": round(common_count / max(selected_count, 1), 6),
                                "count_delta": abs(selected_count - len(old_mesh["triangles"])),
                            })
                        subset_matches.sort(
                            key=lambda item: (
                                -item["matched_triangles"],
                                item["count_delta"],
                                -item["new_coverage"],
                            )
                        )
                        record["gun02_piece_comparison"] = {
                            "old_triangles": len(old_mesh["triangles"]),
                            "pieces": piece_report,
                            "best_subsets": subset_matches[:12],
                        }
            record["resources"] = comparisons
            old_bsp = next(
                (section.data for section in old_sections if section.name.casefold() == "bsp2"),
                None,
            )
            if old_bsp is not None:
                old_mesh = parse_bsp2(old_bsp)
                candidates = body_geometry_candidates(collision_graph, all_pieces, convex_pieces)
                record["body_geometry_candidates"] = [
                    geometry_candidate_summary(candidate)
                    for candidate in candidates
                ]
                record["best_body_combinations"] = best_body_combinations(old_mesh["triangles"], candidates)
                material_names = (
                    comparisons.get(".primitives_processed", {})
                    .get("geometry", {})
                    .get("old_materials", [])
                )
                if key.casefold() == "ch19_121" and relative.stem.casefold() == "chassis":
                    old_by_material = {}
                    for coordinates, material_index in old_mesh["triangles"]:
                        material_name = (
                            material_names[material_index]
                            if 0 <= material_index < len(material_names) else f"#{material_index}"
                        )
                        old_by_material.setdefault(material_name.casefold(), []).append((coordinates, 0))
                    piece_surface_rows = []
                    for candidate in candidates:
                        for piece in candidate.get("source_piece_geometries", []):
                            points = [point for triangle in piece["local_triangles"] for point in triangle]
                            if not points:
                                continue
                            center_x = sum(point[0] for point in points) / len(points)
                            material_key = "lefttrack" if center_x < 0 else "righttrack"
                            old_rows = old_by_material.get(material_key, [])
                            metrics = surface_coverage_metrics(
                                old_rows,
                                [(triangle, 0) for triangle in piece["local_triangles"]],
                            ) if old_rows else None
                            piece_surface_rows.append({
                                "body": candidate.get("key"),
                                "shape_item": piece["shape_item"],
                                "source_item": piece["source_item"],
                                "assigned_material_by_side": material_key,
                                "triangles": len(piece["local_triangles"]),
                                "bounds": {
                                    "min": [min(point[axis] for point in points) for axis in range(3)],
                                    "max": [max(point[axis] for point in points) for axis in range(3)],
                                },
                                "surface_coverage": metrics["symmetric"] if metrics else {},
                            })
                    record["candidate_piece_surface_to_old_material"] = piece_surface_rows
                record["best_per_material"] = best_per_material(
                    old_mesh["triangles"], material_names, candidates
                )
                record["best_per_material_surface"] = best_per_material_surface(
                    old_mesh["triangles"], material_names, candidates
                )
                record["old_material_geometry"] = old_material_geometry_summary(
                    old_mesh["triangles"], material_names
                )
        except Exception as exc:
            record["error"] = f"{type(exc).__name__}: {exc}"
        results.append(record)
    return results


def main() -> int:
    arg_parser = argparse.ArgumentParser()
    arg_parser.add_argument("--old", type=Path, required=True)
    arg_parser.add_argument("--new", type=Path, required=True)
    args = arg_parser.parse_args()

    with tempfile.TemporaryDirectory(prefix="wot-collision-audit-") as temp:
        temp_root = Path(temp)
        old_dir, new_dir = temp_root / "old", temp_root / "new"
        old_dir.mkdir()
        new_dir.mkdir()
        extract_archive(args.old.resolve(), old_dir)
        extract_archive(args.new.resolve(), new_dir)

        old_vehicles, new_vehicles = vehicle_roots(old_dir), vehicle_roots(new_dir)
        common = sorted(set(old_vehicles) & set(new_vehicles))
        print(f"OLD_VEHICLE_TAGS={len(old_vehicles)}")
        print(f"NEW_VEHICLE_TAGS={len(new_vehicles)}")
        print(f"COMMON_VEHICLE_TAGS={len(common)}")
        for key in common:
            old_files = collision_inventory(old_vehicles[key])
            new_files = collision_inventory(new_vehicles[key])
            print("COMMON_TAG " + json.dumps({
                "tag": key,
                "old_collision_files": len(old_files),
                "new_collision_files": len(new_files),
                "old_types": dict(Counter(Path(name).suffix.casefold() for name in old_files)),
                "new_types": dict(Counter(Path(name).suffix.casefold() for name in new_files)),
            }, ensure_ascii=False, sort_keys=True))

        parser = load_havok_parser()
        comparisons = []
        with tempfile.TemporaryDirectory(prefix="wot-generated-collision-") as generated_temp:
            output_dir = Path(generated_temp)
            for key in common:
                comparisons.extend(audit_vehicle(
                    key, new_vehicles[key], old_vehicles[key], parser, output_dir
                ))

        print(f"COMMON_HAVOK_COMPONENTS={len(comparisons)}")
        for item in comparisons:
            print("COLLISION_COMPARE " + json.dumps(item, ensure_ascii=False, sort_keys=True))
            tree = item.get("bsp2_tree", {}).get(".primitives_processed", {})
            print("BSP2_TREE " + json.dumps({
                "vehicle": item.get("vehicle"),
                "havok": item.get("havok"),
                "old": tree.get("old"),
                "new": tree.get("new"),
            }, ensure_ascii=False, sort_keys=True))
        converted = sum(1 for item in comparisons if "resources" in item and not item.get("error"))
        failed = len(comparisons) - converted
        print(f"COMPARE_SUMMARY converted={converted} failed={failed}")
        return 0 if comparisons and failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
