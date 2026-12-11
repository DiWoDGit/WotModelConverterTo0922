# -*- coding: utf-8 -*-
"""Focused regression tests for the standalone SPECIAL vehicle converter."""

from __future__ import annotations

import json
import logging
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
from unittest.mock import patch
from pathlib import Path, PurePosixPath

import special_converter as converter


class DataSectionTests(unittest.TestCase):
    def test_typed_datasection_round_trip(self):
        root = ET.Element("root")
        ET.SubElement(root, "text").text = "vehicle"
        integer = ET.SubElement(root, "integer")
        integer.text = "42"
        integer.set("_bw_type", "2")
        floats = ET.SubElement(root, "floats")
        floats.text = "1.25 -2.5"
        floats.set("_bw_type", "3")
        boolean = ET.SubElement(root, "boolean")
        boolean.text = "1"
        boolean.set("_bw_type", "4")
        blob = ET.SubElement(root, "blob")
        blob.text = converter.encode_blob(b"\x00\xffspecial")
        blob.set("_bw_type", "5")
        group = ET.SubElement(root, "group")
        ET.SubElement(group, "child").text = "nested"

        packed = converter.encode_datasection(root)
        decoded = converter.decode_datasection(packed, preserve_types=True)
        self.assertEqual(converter._tree_signature(root), converter._tree_signature(decoded))

    def test_primitive_section_round_trip(self):
        sections = [
            ("mesh.vertices", b"vertex-data", b"\x11" * 16),
            ("mesh.indices", b"index-data", b"\x22" * 16),
        ]
        packed = converter.write_primitive_file(sections)
        decoded = converter.parse_primitive_file(packed)
        self.assertEqual([(name, data) for name, data, _ in decoded],
                         [(name, data) for name, data, _ in sections])

    def test_packed_xml_boolean_and_matrix_conventions(self):
        root = ET.Element("root")
        boolean = ET.SubElement(root, "boolean")
        boolean.text = "true"
        boolean.set("_bw_type", "4")
        matrix = ET.SubElement(root, "matrix")
        matrix.text = "1 2 3 4 5 6 7 8 9 10 11 12"
        matrix.set("_bw_type", "3")

        packed = converter.encode_datasection(root)
        decoded = converter.decode_vehicle_xml(packed)
        self.assertEqual(decoded.findtext("boolean"), "true")
        self.assertEqual(
            [decoded.findtext(f"matrix/row{index}") for index in range(4)],
            ["1 2 3", "4 5 6", "7 8 9", "10 11 12"],
        )


class ResourceTests(unittest.TestCase):
    def test_infers_canonical_nation_path_from_model_link(self):
        with tempfile.TemporaryDirectory() as temporary:
            vehicle = Path(temporary) / "A00_T110E5"
            model_path = vehicle / "normal" / "lod0" / "Chassis.model"
            model_path.parent.mkdir(parents=True)
            model = ET.Element("root")
            ET.SubElement(model, "nodefullVisual").text = (
                "vehicles/american/A00_T110E5/normal/lod0/Chassis"
            )
            model_path.write_bytes(converter.encode_datasection(model))
            self.assertEqual(
                converter.infer_resource_root(vehicle),
                PurePosixPath("vehicles/american/A00_T110E5"),
            )

    def test_all_checked_in_special_vehicle_resources_parse(self):
        special_dir = Path(__file__).resolve().parent
        expected_roots = {
            "A00_T110E5": "vehicles/american/A00_T110E5",
            "F00_AMX_50Foch_155": "vehicles/french/F00_AMX_50Foch_155",
            "G00_Karl": "vehicles/german/G00_Karl",
            "R00_T_50_2": "vehicles/russian/R00_T_50_2",
        }
        vehicles = {
            path.name: path for path in converter.discover_vehicle_directories(special_dir)
        }
        self.assertEqual(set(vehicles), set(expected_roots))
        for vehicle_id, expected_root in expected_roots.items():
            vehicle_dir = vehicles[vehicle_id]
            self.assertEqual(
                converter.infer_resource_root(vehicle_dir).as_posix(), expected_root
            )
            converted = 0
            for source in vehicle_dir.rglob("*"):
                if not source.is_file():
                    continue
                relative = (
                    PurePosixPath(expected_root)
                    / source.relative_to(vehicle_dir).as_posix()
                ).as_posix()
                converter.convert_resource(source.read_bytes(), relative)
                converted += 1
            self.assertGreater(converted, 0, vehicle_id)

    def test_real_vehicle_xml_and_component_catalogues_decode(self):
        special_dir = Path(__file__).resolve().parent
        vehicles = converter.discover_vehicle_directories(special_dir)
        for vehicle_dir in vehicles:
            discovered = converter.discover_config_source(special_dir, vehicle_dir.name)
            self.assertIsNotNone(discovered, vehicle_dir.name)
            config = converter.decode_vehicle_xml(discovered["path"].read_bytes())
            references = converter.component_references(config)
            self.assertTrue(references, vehicle_dir.name)

            components_dir = (
                special_dir / discovered["version"] / discovered["nation"] / "components"
            )
            for category in references:
                filename = (
                    "fueltanks.xml" if category == "fueltanks"
                    else converter.COMPONENT_FILES[category]
                )
                catalog_path = components_dir / filename
                self.assertTrue(catalog_path.is_file(), str(catalog_path))
                converter.decode_vehicle_xml(catalog_path.read_bytes())

            shells_path = components_dir / "shells.xml"
            self.assertTrue(shells_path.is_file(), str(shells_path))
            converter.decode_vehicle_xml(shells_path.read_bytes())

    def test_model_visual_and_primitive_links_validate(self):
        root = PurePosixPath("vehicles/american/TestTank")
        base = root / "normal" / "lod0" / "Chassis"
        model = ET.Element("root")
        ET.SubElement(model, "nodefullVisual").text = base.as_posix()
        visual = ET.Element("root")
        ET.SubElement(visual, "geometry")
        primitive = converter.write_primitive_file([
            ("vertices", b"vertices", b"\x00" * 16),
            ("indices", b"indices", b"\x00" * 16),
        ])
        resources = {
            base.with_suffix(".model").as_posix(): converter.encode_datasection(model),
            base.with_suffix(".visual").as_posix(): converter.encode_datasection(visual),
            base.with_suffix(".primitives").as_posix(): primitive,
        }
        self.assertEqual(converter.validate_vehicle_resources(root, resources), [])

    def test_package_index_reads_res_prefixed_members(self):
        with tempfile.TemporaryDirectory() as temporary:
            package_dir = Path(temporary) / "packages"
            package_dir.mkdir()
            package = package_dir / "vehicles.pkg"
            payload = b"tank-resource"
            with zipfile.ZipFile(package, "w") as archive:
                archive.writestr("res/vehicles/american/TestTank/model.model", payload)
                archive.writestr(
                    "res/scripts/item_defs/vehicles/usa/test.xml", b"xml-resource"
                )

            logger = logging.getLogger("special-converter-test")
            index = converter.PackageIndex((package_dir,), logger)
            self.assertEqual(
                index.read("vehicles/american/TestTank/model.model"), payload
            )
            self.assertEqual(
                index.read("scripts/item_defs/vehicles/usa/test.xml"), b"xml-resource"
            )
            self.assertEqual(
                index.members_with_prefix("vehicles/american/TestTank"),
                ["vehicles/american/TestTank/model.model"],
            )

    def test_package_index_reads_loose_scripts_in_snapshot_priority(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            packages_0950 = root / "packages0950"
            packages_0900 = root / "packages0900"
            scripts_0950 = root / "scripts0950"
            scripts_0900 = root / "scripts0900"
            for directory in (packages_0950, packages_0900, scripts_0950, scripts_0900):
                directory.mkdir()

            member_root = "res/scripts/item_defs/vehicles/usa/components/"
            with zipfile.ZipFile(packages_0950 / "vehicles_usa.pkg", "w") as archive:
                archive.writestr(member_root + "shells.xml", b"package-0950")
                archive.writestr(member_root + "guns.xml", b"package-guns-0950")
            with zipfile.ZipFile(packages_0900 / "vehicles_usa.pkg", "w") as archive:
                archive.writestr(member_root + "shells.xml", b"package-0900")
                archive.writestr(member_root + "guns.xml", b"package-guns-0900")

            shells_path = (
                scripts_0950 / "item_defs" / "vehicles" / "usa" / "components" / "shells.xml"
            )
            shells_path.parent.mkdir(parents=True)
            shells_path.write_bytes(b"loose-0950")
            old_guns_path = (
                scripts_0900 / "item_defs" / "vehicles" / "usa" / "components" / "guns.xml"
            )
            old_guns_path.parent.mkdir(parents=True)
            old_guns_path.write_bytes(b"loose-0900")

            index = converter.PackageIndex(
                (packages_0950, packages_0900),
                logging.getLogger("special-converter-test"),
                top_level_pkg_only=True,
                loose_script_dirs=(scripts_0950, scripts_0900),
            )
            self.assertEqual(
                index.read("scripts/item_defs/vehicles/usa/components/shells.xml"),
                b"loose-0950",
            )
            self.assertEqual(
                index.read("scripts/item_defs/vehicles/usa/components/guns.xml"),
                b"package-guns-0950",
            )
            catalogue_sources = index.read_all(
                "scripts/item_defs/vehicles/usa/components/shells.xml",
                "packages0900",
            )
            self.assertEqual(
                [directory_index for directory_index, _payload in catalogue_sources],
                [1, 0, 0],
            )
            self.assertEqual(
                [payload for _directory_index, payload in catalogue_sources],
                [b"package-0900", b"loose-0950", b"package-0950"],
            )

    def test_collision_resource_paths_use_collision_client(self):
        self.assertEqual(
            converter.normalize_collision_client_path(
                "vehicles/american/TestTank/collision/Chassis.model"
            ),
            "vehicles/american/TestTank/collision_client/Chassis.model",
        )

    def test_model_links_are_rewritten_to_collision_client(self):
        model = ET.Element("root")
        ET.SubElement(model, "nodelessVisual").text = (
            "vehicles/american/TestTank/collision/Chassis"
        )
        converted, method = converter.convert_resource(
            converter.encode_datasection(model),
            "vehicles/american/TestTank/collision_client/Chassis.model",
        )
        self.assertEqual(method, "datasection-repacked")
        decoded = converter.decode_datasection(converted)
        self.assertEqual(
            decoded.findtext("nodelessVisual"),
            "vehicles/american/TestTank/collision_client/Chassis",
        )

    def test_convert_vehicle_preserves_original_model_directory_and_filename_case(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            vehicle = root / "A00_T110E5"

            model_specs = (
                ("normal/lod0/Chassis", "nodefullVisual"),
                ("crash/lod0/Chassis", "nodefullVisual"),
                ("collision/Chassis", "nodelessVisual"),
            )
            for resource_stem, link_tag in model_specs:
                model_path = vehicle / (resource_stem + ".model")
                model_path.parent.mkdir(parents=True, exist_ok=True)
                model = ET.Element("root")
                ET.SubElement(model, link_tag).text = (
                    "vehicles/american/A00_T110E5/" + resource_stem
                )
                model_path.write_bytes(converter.encode_datasection(model))

                visual_path = vehicle / (resource_stem + ".visual")
                visual_path.write_bytes(
                    converter.encode_datasection(ET.Element("root"))
                )

            logger = logging.getLogger("special-model-path-test")
            empty_index = converter.PackageIndex((), logger)
            target_root = root / "bundle" / "files"

            report = converter.convert_vehicle(
                vehicle, empty_index, target_root, logger
            )

            self.assertEqual(report["status"], "complete")
            for resource_stem, link_tag in model_specs:
                output_stem = resource_stem.replace("collision/", "collision_client/")
                model_output = (
                    target_root / "vehicles" / "american" / "A00_T110E5"
                    / (output_stem + ".model")
                )
                visual_output = (
                    target_root / "vehicles" / "american" / "A00_T110E5"
                    / (output_stem + ".visual")
                )
                self.assertTrue(model_output.is_file())
                self.assertTrue(visual_output.is_file())
                if link_tag == "nodelessVisual":
                    converted_model = converter.decode_datasection(model_output.read_bytes())
                    self.assertEqual(
                        converted_model.findtext(link_tag),
                        "vehicles/american/A00_T110E5/" + output_stem,
                    )

    def test_package_index_uses_only_top_level_pkg_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            package_dir = Path(temporary) / "packages0950"
            nested_dir = package_dir / "nested"
            nested_dir.mkdir(parents=True)
            top = package_dir / "vehicles_american.pkg"
            nested = nested_dir / "vehicles_french.pkg"
            with zipfile.ZipFile(top, "w") as archive:
                archive.writestr("res/vehicles/american/Top/model.model", b"top")
            with zipfile.ZipFile(nested, "w") as archive:
                archive.writestr("res/vehicles/french/Nested/model.model", b"nested")

            index = converter.PackageIndex(
                (package_dir,), logging.getLogger("special-converter-test"),
                top_level_pkg_only=True,
            )
            self.assertEqual(index.read("vehicles/american/Top/model.model"), b"top")
            self.assertIsNone(index.read("vehicles/french/Nested/model.model"))

    def test_package_paths_reject_parent_traversal(self):
        with self.assertRaises(ValueError):
            converter.normalize_path("vehicles/usa/../../outside.model")


class XmlMergeTests(unittest.TestCase):
    def test_overlay_preserves_target_only_fields_and_updates_repeated_nodes(self):
        target = ET.fromstring(
            "<root><wheels><wheel><rotation>1</rotation></wheel>"
            "<wheel><rotation>2</rotation></wheel><targetOnly>keep</targetOnly></wheels>"
            "<newField>preserve</newField></root>"
        )
        incoming = ET.fromstring(
            "<root><wheels><wheel><rotation>10</rotation></wheel>"
            "<wheel><rotation>20</rotation></wheel></wheels></root>"
        )
        merged = converter.overlay_tree(target, incoming)
        self.assertEqual(
            [node.findtext("rotation") for node in merged.findall("./wheels/wheel")],
            ["10", "20"],
        )
        self.assertEqual(merged.findtext("./wheels/targetOnly"), "keep")
        self.assertEqual(merged.findtext("newField"), "preserve")

    def test_list_merge_keeps_existing_id_and_allocates_collision_free_id(self):
        target = ET.fromstring(
            "<root><Existing><id>4</id></Existing><Other><id>5</id></Other></root>"
        )
        existing = ET.fromstring("<Existing><id>99</id><name>updated</name></Existing>")
        status, assigned = converter.merge_list_entry(target, existing)
        self.assertEqual((status, assigned), ("updated", 4))
        incoming = ET.fromstring("<NewVehicle><id>4</id></NewVehicle>")
        status, assigned = converter.merge_list_entry(target, incoming)
        self.assertEqual((status, assigned), ("added", 6))

    def test_0922_vehicle_components_normalize_sound_and_collision_paths(self):
        root = ET.fromstring(
            "<root><chassis><ChassisA>"
            "<soundPC>/ny/engine_pc</soundPC>"
            "<soundNPC>/ny/engine_npc</soundNPC>"
            "<hitTester><collisionModel>"
            "vehicles/american/TestTank/collision/Hull.model"
            "</collisionModel></hitTester>"
            "</ChassisA></chassis>"
            "<engines><EngineA><soundNPC>npc-only</soundNPC></EngineA></engines>"
            "<asset path='vehicles/american/TestTank/collision/Gun.model' />"
            "</root>"
        )

        converted = converter.normalize_0922_sound_fields(root)
        rewritten = converter.rewrite_collision_client_references(root)

        self.assertEqual(converted, 2)
        self.assertEqual(rewritten, 2)
        self.assertEqual(
            root.findtext("chassis/ChassisA/sound"), "/ny/engine_pc"
        )
        self.assertIsNone(root.find("chassis/ChassisA/soundPC"))
        self.assertIsNone(root.find("chassis/ChassisA/soundNPC"))
        self.assertEqual(
            root.findtext("engines/EngineA/sound"), "npc-only"
        )
        self.assertEqual(
            root.findtext("chassis/ChassisA/hitTester/collisionModel"),
            "vehicles/american/TestTank/collision_client/Hull.model",
        )
        self.assertEqual(
            root.find("asset").get("path"),
            "vehicles/american/TestTank/collision_client/Gun.model",
        )

    def test_component_merge_preserves_ids_and_adds_definition(self):
        target = ET.fromstring(
            "<root><ids><stock>7</stock></ids><shared><stock><weight>1</weight></stock></shared></root>"
        )
        source = ET.fromstring(
            "<Engine><id>7</id><weight>2</weight><power>300</power></Engine>"
        )
        summary = converter._merge_component_records(target, "engines", [source])
        self.assertEqual(target.findtext("./ids/Engine"), "8")
        self.assertIsNotNone(target.find("./shared/Engine"))
        self.assertIsNone(target.find("./shared/Engine/id"))
        self.assertEqual(summary["added"], 1)

    def test_shell_merge_preserves_existing_catalog_id(self):
        target = ET.fromstring(
            "<root><icons/><ShellA><id>10</id><damage>1</damage></ShellA></root>"
        )
        source = ET.fromstring("<ShellA><id>3</id><damage>2</damage></ShellA>")
        summary = converter._merge_component_records(target, "shells", [source])
        self.assertEqual(target.findtext("ShellA/id"), "10")
        self.assertEqual(summary["updated"], 1)

    def test_shell_references_match_casefold_catalogue_keys(self):
        gun = ET.fromstring(
            "<Gun><shells><ShellFallback /><shell id='ShellById' /></shells></Gun>"
        )
        self.assertEqual(
            converter.shell_references(gun),
            {"shellfallback", "shellbyid"},
        )

    def test_component_references_include_turret_guns(self):
        config = ET.fromstring(
            "<root><chassis><ChassisA><weight>1</weight></ChassisA></chassis>"
            "<engines><EngineA>shared</EngineA></engines>"
            "<turrets0><TurretA><guns><GunA>shared</GunA></guns></TurretA></turrets0></root>"
        )
        refs = converter.component_references(config)
        self.assertIn("chassisa", refs["chassis"])
        self.assertIn("turreta", refs["turrets"])
        self.assertIn("guna", refs["guns"])
        self.assertIn("enginea", refs["engines"])


if __name__ == "__main__":
    unittest.main()



class IconAndLocalizationTests(unittest.TestCase):
    def test_source_folder_names_are_explicit(self):
        self.assertEqual(
            [path.name for path in converter.SOURCE_PACKAGE_DIRS],
            ["packages0950", "packages0900"],
        )
        self.assertEqual(
            [path.name for path in converter.SOURCE_LOCALIZATION_DIRS],
            ["lc_messages0950", "lc_messages0900"],
        )

    def test_vehicle_icons_extract_from_both_historical_package_folders(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            packages_0950 = root / "res" / "packages0950"
            packages_0900 = root / "res" / "packages0900"
            packages_0950.mkdir(parents=True)
            packages_0900.mkdir(parents=True)

            with zipfile.ZipFile(packages_0950 / "vehicles_american.pkg", "w") as archive:
                archive.writestr(
                    "res/gui/maps/icons/vehicle/normal/A00_T110E5.png", b"0950-interface"
                )
                archive.writestr(
                    "res/gui/maps/icons/vehicle/small/A00_T110E5.png", b"0950-small"
                )
                archive.writestr(
                    "res/gui/maps/icons/vehicle/contour/A00_T110E5.png", b"0950-contour"
                )
                archive.writestr(
                    "res/gui/maps/icons/vehicle/normal/B00_OtherTank.png", b"other"
                )
            with zipfile.ZipFile(packages_0900 / "vehicles_american.pkg", "w") as archive:
                archive.writestr(
                    "res/gui/maps/icons/vehicle/normal/A00_T110E5.png", b"0900-interface"
                )

            target_root = root / "res_mods" / "0.9.22.0.1"
            report = converter.extract_vehicle_icons(
                ["A00_T110E5"], (packages_0950, packages_0900), target_root,
                logging.getLogger("special-converter-test"),
            )
            self.assertEqual(report["count"], 3)
            self.assertEqual(report["vehicles"]["A00_T110E5"][0]["kind"], "contour")
            self.assertEqual(
                (target_root / "gui/maps/icons/vehicle/normal/A00_T110E5.png").read_bytes(),
                b"0950-interface",
            )
            self.assertEqual(
                (target_root / "gui/maps/icons/vehicle/small/A00_T110E5.png").read_bytes(),
                b"0950-small",
            )

    def test_mo_catalogues_merge_into_one_pixel_mo_with_0950_priority(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            messages_0900 = root / "res" / "lc_messages0900"
            messages_0950 = root / "res" / "lc_messages0950"
            messages_0900.mkdir(parents=True)
            messages_0950.mkdir(parents=True)
            (messages_0900 / "vehicles.mo").write_bytes(
                converter.write_mo({
                    "": (
                        "Content-Type: text/plain; charset=UTF-8\\n"
                        "Plural-Forms: nplurals=2; plural=(n != 1);\\n"
                    ),
                    "shared": "old translation",
                    "only_old": "old-only",
                    "item\\x00items": "one\\x00many",
                })
            )
            (messages_0950 / "event.mo").write_bytes(
                converter.write_mo({
                    "": (
                        "Content-Type: text/plain; charset=UTF-8\\n"
                        "Language: ru\\n"
                        "Plural-Forms: nplurals=3; plural=(n%10==1 && n%100!=11 ? 0 : n%10>=2 && n%10<=4 && (n%100<10 || n%100>=20) ? 1 : 2);\\n"
                    ),
                    "shared": "new translation",
                    "only_new": "new-only",
                    "event_key": "event text",
                })
            )
            target_root = root / "res_mods" / "0.9.22.0.1"
            report = converter.merge_pixel_localization(
                (messages_0950, messages_0900), target_root,
                logging.getLogger("special-converter-test"),
            )
            pixel_path = target_root / "text" / "lc_messages" / "pixel.mo"
            merged = converter.read_mo(pixel_path.read_bytes())

            self.assertEqual(report["source_file_count"], 2)
            self.assertEqual(report["messages"], 5)
            self.assertEqual(merged["shared"], "new translation")
            self.assertEqual(merged["only_old"], "old-only")
            self.assertEqual(merged["only_new"], "new-only")
            self.assertEqual(merged["item\\x00items"], "one\\x00many")
            self.assertIn("nplurals=3", merged[""])

    def test_mo_reader_rejects_truncated_file(self):
        with self.assertRaises(ValueError):
            converter.read_mo(b"short")


class IsolatedBundleAndModScriptTests(unittest.TestCase):
    def test_component_catalogue_stores_only_vehicle_references(self):
        with tempfile.TemporaryDirectory() as temporary:
            special_dir = Path(temporary) / "SPECIAL"
            components_dir = special_dir / "vehicles0950" / "american" / "components"
            components_dir.mkdir(parents=True)
            source_catalogue = ET.fromstring(
                "<root><ids><EngineA>7</EngineA><EngineB>8</EngineB></ids>"
                "<shared><EngineA><id>7</id><power>500</power></EngineA>"
                "<EngineB><id>8</id><power>400</power></EngineB></shared></root>"
            )
            (components_dir / "engines.xml").write_bytes(converter.xml_bytes(source_catalogue))
            config = ET.fromstring(
                "<root><engines><EngineA>shared</EngineA></engines></root>"
            )
            logger = logging.getLogger("special-isolated-bundle-test")
            empty_index = converter.PackageIndex((), logger)
            target_root = special_dir / "res_mods" / "0.9.22.0.1"
            bundle_root = special_dir / "res_mods" / "_special_data" / "TestTank"

            report = converter.merge_component_catalogues(
                special_dir,
                {"nation": "american", "version": "vehicles0950", "stem": "TestTank"},
                config,
                empty_index,
                empty_index,
                bundle_root,
                logger,
            )

            isolated_path = bundle_root / "components" / "engines.xml"
            isolated = converter.decode_vehicle_xml(isolated_path.read_bytes())
            self.assertEqual(report["catalogues"]["engines"]["modules"], ["enginea"])
            self.assertEqual(
                [node.tag for node in list(isolated.find("shared"))],
                ["EngineA"],
            )
            self.assertFalse(
                (target_root / "scripts/item_defs/vehicles/american/components/engines.xml").exists()
            )

    def test_component_catalogues_merge_all_nations_with_partial_local_sources(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            special_dir = root / "SPECIAL"
            packages_0950 = root / "res" / "packages0950"
            packages_0900 = root / "res" / "packages0900"
            scripts_0950 = root / "res" / "scripts0950"
            scripts_0900 = root / "res" / "scripts0900"
            for directory in (
                packages_0950, packages_0900, scripts_0950, scripts_0900
            ):
                directory.mkdir(parents=True)

            nations = {
                "china": ("vehicles0950", 950, 500),
                "common": ("vehicles0950", 950, 501),
                "france": ("vehicles0950", 950, 502),
                "germany": ("vehicles0900", 900, 503),
                "japan": ("vehicles0950", 950, 504),
                "uk": ("vehicles0950", 950, 505),
                "usa": ("vehicles0950", 950, 506),
                "ussr": ("vehicles0950", 950, 507),
            }
            logger = logging.getLogger("special-nation-component-test")
            empty_index = converter.PackageIndex((), logger)

            for nation, (version, expected_power, fallback_power) in nations.items():
                source_components = (
                    special_dir / version / nation / "components"
                )
                source_components.mkdir(parents=True)

                fallback_engine = ET.fromstring(
                    "<root><ids><EngineFallback>2</EngineFallback></ids>"
                    "<shared><EngineFallback><power>" + str(fallback_power)
                    + "</power></EngineFallback>"
                    "</shared></root>"
                )
                (source_components / "engines.xml").write_bytes(
                    converter.xml_bytes(fallback_engine)
                )
                fallback_shells = ET.fromstring(
                    "<root><icons/><ShellFallback><id>2</id><damage>700</damage>"
                    "</ShellFallback></root>"
                )
                (source_components / "shells.xml").write_bytes(
                    converter.xml_bytes(fallback_shells)
                )

                for scripts_dir, power in (
                    (scripts_0950, 950),
                    (scripts_0900, 900),
                ):
                    local_components = (
                        scripts_dir / "item_defs" / "vehicles" / nation / "components"
                    )
                    local_components.mkdir(parents=True)
                    local_engine = ET.fromstring(
                        "<root><ids><EngineLocal>1</EngineLocal></ids>"
                        "<shared><EngineLocal><power>" + str(power)
                        + "</power></EngineLocal></shared></root>"
                    )
                    (local_components / "engines.xml").write_bytes(
                        converter.xml_bytes(local_engine)
                    )
                    local_shells = ET.fromstring(
                        "<root><icons/><ShellLocal><id>1</id><damage>100</damage>"
                        "</ShellLocal></root>"
                    )
                    (local_components / "shells.xml").write_bytes(
                        converter.xml_bytes(local_shells)
                    )
                    local_guns = ET.fromstring(
                        "<root><ids><GunLocal>1</GunLocal></ids>"
                        "<shared><GunLocal><shells><ShellFallback /></shells>"
                        "</GunLocal></shared></root>"
                    )
                    (local_components / "guns.xml").write_bytes(
                        converter.xml_bytes(local_guns)
                    )

                source_index = converter.PackageIndex(
                    (packages_0950, packages_0900),
                    logger,
                    top_level_pkg_only=True,
                    loose_script_dirs=(scripts_0950, scripts_0900),
                )
                config = ET.fromstring(
                    "<root><engines><EngineLocal>shared</EngineLocal>"
                    "<EngineFallback>shared</EngineFallback></engines>"
                    "<turrets0><TurretLocal><guns><GunLocal>shared</GunLocal>"
                    "</guns></TurretLocal></turrets0></root>"
                )
                vehicle_id = "Test_" + nation
                bundle_root = (
                    special_dir / "res_mods" / "_special_data" / vehicle_id
                )
                report = converter.merge_component_catalogues(
                    special_dir,
                    {"nation": nation, "version": version, "stem": vehicle_id},
                    config,
                    source_index,
                    empty_index,
                    bundle_root,
                    logger,
                )

                self.assertEqual(report["errors"], [], nation)
                self.assertEqual(
                    report["catalogues"]["engines"]["modules"],
                    ["enginefallback", "enginelocal"],
                    nation,
                )
                self.assertEqual(
                    report["catalogues"]["shells"]["modules"],
                    ["shellfallback"],
                    nation,
                )
                engines = converter.decode_vehicle_xml(
                    (bundle_root / "components" / "engines.xml").read_bytes()
                )
                self.assertEqual(
                    engines.findtext("shared/EngineLocal/power"),
                    str(expected_power),
                    nation,
                )
                self.assertEqual(
                    engines.findtext("shared/EngineFallback/power"),
                    str(fallback_power),
                    nation,
                )
                shells = converter.decode_vehicle_xml(
                    (bundle_root / "components" / "shells.xml").read_bytes()
                )
                self.assertEqual(
                    shells.findtext("ShellFallback/damage"), "700", nation
                )

    def test_component_engine_sound_fields_are_converted_for_0922(self):
        with tempfile.TemporaryDirectory() as temporary:
            special_dir = Path(temporary) / "SPECIAL"
            components_dir = (
                special_dir / "vehicles0950" / "ussr" / "components"
            )
            components_dir.mkdir(parents=True)
            source = ET.fromstring(
                "<root><ids><EngineNY>12</EngineNY></ids><shared>"
                "<EngineNY><id>12</id><soundPC>/ny/engine_pc</soundPC>"
                "<soundNPC>/ny/engine_npc</soundNPC><power>1200</power>"
                "</EngineNY></shared></root>"
            )
            (components_dir / "engines.xml").write_bytes(
                converter.xml_bytes(source)
            )
            config = ET.fromstring(
                "<root><engines><EngineNY>shared</EngineNY></engines></root>"
            )
            logger = logging.getLogger("special-engine-sound-compat-test")
            empty_index = converter.PackageIndex((), logger)
            bundle_root = (
                special_dir / "res_mods" / "_special_data" / "TestEngineTank"
            )

            report = converter.merge_component_catalogues(
                special_dir,
                {"nation": "ussr", "version": "vehicles0950", "stem": "TestEngineTank"},
                config,
                empty_index,
                empty_index,
                bundle_root,
                logger,
            )
            self.assertEqual(report["errors"], [])

            isolated = converter.decode_vehicle_xml(
                (bundle_root / "components" / "engines.xml").read_bytes()
            )
            self.assertEqual(
                isolated.findtext("shared/EngineNY/sound"), "/ny/engine_pc"
            )
            self.assertIsNone(isolated.find("shared/EngineNY/soundPC"))
            self.assertIsNone(isolated.find("shared/EngineNY/soundNPC"))
            self.assertEqual(
                isolated.findtext("shared/EngineNY/power"), "1200"
            )

    def test_enable_and_disable_affect_only_selected_vehicle(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            special_dir = root / "SPECIAL"
            client_dir = root / "Client"
            version = "0.9.22.0.1"
            data_root = special_dir / "res_mods" / "_special_data"

            def create_bundle(vehicle_id, engine_name, list_id, model_payload):
                bundle_dir = data_root / vehicle_id
                files_root = bundle_dir / "files"
                model_relative = f"vehicles/american/{vehicle_id}/model.model"
                config_relative = f"scripts/item_defs/vehicles/american/{vehicle_id}.xml"
                for relative, payload in (
                    (model_relative, model_payload),
                    (config_relative, f"<root><name>{vehicle_id}</name></root>".encode("utf-8")),
                ):
                    target = files_root.joinpath(*PurePosixPath(relative).parts)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(payload)

                (bundle_dir / "components").mkdir(parents=True)
                isolated_engine = ET.fromstring(
                    f"<root><ids><{engine_name}>22</{engine_name}></ids>"
                    f"<shared><{engine_name}><weight>900</weight></{engine_name}></shared></root>"
                )
                (bundle_dir / "components" / "engines.xml").write_bytes(
                    converter.xml_bytes(isolated_engine)
                )
                list_entry = ET.fromstring(
                    f"<{vehicle_id}><id>{list_id}</id><name>{vehicle_id}</name></{vehicle_id}>"
                )
                (bundle_dir / "list_entry.xml").write_bytes(
                    ET.tostring(list_entry, encoding="utf-8", xml_declaration=True)
                )
                metadata = {
                    "vehicle_id": vehicle_id,
                    "nation": "american",
                    "stem": vehicle_id,
                    "source_version": "vehicles0950",
                    "list_relative": "scripts/item_defs/vehicles/american/list.xml",
                    "overlay_files": [model_relative, config_relative],
                }
                (bundle_dir / "bundle.json").write_text(
                    json.dumps(metadata), encoding="utf-8"
                )
                return files_root, model_relative, config_relative

            tank_a_root, tank_a_model, tank_a_config = create_bundle(
                "TestTank", "EventEngineA", 12, b"event-tank-a-model"
            )
            tank_b_root, tank_b_model, tank_b_config = create_bundle(
                "SecondTank", "EventEngineB", 13, b"event-tank-b-model"
            )

            # Existing files are backed up and restored only for the corresponding vehicle.
            game_root = client_dir / "res_mods" / version
            old_tank_a_model = game_root / tank_a_model
            old_tank_a_model.parent.mkdir(parents=True, exist_ok=True)
            old_tank_a_model.write_bytes(b"old-existing-tank-a-model")

            package_dir = client_dir / "res" / "packages"
            package_dir.mkdir(parents=True)
            package_path = package_dir / "vehicles_american.pkg"
            with zipfile.ZipFile(package_path, "w") as archive:
                archive.writestr(
                    "res/scripts/item_defs/vehicles/american/list.xml",
                    "<root><StockTank><id>1</id></StockTank></root>",
                )
                archive.writestr(
                    "res/scripts/item_defs/vehicles/american/components/engines.xml",
                    "<root><ids><StockEngine>4</StockEngine></ids>"
                    "<shared><StockEngine><power>300</power></StockEngine></shared></root>",
                )

            self.assertEqual(
                converter.activate_res_mods(client_dir, special_dir, version, "TestTank"),
                0,
            )
            self.assertEqual(old_tank_a_model.read_bytes(), b"event-tank-a-model")
            self.assertFalse((game_root / tank_b_model).exists())

            list_path = game_root / "scripts/item_defs/vehicles/american/list.xml"
            engines_path = (
                game_root / "scripts/item_defs/vehicles/american/components/engines.xml"
            )
            merged_list = converter.decode_vehicle_xml(list_path.read_bytes())
            self.assertIsNotNone(merged_list.find("TestTank"))
            self.assertIsNone(merged_list.find("SecondTank"))

            merged_engines = converter.decode_vehicle_xml(engines_path.read_bytes())
            self.assertIsNotNone(merged_engines.find("shared/EventEngineA"))
            self.assertIsNone(merged_engines.find("shared/EventEngineB"))

            # A second enable of the same vehicle is idempotent.
            self.assertEqual(
                converter.activate_res_mods(client_dir, special_dir, version, "TestTank"),
                0,
            )
            merged_list = converter.decode_vehicle_xml(list_path.read_bytes())
            self.assertEqual(len(merged_list.findall("TestTank")), 1)

            # Enable another vehicle; both are now represented, each from its own bundle.
            self.assertEqual(
                converter.activate_res_mods(client_dir, special_dir, version, "SecondTank"),
                0,
            )
            self.assertEqual((game_root / tank_b_model).read_bytes(), b"event-tank-b-model")
            self.assertTrue((game_root / tank_b_config).is_file())
            merged_list = converter.decode_vehicle_xml(list_path.read_bytes())
            self.assertIsNotNone(merged_list.find("TestTank"))
            self.assertIsNotNone(merged_list.find("SecondTank"))

            merged_engines = converter.decode_vehicle_xml(engines_path.read_bytes())
            self.assertIsNotNone(merged_engines.find("shared/EventEngineA"))
            self.assertIsNotNone(merged_engines.find("shared/EventEngineB"))

            # Removing A restores only A's overwritten assets and removes only A's entries.
            self.assertEqual(
                converter.deactivate_res_mods(client_dir, special_dir, version, "TestTank"),
                0,
            )
            self.assertEqual(old_tank_a_model.read_bytes(), b"old-existing-tank-a-model")
            self.assertFalse((game_root / tank_a_config).exists())
            self.assertTrue((game_root / tank_b_model).is_file())
            self.assertTrue((game_root / tank_b_config).is_file())

            merged_list = converter.decode_vehicle_xml(list_path.read_bytes())
            self.assertIsNone(merged_list.find("TestTank"))
            self.assertIsNotNone(merged_list.find("SecondTank"))

            merged_engines = converter.decode_vehicle_xml(engines_path.read_bytes())
            self.assertIsNone(merged_engines.find("shared/EventEngineA"))
            self.assertIsNotNone(merged_engines.find("shared/EventEngineB"))

            # Removing the last active vehicle restores the original common catalogues.
            self.assertEqual(
                converter.deactivate_res_mods(client_dir, special_dir, version, "SecondTank"),
                0,
            )
            self.assertFalse((game_root / tank_b_model).exists())
            self.assertFalse((game_root / tank_b_config).exists())
            self.assertFalse(list_path.exists())
            self.assertFalse(engines_path.exists())
            self.assertEqual(old_tank_a_model.read_bytes(), b"old-existing-tank-a-model")
            self.assertFalse((special_dir / "res_mods" / "_special_state" / version).exists())

            # Without --vehicle, enable every completed bundle into the CLIENT res_mods.
            self.assertEqual(
                converter.activate_res_mods(client_dir, special_dir, version),
                0,
            )
            self.assertEqual((game_root / tank_a_model).read_bytes(), b"event-tank-a-model")
            self.assertEqual((game_root / tank_b_model).read_bytes(), b"event-tank-b-model")
            bulk_state_path = (
                special_dir / "res_mods" / "_special_state" / version / "activation.json"
            )
            bulk_state = json.loads(bulk_state_path.read_text(encoding="utf-8"))
            self.assertEqual(set(bulk_state["active_vehicles"]), {"TestTank", "SecondTank"})
            bulk_list = converter.decode_vehicle_xml(list_path.read_bytes())
            self.assertIsNotNone(bulk_list.find("TestTank"))
            self.assertIsNotNone(bulk_list.find("SecondTank"))

            # Without --vehicle, disable every active SPECIAL bundle at once.
            self.assertEqual(
                converter.deactivate_res_mods(client_dir, special_dir, version),
                0,
            )
            self.assertFalse((game_root / tank_a_config).exists())
            self.assertFalse((game_root / tank_b_config).exists())
            self.assertEqual((game_root / tank_a_model).read_bytes(), b"old-existing-tank-a-model")
            self.assertFalse((game_root / tank_b_model).exists())
            self.assertFalse(list_path.exists())
            self.assertFalse(engines_path.exists())
            self.assertFalse((special_dir / "res_mods" / "_special_state" / version).exists())

    def test_legacy_audio_extractor_accepts_loose_source_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            packages_0950 = root / "res" / "packages0950"
            packages_0900 = root / "res" / "packages0900"
            (packages_0950 / "audio").mkdir(parents=True)
            (packages_0900 / "audio").mkdir(parents=True)
            (packages_0950 / "audio" / "ambient_birds_eagle.fsb").write_bytes(b"FSB5")
            (packages_0900 / "audio" / "friction.fsb").write_bytes(b"FSB4")

            report = converter.extract_legacy_audio_sources(
                (packages_0950, packages_0900),
                root / "SPECIAL",
                logging.getLogger("special-audio-test"),
            )
            audio_root = root / "SPECIAL" / "res_mods" / "_special_sources" / "audio"
            self.assertEqual(report["count"], 2)
            self.assertEqual(
                (audio_root / "packages0950" / "audio" / "ambient_birds_eagle.fsb").read_bytes(),
                b"FSB5",
            )
            self.assertEqual(
                (audio_root / "packages0900" / "audio" / "friction.fsb").read_bytes(),
                b"FSB4",
            )
            self.assertFalse(
                (root / "SPECIAL" / "res_mods" / "0.9.22.0.1" / "audioww").exists()
            )


    def test_audscan_extracts_legacy_fsb_tracks(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            special_dir = root / "SPECIAL"
            special_dir.mkdir()
            (special_dir / "audscan.exe").write_bytes(b"test executable")
            packages_0950 = root / "res" / "packages0950"
            packages_0950.mkdir(parents=True)
            audio_source_dir = packages_0950 / "audio"
            audio_source_dir.mkdir()
            source_fsb = audio_source_dir / "ambient_birds_eagle.fsb"
            source_fsb.write_bytes(b"FSB5")

            def fake_audscan(args, **kwargs):
                self.assertTrue(Path(args[2]).is_file())
                output_dir = Path(args[args.index("-d") + 1])
                output_dir.mkdir(parents=True, exist_ok=True)
                (output_dir / "seagull.wav").write_bytes(b"WAVE")
                return type(
                    "ProcessResult",
                    (),
                    {"returncode": 0, "stdout": "", "stderr": ""},
                )()

            with patch.object(converter, "SCRIPT_DIR", special_dir), patch.object(
                converter.subprocess, "run", side_effect=fake_audscan
            ) as run_mock:
                report = converter.extract_legacy_audio_sources(
                    (packages_0950,),
                    special_dir,
                    logging.getLogger("special-audscan-fsb-test"),
                )

            self.assertEqual(report["count"], 1)
            self.assertEqual(report["sample_extractor"], str(special_dir / "audscan.exe"))
            self.assertEqual(report["files"][0]["sample_count"], 1)
            self.assertTrue(report["files"][0]["sample_extract_status"].startswith("complete:"))
            self.assertEqual(run_mock.call_args.args[0][1], "extract")
            self.assertTrue(
                (
                    special_dir / "res_mods" / "_special_sources" / "audio"
                    / "packages0950" / "audio" / "ambient_birds_eagle_samples"
                    / "seagull.wav"
                ).is_file()
            )

    def test_audscan_extracts_wwise_bnk_and_pck_media(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            client_dir = root / "Client"
            audio_dir = client_dir / "res" / "packages" / "audioww.pkg" / "audioww"
            audio_dir.mkdir(parents=True)
            (audio_dir / "Init.bnk").write_bytes(b"BKHD" + b"\x00" * 12)
            (audio_dir / "battle.pck").write_bytes(b"AKPK" + b"\x00" * 12)
            special_dir = root / "SPECIAL"
            special_dir.mkdir()
            (special_dir / "audscan.exe").write_bytes(b"test executable")

            def fake_audscan(args, **kwargs):
                output_dir = Path(args[args.index("-d") + 1])
                output_dir.mkdir(parents=True, exist_ok=True)
                (output_dir / "1001.wem").write_bytes(b"WEM1")
                return type(
                    "ProcessResult",
                    (),
                    {"returncode": 0, "stdout": "", "stderr": ""},
                )()

            with patch.object(converter, "SCRIPT_DIR", special_dir), patch.object(
                converter.subprocess, "run", side_effect=fake_audscan
            ) as run_mock:
                report = converter.inventory_target_wwise(
                    client_dir, special_dir, dry_run=False
                )

            output_root = (
                special_dir / "res_mods" / "_special_sources" / "audio" / "0.9.22"
            )
            self.assertEqual((report["bnk_count"], report["pck_count"]), (1, 1))
            self.assertEqual(report["wem_count"], 2)
            self.assertEqual(report["extractor"], str(special_dir / "audscan.exe"))
            self.assertTrue(all(call.args[0][1] == "extract" for call in run_mock.call_args_list))
            self.assertEqual(
                len(list((output_root / "_extracted").rglob("*.wem"))),
                2,
            )


class WwiseAudioExtractionTests(unittest.TestCase):
    def test_target_bnk_and_pck_are_copied_and_wem_media_is_unpacked(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            client_dir = root / "Client"
            audio_dir = client_dir / "res" / "packages" / "audioww.pkg" / "audioww"
            audio_dir.mkdir(parents=True)
            (audio_dir / "Init.bnk").write_bytes(b"BKHD" + b"\x00" * 12)
            battle_dir = audio_dir / "battle"
            battle_dir.mkdir()
            (battle_dir / "battle.pck").write_bytes(b"AKPK" + b"\x00" * 12)
            special_dir = root / "SPECIAL"

            def fake_bnkextr(args, **kwargs):
                extraction_root = Path(kwargs["cwd"])
                input_path = Path(args[1])
                media_dir = extraction_root / input_path.stem / "media"
                media_dir.mkdir(parents=True)
                (media_dir / "1001.wem").write_bytes(b"WEM1")
                return type(
                    "ProcessResult",
                    (),
                    {"returncode": 0, "stdout": "", "stderr": ""},
                )()

            with patch.object(
                converter.shutil,
                "which",
                side_effect=lambda name: None if name == "audscan" else "bnkextr.exe",
            ), patch.object(
                converter.subprocess, "run", side_effect=fake_bnkextr
            ):
                report = converter.inventory_target_wwise(
                    client_dir, special_dir, dry_run=False
                )

            output_root = (
                special_dir / "res_mods" / "_special_sources" / "audio" / "0.9.22"
            )
            self.assertEqual(report["bnk_count"], 1)
            self.assertEqual(report["pck_count"], 1)
            self.assertEqual(report["wem_count"], 2)
            self.assertEqual(
                (output_root / "audioww" / "Init.bnk").read_bytes(),
                b"BKHD" + b"\x00" * 12,
            )
            self.assertEqual(
                (output_root / "audioww" / "battle" / "battle.pck").read_bytes(),
                b"AKPK" + b"\x00" * 12,
            )
            self.assertEqual(
                len(list((output_root / "_extracted").rglob("*.wem"))),
                2,
            )
            self.assertTrue((output_root / "wwise_inventory.json").is_file())

    def test_target_wwise_inventory_handles_archive_package(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            client_dir = root / "Client"
            package_dir = client_dir / "res" / "packages"
            package_dir.mkdir(parents=True)
            with zipfile.ZipFile(package_dir / "audioww.pkg", "w") as archive:
                archive.writestr("res/audioww/Init.bnk", b"BKHD" + b"\x00" * 8)
                archive.writestr("res/audioww/streams/ambient.pck", b"AKPK" + b"\x00" * 8)

            with patch.object(converter.shutil, "which", return_value=None):
                report = converter.inventory_target_wwise(
                    client_dir, root / "SPECIAL", dry_run=False
                )

            output_root = (
                root / "SPECIAL" / "res_mods" / "_special_sources" / "audio" / "0.9.22"
            )
            self.assertEqual((report["bnk_count"], report["pck_count"]), (1, 1))
            self.assertEqual(report["wem_count"], 0)
            self.assertTrue((output_root / "audioww" / "Init.bnk").is_file())
            self.assertTrue((output_root / "audioww" / "streams" / "ambient.pck").is_file())
            self.assertIn("bnkextr.exe", report["extractor_note"])



class ConversionActivationFlowTests(unittest.TestCase):
    def test_converter_disables_rebuilds_and_activates_in_order(self):
        events = []
        client_dir = Path("client")
        special_dir = Path("special")

        def disable(client, special, version, vehicle):
            events.append(("disable", client, special, version, vehicle))
            return 0

        def convert(client, special, dry_run, vehicle_filter):
            events.append(("convert", client, special, dry_run, vehicle_filter))
            return 0

        def enable(client, special, version, vehicle):
            events.append(("enable", client, special, version, vehicle))
            return 0

        with patch.object(converter, "deactivate_res_mods", side_effect=disable):
            with patch.object(converter, "run", side_effect=convert):
                with patch.object(converter, "activate_res_mods", side_effect=enable):
                    result = converter.convert_and_activate(
                        client_dir, special_dir, "R11_MS-1"
                    )

        self.assertEqual(0, result)
        self.assertEqual(
            [
                ("disable", client_dir, special_dir, converter.TARGET_VERSION, "R11_MS-1"),
                ("convert", client_dir, special_dir, False, "R11_MS-1"),
                ("enable", client_dir, special_dir, converter.TARGET_VERSION, "R11_MS-1"),
            ],
            events,
        )

    def test_failed_conversion_does_not_activate_partial_bundles(self):
        events = []

        def disable(*args):
            events.append("disable")
            return 0

        def convert(*args, **kwargs):
            events.append("convert")
            return 1

        def enable(*args):
            events.append("enable")
            return 0

        with patch.object(converter, "deactivate_res_mods", side_effect=disable):
            with patch.object(converter, "run", side_effect=convert):
                with patch.object(converter, "activate_res_mods", side_effect=enable):
                    result = converter.convert_and_activate(
                        Path("client"), Path("special")
                    )

        self.assertEqual(1, result)
        self.assertEqual(["disable", "convert"], events)

    def test_failed_deactivation_does_not_rebuild_active_bundles(self):
        events = []

        def disable(*args):
            events.append("disable")
            return 2

        def convert(*args, **kwargs):
            events.append("convert")
            return 0

        with patch.object(converter, "deactivate_res_mods", side_effect=disable):
            with patch.object(converter, "run", side_effect=convert):
                with patch.object(converter, "activate_res_mods") as enable:
                    result = converter.convert_and_activate(
                        Path("client"), Path("special")
                    )

        self.assertEqual(2, result)
        self.assertEqual(["disable"], events)
        enable.assert_not_called()


class VehicleXmlErrorCountTests(unittest.TestCase):
    def test_source_only_config_with_stored_list_is_not_a_blocking_error(self):
        report = {
            "vehicle_xml": {
                "status": "partial",
                "config": "source-only",
                "list": "stored:R00_T_50_2",
                "components": {"errors": [], "warnings": []},
            }
        }
        self.assertEqual(0, converter.vehicle_xml_error_count(report))

    def test_component_errors_remain_blocking_for_source_only_config(self):
        report = {
            "vehicle_xml": {
                "status": "partial",
                "config": "source-only",
                "list": "stored:R00_T_50_2",
                "components": {
                    "errors": ["engines:V-16M_NY: no source module definition"],
                    "warnings": [],
                },
            }
        }
        self.assertEqual(1, converter.vehicle_xml_error_count(report))

    def test_missing_vehicle_list_remains_a_blocking_error(self):
        report = {
            "vehicle_xml": {
                "status": "partial",
                "config": "source-only",
                "list": "entry-not-found",
                "components": {"errors": [], "warnings": []},
            }
        }
        self.assertEqual(1, converter.vehicle_xml_error_count(report))
