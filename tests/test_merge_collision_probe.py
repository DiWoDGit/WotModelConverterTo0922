import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import merge_collision_probe as probe
import model_converter


class CollisionProbeTests(unittest.TestCase):
    def make_model(self, link):
        root = ET.Element("root")
        ET.SubElement(root, "nodelessVisual").text = link
        return model_converter.encode_datasection(root)

    def test_indexes_only_stock_models_with_existing_visual_and_primitives(self):
        with tempfile.TemporaryDirectory() as temp:
            packages = Path(temp)
            package = packages / "vehicles.pkg"
            with zipfile.ZipFile(package, "w") as archive:
                archive.writestr(
                    "res/vehicles/usa/st123/collision_client/Hull.model",
                    self.make_model("vehicles/usa/st123/collision_client/Hull"),
                )
                archive.writestr(
                    "res/vehicles/usa/st123/collision_client/Hull.visual_processed",
                    b"visual",
                )
                archive.writestr(
                    "res/vehicles/usa/st123/collision_client/Hull.primitives_processed",
                    b"bsp2",
                )
                archive.writestr(
                    "res/vehicles/usa/st123/collision_client/Orphan.model",
                    self.make_model("vehicles/usa/st123/collision_client/Orphan"),
                )

            donors = probe.index_stock_collision_models(packages)

            self.assertEqual(len(donors), 1)
            self.assertEqual(donors[0].key, "usa/st123")
            self.assertEqual(sorted(donors[0].models), ["hull.model"])

    def test_random_donor_is_chosen_only_from_best_filename_matches(self):
        donor_a = probe.StockDonor("usa", "st123", {
            "hull.model": probe.StockCollisionModel("Hull.model", None, b"a"),
            "turret.model": probe.StockCollisionModel("Turret.model", None, b"b"),
        })
        donor_b = probe.StockDonor("usa", "st124", {
            "hull.model": probe.StockCollisionModel("Hull.model", None, b"c"),
        })
        target = probe.TargetVehicle("germany", "cx123", Path("."), {"hull.model", "turret.model"})

        replacements = probe.build_collision_replacements([target], [donor_a, donor_b], seed=4)

        self.assertIs(replacements[0].donor, donor_a)
        self.assertEqual(replacements[0].selected_names, ["hull.model", "turret.model"])
        self.assertEqual(replacements[0].matched_names, ["hull.model", "turret.model"])

    def test_replaces_only_model_descriptors_in_output_and_res_mods(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            vehicle_root = root / "output" / "vehicles" / "germany" / "cx123"
            output_collision = vehicle_root / "collision_client"
            installed_collision = root / "res_mods" / "vehicles" / "germany" / "cx123" / "collision_client"
            output_collision.mkdir(parents=True)
            installed_collision.mkdir(parents=True)
            (output_collision / "Hull.model").write_bytes(b"generated-model")
            (output_collision / "Hull.visual_processed").write_bytes(b"keep-output-visual")
            (output_collision / "Hull.primitives_processed").write_bytes(b"keep-output-bsp2")
            (installed_collision / "Hull.visual_processed").write_bytes(b"keep-installed-visual")
            (installed_collision / "Hull.primitives_processed").write_bytes(b"keep-installed-bsp2")

            donor = probe.StockDonor("usa", "st123", {
                "hull.model": probe.StockCollisionModel("Hull.model", None, b"stock-model")
            })
            target = probe.TargetVehicle("germany", "cx123", vehicle_root, {"hull.model"})
            replacement = probe.Replacement(
                target, donor, ["hull.model"], [("Hull.model", b"stock-model")], ["hull.model"]
            )

            report = probe.apply_collision_replacements(
                [replacement],
                output_dir=root / "output",
                res_mods_version=root / "res_mods",
            )

            self.assertEqual(report["files_written"], 1)
            self.assertEqual((output_collision / "Hull.model").read_bytes(), b"stock-model")
            self.assertEqual((installed_collision / "Hull.model").read_bytes(), b"stock-model")
            self.assertEqual((output_collision / "Hull.visual_processed").read_bytes(), b"keep-output-visual")
            self.assertEqual((output_collision / "Hull.primitives_processed").read_bytes(), b"keep-output-bsp2")
            self.assertEqual((installed_collision / "Hull.visual_processed").read_bytes(), b"keep-installed-visual")
            self.assertEqual((installed_collision / "Hull.primitives_processed").read_bytes(), b"keep-installed-bsp2")

    def test_discovers_custom_target_even_without_generated_collision_model(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "vehicles"
            (root / "germany" / "cx123").mkdir(parents=True)
            (root / "usa" / "st123").mkdir(parents=True)

            targets = probe.discover_target_vehicles(root.parent)

            self.assertEqual(
                [(target.nation, target.vehicle_id, target.model_names) for target in targets],
                [("germany", "cx123", set()), ("usa", "st123", set())],
            )


    def test_dry_run_skips_regular_merge_and_does_not_write(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            output = root / "output"
            res_mods = root / "res_mods"
            (output / "vehicles" / "germany" / "cx123").mkdir(parents=True)
            res_mods.mkdir()

            donor = probe.StockDonor("usa", "st123", {
                "hull.model": probe.StockCollisionModel("Hull.model", None, b"stock-model")
            })

            with patch.object(probe.merge_files, "OUTPUT_DIR", output), \
                 patch.object(probe.merge_files, "RES_MODS_VERSION", res_mods), \
                 patch.object(probe.merge_files, "OLD_PACKAGES_DIR", root / "packages"), \
                 patch.object(probe.merge_files, "run") as regular_merge, \
                 patch.object(probe, "index_stock_collision_models", return_value=[donor]):
                result = probe.run(seed=1, dry_run=True)

            regular_merge.assert_not_called()
            self.assertEqual(result, 0)
            self.assertFalse((output / "vehicles" / "germany" / "cx123" / "collision_client" / "Hull.model").exists())
            self.assertFalse((res_mods / "vehicles" / "germany" / "cx123" / "collision_client" / "Hull.model").exists())


if __name__ == "__main__":
    unittest.main()
