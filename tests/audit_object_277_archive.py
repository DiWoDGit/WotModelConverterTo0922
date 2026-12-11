#!/usr/bin/env python3
"""GitHub Actions audit for the real Object 277 source archive.

The test reads the vehicle asset archive and the matching XML/component fixtures
committed in xml_demo/new. It never opens or reads a battle boot trace and does
not compare the vehicle with another vehicle.
"""
from __future__ import annotations

import sys
import tempfile
import zipfile
from collections import Counter
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree as ET

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY_ROOT))
sys.path.insert(0, str(REPOSITORY_ROOT / "tests"))

import collision_geometry_analysis
from modules import model_converter
from modules import xml_converter


def _simple_values(root: ET.Element) -> dict[str, str]:
    values = {}
    hull = root.find("./hull")
    if hull is not None:
        weight = hull.findtext("weight")
        sensitivity = hull.findtext("./swinging/sensitivityToImpulse")
        if weight is not None:
            values["hull/weight"] = weight.strip()
        if sensitivity is not None:
            values["hull/swinging/sensitivityToImpulse"] = sensitivity.strip()
        armor = hull.find("armor")
        if armor is not None:
            for node in list(armor):
                if node.text and node.text.strip():
                    values[f"hull/armor/{node.tag}"] = node.text.strip()
    for chassis in root.findall("./chassis/*"):
        max_load = chassis.findtext("maxLoad")
        if max_load is not None:
            values[f"chassis/{chassis.tag}/maxLoad"] = max_load.strip()
    return values


def _component_weight_archive(root: Path, destination: Path) -> None:
    package_root = root / "tests" / "fixtures" / "xml_demo" / "new" / "scripts.pkg"
    vehicles_root = package_root / "scripts" / "item_defs" / "vehicles"
    with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED) as output:
        for component_file in vehicles_root.rglob("*.xml"):
            if component_file.parent.name.casefold() != "components":
                continue
            relative = component_file.relative_to(package_root)
            output.write(component_file, relative.as_posix())


def main(archive_path: Path) -> int:
    config_path = (
        REPOSITORY_ROOT / "tests" / "fixtures" / "xml_demo" / "new" / "scripts.pkg" / "scripts" /
        "item_defs" / "vehicles" / "ussr" / "R155_Object_277.xml"
    )
    if not config_path.is_file():
        raise FileNotFoundError(f"Object 277 source XML is missing: {config_path}")
    config_member = (
        "scripts.pkg/scripts/item_defs/vehicles/ussr/R155_Object_277.xml"
    )
    config_payload, representation = xml_converter.unpack_xml_with_namespace_recovery(
        config_path.read_bytes()
    )
    source_root = ET.fromstring(config_payload)
    source_hit_testers = [
        node for node in source_root.iter()
        if str(node.tag).rsplit("}", 1)[-1].casefold() == "hittester"
    ]
    source_ground_nodes = source_root.findall("./chassis/*/groundNodes/node")
    source_physics = _simple_values(source_root)
    source_track_debris = sum(
        1 for node in source_root.iter()
        if str(node.tag).rsplit("}", 1)[-1].casefold() == "trackdebris"
    )
    source_hull_colliders = sum(
        1 for node in source_root.iter()
        if str(node.tag).rsplit("}", 1)[-1].casefold() == "hullcollider"
    )

    with tempfile.TemporaryDirectory(prefix="object277-audit-") as temp_dir:
        temp_root = Path(temp_dir)
        component_archive = temp_root / "component-catalogs.zip"
        _component_weight_archive(REPOSITORY_ROOT, component_archive)
        component_weights = xml_converter.build_component_weight_index([component_archive])
        schema = xml_converter.load_embedded_legacy_schema()
        transformed = xml_converter.transform_vehicle_xml(
            config_payload,
            schema,
            config_member,
            component_weight_index=component_weights,
        )
        validation = xml_converter.validate_legacy_xml(
            transformed.xml_bytes, schema, config_member
        )
        if not validation.get("valid"):
            raise RuntimeError(f"Object 277 legacy XML validation failed: {validation}")
        converted_root = ET.fromstring(transformed.xml_bytes)
        converted_physics = _simple_values(converted_root)
        converted_hit_testers = [
            node for node in converted_root.iter()
            if str(node.tag).rsplit("}", 1)[-1].casefold() == "hittester"
        ]
        converted_ground_groups = converted_root.findall("./chassis/*/groundNodes/group")
        converted_ground_nodes = converted_root.findall("./chassis/*/groundNodes/node")
        represented_ground_nodes = sum(
            int(group.findtext("count") or "0")
            for group in converted_ground_groups
        )
        if (
            source_ground_nodes
            and (
                converted_ground_nodes
                or represented_ground_nodes != len(source_ground_nodes)
            )
        ):
            raise RuntimeError(
                "Object 277 ground-node contacts were not fully represented "
                f"in the legacy XML: source={len(source_ground_nodes)}, "
                f"groups={len(converted_ground_groups)}, "
                f"represented={represented_ground_nodes}, "
                f"remaining_nodes={len(converted_ground_nodes)}"
            )
        converted_track_debris = sum(
            1 for node in converted_root.iter()
            if str(node.tag).rsplit("}", 1)[-1].casefold() == "trackdebris"
        )
        converted_hull_colliders = sum(
            1 for node in converted_root.iter()
            if str(node.tag).rsplit("}", 1)[-1].casefold() == "hullcollider"
        )

        # Mass, armor and impulse sensitivity are legacy physics inputs. These
        # scalar values must not silently change during structural conversion.
        for key in ("hull/weight", "hull/swinging/sensitivityToImpulse"):
            if key in source_physics and converted_physics.get(key) != source_physics[key]:
                raise RuntimeError(
                    f"Legacy XML conversion changed {key}: "
                    f"{source_physics[key]!r} -> {converted_physics.get(key)!r}"
                )
        for key, value in source_physics.items():
            if key.startswith("hull/armor/") and converted_physics.get(key) != value:
                raise RuntimeError(
                    f"Legacy XML conversion changed {key}: "
                    f"{value!r} -> {converted_physics.get(key)!r}"
                )
        if len(converted_hit_testers) != len(source_hit_testers):
            raise RuntimeError(
                "Legacy XML conversion changed hitTester count: "
                f"{len(source_hit_testers)} -> {len(converted_hit_testers)}"
            )

        print(
            "OBJECT_277_XML_AUDIT "
            f"representation={representation} "
            f"hit_testers={len(source_hit_testers)}->{len(converted_hit_testers)} "
            f"groundNodes={len(source_ground_nodes)}->{len(converted_ground_groups)} groups/"
            f"{represented_ground_nodes} represented "
            f"trackDebris={source_track_debris}->{converted_track_debris} "
            f"hullCollider={source_hull_colliders}->{converted_hull_colliders}"
        )
        print(f"OBJECT_277_SOURCE_PHYSICS {source_physics}")
        print(f"OBJECT_277_LEGACY_PHYSICS {converted_physics}")
        print(
            "OBJECT_277_XML_REMOVALS "
            f"paths={transformed.stats.get('removed_paths', {})} "
            f"reasons={transformed.stats.get('removed_path_reasons', {})}"
        )

        list_path = (
            REPOSITORY_ROOT / "tests" / "fixtures" / "xml_demo" / "new" / "scripts.pkg" / "scripts" /
            "item_defs" / "vehicles" / "ussr" / "list.xml"
        )
        list_payload, _list_representation = xml_converter.unpack_xml_with_namespace_recovery(
            list_path.read_bytes()
        )
        source_list_root = ET.fromstring(list_payload)
        source_list_entry = next(
            (
                node for node in list(source_list_root)
                if str(node.tag).rsplit("}", 1)[-1].casefold() == "r155_object_277"
            ),
            None,
        )
        if source_list_entry is None:
            raise RuntimeError("Object 277 is missing from the new USSR list.xml")
        source_list_tags = (source_list_entry.findtext("tags") or "").split()
        wrapped_list = ET.Element("root")
        wrapped_list.append(ET.fromstring(ET.tostring(source_list_entry, encoding="utf-8")))
        list_source_path = "scripts.pkg/scripts/item_defs/vehicles/ussr/list.xml"
        converted_list = xml_converter.transform_vehicle_xml(
            ET.tostring(wrapped_list, encoding="utf-8", xml_declaration=True),
            schema,
            list_source_path,
        )
        list_validation = xml_converter.validate_legacy_xml(
            converted_list.xml_bytes, schema, list_source_path
        )
        if not list_validation.get("valid"):
            raise RuntimeError(f"Object 277 converted list entry is invalid: {list_validation}")
        converted_list_root = ET.fromstring(converted_list.xml_bytes)
        converted_list_entry = list(converted_list_root)[0]
        converted_list_tags = (converted_list_entry.findtext("tags") or "").split()
        list_scalar_fields = {
            child.tag: (child.text or "").strip()
            for child in list(converted_list_entry)
            if not list(child)
        }
        print(
            "OBJECT_277_LIST_AUDIT "
            f"source_tags={source_list_tags} "
            f"legacy_tags={converted_list_tags} "
            f"removed_tag_values={converted_list.stats.get('removed_tag_values', {})} "
            f"scalar_fields={list_scalar_fields}"
        )

        with zipfile.ZipFile(archive_path, "r") as archive:
            members = [
                name for name in archive.namelist()
                if not name.endswith("/")
            ]
            collision_members = sorted(
                name for name in members
                if "collision_client" in {
                    part.casefold() for part in PurePosixPath(name).parts
                }
            )
            havok_members = [
                name for name in collision_members
                if PurePosixPath(name).suffix.casefold() == ".havok"
            ]
            collision_suffixes = Counter(
                PurePosixPath(name).suffix.casefold()
                for name in collision_members
            )
            all_havok_members = [
                name for name in members
                if PurePosixPath(name).suffix.casefold() == ".havok"
            ]
            print(
                "OBJECT_277_ARCHIVE_COLLISION_MEMBERS "
                f"count={len(collision_members)} "
                f"suffixes={dict(collision_suffixes)} "
                f"members={collision_members}"
            )
            print(f"OBJECT_277_ARCHIVE_ALL_HAVOK {all_havok_members}")
            if not havok_members:
                print(
                    "OBJECT_277_HAVOK_AUDIT_SKIPPED "
                    "The committed asset ZIP does not contain collision_client "
                    "Havok source files; XML compatibility checks completed."
                )
                return 0

            parser = model_converter.load_havok_parser()
            canonical_root = PurePosixPath("vehicles", "russian", "R155_Object_277")
            output_vehicle = temp_root / "R155_Object_277"
            for member in havok_members:
                payload = archive.read(member)
                inventory = parser.extract_collision_shape_data_items(payload)
                collision_modules = [
                    module for module in inventory.get("modules", [])
                    if str(module.get("resource_name", "")).casefold() == "collision physics data"
                    and module.get("resource_type") == "hknpPhysicsSystemData"
                ]
                if not collision_modules:
                    raise RuntimeError(f"{member}: Collision Physics Data is missing")

                shape_types = Counter()
                body_rows = []
                for module in collision_modules:
                    for system in module.get("systems", []):
                        for body in system.get("bodies", []):
                            types = [shape.get("type") for shape in body.get("shape_graph", [])]
                            shape_types.update(types)
                            body_rows.append({
                                "name": body.get("name"),
                                "shape_types": types,
                            })
                print(
                    f"OBJECT_277_HAVOK_INVENTORY {member} "
                    f"bodies={len(body_rows)} shape_types={dict(shape_types)}"
                )
                print(f"OBJECT_277_HAVOK_BODIES {member} {body_rows}")

                path = PurePosixPath(member.replace("\\", "/"))
                parts = path.parts
                branch_index = next(
                    index for index, part in enumerate(parts)
                    if part.casefold() == "collision_client"
                )
                relative_havok = PurePosixPath(*parts[branch_index:])
                report = model_converter.generate_collision_resources(
                    payload,
                    member,
                    relative_havok,
                    output_vehicle,
                    canonical_root,
                )
                if len(report.get("generated", [])) != 3:
                    raise RuntimeError(f"{member}: collision builder did not emit all three resources")
                if not report.get("collision_model_validation", {}).get("bsp2", {}).get("triangles"):
                    raise RuntimeError(f"{member}: generated collision BSP2 has no triangles")

                print(
                    f"OBJECT_277_COLLISION_RESULT {member} "
                    f"triangles={report.get('triangles')} "
                    f"materials={report.get('material_ids')} "
                    f"material_properties={report.get('material_properties')} "
                    f"body_material_assignments={report.get('body_material_assignments')}"
                )
                visual_path = output_vehicle.joinpath(
                    *relative_havok.with_suffix(".visual_processed").parts
                )
                primitive_path = output_vehicle.joinpath(
                    *relative_havok.with_suffix(".primitives_processed").parts
                )
                geometry = collision_geometry_analysis.load_collision_geometry(
                    primitive_path.read_bytes(),
                    visual_path.read_bytes(),
                    member,
                )
                metrics = geometry["metrics"]
                metric_fields = (
                    "triangle_count",
                    "surface_area",
                    "bounds_min",
                    "bounds_max",
                    "normal_away_from_bounds_center_ratio",
                    "degenerate_triangles",
                    "consistent_winding_edges",
                    "inconsistent_winding_edges",
                    "boundary_edges",
                    "non_manifold_edges",
                    "non_manifold_edge_samples",
                )
                print(
                    f"OBJECT_277_GEOMETRY_METRICS {member} "
                    f"{ {key: metrics.get(key) for key in metric_fields} } "
                    f"material_triangles={metrics.get('material_name_triangle_counts')}"
                )

            collision_records, collision_errors = (
                model_converter.validate_collision_model_client_references(
                    transformed.xml_bytes,
                    output_vehicle,
                    canonical_root,
                    require_local=True,
                )
            )
            if collision_errors or len(collision_records) != len(converted_hit_testers):
                raise RuntimeError(
                    "Object 277 collisionModelClient references do not all resolve "
                    f"to generated collision resources: records={len(collision_records)}, "
                    f"hit_testers={len(converted_hit_testers)}, errors={collision_errors}"
                )
            print(
                "OBJECT_277_HIT_TESTER_COLLISION_CHAIN "
                f"hit_testers={len(converted_hit_testers)} "
                f"resolved={len(collision_records)} "
                f"resources={[record.get('model') for record in collision_records]}"
            )

    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: audit_object_277_archive.py R155_Object_277.zip")
    raise SystemExit(main(Path(sys.argv[1])))
