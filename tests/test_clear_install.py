import importlib.util
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path, PurePosixPath
from unittest.mock import patch
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modules import collision_builder, model_converter, pack_engine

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

    def test_no_argument_run_installs_to_legacy_res_mods_without_reading_legacy_packages(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            install_client = root / "legacy-client"
            new_client = root / "new-client"
            packages_dir = new_client / "res" / "packages"
            packages_dir.mkdir(parents=True)
            # A stock package is present as a decoy. The installation process
            # must not inspect it or copy anything from it.
            old_packages = install_client / "res" / "packages"
            old_packages.mkdir(parents=True)
            with zipfile.ZipFile(old_packages / "scripts.pkg", "w") as archive:
                archive.writestr(
                    "scripts/item_defs/vehicles/ussr/list.xml",
                    "<root><StockVehicle><id>1</id></StockVehicle></root>",
                )

            report_path = root / "errors" / "ussr-conversion-report.log"
            selected_ids = ["R144_K_91"]
            conversion_report = {
                "summary": {
                    "external_dependencies_missing": 0,
                    "missing_extracted_sources": [],
                },
                "vehicles": [{"model_id": "R144_K_91", "status": "complete"}],
            }

            def fake_install(output_dir, model_ids, extracted_dir, res_mods_version):
                return {
                    "installed_collision_resources": [
                        "vehicles/russian/R144_K_91/collision_client/Hull.model"
                    ]
                }

            with (
                patch.object(clean_install, "INSTALL_CLIENT_DIR", install_client),
                patch.object(clean_install, "DEFAULT_NEW_CLIENT_DIR", new_client),
                patch.object(clean_install, "DEFAULT_REPORT_PATH", report_path),
                patch.object(sys, "argv", ["test_clear_install.py"]),
                patch.object(
                    clean_install,
                    "discover_requested_models",
                    return_value=(selected_ids, []),
                ),
                patch.object(
                    clean_install,
                    "convert_from_extracted",
                    return_value=(0, conversion_report),
                ) as convert_mock,
                patch.object(
                    clean_install, "audit_collision_outputs", return_value=(1, [])
                ),
                patch.object(
                    clean_install,
                    "install_clean_ussr_output",
                    side_effect=fake_install,
                ) as install_mock,
            ):
                result = clean_install.main()

            self.assertEqual(result, 0)
            convert_mock.assert_called_once_with(
                new_client,
                selected_ids,
                extracted_dir=clean_install.EXTRACTED_DIR,
                converted_dir=clean_install.OUTPUT_DIR,
            )
            install_mock.assert_called_once_with(
                clean_install.OUTPUT_DIR,
                selected_ids,
                extracted_dir=clean_install.EXTRACTED_DIR,
                res_mods_version=install_client / "res_mods" / "0.9.22.0.1",
            )
            log_text = report_path.read_text(encoding="utf-8")
            self.assertIn("Installation: installed", log_text)
            self.assertIn(
                "INSTALLED_COLLISION_RESOURCE "
                "vehicles/russian/R144_K_91/collision_client/Hull.model",
                log_text,
            )

    def test_conversion_reads_new_client_only_during_extraction_then_uses_extracted(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            new_client = root / "new-client"
            packages_dir = new_client / "res" / "packages"
            packages_dir.mkdir(parents=True)
            (packages_dir / "vehicles.pkg").write_bytes(b"new-client source package")

            extracted = root / "Output" / "Extracted"
            converted = root / "Output" / "Converted"
            stale_extracted = extracted / "stale.zip"
            stale_converted = converted / "stale.zip"
            extracted.mkdir(parents=True)
            converted.mkdir(parents=True)
            stale_extracted.write_bytes(b"stale")
            stale_converted.write_bytes(b"stale")
            report_path = root / "errors" / "conversion.json"
            captured = {}

            def fake_extract(**kwargs):
                captured["extract"] = kwargs
                self.assertFalse(stale_extracted.exists())
                kwargs["extracted_dir"].mkdir(parents=True, exist_ok=True)
                source_zip = kwargs["extracted_dir"] / "R144_K_91.zip"
                with zipfile.ZipFile(source_zip, "w") as archive:
                    archive.writestr(
                        "sha.json",
                        '{"files":{"vehicle.xml":"hash"},"metadata":{"nation":"ussr"}}',
                    )
                    archive.writestr("vehicle.xml", "<root />")
                return {
                    "requested": 1,
                    "found": 1,
                    "missing": [],
                    "extracted": 1,
                    "errors": [],
                }

            def fake_convert(**kwargs):
                captured["convert"] = kwargs
                self.assertTrue((kwargs["extracted_dir"] / "R144_K_91.zip").is_file())
                self.assertFalse(stale_converted.exists())
                (kwargs["converted_dir"] / "R144_K_91.zip").write_bytes(b"converted")
                return {
                    "requested": 1,
                    "converted": 1,
                    "unchanged": 0,
                    "partial": [],
                    "missing": [],
                    "no_model": [],
                    "failed": [],
                }

            with (
                patch.object(clean_install, "EXTRACTED_DIR", extracted),
                patch.object(clean_install, "OUTPUT_DIR", converted),
                patch.object(clean_install, "CONVERSION_REPORT_PATH", report_path),
                patch.object(
                    clean_install.run_extractor,
                    "extract_all",
                    side_effect=fake_extract,
                ),
                patch.object(
                    clean_install.run_conversion,
                    "convert_all",
                    side_effect=fake_convert,
                ),
            ):
                result, conversion_report = clean_install.convert_from_extracted(
                    new_client,
                    ["R144_K_91"],
                )

            self.assertEqual(result, 0)
            self.assertEqual(conversion_report["vehicles"], [
                {"model_id": "R144_K_91", "status": "complete"}
            ])
            self.assertEqual(
                captured["extract"]["client_paths"],
                {"RU": new_client},
            )
            self.assertEqual(captured["extract"]["priority"], "RU")
            self.assertEqual(
                captured["convert"]["extracted_dir"],
                extracted,
            )
            self.assertEqual(
                captured["convert"]["converted_dir"],
                converted,
            )
            self.assertNotIn("packages_dir", captured["convert"])
            self.assertTrue((converted / "R144_K_91.zip").is_file())

    def test_conversion_allowlist_comes_only_from_input_csv(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            packages_dir = root / "new-client" / "res" / "packages"
            packages_dir.mkdir(parents=True)
            with zipfile.ZipFile(packages_dir / "vehicles.pkg", "w") as archive:
                for model_id in (
                    "R144_K_91",
                    "R155_Object_277",
                    "R191_Object_283",
                    "R999_Unrequested",
                ):
                    archive.writestr(
                        f"vehicles/russian/{model_id}/normal/lod0/Hull.model",
                        b"fixture",
                    )

            input_csv = root / "input.csv"
            input_csv.write_text(
                "model_id\nR155_Object_277\nR144_K_91\n",
                encoding="utf-8",
            )
            requested, missing = clean_install.discover_requested_models(
                input_csv, packages_dir
            )

        self.assertEqual(requested, ["R155_Object_277", "R144_K_91"])
        self.assertEqual(missing, [])

    def test_source_package_list_excludes_every_unrequested_vehicle_zip(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive_dir = root / "models"
            archive_dir.mkdir()
            for model_id in (
                "R144_K_91",
                "R155_Object_277",
                "R191_Object_283",
                "R999_Unrequested",
            ):
                with zipfile.ZipFile(archive_dir / f"{model_id}.zip", "w") as archive:
                    archive.writestr("collision_client/Hull.havok", b"fixture")

            source_scripts = root / "scripts.pkg.source"
            (source_scripts / "scripts/item_defs/vehicles/ussr").mkdir(parents=True)
            (source_scripts / "scripts/item_defs/vehicles/ussr/list.xml").write_text(
                "<root/>", encoding="utf-8"
            )
            work_dir = root / "work"
            with (
                patch.object(clean_install, "MODEL_ARCHIVES_DIR", archive_dir),
                patch.object(clean_install, "XML_SOURCE_ROOT", source_scripts),
            ):
                packages = clean_install.build_source_package_list(
                    work_dir,
                    ["R155_Object_277", "R144_K_91"],
                )

        self.assertEqual(
            [path.name for path in packages],
            ["R155_Object_277.zip", "R144_K_91.zip", "scripts.pkg"],
        )

    def test_clean_install_generates_fresh_list_and_components_without_stock_entries(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            install_client = root / "legacy-client"
            old_packages = install_client / "res" / "packages"
            old_packages.mkdir(parents=True)
            with zipfile.ZipFile(old_packages / "scripts.pkg", "w") as archive:
                archive.writestr(
                    "scripts/item_defs/vehicles/ussr/list.xml",
                    "<root><StockVehicle><id>1</id></StockVehicle></root>",
                )
                archive.writestr(
                    "scripts/item_defs/vehicles/ussr/components/chassis.xml",
                    "<root><ids><StockChassis>1</StockChassis></ids><shared/></root>",
                )

            version_root = install_client / "res_mods" / "0.9.22.0.1"
            target_vehicles = version_root / "vehicles"
            target_ussr = version_root / "scripts/item_defs/vehicles/ussr"
            target_components = target_ussr / "components"
            target_vehicles.mkdir(parents=True)
            (target_vehicles / "old-resource.bin").write_bytes(b"old")
            target_components.mkdir(parents=True)
            (target_components / "stale.xml").write_text("<root/>", encoding="utf-8")
            (target_ussr / "list.xml").write_text(
                "<root><StaleEntry/></root>", encoding="utf-8"
            )
            techtree = version_root / "gui/flash/techtree/ussr-tree.xml"
            techtree.parent.mkdir(parents=True)
            techtree.write_bytes(b"must remain unchanged")

            extracted = root / "Output" / "Extracted"
            extracted.mkdir(parents=True)
            output_dir = root / "Output" / "Converted"
            vehicle_root = output_dir / "vehicles/russian/TestVehicle"
            vehicle_root.mkdir(parents=True)
            (vehicle_root / "vehicle.model").write_bytes(b"converted vehicle")
            (output_dir / "scripts/item_defs/vehicles/ussr/TestVehicle.xml").parent.mkdir(
                parents=True
            )
            (output_dir / "scripts/item_defs/vehicles/ussr/TestVehicle.xml").write_text(
                "<root/>", encoding="utf-8"
            )
            fragment_dir = output_dir / "_chassis"
            fragment_dir.mkdir()
            (fragment_dir / "TestVehicle.xml").write_text(
                "<root><TestVehicle><id>2</id></TestVehicle></root>",
                encoding="utf-8",
            )

            def fake_merge(**kwargs):
                self.assertEqual(kwargs["extracted_dir"], extracted)
                list_root = ET.Element("root")
                entry = ET.SubElement(list_root, "TestVehicle")
                ET.SubElement(entry, "id").text = "2"
                ET.ElementTree(list_root).write(
                    target_ussr / "list.xml",
                    encoding="utf-8",
                    xml_declaration=True,
                )
                components_root = ET.Element("root")
                ids = ET.SubElement(components_root, "ids")
                ET.SubElement(ids, "TestVehicle").text = "2"
                ET.SubElement(components_root, "shared")
                ET.ElementTree(components_root).write(
                    target_components / "chassis.xml",
                    encoding="utf-8",
                    xml_declaration=True,
                )
                installed_vehicle = target_vehicles / "russian" / "TestVehicle"
                installed_vehicle.parent.mkdir(parents=True, exist_ok=True)
                shutil.copytree(vehicle_root, installed_vehicle)
                return 0

            with (
                patch.object(pack_engine, "run", side_effect=fake_merge),
                patch.object(clean_install, "audit_collision_outputs", return_value=(1, [])),
            ):
                result = clean_install.install_clean_ussr_output(
                    output_dir,
                    ["TestVehicle"],
                    extracted_dir=extracted,
                    res_mods_version=version_root,
                )

            self.assertFalse((target_vehicles / "old-resource.bin").exists())
            self.assertTrue((target_vehicles / "russian/TestVehicle/vehicle.model").is_file())
            self.assertFalse((target_components / "stale.xml").exists())
            self.assertTrue((target_components / "chassis.xml").is_file())
            installed_root = ET.fromstring((target_ussr / "list.xml").read_bytes())
            self.assertEqual(clean_install._direct_entry_names(installed_root), {"testvehicle"})
            self.assertIsNone(installed_root.find("StockVehicle"))
            self.assertEqual(techtree.read_bytes(), b"must remain unchanged")
            self.assertTrue(result["tech_tree_unchanged"])


if __name__ == "__main__":
    unittest.main()
