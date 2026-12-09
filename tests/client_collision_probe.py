# -*- coding: utf-8 -*-
"""Run in the original World of Tanks 0.9.22 Python 2.7 client runtime."""
import os
import BigWorld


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
            checked.append(model_name)
            print("[COLLISION OK] %s bbox=%r" % (model_name, bounding_box))

    if not checked:
        raise RuntimeError("No collision .model files found under %s" % vehicle_resource_root)
    print("[COLLISION PROBE PASS] %d model(s)" % len(checked))
    return checked
