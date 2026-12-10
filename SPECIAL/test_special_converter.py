# -*- coding: utf-8 -*-
"""Focused regression tests for the standalone SPECIAL vehicle converter."""

from __future__ import annotations

import logging
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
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
                ["vehicles/american/testtank/model.model"],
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

            target_root = root / "res_mods2" / "0.9.22.0.1"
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
            target_root = root / "res_mods2" / "0.9.22.0.1"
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
