import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modules import pack_engine
from modules.pack_engine import (
    _copy_gui_resources, _copy_vehicle_resources, _copy_remaining_xml_resources,
)


class VehicleResourceInstallTests(unittest.TestCase):
    def test_copies_nested_resources_and_overwrites_existing_files(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            output_dir = root / "output"
            res_mods = root / "res_mods" / "0.9.22.0.1"
            source = output_dir / "vehicles" / "russian" / "Test" / "collision"
            target = res_mods / "vehicles" / "russian" / "Test" / "collision"
            source.mkdir(parents=True)
            target.mkdir(parents=True)

            (source / "Hull.model").write_bytes(b"new model")
            (source / "Hull.visual_processed").write_bytes(b"new visual")
            (source / "Hull.primitives_processed").write_bytes(b"new primitives")
            (source.parent / "shared.dds").write_bytes(b"texture")
            (target / "Hull.model").write_bytes(b"old model")

            result = _copy_vehicle_resources(output_dir, res_mods)

            self.assertEqual(result, (3, 1, 0))
            self.assertEqual((target / "Hull.model").read_bytes(), b"new model")
            self.assertEqual((target / "Hull.visual_processed").read_bytes(), b"new visual")
            self.assertEqual((target / "Hull.primitives_processed").read_bytes(), b"new primitives")
            self.assertEqual((target.parent / "shared.dds").read_bytes(), b"texture")
            self.assertEqual(_copy_vehicle_resources(output_dir, res_mods), (0, 0, 4))


    def test_copies_vehicle_contour_and_interface_icons_into_res_mods_gui(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            output_dir = root / "output"
            res_mods = root / "res_mods" / "0.9.22.0.1"
            resources = {
                "maps/icons/vehicle/contour/ussr-R155_Object_277.png": b"contour-icon",
                "maps/icons/vehicle/420x307/r155_object_277.png": b"interface-icon",
                "maps/icons/vehicle/small/ussr-R155_Object_277.png": b"small-icon",
            }
            for relative, payload in resources.items():
                source = output_dir / "gui" / relative
                source.parent.mkdir(parents=True, exist_ok=True)
                source.write_bytes(payload)

            result = _copy_gui_resources(output_dir, res_mods)

            self.assertEqual(result, (3, 0, 0))
            for relative, payload in resources.items():
                target = res_mods / "gui" / relative
                self.assertTrue(target.is_file(), relative)
                self.assertEqual(target.read_bytes(), payload)
            self.assertEqual(_copy_gui_resources(output_dir, res_mods), (0, 0, 3))

    def test_missing_gui_output_is_a_noop(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            self.assertEqual(_copy_gui_resources(root / "output", root / "res_mods"), (0, 0, 0))

    def test_missing_collision_model_client_resource_fails_merge_validation(self):
        from modules.pack_engine import _validate_installed_collision_references

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            output_dir = root / "output"
            res_mods = root / "res_mods" / "0.9.22.0.1"
            packages = root / "packages"
            config = output_dir / "scripts" / "item_defs" / "vehicles" / "russian" / "R144_K_91.xml"
            config.parent.mkdir(parents=True)
            packages.mkdir()
            config.write_text(
                "<root><hull><hitTester><collisionModelClient>"
                "vehicles/russian/R144_K_91/collision_client/Hull.model"
                "</collisionModelClient></hitTester></hull></root>",
                encoding="utf-8",
            )

            checked, errors = _validate_installed_collision_references(
                output_dir, res_mods, packages
            )

            self.assertEqual(checked, 0)
            self.assertEqual(len(errors), 1)
            self.assertIn("Hull.model", errors[0])
            self.assertIn("resource is absent", errors[0])

    def test_collision_reference_validator_ignores_configs_without_hit_tester(self):
        from modules.pack_engine import _validate_installed_collision_references

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            output_dir = root / "output"
            config = output_dir / "scripts" / "item_defs" / "vehicles" / "russian" / "R144_K_91.xml"
            config.parent.mkdir(parents=True)
            config.write_text("<root><vehicleType>mediumTank</vehicleType></root>", encoding="utf-8")

            checked, errors = _validate_installed_collision_references(
                output_dir, root / "res_mods", root / "packages"
            )

            self.assertEqual((checked, errors), (0, []))

    def test_xml_only_copies_all_other_staged_xml_but_not_internal_fragments(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            output_dir = root / "output"
            res_mods = root / "res_mods" / "0.9.22.0.1"
            resources = {
                "scripts/extra/definition.xml": b"<definition />",
                "scripts/item_defs/customization/extra.xml": b"<customization />",
                "vehicles/russian/TestVehicle/metadata.xml": b"<metadata />",
                "gui/flash/techtree/extra.xml": b"<tree />",
                "scripts/item_defs/vehicles/russian/TestVehicle.xml": b"<vehicle />",
                "scripts/item_defs/vehicles/russian/extra/nested.xml": b"<nested />",
                "_guns/TestVehicle.xml": b"<guns />",
            }
            for relative, payload in resources.items():
                source = output_dir / relative
                source.parent.mkdir(parents=True, exist_ok=True)
                source.write_bytes(payload)

            created, replaced, unchanged = _copy_remaining_xml_resources(
                output_dir, res_mods
            )

            self.assertEqual((created, replaced, unchanged), (3, 0, 0))
            self.assertEqual(
                (res_mods / "scripts/extra/definition.xml").read_bytes(),
                b"<definition />",
            )
            self.assertEqual(
                (res_mods / "scripts/item_defs/customization/extra.xml").read_bytes(),
                b"<customization />",
            )
            self.assertFalse((res_mods / "vehicles/russian/TestVehicle/metadata.xml").exists())
            self.assertFalse((res_mods / "gui/flash/techtree/extra.xml").exists())
            self.assertFalse(
                (res_mods / "scripts/item_defs/vehicles/russian/TestVehicle.xml").exists()
            )
            self.assertFalse((res_mods / "_guns/TestVehicle.xml").exists())
            self.assertEqual(
                (res_mods / "scripts/item_defs/vehicles/russian/extra/nested.xml").read_bytes(),
                b"<nested />",
            )

    def test_xml_only_run_skips_collision_binary_validations(self):
        from unittest.mock import MagicMock

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            output_dir = root / "output"
            res_mods = root / "res_mods" / "0.9.22.0.1"
            packages = root / "packages"
            output_dir.mkdir()
            res_mods.mkdir(parents=True)
            packages.mkdir()

            logger = MagicMock()
            with (
                patch.object(pack_engine, "configure_file_logger", return_value=logger),
                patch.object(pack_engine, "install_console_tee", return_value=lambda: None),
                patch.object(pack_engine, "install_path_audit", return_value=lambda: None),
                patch.object(pack_engine, "_vehicle_nation_map", return_value={}),
                patch.object(pack_engine, "_component_fragment_records", return_value=([], {})),
                patch.object(pack_engine, "_enrich_chassis_turret_records", return_value={}),
                patch.object(pack_engine, "_install_vehicle_customizations", return_value=([], [], [])),
                patch.object(pack_engine, "_install_player_emblems", return_value=([], [])),
                patch.object(
                    pack_engine, "_validate_installed_collision_resources",
                    side_effect=AssertionError("binary collision validation must be skipped"),
                ) as collision_models,
                patch.object(
                    pack_engine, "_validate_installed_collision_references",
                    side_effect=AssertionError("collision reference validation must be skipped"),
                ) as collision_refs,
            ):
                result = pack_engine.run(
                    output_dir=output_dir,
                    res_mods_version=res_mods,
                    old_packages_dir=packages,
                    source_catalog_dir=root / "source",
                    xml_only=True,
                )

            self.assertEqual(result, 0)
            collision_models.assert_not_called()
            collision_refs.assert_not_called()

    def test_missing_vehicle_output_is_a_noop(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            self.assertEqual(_copy_vehicle_resources(root / "output", root / "res_mods"), (0, 0, 0))


if __name__ == "__main__":
    unittest.main()
