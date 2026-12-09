import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merge_files import _copy_vehicle_resources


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

    def test_missing_vehicle_output_is_a_noop(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            self.assertEqual(_copy_vehicle_resources(root / "output", root / "res_mods"), (0, 0, 0))


if __name__ == "__main__":
    unittest.main()
