#!/usr/bin/env python3
"""Geometry-level inspection for legacy BigWorld BSP2 collision resources."""
from __future__ import annotations

import math
import struct
from collections import Counter, defaultdict
from pathlib import PurePosixPath
from xml.etree import ElementTree as ET

from modules import model_converter


_EPSILON = 1.0e-10
_EDGE_PRECISION = 5
_RAY_FRACTIONS = (0.12, 0.30, 0.50, 0.70, 0.88)


def _sub(a, b):
    return tuple(a[i] - b[i] for i in range(3))


def _add(a, b):
    return tuple(a[i] + b[i] for i in range(3))


def _scale(value, factor):
    return tuple(component * factor for component in value)


def _dot(a, b):
    return sum(a[i] * b[i] for i in range(3))


def _cross(a, b):
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _length(value):
    return math.sqrt(_dot(value, value))


def _unit(value):
    size = _length(value)
    if size <= _EPSILON:
        return (0.0, 0.0, 0.0)
    return _scale(value, 1.0 / size)


def _point_key(point):
    return tuple(round(float(value), _EDGE_PRECISION) for value in point)


def decode_bsp2_triangles(payload):
    """Decode BSP2 v2 triangle vertices and material-table indices."""
    summary = model_converter.validate_bsp2_v2(payload)
    triangle_count = summary["triangles"]
    triangles = []
    for index in range(triangle_count):
        record = struct.unpack_from("<9fHH", payload, 60 + index * 40)
        points = (
            tuple(record[0:3]),
            tuple(record[3:6]),
            tuple(record[6:9]),
        )
        triangles.append({
            "points": points,
            "material_index": int(record[9]),
        })
    return triangles, summary


def analyze_triangles(triangles):
    """Measure bounds, winding, normals, areas, duplicates and edge topology."""
    if not triangles:
        raise ValueError("Collision geometry has no BSP2 triangles")

    points = [
        point
        for triangle in triangles
        for point in triangle["points"]
    ]
    minimum = tuple(min(point[axis] for point in points) for axis in range(3))
    maximum = tuple(max(point[axis] for point in points) for axis in range(3))
    center = tuple((minimum[axis] + maximum[axis]) * 0.5 for axis in range(3))
    extents = tuple(maximum[axis] - minimum[axis] for axis in range(3))

    areas = []
    aspect_ratios = []
    normals = []
    edge_counts = Counter()
    edge_directions = defaultdict(list)
    edge_triangle_indices = defaultdict(list)
    duplicate_keys = Counter()
    material_indices = Counter()
    degenerate = 0
    outward = 0
    inward = 0
    tangent = 0
    signed_volume = 0.0

    for triangle_index, triangle in enumerate(triangles):
        p0, p1, p2 = triangle["points"]
        edge1 = _sub(p1, p0)
        edge2 = _sub(p2, p0)
        raw_normal = _cross(edge1, edge2)
        double_area = _length(raw_normal)
        area = 0.5 * double_area
        areas.append(area)
        if double_area <= _EPSILON:
            degenerate += 1
            normal = (0.0, 0.0, 0.0)
            aspect_ratios.append(float("inf"))
        else:
            normal = _scale(raw_normal, 1.0 / double_area)
            edge3 = _sub(p2, p1)
            longest_edge = max(
                _length(edge1), _length(edge2), _length(edge3)
            )
            aspect_ratios.append(
                longest_edge * longest_edge / max(double_area, _EPSILON)
            )
            radial = _sub(
                _scale(_add(_add(p0, p1), p2), 1.0 / 3.0),
                center,
            )
            orientation = _dot(normal, radial)
            if orientation > 1.0e-8:
                outward += 1
            elif orientation < -1.0e-8:
                inward += 1
            else:
                tangent += 1
            signed_volume += _dot(p0, _cross(p1, p2)) / 6.0

        normals.append(normal)
        material_indices[int(triangle["material_index"])] += 1
        keys = [_point_key(point) for point in (p0, p1, p2)]
        duplicate_keys[tuple(sorted(keys))] += 1
        for first, second in ((keys[0], keys[1]),
                              (keys[1], keys[2]),
                              (keys[2], keys[0])):
            undirected = tuple(sorted((first, second)))
            edge_counts[undirected] += 1
            edge_directions[undirected].append(
                1 if first <= second else -1
            )
            edge_triangle_indices[undirected].append(triangle_index)

    topology = Counter(edge_counts.values())
    consistent_winding_edges = 0
    inconsistent_winding_edges = 0
    for edge, directions in edge_directions.items():
        if len(directions) != 2:
            continue
        if directions[0] == -directions[1]:
            consistent_winding_edges += 1
        else:
            inconsistent_winding_edges += 1
    non_manifold_edge_samples = []
    for edge in sorted(edge_triangle_indices):
        triangle_indices = edge_triangle_indices[edge]
        if len(triangle_indices) <= 2:
            continue
        materials = sorted({
            str(triangles[index]["material_name"])
            for index in triangle_indices
            if triangles[index].get("material_name") is not None
        })
        non_manifold_edge_samples.append({
            "vertices": edge,
            "face_count": len(triangle_indices),
            "triangle_indices": triangle_indices,
            "materials": materials,
        })
        if len(non_manifold_edge_samples) >= 16:
            break

    duplicates = sum(count - 1 for count in duplicate_keys.values()
                     if count > 1)
    non_degenerate_areas = [value for value in areas if value > _EPSILON]
    non_infinite_aspect = [
        value for value in aspect_ratios if math.isfinite(value)
    ]
    return {
        "triangle_count": len(triangles),
        "degenerate_triangles": degenerate,
        "bounds_min": minimum,
        "bounds_max": maximum,
        "extents": extents,
        "surface_area": sum(areas),
        "signed_volume": signed_volume,
        # Center-based orientation is a diagnostic heuristic; adjacency
        # winding consistency below is the reliable local orientation check.
        "normal_away_from_bounds_center": outward,
        "normal_toward_bounds_center": inward,
        "normal_tangent_to_bounds_center": tangent,
        "normal_away_from_bounds_center_ratio": (
            float(outward) / max(1, outward + inward)
        ),
        "consistent_winding_edges": consistent_winding_edges,
        "inconsistent_winding_edges": inconsistent_winding_edges,
        "min_triangle_area": min(non_degenerate_areas)
        if non_degenerate_areas else 0.0,
        "max_triangle_area": max(areas) if areas else 0.0,
        "max_aspect_ratio": max(non_infinite_aspect)
        if non_infinite_aspect else None,
        "unique_edges": len(edge_counts),
        "boundary_edges": topology.get(1, 0),
        "two_face_edges": topology.get(2, 0),
        "non_manifold_edges": sum(
            count for degree, count in topology.items() if degree > 2
        ),
        "non_manifold_edge_samples": non_manifold_edge_samples,
        "duplicate_triangles": duplicates,
        "material_triangle_counts": dict(sorted(material_indices.items())),
    }


def _read_material_table(sections, visual_payload):
    material_payload = sections.get("bsp2_materials")
    if material_payload is None:
        raise ValueError("Primitive file has no bsp2_materials section")
    root = ET.fromstring(material_payload.split(b"\0", 1)[0])
    bsp_material_ids = [
        (node.text or "").strip() for node in root.findall("id")
    ]
    if not bsp_material_ids or any(not value for value in bsp_material_ids):
        raise ValueError("BSP2 material table is empty")

    visual_root, _effects, _properties = (
        model_converter.validate_visual_payload(visual_payload)
    )
    visual_ids = model_converter.visual_material_ids(visual_root)
    groups = visual_root.findall(".//primitiveGroup")
    if bsp_material_ids != visual_ids or len(groups) != len(bsp_material_ids):
        raise ValueError(
            "BSP2 material IDs do not match visual primitiveGroup order"
        )

    material_kinds = []
    for index, group in enumerate(groups):
        material = group.find("material")
        raw_kind = material.findtext("materialKind") if material is not None else None
        try:
            kind = int((raw_kind or "").strip())
        except ValueError as exc:
            raise ValueError(
                "Visual material %s has no numeric materialKind"
                % bsp_material_ids[index]
            ) from exc
        if not 0 <= kind <= 255:
            raise ValueError(
                "Visual material %s materialKind is outside uint8"
                % bsp_material_ids[index]
            )
        material_kinds.append(kind)
    return bsp_material_ids, material_kinds


def load_collision_geometry(primitive_payload, visual_payload, source_name):
    """Validate and decode BSP2 plus the material IDs and material kinds."""
    sections = {}
    for section in model_converter.parse_primitive_file(primitive_payload):
        key = section.name.casefold()
        if key in sections:
            raise ValueError("%s: duplicate primitive section %s"
                             % (source_name, section.name))
        sections[key] = section.data
    for name in ("bsp2", "bsp2_materials"):
        if name not in sections:
            raise ValueError("%s: missing primitive section %s"
                             % (source_name, name))

    material_ids, material_kinds = _read_material_table(
        sections, visual_payload
    )
    triangles, bsp_summary = decode_bsp2_triangles(sections["bsp2"])
    for index, triangle in enumerate(triangles):
        material_index = triangle["material_index"]
        if material_index >= len(material_ids):
            raise ValueError(
                "%s: BSP2 triangle %d references material %d of %d"
                % (source_name, index, material_index, len(material_ids))
            )
        triangle["material_name"] = material_ids[material_index]
        triangle["material_kind"] = material_kinds[material_index]

    metrics = analyze_triangles(triangles)
    metrics["material_name_triangle_counts"] = dict(sorted(
        Counter(triangle["material_name"] for triangle in triangles).items()
    ))
    metrics["material_kind_triangle_counts"] = dict(sorted(
        Counter(triangle["material_kind"] for triangle in triangles).items()
    ))
    if metrics["degenerate_triangles"]:
        # Report degenerates, but do not silently discard geometry. The BSP2
        # validator and native probe remain responsible for loadability.
        metrics["geometry_warning"] = "degenerate triangles are present"
    else:
        metrics["geometry_warning"] = None

    return {
        "source": source_name,
        "triangles": triangles,
        "materials": [
            {"name": name, "material_kind": kind}
            for name, kind in zip(material_ids, material_kinds)
        ],
        "metrics": metrics,
        "bsp2": bsp_summary,
    }


def _build_probe_rays(bounds_a, bounds_b, triangles_a=(), triangles_b=()):
    """Build deterministic volume rays plus rays through sampled source faces.

    The centroid rays ensure thin gun proxies and narrow collision pieces are
    exercised even when a regular bounds grid would pass between their faces.
    They are generated from both inputs, then shared unchanged by both meshes.
    """
    minimum = tuple(
        min(bounds_a[0][axis], bounds_b[0][axis]) for axis in range(3)
    )
    maximum = tuple(
        max(bounds_a[1][axis], bounds_b[1][axis]) for axis in range(3)
    )
    extents = tuple(maximum[axis] - minimum[axis] for axis in range(3))
    pad = max(max(extents), 1.0) * 0.10 + 0.01
    rays = []
    for axis in range(3):
        other = [value for value in range(3) if value != axis]
        for first_fraction in _RAY_FRACTIONS:
            for second_fraction in _RAY_FRACTIONS:
                start = [0.0, 0.0, 0.0]
                stop = [0.0, 0.0, 0.0]
                for coordinate, fraction in zip(
                    other, (first_fraction, second_fraction)
                ):
                    value = (
                        minimum[coordinate]
                        + extents[coordinate] * fraction
                    )
                    start[coordinate] = value
                    stop[coordinate] = value
                start[axis] = minimum[axis] - pad
                stop[axis] = maximum[axis] + pad
                rays.append((tuple(start), tuple(stop)))

    for mesh in (triangles_a, triangles_b):
        if not mesh:
            continue
        sample_count = min(96, len(mesh))
        selected = [
            mesh[(index * len(mesh)) // sample_count]
            for index in range(sample_count)
        ]
        for triangle in selected:
            p0, p1, p2 = triangle["points"]
            normal = _unit(_cross(_sub(p1, p0), _sub(p2, p0)))
            if _length(normal) <= _EPSILON:
                continue
            center = tuple(
                (p0[axis] + p1[axis] + p2[axis]) / 3.0
                for axis in range(3)
            )
            offset = _scale(normal, pad)
            start = _add(center, offset)
            stop = _sub(center, offset)
            rays.append((start, stop))
            rays.append((stop, start))
    return rays


def intersect_segment(start, stop, triangles):
    """Möller-Trumbore segment test; returns ordered BSP2-like hit records."""
    direction = _sub(stop, start)
    segment_length = _length(direction)
    if segment_length <= _EPSILON:
        return []
    hits = []
    epsilon = 1.0e-9
    for index, triangle in enumerate(triangles):
        p0, p1, p2 = triangle["points"]
        edge1 = _sub(p1, p0)
        edge2 = _sub(p2, p0)
        p_vector = _cross(direction, edge2)
        determinant = _dot(edge1, p_vector)
        if abs(determinant) <= epsilon:
            continue
        inverse = 1.0 / determinant
        t_vector = _sub(start, p0)
        u = _dot(t_vector, p_vector) * inverse
        if u < -epsilon or u > 1.0 + epsilon:
            continue
        q_vector = _cross(t_vector, edge1)
        v = _dot(direction, q_vector) * inverse
        if v < -epsilon or u + v > 1.0 + epsilon:
            continue
        fraction = _dot(edge2, q_vector) * inverse
        if fraction < -epsilon or fraction > 1.0 + epsilon:
            continue
        normal = _unit(_cross(edge1, edge2))
        hits.append({
            "triangle_index": index,
            "fraction": max(0.0, min(1.0, fraction)),
            "distance": max(0.0, min(1.0, fraction)) * segment_length,
            "normal": normal,
            "material_kind": triangle.get("material_kind"),
            "material_name": triangle.get("material_name"),
        })
    hits.sort(key=lambda hit: (
        hit["fraction"], hit["triangle_index"]
    ))
    return hits


def compare_collision_geometry(old_geometry, new_geometry):
    """Compare old/new collision meshes using identical local-space rays."""
    old_metrics = old_geometry["metrics"]
    new_metrics = new_geometry["metrics"]
    rays = _build_probe_rays(
        (old_metrics["bounds_min"], old_metrics["bounds_max"]),
        (new_metrics["bounds_min"], new_metrics["bounds_max"]),
        old_geometry["triangles"],
        new_geometry["triangles"],
    )
    old_triangles = old_geometry["triangles"]
    new_triangles = new_geometry["triangles"]
    old_material_kinds = {
        item["name"]: item["material_kind"]
        for item in old_geometry.get("materials", [])
    }
    new_material_kinds = {
        item["name"]: item["material_kind"]
        for item in new_geometry.get("materials", [])
    }
    material_kind_mapping_mismatches = [
        {
            "material": name,
            "old": old_material_kinds.get(name),
            "new": new_material_kinds.get(name),
        }
        for name in sorted(set(old_material_kinds) | set(new_material_kinds))
        if old_material_kinds.get(name) != new_material_kinds.get(name)
    ]

    old_hit_rays = 0
    new_hit_rays = 0
    hit_disagreements = 0
    distance_deltas = []
    normal_angles = []
    material_kind_disagreements = 0
    old_intersections = 0
    new_intersections = 0
    per_ray = []

    for ray_index, (start, stop) in enumerate(rays):
        old_hits = intersect_segment(start, stop, old_triangles)
        new_hits = intersect_segment(start, stop, new_triangles)
        old_intersections += len(old_hits)
        new_intersections += len(new_hits)
        if old_hits:
            old_hit_rays += 1
        if new_hits:
            new_hit_rays += 1
        if bool(old_hits) != bool(new_hits):
            hit_disagreements += 1
        old_nearest = old_hits[0] if old_hits else None
        new_nearest = new_hits[0] if new_hits else None
        if old_nearest and new_nearest:
            distance_deltas.append(
                abs(old_nearest["distance"] - new_nearest["distance"])
            )
            old_normal = old_nearest["normal"]
            new_normal = new_nearest["normal"]
            cosine = max(-1.0, min(1.0, _dot(old_normal, new_normal)))
            normal_angles.append(math.degrees(math.acos(cosine)))
            if (
                old_nearest["material_kind"]
                != new_nearest["material_kind"]
            ):
                material_kind_disagreements += 1
        per_ray.append({
            "index": ray_index,
            "old_hits": len(old_hits),
            "new_hits": len(new_hits),
            "old_nearest": old_nearest,
            "new_nearest": new_nearest,
        })

    if old_hit_rays == 0:
        raise ValueError(
            "%s: comparison rays found no hits in old geometry"
            % old_geometry["source"]
        )
    if new_hit_rays == 0:
        raise ValueError(
            "%s: comparison rays found no hits in converted geometry"
            % new_geometry["source"]
        )

    def delta_stats(values):
        if not values:
            return {"mean": None, "max": None}
        return {
            "mean": sum(values) / len(values),
            "max": max(values),
        }

    return {
        "ray_count": len(rays),
        "old_hit_rays": old_hit_rays,
        "new_hit_rays": new_hit_rays,
        "hit_disagreements": hit_disagreements,
        "old_intersections": old_intersections,
        "new_intersections": new_intersections,
        "nearest_distance_delta": delta_stats(distance_deltas),
        "nearest_normal_angle_degrees": delta_stats(normal_angles),
        "nearest_material_kind_disagreements": material_kind_disagreements,
        "material_kind_mapping_mismatches": material_kind_mapping_mismatches,
        "old_material_kind_mapping": old_material_kinds,
        "new_material_kind_mapping": new_material_kinds,
        "per_ray": per_ray,
    }


def format_geometry_comparison(old_geometry, new_geometry, comparison):
    old = old_geometry["metrics"]
    new = new_geometry["metrics"]
    distance = comparison["nearest_distance_delta"]
    angle = comparison["nearest_normal_angle_degrees"]
    return (
        "triangles=%d->%d area=%.3f->%.3f "
        "normal_away_from_bounds_center=%.1f%%->%.1f%% "
        "degenerate=%d->%d "
        "rays=%d old_hits=%d new_hits=%d hit_mismatch=%d "
        "distance_delta_mean=%s distance_delta_max=%s "
        "normal_angle_mean=%s material_kind_mismatch=%d "
        "material_map_mismatches=%d "
        "consistent_winding=%d->%d inconsistent_winding=%d->%d "
        "boundary_edges=%d->%d nonmanifold_edges=%d->%d"
        % (
            old["triangle_count"], new["triangle_count"],
            old["surface_area"], new["surface_area"],
            old["normal_away_from_bounds_center_ratio"] * 100.0,
            new["normal_away_from_bounds_center_ratio"] * 100.0,
            old["degenerate_triangles"], new["degenerate_triangles"],
            comparison["ray_count"], comparison["old_hit_rays"],
            comparison["new_hit_rays"], comparison["hit_disagreements"],
            "n/a" if distance["mean"] is None else "%.5f" % distance["mean"],
            "n/a" if distance["max"] is None else "%.5f" % distance["max"],
            "n/a" if angle["mean"] is None else "%.1fdeg" % angle["mean"],
            comparison["nearest_material_kind_disagreements"],
            len(comparison["material_kind_mapping_mismatches"]),
            old["consistent_winding_edges"], new["consistent_winding_edges"],
            old["inconsistent_winding_edges"], new["inconsistent_winding_edges"],
            old["boundary_edges"], new["boundary_edges"],
            old["non_manifold_edges"], new["non_manifold_edges"],
        )
    )
