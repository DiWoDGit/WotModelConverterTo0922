# -*- coding: utf-8 -*-
"""Run in the original World of Tanks 0.9.22 Python 2.7 client runtime."""
import os
import BigWorld
import Math


def run_collision_probe(vehicle_resource_root=None):
    if vehicle_resource_root is None:
        res_mods_root = os.path.join(os.getcwd(), "res_mods", "0.9.22.0.1")
        vehicle_resource_root = os.path.join(res_mods_root, "vehicles")
    else:
        vehicle_resource_root = os.path.abspath(vehicle_resource_root)
        res_mods_root = os.path.dirname(vehicle_resource_root)

    if not os.path.isdir(vehicle_resource_root):
        raise RuntimeError("Vehicle res_mods directory not found: %s" % vehicle_resource_root)

    checked = []
    for current_root, _directories, filenames in os.walk(vehicle_resource_root):
        relative_directory = os.path.relpath(current_root, vehicle_resource_root)
        parts = relative_directory.replace("\\", "/").lower().split("/")
        if "collision" not in parts and "collision_client" not in parts:
            continue

        for filename in sorted(filenames):
            if not filename.lower().endswith(".model"):
                continue
            filesystem_path = os.path.join(current_root, filename)
            model_name = os.path.relpath(filesystem_path, res_mods_root).replace("\\", "/")
            collision_model = BigWorld.WGBspCollisionModel()
            if not collision_model.setModelName(model_name):
                raise RuntimeError("BigWorld rejected collision model: %s" % model_name)
            bounding_box = collision_model.getBoundingBox()
            if bounding_box is None:
                raise RuntimeError("BigWorld returned no bounding box: %s" % model_name)

            minimum, maximum, _radius = bounding_box
            center = (minimum + maximum) * 0.5
            segments = (
                (
                    Math.Vector3(minimum.x - 1.0, center.y, center.z),
                    Math.Vector3(maximum.x + 1.0, center.y, center.z),
                ),
                (
                    Math.Vector3(center.x, minimum.y - 1.0, center.z),
                    Math.Vector3(center.x, maximum.y + 1.0, center.z),
                ),
                (
                    Math.Vector3(center.x, center.y, minimum.z - 1.0),
                    Math.Vector3(center.x, center.y, maximum.z + 1.0),
                ),
            )
            hit_count = 0
            material_kinds = set()
            for start, end in segments:
                hits = collision_model.collideSegment(start, end)
                if hits is None:
                    continue
                if not isinstance(hits, list):
                    raise RuntimeError(
                        "BigWorld returned invalid collideSegment result: %s" % model_name
                    )
                for hit in hits:
                    if not isinstance(hit, tuple) or len(hit) != 4:
                        raise RuntimeError(
                            "BigWorld returned invalid collision hit record: %s" % model_name
                        )
                    material_kind = hit[3]
                    if not isinstance(material_kind, (int, long)) or not 0 <= material_kind <= 255:
                        raise RuntimeError(
                            "BigWorld returned invalid collision materialKind: %s" % model_name
                        )
                    material_kinds.add(material_kind)
                    hit_count += 1

            checked.append(model_name)
            print(
                "[COLLISION OK] %s bbox=%r hits=%d materialKinds=%r"
                % (model_name, bounding_box, hit_count, sorted(material_kinds))
            )

    if not checked:
        raise RuntimeError("No collision .model files found under %s" % vehicle_resource_root)
    print("[COLLISION PROBE PASS] %d model(s)" % len(checked))
    return checked
