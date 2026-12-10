import base64
import struct
import sys
import tempfile
import zipfile
import unittest
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from model_converter import (
    ConvexPiece,
    HavokTag0Graph,
    PrimitiveSection,
    decode_datasection,
    build_external_resource_index,
    external_references_from_datasections,
    extract_collision_material_properties,
    generate_collision_resources,
    make_collision_model,
    make_bsp2_v2,
    parse_primitive_file,
    select_legacy_collision_bodies,
    validate_collision_model_client_references,
    collect_collision_model_server_references,
    validate_collision_model_resource_chain,
    validate_model_payload,
    encode_datasection,
    find_primitive_source,
    write_primitive_file,
    load_groups_from_package_files,
    output_vehicle_resource_root,
    remove_hit_testers_without_source_collision,
    resource_link_relative,
    select_referenced_sections,
    validate_legacy_model_payload,
    validate_vehicle_resource_module_completeness,
    visual_geometry_refs,
    visual_primitive_blob_aliases,
)


class CollisionFixtureParser:
    def __init__(self, material_names, material_properties=None):
        self.material_names = material_names
        self.material_properties = material_properties or {
            name: {"collisionFlags": 0, "materialKind": index + 1}
            for index, name in enumerate(material_names)
        }

    def extract_convex_pieces(self, _payload):
        return [], {}

    def extract_collision_shape_data_items(self, _payload):
        data_items = [101 + index for index in range(len(self.material_names))]
        flags = [
            {
                "name": name,
                "collisionFlags": self.material_properties[name]["collisionFlags"],
                "normalMatKind": self.material_properties[name]["materialKind"],
            }
            for name in self.material_names
        ]
        bodies = [
            {
                "name": f"s_{name}",
                "shape_graph": [
                    {
                        "type": "hknpCompressedMeshShape",
                        "item": 22 + index,
                        "first_entry": {"data": {"item_ref": data_items[index]}},
                        "instances": [],
                    }
                ],
            }
            for index, name in enumerate(self.material_names)
        ]
        return {
            "collision_shape_data_items": data_items,
            "modules": [
                {"resource_type": "HKBodyFlagsData", "body_flags": flags},
                {
                    "resource_type": "hknpPhysicsSystemData",
                    "resource_name": "Collision Physics Data",
                    "systems": [{"bodies": bodies}],
                },
            ],
        }

    def extract_compressed_mesh_pieces(self, _payload, selected_data_items=None):
        pieces = []
        for index, name in enumerate(self.material_names):
            source_item = 101 + index
            if selected_data_items is not None and source_item not in selected_data_items:
                continue
            z = float(index)
            pieces.append(
                ConvexPiece(
                    vertices=[
                        (0.0, 0.0, z),
                        (1.0, 0.0, z),
                        (0.0, 1.0, z),
                    ],
                    triangles=[(0, 1, 2)],
                    source_item=source_item,
                )
            )
        return pieces, {
            "compressed_mesh_errors": [],
            "legacy_material_names": self.material_names,
            "compressed_mesh_data_objects": len(pieces),
            "compressed_mesh_sections": len(pieces),
            "compressed_mesh_custom_primitives": 0,
        }


class PackageVehicleRootDiscoveryTests(unittest.TestCase):
    def test_vehicle_zip_with_root_relative_members_is_scanned_under_its_archive_id(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            archive_path = Path(temp_dir) / "R144_K_91.zip"
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr("collision_client/Chassis.havok", b"havok")
                archive.writestr("collision_client/lod0/turret/Hull.havok", b"nested havok")
                archive.writestr("normal/lod0/Hull.model", b"model")
                archive.writestr("normal/lod0/Hull.visual_processed", b"visual")
                archive.writestr("normal/lod0/Hull.primitives_processed", b"primitives")
                archive.writestr("Object_120_Taran_hull_01_AM.dds", b"vehicle texture")
                archive.writestr("normal/lod0/turret/Chassis.model", b"nested model")
                archive.writestr("normal/lod0/turret/Chassis.visual_processed", b"nested visual")
                archive.writestr("normal/lod0/turret/Chassis.primitives_processed", b"nested primitives")
                archive.writestr("crash/lod1/turret/Chassis.model", b"crash model")
                archive.writestr("crash/lod1/turret/Chassis.visual_processed", b"crash visual")
                archive.writestr("crash/lod1/turret/Chassis.primitives_processed", b"crash primitives")
                archive.writestr("collision/lod0/hull/Hull.model", b"collision model")
                archive.writestr("collision/lod0/hull/Hull.visual_processed", b"collision visual")
                archive.writestr("collision/lod0/hull/Hull.primitives_processed", b"collision primitives")

            groups = load_groups_from_package_files([archive_path], {"R144_K_91"})

        self.assertEqual(len(groups), 1)
        group = next(iter(groups.values()))
        self.assertEqual(group["model_id"], "R144_K_91")
        self.assertEqual(
            group["raw_root"].as_posix(),
            "vehicles/russian/R144_K_91",
        )
        self.assertEqual(
            {resource[0].as_posix() for resource in group["resources"].values()},
            {
                "collision_client/Chassis.havok",
                "collision_client/lod0/turret/Hull.havok",
                "normal/lod0/Hull.model",
                "normal/lod0/Hull.visual_processed",
                "normal/lod0/Hull.primitives_processed",
                "Object_120_Taran_hull_01_AM.dds",
                "normal/lod0/turret/Chassis.model",
                "normal/lod0/turret/Chassis.visual_processed",
                "normal/lod0/turret/Chassis.primitives_processed",
                "crash/lod1/turret/Chassis.model",
                "crash/lod1/turret/Chassis.visual_processed",
                "crash/lod1/turret/Chassis.primitives_processed",
                "collision/lod0/hull/Hull.model",
                "collision/lod0/hull/Hull.visual_processed",
                "collision/lod0/hull/Hull.primitives_processed",
            },
        )

    def test_taran_archive_vehicle_texture_references_resolve_to_root_dds(self):
        archive_path = (
            Path(__file__).resolve().parents[1]
            / "model_examples"
            / "all_ussr_actual_new"
            / "R222_Object_120_Taran.zip"
        )
        self.assertTrue(archive_path.is_file(), "Taran source archive is missing")

        vehicle_id = "R222_Object_120_Taran"
        groups = load_groups_from_package_files([archive_path], {vehicle_id})
        self.assertEqual(len(groups), 1)
        group = next(iter(groups.values()))

        texture_refs = {
            reference
            for reference in external_references_from_datasections(group["resources"])
            if ("/" + vehicle_id + "/") in reference
        }
        self.assertTrue(texture_refs, "Taran visuals did not expose vehicle texture references")

        indexed = build_external_resource_index([archive_path])
        missing = sorted(
            reference for reference in texture_refs
            if reference.casefold() not in indexed
        )
        self.assertEqual(missing, [], "Taran visual textures are absent from the resource index")

        collected = {
            rel.as_posix().casefold()
            for rel, _payload, _source in group["resources"].values()
            if rel.suffix.casefold() == ".dds"
        }
        expected_root_textures = {
            PurePosixPath(reference).name.casefold()
            for reference in texture_refs
        }
        self.assertTrue(expected_root_textures.issubset(collected))

    def test_vehicle_zip_root_dds_is_indexed_by_its_visual_resource_path(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            archive_path = Path(temp_dir) / "R222_Object_120_Taran.zip"
            member = "Object_120_Taran_hull_01_AM.dds"
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr(member, b"vehicle texture")

            resource_index = build_external_resource_index([archive_path])

        resource_path = (
            "vehicles/russian/R222_Object_120_Taran/" + member
        ).casefold()
        self.assertIn(resource_path, resource_index)
        self.assertEqual(resource_index[resource_path], (archive_path, member))

    def test_shared_model_link_does_not_redirect_variant_output_directory(self):
        group = {
            "model_id": "R95_Object_907A",
            "raw_root": PurePosixPath("vehicles/russian/R95_Object_907A"),
        }
        self.assertEqual(
            output_vehicle_resource_root(group),
            PurePosixPath("vehicles/russian/R95_Object_907A"),
        )

    def test_hit_tester_without_own_havok_is_removed_but_external_link_is_preserved(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "vehicle.xml"
            config_path.write_text(
                "<root>"
                "<hull><hitTester><collisionModelClient>vehicles/russian/Test/collision_client/Hull.model</collisionModelClient></hitTester></hull>"
                "<chassis><hitTester><collisionModelClient>vehicles/russian/Test/collision_client/Chassis.model</collisionModelClient></hitTester></chassis>"
                "<turret><hitTester><collisionModelClient>vehicles/russian/Base/collision_client/Turret_01.model</collisionModelClient></hitTester></turret>"
                "</root>",
                encoding="utf-8",
            )
            group = {
                "resources": {
                    "hull": (PurePosixPath("collision_client/Hull.havok"), b"havok", "fixture"),
                }
            }
            report = {"warnings": [], "errors": []}
            removed = remove_hit_testers_without_source_collision(
                config_path, group, PurePosixPath("vehicles/russian/Test"), report
            )
            root = ET.fromstring(config_path.read_bytes())

        self.assertEqual(
            removed,
            ["vehicles/russian/Test/collision_client/Chassis.model"],
        )
        self.assertIsNotNone(root.find("hull/hitTester"))
        self.assertIsNone(root.find("chassis/hitTester"))
        self.assertIsNotNone(root.find("turret/hitTester"))
        self.assertEqual(len(report["warnings"]), 1)
        self.assertEqual(len(report["errors"]), 1)
        self.assertIn("hitTester set is incomplete", report["errors"][0]["error"])
        self.assertIn(
            "vehicles/russian/Test/collision_client/Chassis.model",
            report["errors"][0]["references"],
        )


    def test_non_vehicle_shared_zip_is_not_assigned_an_invented_vehicle_id(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            archive_path = Path(temp_dir) / "tracks.zip"
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr("track/track.model", b"track")
            groups = load_groups_from_package_files([archive_path], {"R144_K_91"})
        self.assertEqual(groups, {})


class PrimitiveSourcePathTests(unittest.TestCase):
    def test_resource_link_keeps_base64_looking_filename_literal(self):
        canonical_root = PurePosixPath("vehicles/russian/Test")
        resource = (
            "vehicles/russian/Test/collision_client/"
            "dmVydGljZXM=.model"
        )

        self.assertEqual(
            PurePosixPath("collision_client/dmVydGljZXM=.model"),
            resource_link_relative(resource, canonical_root),
        )

    @staticmethod
    def make_resource(path, marker, section_names=("vertices", "indices")):
        rel = PurePosixPath(path)
        payload = write_primitive_file([
            PrimitiveSection(name, f"{marker}:{name}".encode("ascii"))
            for name in section_names
        ])
        return rel.as_posix().casefold(), (rel, payload, "fixture")

    def test_selects_sibling_primitives_for_nested_normal_crash_and_collision_modules(self):
        visual_paths = [
            "normal/lod0/hull/Chassis.visual_processed",
            "normal/lod1/turret/Chassis.visual_processed",
            "crash/lod0/hull/Chassis.visual_processed",
            "crash/lod1/turret/Chassis.visual_processed",
            "collision/lod0/hull/Chassis.visual_processed",
            "collision_client/lod0/hull/Chassis.visual_processed",
            "collision_client/lod0/turret/Chassis.visual_processed",
        ]
        resources = {}
        for visual_path in visual_paths:
            primitive_path = PurePosixPath(visual_path).with_suffix(".primitives_processed")
            key, resource = self.make_resource(primitive_path.as_posix(), visual_path)
            resources[key] = resource

        # These decoys have the same stem and branch but belong to another
        # nested module or LOD. They must never be used for a sibling visual.
        for path, marker in (
            ("normal/lod0/turret/Chassis.primitives_processed", "wrong-normal-turret"),
            ("crash/lod0/hull/other/Chassis.primitives_processed", "wrong-crash-child"),
            ("collision_client/lod1/hull/Chassis.primitives_processed", "wrong-collision-lod"),
        ):
            key, resource = self.make_resource(path, marker)
            resources[key] = resource

        for visual_path in visual_paths:
            visual = PurePosixPath(visual_path)
            expected = visual.with_suffix(".primitives_processed")
            source, sections = find_primitive_source(resources, visual, {"vertices", "indices"})

            self.assertEqual(source, expected)
            self.assertIsNotNone(sections)
            self.assertEqual(sections[0].data, f"{visual_path}:vertices".encode("ascii"))

    def test_does_not_fall_back_to_another_nested_module_when_sibling_is_missing(self):
        visual = PurePosixPath("normal/lod0/turret/Chassis.visual_processed")
        decoy_path = PurePosixPath("normal/lod0/hull/Chassis.primitives_processed")
        key, resource = self.make_resource(decoy_path.as_posix(), "wrong-module")
        source, sections = find_primitive_source(
            {key: resource}, visual, {"vertices", "indices"}
        )

        self.assertIsNone(source)
        self.assertIsNone(sections)

    def test_does_not_fall_back_when_exact_sibling_lacks_a_required_section(self):
        visual = PurePosixPath("crash/lod2/turret/Chassis.visual_processed")
        exact_path = visual.with_suffix(".primitives_processed")
        decoy_path = PurePosixPath("crash/lod2/hull/Chassis.primitives_processed")
        exact_key, exact_resource = self.make_resource(
            exact_path.as_posix(), "incomplete", section_names=("vertices",)
        )
        decoy_key, decoy_resource = self.make_resource(
            decoy_path.as_posix(), "other-module"
        )

        source, sections = find_primitive_source(
            {exact_key: exact_resource, decoy_key: decoy_resource},
            visual,
            {"vertices", "indices"},
        )

        self.assertIsNone(source)
        self.assertIsNone(sections)


class NativeModelAndGeometryRegressionTests(unittest.TestCase):
    def test_native_nodefull_model_is_not_validated_as_a_collision_model(self):
        root = ET.Element("root")
        ET.SubElement(root, "nodefullVisual").text = (
            "vehicles/russian/Test/normal/lod0/Chassis"
        )
        payload = encode_datasection(root)

        parsed = validate_legacy_model_payload(payload)
        self.assertEqual(
            parsed.findtext("nodefullVisual"),
            "vehicles/russian/Test/normal/lod0/Chassis",
        )
        with self.assertRaisesRegex(ValueError, "collision model materialNames"):
            validate_model_payload(payload)

    def test_opaque_visual_blob_uses_only_its_exact_sibling_primitive(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            generated = generate_collision_resources(
                b"test-havok-payload",
                "fixture::vehicles/russian/Test/collision_client/Hull.havok",
                PurePosixPath("collision_client/Hull.havok"),
                Path(temp_dir),
                PurePosixPath("vehicles/russian/Test"),
                CollisionFixtureParser(["metal"]),
            )
            source_primitive = (
                Path(temp_dir) / "collision_client" / "Hull.primitives_processed"
            ).read_bytes()

            visual_root = ET.Element("root")
            geometry = ET.SubElement(ET.SubElement(visual_root, "renderSet"), "geometry")
            vertices = ET.SubElement(geometry, "vertices")
            vertices.set("_bw_type", "5")
            vertices.text = base64.b64encode(b"\x00\xff\xfe\x80").decode("ascii")
            primitive = ET.SubElement(geometry, "primitive")
            primitive.set("_bw_type", "5")
            primitive.text = base64.b64encode(b"\x01\xff\xfd\x81").decode("ascii")
            self.assertIsNone(visual_geometry_refs(visual_root, allow_opaque=True))

            visual_rel = PurePosixPath("normal/lod0/Hull.visual_processed")
            exact_rel = visual_rel.with_suffix(".primitives_processed")
            decoy_rel = PurePosixPath("normal/lod0/turret/Hull.primitives_processed")
            resources = {
                exact_rel.as_posix().casefold(): (exact_rel, source_primitive, "same module"),
                decoy_rel.as_posix().casefold(): (decoy_rel, b"wrong-module", "decoy"),
            }

            primitive_rel, sections = find_primitive_source(resources, visual_rel, None)
            self.assertEqual(primitive_rel, exact_rel)
            self.assertIsNotNone(sections)
            selected, errors = select_referenced_sections(sections, None)
            self.assertEqual(errors, [])
            self.assertEqual(
                {section.name.casefold() for section in selected},
                {"vertices", "indices"},
            )
            self.assertEqual(generated["generated"][-1], "collision_client/Hull.primitives_processed")

    def test_module_completeness_does_not_mix_same_stem_between_folders(self):
        source_resources = {}
        module_paths = []
        for parent in ("normal/lod0", "crash/lod0", "collision_client"):
            if parent == "collision_client":
                paths = [PurePosixPath(parent) / "Chassis.havok"]
            else:
                paths = [
                    PurePosixPath(parent) / ("Chassis" + suffix)
                    for suffix in (".model", ".visual_processed", ".primitives_processed")
                ]
            for rel in paths:
                source_resources[rel.as_posix().casefold()] = (rel, b"source", "fixture")
                if rel.suffix.casefold() != ".havok":
                    module_paths.append(rel)
                else:
                    module_paths.extend(
                        rel.with_suffix(suffix)
                        for suffix in (".model", ".visual_processed", ".primitives_processed")
                    )

        with tempfile.TemporaryDirectory() as temp_dir:
            output_root = Path(temp_dir)
            for rel in module_paths:
                destination = output_root.joinpath(*rel.parts)
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(b"fixture")
            summary, errors = validate_vehicle_resource_module_completeness(
                source_resources, output_root
            )
            self.assertEqual(errors, [])
            self.assertEqual(summary["source_modules"], 3)
            self.assertEqual(summary["source_native_modules"], 2)
            self.assertEqual(summary["source_collision_havok_modules"], 1)
            self.assertTrue(summary["complete"])

            (output_root / "crash" / "lod0" / "Chassis.model").unlink()
            summary, errors = validate_vehicle_resource_module_completeness(
                source_resources, output_root
            )
            self.assertFalse(summary["complete"])
            self.assertTrue(
                any("crash/lod0/Chassis" in error and ".model" in error for error in errors)
            )
            self.assertFalse(
                any("normal/lod0/Chassis" in error for error in errors)
            )


class CollisionInitializationTests(unittest.TestCase):
    def generate(self, output_dir, material_names):
        return generate_collision_resources(
            b"test-havok-payload",
            "fixture::vehicles/russian/Test/collision_client/Chassis.havok",
            PurePosixPath("collision_client/Chassis.havok"),
            output_dir,
            PurePosixPath("vehicles/russian/Test"),
            CollisionFixtureParser(material_names),
        )

    def test_collision_model_uses_legacy_material_and_bounds_fields(self):
        payload = make_collision_model(
            ((-1.0, -2.0, -3.0), (1.0, 2.0, 3.0)),
            PurePosixPath("vehicles/russian/Test"),
            PurePosixPath("collision_client/Hull"),
            ["metal"],
        )
        root = decode_datasection(payload, preserve_types=True)
        material_names = root.find("materialNames")
        self.assertIsNotNone(material_names)
        self.assertEqual(material_names.get("_bw_type"), "1")
        self.assertEqual(material_names.text or "", "")
        self.assertEqual(list(material_names), [])
        self.assertEqual(root.find("visibilityBox/min").get("_bw_type"), "1")
        self.assertEqual(root.find("visibilityBox/max").get("_bw_type"), "1")
        self.assertEqual(root.findtext("visibilityBox/min"), "-1 -2 -3")
        self.assertEqual(root.findtext("visibilityBox/max"), "1 2 3")
        validate_model_payload(payload)

        material_names.append(ET.Element("id"))
        malformed = encode_datasection(root)
        with self.assertRaisesRegex(ValueError, "materialNames must be an empty string leaf"):
            validate_model_payload(malformed)

    def test_collision_model_material_table_matches_bsp2_table_and_resource_tree(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir)
            report = self.generate(output_dir, ["metal", "armor_1"])

            model_path = output_dir / "collision_client" / "Chassis.model"
            visual_path = output_dir / "collision_client" / "Chassis.visual_processed"
            primitive_path = output_dir / "collision_client" / "Chassis.primitives_processed"

            self.assertTrue(model_path.is_file())
            self.assertTrue(visual_path.is_file())
            self.assertTrue(primitive_path.is_file())
            self.assertEqual(
                {p.relative_to(output_dir).as_posix() for p in output_dir.rglob("*") if p.is_file()},
                {
                    "collision_client/Chassis.model",
                    "collision_client/Chassis.visual_processed",
                    "collision_client/Chassis.primitives_processed",
                },
            )

            model = decode_datasection(model_path.read_bytes(), preserve_types=True)
            model_material_names = model.find("materialNames")
            self.assertIsNotNone(model_material_names)
            self.assertEqual(model_material_names.get("_bw_type"), "1")
            self.assertEqual(model_material_names.text or "", "")
            self.assertEqual(list(model_material_names), [])
            self.assertEqual(model.find("visibilityBox/min").get("_bw_type"), "1")
            self.assertEqual(model.find("visibilityBox/max").get("_bw_type"), "1")
            self.assertEqual(
                model.findtext("nodelessVisual"),
                "vehicles/russian/Test/collision_client/Chassis",
            )

            sections = {
                section.name: section.data
                for section in parse_primitive_file(primitive_path.read_bytes())
            }
            self.assertEqual(
                set(sections),
                {"indices", "vertices", "bsp2", "bsp2_materials"},
            )
            self.assertNotIn("dmVydGljZXM=", sections)
            bsp2 = sections["bsp2"]
            bsp2_header = struct.unpack_from("<7I", bsp2)
            self.assertEqual(bsp2_header[4], 2)
            triangle_materials_by_z = {}
            for triangle_index in range(bsp2_header[4]):
                triangle_offset = 60 + triangle_index * 40
                triangle = struct.unpack_from("<9fHH", bsp2, triangle_offset)
                triangle_z = triangle[2]
                triangle_materials_by_z[triangle_z] = triangle[9]
            # BSP2 stores a material table index; BigWorld's VisualLoader
            # later remaps it to the collisionFlags/materialKind in the
            # matching visual material.
            self.assertEqual(triangle_materials_by_z, {0.0: 0, 1.0: 1})

            bsp2_materials_xml = sections["bsp2_materials"]
            self.assertIn(b"\n", bsp2_materials_xml)
            self.assertTrue(
                bsp2_materials_xml.startswith(b"<temp_bsp_materials.xml>")
            )
            bsp2_materials = ET.fromstring(bsp2_materials_xml)
            self.assertEqual(bsp2_materials.tag, "temp_bsp_materials.xml")
            primitive_materials = [
                (node.text or "").strip()
                for node in bsp2_materials.findall("id")
            ]
            self.assertEqual(report["material_ids"], primitive_materials)
            self.assertEqual(len(report["generated"]), 3)

            indices_section = sections["indices"]
            index_count, group_count = struct.unpack_from("<II", indices_section, 64)
            self.assertEqual(index_count, 6)
            self.assertEqual(group_count, len(primitive_materials))
            self.assertEqual(struct.unpack_from("<6H", indices_section, 72), (0, 1, 2, 3, 4, 5))
            group_table = 72 + index_count * 2
            groups = [
                struct.unpack_from("<4I", indices_section, group_table + index * 16)
                for index in range(group_count)
            ]
            self.assertEqual(groups, [(0, 1, 0, 3), (3, 1, 3, 3)])

            visual = decode_datasection(visual_path.read_bytes())
            visual_groups = visual.findall("./renderSet/geometry/primitiveGroup")
            self.assertEqual([group.text for group in visual_groups], ["0", "1"])
            self.assertEqual(
                [group.findtext("material/identifier") for group in visual_groups],
                primitive_materials,
            )
            self.assertEqual(
                [group.findtext("material/materialKind") for group in visual_groups],
                ["1", "2"],
            )
            self.assertEqual(
                [group.findtext("material/collisionFlags") for group in visual_groups],
                ["0", "0"],
            )

    def test_generated_collision_chain_matches_model_hit_tester_resource_path(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            vehicle_root = Path(temp_dir)
            self.generate(vehicle_root, ["metal", "armor_1"])
            model_path = vehicle_root / "collision_client" / "Chassis.model"
            summary = validate_collision_model_resource_chain(
                model_path.read_bytes(),
                vehicle_root,
                PurePosixPath("vehicles/russian/Test"),
            )
            self.assertEqual(summary["visual"], "collision_client/Chassis.visual_processed")
            self.assertEqual(summary["primitives"], "collision_client/Chassis.primitives_processed")
            self.assertEqual(summary["bsp2"]["triangles"], 2)
            self.assertGreaterEqual(summary["bsp2"]["nodes"], 1)
            self.assertEqual(summary["materials"], ["metal", "armor_1"])

    def test_identical_havok_inputs_produce_byte_identical_collision_resources(self):
        with tempfile.TemporaryDirectory() as first_dir, tempfile.TemporaryDirectory() as second_dir:
            first_report = self.generate(Path(first_dir), ["metal", "armor_1"])
            second_report = self.generate(Path(second_dir), ["metal", "armor_1"])

            def resource_bytes(root):
                return {
                    path.relative_to(root).as_posix(): path.read_bytes()
                    for path in root.rglob("*")
                    if path.is_file()
                }

            self.assertEqual(resource_bytes(Path(first_dir)), resource_bytes(Path(second_dir)))
            self.assertEqual(first_report["generated"], second_report["generated"])
            self.assertEqual(first_report["material_ids"], second_report["material_ids"])
            self.assertEqual(first_report["bsp2_v2"], second_report["bsp2_v2"])

    def test_collision_chain_rejects_double_base64_vertex_blob(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            vehicle_root = Path(temp_dir)
            self.generate(vehicle_root, ["metal", "armor_1"])
            visual_path = vehicle_root / "collision_client" / "Chassis.visual_processed"
            visual = decode_datasection(visual_path.read_bytes(), preserve_types=True)
            vertices = visual.find("./renderSet/geometry/vertices")
            self.assertIsNotNone(vertices)
            # This is the old broken value: Base64("vertices"), which then
            # makes the client request the nonexistent dmVydGljZXM= resource.
            vertices.text = base64.b64encode(b"vertices").decode("ascii")
            visual_path.write_bytes(encode_datasection(visual))
            model_path = vehicle_root / "collision_client" / "Chassis.model"
            with self.assertRaisesRegex(
                ValueError, "missing type-5 BLOB lookup alias: dmVydGljZXM="
            ):
                validate_collision_model_resource_chain(
                    model_path.read_bytes(),
                    vehicle_root,
                    PurePosixPath("vehicles/russian/Test"),
                )


    def test_server_collision_reference_is_preserved_without_server_mesh_and_client_chain_is_validated(self):
        server_ref = "vehicles/russian/Test/collision/Hull.model"
        client_ref = "vehicles/russian/Test/collision_client/Chassis.model"
        config = (
            b"<root><hull><hitTester>"
            b"<collisionModelServer>" + server_ref.encode("ascii") +
            b"</collisionModelServer>"
            b"<collisionModelClient>" + client_ref.encode("ascii") +
            b"</collisionModelClient>"
            b"</hitTester></hull></root>"
        )

        with tempfile.TemporaryDirectory() as temp_dir:
            vehicle_root = Path(temp_dir)
            self.generate(vehicle_root, ["metal", "armor_1"])
            server_records = collect_collision_model_server_references(config)
            client_records, errors = validate_collision_model_client_references(
                config,
                vehicle_root,
                PurePosixPath("vehicles/russian/Test"),
                require_local=True,
            )

            self.assertFalse(
                (vehicle_root / "collision" / "Hull.model").exists()
            )

        self.assertEqual(errors, [])
        self.assertEqual(client_records[0]["status"], "ok")
        self.assertEqual(
            server_records,
            [{
                "hit_tester": 1,
                "resource": server_ref,
                "status": "preserved_server_reference_not_generated_by_client_converter",
                "paired_client_resources": [client_ref],
            }],
        )


    def test_collision_model_client_validation_rejects_tester_without_client_reference(self):
        config = (
            b"<root>"
            b"<hull><hitTester><collisionModelClient>vehicles/russian/Test/collision_client/Chassis.model</collisionModelClient></hitTester></hull>"
            b"<turret><hitTester /></turret>"
            b"</root>"
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            vehicle_root = Path(temp_dir)
            self.generate(vehicle_root, ["metal", "armor_1"])
            records, errors = validate_collision_model_client_references(
                config,
                vehicle_root,
                PurePosixPath("vehicles/russian/Test"),
                require_local=True,
            )
        self.assertEqual(records[0]["status"], "ok")
        self.assertTrue(
            any("hitTester[2] has no collisionModelClient reference" in item for item in errors),
            errors,
        )

    def test_collision_model_client_reference_fails_when_model_is_missing(self):
        config = b"""<root><hull><hitTester><collisionModelClient>vehicles/russian/Test/collision_client/Chassis.model</collisionModelClient></hitTester></hull></root>"""
        with tempfile.TemporaryDirectory() as temp_dir:
            records, errors = validate_collision_model_client_references(
                config,
                Path(temp_dir),
                PurePosixPath("vehicles/russian/Test"),
            )
        self.assertEqual(records[0]["status"], "missing")
        self.assertTrue(any("collisionModelClient model is missing" in item for item in errors))

    def test_collision_model_client_reference_accepts_a_complete_generated_chain(self):
        config = b"""<root><hull><hitTester><collisionModelClient>vehicles/russian/Test/collision_client/Chassis.model</collisionModelClient></hitTester></hull></root>"""
        with tempfile.TemporaryDirectory() as temp_dir:
            vehicle_root = Path(temp_dir)
            self.generate(vehicle_root, ["metal", "armor_1"])
            records, errors = validate_collision_model_client_references(
                config,
                vehicle_root,
                PurePosixPath("vehicles/russian/Test"),
            )
        self.assertEqual(errors, [])
        self.assertEqual(records[0]["status"], "ok")

    def test_collision_chain_rejects_bsp2_material_index_outside_table(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            vehicle_root = Path(temp_dir)
            self.generate(vehicle_root, ["metal", "armor_1"])
            primitive_path = vehicle_root / "collision_client" / "Chassis.primitives_processed"
            sections = parse_primitive_file(primitive_path.read_bytes())
            for section in sections:
                if section.name.casefold() == "bsp2":
                    payload = bytearray(section.data)
                    struct.pack_into("<H", payload, 96, 7)
                    section.data = bytes(payload)
            from model_converter import write_primitive_file
            primitive_path.write_bytes(write_primitive_file(sections))
            model_path = vehicle_root / "collision_client" / "Chassis.model"
            with self.assertRaisesRegex(ValueError, "references material 7"):
                validate_collision_model_resource_chain(
                    model_path.read_bytes(),
                    vehicle_root,
                    PurePosixPath("vehicles/russian/Test"),
                )

    def test_collision_visual_matches_legacy_0922_data_section_types(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir)
            self.generate(output_dir, ["leftTrack", "gun", "armor_1"])

            visual_path = output_dir / "collision_client" / "Chassis.visual_processed"
            visual = decode_datasection(visual_path.read_bytes(), preserve_types=True)

            vertices = visual.find("./renderSet/geometry/vertices")
            self.assertIsNotNone(vertices)
            self.assertEqual(vertices.get("_bw_type"), "5")
            self.assertEqual(vertices.text, "vertices")
            self.assertEqual(
                base64.b64decode(vertices.text, validate=True),
                bytes((0xBD, 0xEA, 0xED, 0x89, 0xC7, 0xAC)),
            )
            self.assertEqual(
                visual_geometry_refs(visual, allow_opaque=True),
                {"vertices", "indices"},
            )
            self.assertEqual(visual_primitive_blob_aliases(visual), [])

            world_space = visual.find("./renderSet/treatAsWorldSpaceObject")
            self.assertIsNotNone(world_space)
            self.assertEqual(world_space.get("_bw_type"), "4")
            self.assertEqual(world_space.text, "0")

            groups = visual.findall("./renderSet/geometry/primitiveGroup")
            self.assertEqual([group.findtext("material/identifier") for group in groups],
                             ["leftTrack", "gun", "armor_1"])
            for group, material_id in zip(groups, ("leftTrack", "gun", "armor_1")):
                properties = group.findall("./material/property")
                double_sided = [
                    prop for prop in properties if (prop.text or "").strip() == "doubleSided"
                ]
                if material_id in {"leftTrack", "gun"}:
                    self.assertEqual(double_sided, [])
                else:
                    self.assertEqual(len(double_sided), 1)
                    flag = double_sided[0].find("Bool")
                    self.assertIsNotNone(flag)
                    self.assertEqual(flag.get("_bw_type"), "4")
                    self.assertEqual(flag.text, "1")

    def test_bsp2_root_leaf_uses_the_legacy_client_record_layout(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir)
            self.generate(output_dir, ["metal", "armor_1"])
            primitive_path = output_dir / "collision_client" / "Chassis.primitives_processed"
            sections = {
                section.name: section.data
                for section in parse_primitive_file(primitive_path.read_bytes())
            }
            bsp2 = sections["bsp2"]
            header = struct.unpack_from("<7I", bsp2)
            self.assertEqual(header, (0x02505342, 16, 40, 40, 2, 1, 0))

            node = struct.unpack_from("<II4fIIII", bsp2, 60 + 2 * 40)
            self.assertEqual(node[:2], (0xFFFFFFFF, 0xFFFFFFFF))
            self.assertEqual(node[6:10], (0, 2, 0xFFFFFFFF, 0))
            self.assertEqual(
                [struct.unpack_from("<H", bsp2, 60 + index * 40 + 36)[0] for index in range(2)],
                [0, 1],
            )
            self.assertEqual(
                [struct.unpack_from("<H", bsp2, 60 + index * 40 + 38)[0] for index in range(2)],
                [0, 0],
            )

    def test_bsp2_builds_native_shared_triangle_tree_and_keeps_material_ids(self):
        triangles = []
        expected_materials = {}

        def add_horizontal_face(x, z, material):
            triangles.append((
                (float(x), 0.0, float(z)),
                (float(x) + 1.0, 0.0, float(z)),
                (float(x), 1.0, float(z)),
            ))
            expected_materials[float(x)] = material

        # The candidate sampler for the root node omits position 2. Put the
        # straddling face there so every sampled split candidate is one of
        # these horizontal faces, and the straddler must be shared by both
        # child nodes.
        add_horizontal_face(0, -2.0, 0)
        add_horizontal_face(10, -2.0, 1)
        triangles.append((
            (1000.0, 0.0, -10.0),
            (1000.0, 100.0, 10.0),
            (1100.0, 0.0, 10.0),
        ))
        expected_materials[1000.0] = 2

        for index in range(2, 7):
            add_horizontal_face(index * 10, -2.0, index % 3)
        for index in range(8):
            add_horizontal_face(100 + index * 10, 2.0, (index + 1) % 3)

        material_indices = [
            expected_materials[triangle[0][0]]
            for triangle in triangles
        ]
        points = [point for triangle in triangles for point in triangle]
        bounds = (
            tuple(min(point[axis] for point in points) for axis in range(3)),
            tuple(max(point[axis] for point in points) for axis in range(3)),
        )
        bsp2 = make_bsp2_v2(triangles, bounds, material_indices)
        header = struct.unpack_from("<7I", bsp2)
        self.assertEqual(header[:5], (0x02505342, 16, 40, 40, len(triangles)))
        self.assertGreater(header[5], 1)
        self.assertGreater(header[6], 0)

        shared_start = 60 + header[4] * 40
        shared_triangles = list(
            struct.unpack_from("<" + "I" * header[6], bsp2, shared_start)
        )
        self.assertTrue(shared_triangles)
        self.assertTrue(all(index < header[4] for index in shared_triangles))

        # The straddling triangle at source position 2 must be shared, and
        # its serialized material must remain attached to its geometry.
        serialized_straddler = next(
            index for index in range(header[4])
            if struct.unpack_from("<f", bsp2, 60 + index * 40)[0] == 1000.0
        )
        self.assertIn(serialized_straddler, shared_triangles)

        node_start = shared_start + header[6] * 4
        nodes = [
            struct.unpack_from("<II4fIIII", bsp2, node_start + index * 40)
            for index in range(header[5])
        ]
        self.assertTrue(any(node[0] != 0xFFFFFFFF or node[1] != 0xFFFFFFFF for node in nodes))

        direct_ranges = sorted(
            (node[6], node[6] + node[7])
            for node in nodes if node[7]
        )
        cursor = 0
        for start, end in direct_ranges:
            self.assertEqual(start, cursor)
            cursor = end
        self.assertEqual(cursor, len(triangles))

        shared_ranges = sorted(
            (node[8], node[8] + node[9])
            for node in nodes if node[9]
        )
        cursor = 0
        for start, end in shared_ranges:
            self.assertEqual(start, cursor)
            cursor = end
        self.assertEqual(cursor, len(shared_triangles))

        root = nodes[0]
        self.assertGreater(root[7], 0)
        plane = root[2:6]
        root_triangles = range(root[6], root[6] + root[7])
        has_plane_triangle = False
        for triangle_index in root_triangles:
            values = struct.unpack_from("<9f", bsp2, 60 + triangle_index * 40)
            vertices = (values[0:3], values[3:6], values[6:9])
            distances = [
                sum(plane[axis] * point[axis] for axis in range(3)) - plane[3]
                for point in vertices
            ]
            if max(abs(distance) for distance in distances) <= 1e-3:
                has_plane_triangle = True
                break
        self.assertTrue(has_plane_triangle)

        output_materials = {}
        for index in range(header[4]):
            offset = 60 + index * 40
            first_x = struct.unpack_from("<f", bsp2, offset)[0]
            material_index = struct.unpack_from("<H", bsp2, offset + 36)[0]
            output_materials[first_x] = material_index
        self.assertEqual(output_materials, expected_materials)

    def test_havok_body_flags_are_written_to_visual_collision_materials(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir)
            report = generate_collision_resources(
                b"test-havok-payload",
                "fixture::vehicles/russian/Test/collision_client/Chassis.havok",
                PurePosixPath("collision_client/Chassis.havok"),
                output_dir,
                PurePosixPath("vehicles/russian/Test"),
                CollisionFixtureParser(
                ["metal"], {"metal": {"collisionFlags": 5, "materialKind": 17}}
            ),
            )
            visual_path = output_dir / "collision_client" / "Chassis.visual_processed"
            visual = decode_datasection(visual_path.read_bytes())
            material = visual.find("./renderSet/geometry/primitiveGroup/material")
            self.assertIsNotNone(material)
            self.assertEqual(material.findtext("collisionFlags"), "5")
            self.assertEqual(material.findtext("materialKind"), "17")
            self.assertEqual(
                report["material_properties"],
                {"metal": {"collisionFlags": 5, "materialKind": 17}},
            )
            self.assertEqual(
                report["material_flags_source"],
                "HKBodyFlagsData.collisionFlags/normalMatKind",
            )

    def test_collision_generation_rejects_missing_havok_material_names(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            with self.assertRaisesRegex(ValueError, "material-name table is empty"):
                self.generate(Path(temp_dir), [])
            self.assertEqual(list(Path(temp_dir).rglob("*")), [])


class CollisionMaterialMappingTests(unittest.TestCase):
    def test_maps_havok_collision_flags_and_normal_material_kind(self):
        graph = {
            "modules": [
                {
                    "resource_type": "HKBodyFlagsData",
                    "body_flags": [
                        {"name": "leftTrack", "collisionFlags": 0, "normalMatKind": 23},
                        {"name": "rightTrack", "collisionFlags": 4, "normalMatKind": 24},
                    ],
                }
            ]
        }
        self.assertEqual(
            extract_collision_material_properties(graph, ["rightTrack", "leftTrack"]),
            {
                "rightTrack": {"collisionFlags": 4, "materialKind": 24},
                "leftTrack": {"collisionFlags": 0, "materialKind": 23},
            },
        )

    def test_rejects_missing_havok_material_flags(self):
        graph = {
            "modules": [
                {"resource_type": "HKBodyFlagsData", "body_flags": []}
            ]
        }
        with self.assertRaisesRegex(ValueError, "Missing HKBodyFlagsData"):
            extract_collision_material_properties(graph, ["metal"])

    def test_rejects_material_flags_outside_legacy_byte_range(self):
        graph = {
            "modules": [
                {
                    "resource_type": "HKBodyFlagsData",
                    "body_flags": [
                        {"name": "metal", "collisionFlags": 0, "normalMatKind": 256}
                    ],
                }
            ]
        }
        with self.assertRaisesRegex(ValueError, "outside uint8 range"):
            extract_collision_material_properties(graph, ["metal"])


class CollisionBodySelectionTests(unittest.TestCase):
    def candidate(self, resource, body, material_name, triangles):
        return {
            "key": f"{resource}/{body}",
            "resource": resource,
            "body": body,
            "material_name": material_name,
            "triangles": triangles,
        }

    def test_selects_simpler_gun_proxy_when_bounds_match(self):
        triangle = ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0))
        primary = self.candidate("Collision Physics Data", "s_gun", "gun", [triangle] * 900)
        proxy = self.candidate("Physics Physics Data", "s_gun", "gun", [triangle] * 200)

        selected = select_legacy_collision_bodies([primary, proxy], ["gun"])

        self.assertEqual(len(selected), 1)
        self.assertIs(selected[0]["candidate"], proxy)

    def test_rejects_simpler_gun_proxy_when_bounds_do_not_match(self):
        primary_triangle = ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0))
        shifted_triangle = ((1.0, 0.0, 0.0), (2.0, 0.0, 0.0), (1.0, 1.0, 0.0))
        primary = self.candidate(
            "Collision Physics Data", "s_gun", "gun", [primary_triangle] * 900
        )
        proxy = self.candidate(
            "Physics Physics Data", "s_gun", "gun", [shifted_triangle] * 100
        )

        selected = select_legacy_collision_bodies([primary, proxy], ["gun"])

        self.assertIs(selected[0]["candidate"], primary)



class CollisionGraphTraversalTests(unittest.TestCase):
    class FakeGraph:
        ref = staticmethod(HavokTag0Graph.ref)

        def __init__(self, children):
            self.items = [{"index": 1, "type": "hkRootLevelContainer"}]
            self.children = children

        def read(self, item_index):
            fixed = {
                1: [{"namedVariants": {"item_ref": 2}}],
                2: [{"variant": {"item_ref": 3}}],
                3: [{"resourceHandles": {"item_ref": 4}}],
                4: [{"item_ref": 5}],
                5: [{"name": {"item_ref": 6}, "variant": {"item_ref": 7}}],
                7: [{"bodyCinfos": {"item_ref": 8}}],
                8: [{"name": {"item_ref": 9}, "shape": {"item_ref": 10}}],
            }
            if item_index in fixed:
                return fixed[item_index]
            if item_index in self.children:
                return [{"instances": {"elements": {"item_ref": 1000 + item_index}}}]
            if item_index >= 1010:
                shape_index = item_index - 1000
                child = self.children[shape_index]
                return [{"shape": {"item_ref": child}}]
            raise KeyError(item_index)

        def item(self, item_index):
            return {"type": "hknpCompoundShape"}

        def type_name(self, item_index):
            return "hknpPhysicsSystemData" if item_index == 7 else "hknpCompoundShape"

        def string(self, item_index):
            return {
                6: "Collision Physics Data",
                9: "test_body",
            }[item_index]

        collision_inventory = HavokTag0Graph.collision_inventory

    def test_rejects_cyclic_compound_shape_graph_instead_of_skipping_it(self):
        graph = self.FakeGraph({10: 10})
        with self.assertRaisesRegex(ValueError, "cycle at ITEM 10"):
            graph.collision_inventory()

    def test_rejects_excessively_deep_compound_shape_graph(self):
        graph = self.FakeGraph({
            item: item + 1 for item in range(10, 60)
        })
        with self.assertRaisesRegex(ValueError, "maximum depth of 49 at ITEM 59"):
            graph.collision_inventory()


if __name__ == "__main__":
    unittest.main()
