import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modules.xml_converter import load_embedded_legacy_schema, write_vehicle_component_fragments


class InlineLegacyComponentTests(unittest.TestCase):
    def test_chassis_and_turret_catalog_misses_are_expected_inline_records(self):
        vehicle_xml = b"""
        <root>
          <chassis>
            <Chassis_Test>
              <id>101</id>
              <weight>12000</weight>
            </Chassis_Test>
          </chassis>
          <turrets0>
            <Turret_Test>
              <id>202</id>
              <guns />
            </Turret_Test>
          </turrets0>
        </root>
        """
        group = {
            "model_id": "TestVehicle",
            "config_resources": {
                "vehicle": (
                    PurePosixPath("scripts/item_defs/vehicles/ussr/TestVehicle.xml"),
                    vehicle_xml,
                    "fixture",
                )
            },
        }
        empty_component_index = {
            "__by_nation__": {},
            "__catalog_count__": 0,
            "__definition_count__": 0,
        }

        stdout = io.StringIO()
        stderr = io.StringIO()
        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir)
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                report = write_vehicle_component_fragments(
                    group,
                    empty_component_index,
                    output_dir,
                    load_embedded_legacy_schema(),
                )

            self.assertEqual(
                {item["category"] for item in report},
                {"chassis", "turrets"},
            )
            self.assertTrue(all(item["legacy_validation"]["valid"] for item in report))
            self.assertEqual(stderr.getvalue(), "")
            self.assertIn("[COMPONENT INLINE] TestVehicle: chassis:Chassis_Test", stdout.getvalue())
            self.assertIn("[COMPONENT INLINE] TestVehicle: turrets:Turret_Test", stdout.getvalue())

            chassis_root = ET.parse(output_dir / "_chassis" / "TestVehicle.xml").getroot()
            turret_root = ET.parse(output_dir / "_turrets" / "TestVehicle.xml").getroot()
            self.assertEqual(chassis_root.findtext("Chassis_Test/id"), "101")
            self.assertEqual(turret_root.findtext("Turret_Test/id"), "202")


if __name__ == "__main__":
    unittest.main()
