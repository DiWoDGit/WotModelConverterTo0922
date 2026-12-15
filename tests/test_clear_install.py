import shutil
import sys
import tempfile
import zipfile
import unittest
from pathlib import Path, PurePosixPath
from unittest.mock import patch
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import importlib.util
from modules import pack_engine as merge_files
from modules import collision_builder
from modules import model_converter

SCRIPT_PATH = Path(__file__).resolve().parent / "clean_install.py"
SPEC = importlib.util.spec_from_file_location("clean_install_script", SCRIPT_PATH)
clean_install = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(clean_install)


class CleanInstallSourceTests(unittest.TestCase):
    def test_collision_conversion_is_delegated_to_collision_builder(self):
        relative_havok = PurePosixPath("collision_client/Hull.havok")
        output_vehicle = Path("output/vehicles/russian/TestVehicle")
        canonical_root = PurePosixPath("vehicles/russian/TestVehicle")
        expected = {"builder": "collision_builder.py/v1"}

        with patch.object(
            collision_builder,
            "build_collision_resources",
            return_value=expected,
        ) as builder:
            result = model_converter.generate_collision_resources(
                b"TAG0 fixture",
                "TestVehicle/Hull.havok",
                relative_havok,
                output_vehicle,
                canonical_root,
            )

        self.assertIs(result, expected)
        builder.assert_called_once_with(
            b"TAG0 fixture",
            "TestVehicle/Hull.havok",
            relative_havok,
            output_vehicle,
            canonical_root,
            havok_parser=None,
        )

    def test_missing_external_assets_are_a_warning_not_an_installation_blocker(self):
        report = {"warnings": [], "errors": []}

        clean_install.record_external_dependency_warning(report, 72)

        self.assertEqual(report["errors"], [])
        self.assertEqual(len(report["warnings"]), 1)
        self.assertIn("72", report["warnings"][0])
        self.assertIn("не отменяет установку", report["warnings"][0])

    def test_no_argument_run_installs_default_clients_and_writes_log(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            old_client = root / "old-client"
            new_client = root / "new-client"
            packages_dir = new_client / "res" / "packages"
            packages_dir.mkdir(parents=True)
            report_path = root / "errors" / "ussr-conversion-report.log"
            selected_ids = ["R144_K_91"]
            conversion_report = {
                "summary": {"external_dependencies_missing": 0},
                "vehicles": [{"model_id": "R144_K_91", "status": "complete"}],
            }

            def fake_install(output_dir, model_ids, old_client_dir, res_mods_version):
                return {
                    "installed_collision_resources": [
                        "vehicles/russian/R144_K_91/collision_client/Hull.model"
                    ]
                }

            with patch.object(clean_install, "OLD_CLIENT_DIR", old_client), \
                patch.object(clean_install, "DEFAULT_REPORT_PATH", report_path), \
                patch.object(clean_install.run_legacy_convert, "NEW_CLIENT_DIR", new_client), \
                patch.object(sys, "argv", ["test_clear_install.py"]), \
                patch.object(clean_install, "discover_requested_models", return_value=(selected_ids, [])), \
                patch.object(clean_install, "convert_from_installed_packages", return_value=(0, conversion_report)) as convert_mock, \
                patch.object(clean_install, "audit_collision_outputs", return_value=(1, [])), \
                patch.object(clean_install, "install_clean_ussr_baseline", side_effect=fake_install) as install_mock:
                result = clean_install.main()

            self.assertEqual(result, 0)
            convert_mock.assert_called_once_with(new_client, selected_ids)
            install_mock.assert_called_once_with(
                clean_install.OUTPUT_DIR,
                selected_ids,
                old_client_dir=old_client,
                res_mods_version=old_client / "res_mods" / "0.9.22.0.1",
            )
            log_text = report_path.read_text(encoding="utf-8")
            self.assertIn("Installation: installed", log_text)
            self.assertIn("INSTALLED_COLLISION_RESOURCE vehicles/russian/R144_K_91/collision_client/Hull.model", log_text)
            self.assertIn('"status": "installed"', log_text)

    def test_merge_copies_all_collision_client_model_visual_and_primitive_files(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            output_dir = root / "output"
            vehicle_root = output_dir / "vehicles" / "russian" / "R144_K_91"
            source_collision = vehicle_root / "collision_client"
            expected = set()
            for module in ("Chassis", "Gun_01", "Hull", "Turret_01"):
                for suffix in (".model", ".visual_processed", ".primitives_processed"):
                    relative = Path("vehicles/russian/R144_K_91/collision_client") / f"{module}{suffix}"
                    source_path = output_dir / relative
                    source_path.parent.mkdir(parents=True, exist_ok=True)
                    source_path.write_bytes(f"{module}{suffix}".encode("ascii"))
                    expected.add(relative.as_posix())

            res_mods_version = root / "res_mods" / "0.9.22.0.1"
            created, replaced, unchanged = merge_files._copy_vehicle_resources(
                output_dir, res_mods_version
            )

            installed = {
                path.relative_to(res_mods_version).as_posix()
                for path in (res_mods_version / "vehicles").rglob("*")
                if path.is_file()
            }

        self.assertEqual((created, replaced, unchanged), (12, 0, 0))
        self.assertEqual(installed, expected)

    def test_xml_only_vehicle_resource_copy_never_replaces_model_binaries(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            output_dir = root / "output"
            source_root = output_dir / "vehicles" / "russian" / "TestVehicle"
            source_root.mkdir(parents=True)
            (source_root / "Hull.model").write_bytes(b"new-model")
            (source_root / "metadata.xml").write_text("<metadata />", encoding="utf-8")

            res_mods = root / "res_mods" / "0.9.22.0.1"
            target_model = res_mods / "vehicles" / "russian" / "TestVehicle" / "Hull.model"
            target_model.parent.mkdir(parents=True)
            target_model.write_bytes(b"installed-model")

            created, replaced, unchanged = merge_files._copy_vehicle_resources(
                output_dir, res_mods, xml_only=True
            )

            self.assertEqual((created, replaced, unchanged), (1, 0, 0))
            self.assertEqual(target_model.read_bytes(), b"installed-model")
            self.assertEqual(
                (res_mods / "vehicles" / "russian" / "TestVehicle" / "metadata.xml").read_text(
                    encoding="utf-8"
                ),
                "<metadata />",
            )

    def test_xml_only_gui_resource_copy_installs_every_xml_and_preserves_binaries(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            output_dir = root / "output"
            source_gui = output_dir / "gui"
            (source_gui / "flash" / "techtree").mkdir(parents=True)
            (source_gui / "maps" / "icons" / "vehicle" / "contour").mkdir(parents=True)
            (source_gui / "flash" / "techtree" / "new.xml").write_text(
                "<tree />", encoding="utf-8"
            )
            (source_gui / "flash" / "techtree" / "replace.xml").write_text(
                "<tree new='true' />", encoding="utf-8"
            )
            (source_gui / "flash" / "techtree" / "same.xml").write_text(
                "<tree same='true' />", encoding="utf-8"
            )
            (source_gui / "maps" / "icons" / "vehicle" / "contour" / "metadata.xml").write_text(
                "<metadata />", encoding="utf-8"
            )
            (source_gui / "maps" / "icons" / "vehicle" / "contour" / "icon.png").write_bytes(
                b"new-png"
            )

            res_mods = root / "res_mods" / "0.9.22.0.1"
            gui_target = res_mods / "gui"
            (gui_target / "flash" / "techtree").mkdir(parents=True)
            (gui_target / "flash" / "techtree" / "replace.xml").write_text(
                "<tree old='true' />", encoding="utf-8"
            )
            (gui_target / "flash" / "techtree" / "same.xml").write_text(
                "<tree same='true' />", encoding="utf-8"
            )
            (gui_target / "maps" / "icons" / "vehicle" / "contour").mkdir(parents=True)
            (gui_target / "maps" / "icons" / "vehicle" / "contour" / "icon.png").write_bytes(
                b"installed-png"
            )

            with patch.object(merge_files, "_ensure_contour_hook") as contour_hook:
                created, replaced, unchanged = merge_files._copy_gui_resources(
                    output_dir, res_mods, xml_only=True
                )
                contour_hook.assert_not_called()

            self.assertEqual((created, replaced, unchanged), (2, 1, 1))
            self.assertEqual(
                (gui_target / "flash" / "techtree" / "new.xml").read_text(encoding="utf-8"),
                "<tree />",
            )
            self.assertEqual(
                (gui_target / "flash" / "techtree" / "replace.xml").read_text(encoding="utf-8"),
                "<tree new='true' />",
            )
            self.assertTrue(
                (gui_target / "maps" / "icons" / "vehicle" / "contour" / "metadata.xml").is_file()
            )
            self.assertEqual(
                (gui_target / "maps" / "icons" / "vehicle" / "contour" / "icon.png").read_bytes(),
                b"installed-png",
            )

    def test_clean_install_reports_collision_client_files_written_to_res_mods(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            old_client = root / "Client"
            packages_dir = old_client / "res" / "packages"
            self.make_scripts_package(packages_dir)
            version_root = old_client / "res_mods" / "0.9.22.0.1"
            target_vehicles = version_root / "vehicles"
            target_ussr = version_root / "scripts/item_defs/vehicles/ussr"
            techtree = version_root / "gui/flash/techtree/ussr-tree.xml"
            techtree.parent.mkdir(parents=True)
            techtree.write_bytes(b"must remain unchanged")

            output_dir = root / "output"
            vehicle_root = output_dir / "vehicles/russian/R144_K_91"
            collision_root = vehicle_root / "collision_client"
            expected = set()
            for module in ("Chassis", "Gun_01", "Hull", "Turret_01"):
                for suffix in (".model", ".visual_processed", ".primitives_processed"):
                    path = collision_root / f"{module}{suffix}"
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(f"{module}{suffix}".encode("ascii"))
                    expected.add(
                        (Path("vehicles/russian/R144_K_91/collision_client") / path.name).as_posix()
                    )

            def fake_merge():
                list_path = target_ussr / "list.xml"
                list_root = ET.fromstring(list_path.read_bytes())
                ET.SubElement(list_root, "R144_K_91")
                list_path.write_bytes(ET.tostring(list_root, encoding="utf-8"))
                target_vehicle = target_vehicles / "russian" / "R144_K_91"
                target_vehicle.parent.mkdir(parents=True, exist_ok=True)
                shutil.copytree(vehicle_root, target_vehicle)
                return 0

            with patch.object(merge_files, "run", side_effect=fake_merge), patch.object(
                clean_install, "audit_collision_outputs", return_value=(4, [])
            ):
                result = clean_install.install_clean_ussr_baseline(
                    output_dir,
                    ["R144_K_91"],
                    old_client_dir=old_client,
                    res_mods_version=version_root,
                )

            self.assertEqual(result["installed_collision_models_validated"], 4)
            self.assertEqual(set(result["installed_collision_resources"]), expected)
            self.assertEqual(len(result["installed_collision_resources"]), 12)


    def make_scripts_package(self, packages_dir: Path) -> Path:
        packages_dir.mkdir(parents=True, exist_ok=True)
        package = packages_dir / "scripts.pkg"
        with zipfile.ZipFile(package, "w") as archive:
            archive.writestr(
                "scripts/item_defs/vehicles/ussr/list.xml",
                "<root><R001><id>1</id></R001></root>",
            )
            archive.writestr(
                "scripts/item_defs/vehicles/ussr/components/chassis.xml",
                "<root><ids><StockChassis/></ids><shared/></root>",
            )
            archive.writestr(
                "scripts/item_defs/vehicles/usa/list.xml",
                "<root><US01><id>2</id></US01></root>",
            )
        return package

    def test_conversion_allowlist_comes_only_from_input_csv(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            packages_dir = root / "Tanki" / "res" / "packages"
            packages_dir.mkdir(parents=True)
            with zipfile.ZipFile(packages_dir / "vehicles.pkg", "w") as archive:
                for model_id in ("R144_K_91", "R155_Object_277", "R191_Object_283", "R999_Unrequested"):
                    archive.writestr(
                        f"vehicles/russian/{model_id}/normal/lod0/Hull.model",
                        b"fixture",
                    )

            input_csv = root / "input.csv"
            input_csv.write_text(
                "model_id\nR155_Object_277\nR144_K_91\n",
                encoding="utf-8",
            )
            requested, missing = clean_install.discover_requested_models(input_csv, packages_dir)

        self.assertEqual(requested, ["R155_Object_277", "R144_K_91"])
        self.assertEqual(missing, [])

    def test_clean_conversion_uses_game_packages_and_clears_neighbor_output(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            new_client = root / "Tanki"
            packages_dir = new_client / "res" / "packages"
            packages_dir.mkdir(parents=True)
            with zipfile.ZipFile(packages_dir / "vehicles.pkg", "w") as archive:
                archive.writestr(
                    "vehicles/russian/R144_K_91/normal/lod0/Hull.model",
                    b"source model",
                )

            output_dir = root / "converter" / "output"
            stale_file = output_dir / "stale.bin"
            stale_file.parent.mkdir(parents=True)
            stale_file.write_bytes(b"stale")
            report_path = root / "converter" / "errors" / "conversion.json"
            captured = {}

            def fake_converter(**kwargs):
                captured.update(kwargs)
                self.assertFalse(output_dir.exists())
                kwargs["output_dir"].mkdir(parents=True)
                (kwargs["output_dir"] / "converted.bin").write_bytes(b"converted")
                kwargs["report_path"].parent.mkdir(parents=True, exist_ok=True)
                kwargs["report_path"].write_text(
                    '{"summary":{"complete":1},"vehicles":[]}',
                    encoding="utf-8",
                )
                return 0

            with patch.object(clean_install, "OUTPUT_DIR", output_dir), patch.object(
                clean_install, "CONVERSION_REPORT_PATH", report_path
            ), patch.object(
                clean_install.run_legacy_convert, "main", side_effect=fake_converter
            ):
                result, conversion_report = clean_install.convert_from_installed_packages(
                    new_client,
                    ["R144_K_91"],
                )

            self.assertEqual(result, 0)
            self.assertEqual(conversion_report["summary"]["complete"], 1)
            self.assertEqual(captured["packages_dir"], packages_dir)
            self.assertEqual(captured["output_dir"], output_dir)
            self.assertEqual(captured["extracted_res_root"], new_client / "res")
            self.assertEqual(captured["model_ids"], ["R144_K_91"])
            self.assertNotIn("package_files", captured)
            self.assertNotIn("external_packages", captured)
            self.assertTrue((output_dir / "converted.bin").is_file())
            self.assertFalse(stale_file.exists())

    def test_source_package_list_excludes_every_unrequested_vehicle_zip(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            archive_dir = root / "models"
            archive_dir.mkdir()
            for model_id in ("R144_K_91", "R155_Object_277", "R191_Object_283", "R999_Unrequested"):
                with zipfile.ZipFile(archive_dir / f"{model_id}.zip", "w") as archive:
                    archive.writestr("collision_client/Hull.havok", b"fixture")

            source_scripts = root / "scripts.pkg.source"
            (source_scripts / "scripts/item_defs/vehicles/ussr").mkdir(parents=True)
            (source_scripts / "scripts/item_defs/vehicles/ussr/list.xml").write_text(
                "<root/>", encoding="utf-8"
            )
            work_dir = root / "work"
            with patch.object(clean_install, "MODEL_ARCHIVES_DIR", archive_dir), patch.object(
                clean_install, "XML_SOURCE_ROOT", source_scripts
            ):
                packages = clean_install.build_source_package_list(
                    work_dir,
                    ["R155_Object_277", "R144_K_91"],
                )

        self.assertEqual(
            [path.name for path in packages],
            ["R155_Object_277.zip", "R144_K_91.zip", "scripts.pkg"],
        )

    def test_reads_only_original_ussr_list_and_component_catalogues(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            package = self.make_scripts_package(Path(temp_dir) / "res" / "packages")
            list_xml, components = clean_install.read_original_ussr_baseline(package)

        root = ET.fromstring(list_xml)
        self.assertEqual([child.tag for child in list(root)], ["R001"])
        self.assertEqual(list(components), ["chassis.xml"])
        self.assertIsNotNone(ET.fromstring(components["chassis.xml"]).find("ids/StockChassis"))

    def test_clean_install_replaces_only_vehicles_and_ussr_catalogues(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            old_client = root / "Client"
            packages_dir = old_client / "res" / "packages"
            self.make_scripts_package(packages_dir)
            version_root = old_client / "res_mods" / "0.9.22.0.1"
            target_vehicles = version_root / "vehicles"
            target_components = version_root / "scripts/item_defs/vehicles/ussr/components"
            target_ussr = target_components.parent
            target_vehicles.mkdir(parents=True)
            (target_vehicles / "old-resource.bin").write_bytes(b"old")
            target_components.mkdir(parents=True)
            (target_components / "stale.xml").write_text("<root/>", encoding="utf-8")
            (target_ussr / "list.xml").write_text("<root><Stale/></root>", encoding="utf-8")
            techtree = version_root / "gui/flash/techtree/ussr-tree.xml"
            techtree.parent.mkdir(parents=True)
            techtree.write_bytes(b"must remain unchanged")

            output_dir = root / "output"
            new_vehicle = output_dir / "vehicles/russian/TestVehicle"
            new_vehicle.mkdir(parents=True)
            (new_vehicle / "vehicle.model").write_bytes(b"converted")
            fragment_dir = output_dir / "_chassis"
            fragment_dir.mkdir()
            (fragment_dir / "TestVehicle.xml").write_text("<root/>", encoding="utf-8")

            def fake_merge():
                installed_list = target_ussr / "list.xml"
                list_root = ET.fromstring(installed_list.read_bytes())
                ET.SubElement(list_root, "TestVehicle")
                installed_list.write_bytes(ET.tostring(list_root, encoding="utf-8"))
                installed_vehicle = target_vehicles / "russian" / "TestVehicle"
                installed_vehicle.parent.mkdir(parents=True, exist_ok=True)
                shutil.copytree(new_vehicle, installed_vehicle)
                return 0

            with patch.object(merge_files, "run", side_effect=fake_merge), patch.object(
                clean_install, "audit_collision_outputs", return_value=(1, [])
            ):
                result = clean_install.install_clean_ussr_baseline(
                    output_dir,
                    ["TestVehicle"],
                    old_client_dir=old_client,
                    res_mods_version=version_root,
                )

            self.assertFalse((target_vehicles / "old-resource.bin").exists())
            self.assertTrue((target_vehicles / "russian/TestVehicle/vehicle.model").is_file())
            self.assertFalse((target_components / "stale.xml").exists())
            self.assertTrue((target_components / "chassis.xml").is_file())
            installed_root = ET.fromstring((target_ussr / "list.xml").read_bytes())
            self.assertIsNotNone(installed_root.find("R001"))
            self.assertIsNotNone(installed_root.find("TestVehicle"))
            self.assertEqual(techtree.read_bytes(), b"must remain unchanged")
            self.assertTrue(result["tech_tree_unchanged"])


if __name__ == "__main__":
    unittest.main()
