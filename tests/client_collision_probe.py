# -*- coding: utf-8 -*-
"""Run inside the original World of Tanks 0.9.22 Python 2.7 client runtime.

The probe deliberately loads collision_client resources only. A model that
loads but returns no segment intersections is a failure, not a successful load.
"""
import math
import os

import BigWorld
import Math


def _finite(value):
    return not (math.isnan(value) or math.isinf(value))


def _collision_segments(minimum, maximum):
    """Build 75 deterministic local rays through the complete model bounds."""
    low = (minimum.x, minimum.y, minimum.z)
    high = (maximum.x, maximum.y, maximum.z)
    extents = tuple(max(0.0, high[i] - low[i]) for i in range(3))
    pad = max(1.0, max(extents)) * 0.05 + 0.01
    fractions = (0.12, 0.30, 0.50, 0.70, 0.88)
    segments = []

    for axis in range(3):
        other = [index for index in range(3) if index != axis]
        for first in fractions:
            for second in fractions:
                start = [0.0, 0.0, 0.0]
                stop = [0.0, 0.0, 0.0]
                for index, fraction in zip(other, (first, second)):
                    coordinate = low[index] + extents[index] * fraction
                    start[index] = coordinate
                    stop[index] = coordinate
                start[axis] = low[axis] - pad
                stop[axis] = high[axis] + pad
                segments.append((
                    Math.Vector3(start[0], start[1], start[2]),
                    Math.Vector3(stop[0], stop[1], stop[2]),
                ))
    return segments


def _validate_hit(model_name, hit):
    if not isinstance(hit, tuple) or len(hit) != 4:
        raise RuntimeError(
            "BigWorld returned invalid collision hit record: %s" % model_name
        )

    try:
        distance = float(hit[0])
        normal = hit[1]
        normal_values = (float(normal.x), float(normal.y), float(normal.z))
        angle_cos = float(hit[2])
        material_kind = hit[3]
    except Exception as error:
        raise RuntimeError(
            "BigWorld returned malformed collision hit: %s (%s)"
            % (model_name, error)
        )

    if not _finite(distance) or distance < 0.0:
        raise RuntimeError(
            "BigWorld returned invalid collision distance: %s" % model_name
        )
    if not all(_finite(value) for value in normal_values):
        raise RuntimeError(
            "BigWorld returned a non-finite collision normal: %s" % model_name
        )
    normal_length = math.sqrt(sum(value * value for value in normal_values))
    if normal_length <= 1.0e-6 or abs(normal_length - 1.0) > 0.05:
        raise RuntimeError(
            "BigWorld returned a non-unit collision normal: %s length=%r"
            % (model_name, normal_length)
        )
    if not _finite(angle_cos) or angle_cos < -1.001 or angle_cos > 1.001:
        raise RuntimeError(
            "BigWorld returned invalid collision angle cosine: %s" % model_name
        )
    if not isinstance(material_kind, (int, long)) or not 0 <= material_kind <= 255:
        raise RuntimeError(
            "BigWorld returned invalid collision materialKind: %s" % model_name
        )
    return material_kind


def run_collision_probe(vehicle_resource_root=None):
    if vehicle_resource_root is None:
        res_mods_root = os.path.join(os.getcwd(), "res_mods", "0.9.22.0.1")
        vehicle_resource_root = os.path.join(res_mods_root, "vehicles")
    else:
        vehicle_resource_root = os.path.abspath(vehicle_resource_root)
        res_mods_root = os.path.dirname(vehicle_resource_root)

    if not os.path.isdir(vehicle_resource_root):
        raise RuntimeError(
            "Vehicle res_mods directory not found: %s" % vehicle_resource_root
        )

    checked = []
    for current_root, _directories, filenames in os.walk(vehicle_resource_root):
        relative_directory = os.path.relpath(current_root, vehicle_resource_root)
        parts = relative_directory.replace("\\", "/").lower().split("/")
        if "collision_client" not in parts:
            continue

        for filename in sorted(filenames):
            if not filename.lower().endswith(".model"):
                continue
            filesystem_path = os.path.join(current_root, filename)
            model_name = os.path.relpath(
                filesystem_path, res_mods_root
            ).replace("\\", "/")
            collision_model = BigWorld.WGBspCollisionModel()
            if not collision_model.setModelName(model_name):
                raise RuntimeError(
                    "BigWorld rejected collision_client model: %s" % model_name
                )

            bounding_box = collision_model.getBoundingBox()
            if bounding_box is None:
                raise RuntimeError(
                    "BigWorld returned no bounding box: %s" % model_name
                )
            minimum, maximum, _radius = bounding_box
            segments = _collision_segments(minimum, maximum)
            hit_count = 0
            empty_rays = 0
            material_kinds = set()
            for start, end in segments:
                hits = collision_model.collideSegment(start, end)
                if hits is None:
                    empty_rays += 1
                    continue
                if not isinstance(hits, list):
                    raise RuntimeError(
                        "BigWorld returned invalid collideSegment result: %s"
                        % model_name
                    )
                if not hits:
                    empty_rays += 1
                    continue
                for hit in hits:
                    material_kind = _validate_hit(model_name, hit)
                    material_kinds.add(material_kind)
                    hit_count += 1

            if hit_count == 0:
                raise RuntimeError(
                    "BigWorld loaded %s but all %d collision rays missed"
                    % (model_name, len(segments))
                )

            checked.append(model_name)
            print(
                "[COLLISION_CLIENT HIT TEST OK] %s bbox=%r rays=%d "
                "emptyRays=%d hits=%d materialKinds=%r"
                % (
                    model_name, bounding_box, len(segments), empty_rays,
                    hit_count, sorted(material_kinds),
                )
            )

    if not checked:
        raise RuntimeError(
            "No collision_client .model files found under %s"
            % vehicle_resource_root
        )
    print(
        "[COLLISION_CLIENT HIT TEST PASS] %d model(s)" % len(checked)
    )
    return checked
