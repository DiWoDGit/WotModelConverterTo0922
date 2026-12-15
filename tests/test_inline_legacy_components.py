import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modules import xml_converter
from modules.xml_converter import (
    load_embedded_legacy_schema,
    transform_component_definition,
    write_vehicle_component_fragments,
)


class InlineLegacyComponentTests(unittest.TestCase):
    def test_shared_chassis_and_turret_refs_expand_to_legacy_inline_definitions(self):
        vehicle = xml_converter._parse_xml(b"""
        <root>
          <chassis><Chassis_Test>shared</Chassis_Test></chassis>
          <turrets0>
            <Turret_Test>
              shared
              <armor><front>250</front></armor>
            </Turret_Test>
          </turrets0>
        </root>
        """)
        chassis = ET.fromstring(
            "<Chassis_Test><id>101</id><weight>12000</weight></Chassis_Test>"
        )
        turret = ET.fromstring(
            """<Turret_Test><id>202</id><weight>3500</weight>
                 <armor><front>200</front><side>80</side></armor>
                 <guns><Gun_Test>shared</Gun_Test></guns>
               </Turret_Test>"""
        )
        index = {
            "__by_nation__": {
                "ussr": {
                    "chassis": {
                        "chassis_test": {"node": chassis, "score": (1, 1, 1)}
                    },
                    "turrets": {
                        "turret_test": {"node": turret, "score": (1, 1, 1)}
                    },
                }
            }
        }
        stats = xml_converter._make_stats()

        xml_converter._restore_inline_id_only_components(vehicle, "ussr", index, stats)

        self.assertEqual(vehicle.findtext("chassis/Chassis_Test/weight"), "12000")
        self.assertEqual(vehicle.findtext("turrets0/Turret_Test/id"), "202")
        self.assertEqual(vehicle.findtext("turrets0/Turret_Test/weight"), "3500")
        # A local override wins, while untouched shared fields are restored.
        self.assertEqual(vehicle.findtext("turrets0/Turret_Test/armor/front"), "250")
        self.assertEqual(vehicle.findtext("turrets0/Turret_Test/armor/side"), "80")
        self.assertEqual(vehicle.findtext("turrets0/Turret_Test/guns/Gun_Test"), "shared")
        self.assertEqual(len(stats["aliases"]), 2)

    def test_unresolved_shared_turret_is_rejected_instead_of_emitted_as_a_marker(self):
        vehicle = xml_converter._parse_xml(
            b"<root><turrets0><Turret_Test>shared</Turret_Test></turrets0></root>"
        )

        with self.assertRaisesRegex(ValueError, "unresolved shared turrets reference"):
            xml_converter._restore_inline_id_only_components(
                vehicle, "ussr", {}, xml_converter._make_stats()
            )

    def test_self_named_component_wrappers_are_flattened_across_slots_and_depths(self):
        vehicle = xml_converter._parse_xml(b"""
        <root>
          <chassis>
            <Chassis_A>
              <Chassis_A>shared</Chassis_A>
              <id>11</id><weight>100</weight>
            </Chassis_A>
          </chassis>
          <turrets1>
            <Turret_B>
              <Turret_B>
                <Turret_B>
                  <id>12</id>
                  <armor><front>50</front></armor>
                </Turret_B>
              </Turret_B>
              <weight>120</weight>
            </Turret_B>
          </turrets1>
          <engines>
            <Engine_A>
              <Engine_A>shared</Engine_A>
              <id>13</id><power>300</power>
            </Engine_A>
          </engines>
        </root>
        """)
        stats = xml_converter._make_stats()

        xml_converter._restore_inline_id_only_components(
            vehicle, "ussr", {}, stats
        )

        chassis = vehicle.find("chassis/Chassis_A")
        turret = vehicle.find("turrets1/Turret_B")
        engine = vehicle.find("engines/Engine_A")
        self.assertIsNotNone(chassis)
        self.assertIsNotNone(turret)
        self.assertIsNotNone(engine)
        self.assertIsNone(chassis.find("Chassis_A"))
        self.assertIsNone(turret.find("Turret_B"))
        self.assertIsNone(engine.find("Engine_A"))
        self.assertEqual(chassis.findtext("weight"), "100")
        self.assertEqual(turret.findtext("id"), "12")
        self.assertEqual(turret.findtext("weight"), "120")
        self.assertEqual(turret.findtext("armor/front"), "50")
        self.assertEqual(engine.findtext("power"), "300")
        self.assertGreaterEqual(
            sum(
                count for key, count in stats["aliases"].items()
                if "nested component wrapper flattened" in key
            ),
            4,
        )

    def test_shared_marker_inside_a_component_wrapper_is_lifted_to_the_slot(self):
        vehicle = xml_converter._parse_xml(b"""
        <root>
          <engines>
            <Engine_A><Engine_A>shared</Engine_A></Engine_A>
          </engines>
        </root>
        """)
        stats = xml_converter._make_stats()

        xml_converter._restore_inline_id_only_components(
            vehicle, "ussr", {}, stats
        )

        self.assertEqual(vehicle.findtext("engines/Engine_A"), "shared")
        self.assertIsNone(vehicle.find("engines/Engine_A/Engine_A"))

    def test_legacy_gun_component_conversion_is_idempotent(self):
        fixture = (
            Path(__file__).parent
            / "fixtures"
            / "xml_demo"
            / "new"
            / "scripts.pkg"
            / "scripts"
            / "item_defs"
            / "vehicles"
            / "czech"
            / "components"
            / "guns.xml"
        )
        source_root = xml_converter._parse_xml(fixture.read_bytes())
        source_gun = source_root.find("./shared/_47mm_Skoda_A11")
        self.assertIsNotNone(source_gun)

        schema = load_embedded_legacy_schema()
        converted = transform_component_definition(source_gun, "guns", "czech", schema)
        converted_again = transform_component_definition(converted, "guns", "czech", schema)

        self.assertEqual(
            ET.tostring(converted_again, encoding="utf-8"),
            ET.tostring(converted, encoding="utf-8"),
        )
        self.assertEqual(converted.findtext("weight"), "400")
        self.assertIsNotNone(converted.find("shots"))
        self.assertIsNotNone(converted.find("recoil/amplitude"))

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
