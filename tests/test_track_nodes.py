import sys
import unittest
from pathlib import Path
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from xml_converter import (
    LegacySchema,
    _filter_node,
    _flatten_modern_wrappers,
    _make_stats,
    load_embedded_legacy_schema,
    validate_legacy_xml,
)


def minimal_vehicle_schema():
    schema = LegacySchema()
    paths = {
        ("root",),
        ("root", "chassis"),
        ("root", "chassis", "*"),
        ("root", "chassis", "*", "trackThickness"),
        ("root", "chassis", "*", "trackNodes"),
        ("root", "chassis", "*", "trackNodes", "maxAmplitude"),
        ("root", "chassis", "*", "trackNodes", "node"),
        ("root", "chassis", "*", "trackNodes", "node", "name"),
    }
    schema.paths = {"vehicle": paths}
    schema.tags = {
        "vehicle": {
            "root", "chassis", "trackThickness", "trackNodes",
            "maxAmplitude", "node", "name",
        }
    }
    schema.attributes = {"vehicle": {}}
    schema.tag_values = {"vehicle": {}}
    return schema


class TrackNodesTests(unittest.TestCase):
    def test_embedded_legacy_schema_places_track_thickness_at_chassis_level(self):
        schema = load_embedded_legacy_schema()
        self.assertIn(
            ("root", "chassis", "*", "trackThickness"),
            schema.paths["vehicle"],
        )
        self.assertNotIn(
            ("root", "chassis", "*", "trackNodes", "trackThickness"),
            schema.paths["vehicle"],
        )

    def test_track_pair_is_flattened_and_thickness_moves_to_chassis(self):
        source = ET.fromstring(
            """
            <root>
              <chassis>
                <Chassis_Test>
                  <trackNodes>
                    <trackPair>
                      <trackPairIdx>0</trackPairIdx>
                      <trackThickness>-0.0288139991</trackThickness>
                      <maxAmplitude>0.1</maxAmplitude>
                      <node>
                        <trackPairIdx>0</trackPairIdx>
                        <name>Track_VD_L0</name>
                      </node>
                    </trackPair>
                  </trackNodes>
                </Chassis_Test>
              </chassis>
            </root>
            """
        )
        schema = minimal_vehicle_schema()
        stats = _make_stats()

        _flatten_modern_wrappers(source, (), stats)
        converted = _filter_node(source, (), "vehicle", schema, stats)

        chassis = converted.find("./chassis/Chassis_Test")
        track_nodes = chassis.find("trackNodes")
        self.assertIsNotNone(track_nodes)
        self.assertIsNone(track_nodes.find("trackPair"))
        self.assertEqual(chassis.findtext("trackThickness"), "-0.0288139991")
        self.assertIsNone(track_nodes.find("trackThickness"))
        self.assertEqual(track_nodes.findtext("maxAmplitude"), "0.1")
        self.assertEqual(track_nodes.findtext("node/name"), "Track_VD_L0")
        self.assertIsNone(track_nodes.find("node/trackPairIdx"))
        self.assertEqual(
            stats["aliases"]["trackNodes/trackPair -> trackNodes (flatten)"],
            1,
        )
        self.assertEqual(
            stats["aliases"]["trackNodes/trackPair/trackThickness -> chassis/trackThickness"],
            1,
        )

    def test_different_track_pair_thickness_values_are_not_guessed(self):
        source = ET.fromstring(
            """
            <root>
              <chassis>
                <Chassis_Test>
                  <trackNodes>
                    <trackPair>
                      <trackPairIdx>0</trackPairIdx>
                      <trackThickness>-0.02</trackThickness>
                    </trackPair>
                    <trackPair>
                      <trackPairIdx>1</trackPairIdx>
                      <trackThickness>-0.03</trackThickness>
                    </trackPair>
                  </trackNodes>
                </Chassis_Test>
              </chassis>
            </root>
            """
        )
        schema = minimal_vehicle_schema()
        stats = _make_stats()

        _flatten_modern_wrappers(source, (), stats)
        converted = _filter_node(source, (), "vehicle", schema, stats)

        chassis = converted.find("./chassis/Chassis_Test")
        self.assertIsNone(chassis.find("trackThickness"))
        self.assertEqual(
            stats["removed_reasons"][
                "multiple trackPair trackThickness values cannot be represented by one legacy chassis field"
            ],
            2,
        )

    def validate_chassis(self, chassis_xml):
        xml = (
            "<root><chassis><Chassis_Test>"
            + chassis_xml
            + "</Chassis_Test></chassis></root>"
        ).encode("utf-8")
        return validate_legacy_xml(
            xml,
            minimal_vehicle_schema(),
            "scripts/item_defs/vehicles/ussr/Test.xml",
        )

    def test_validator_rejects_missing_track_thickness(self):
        report = self.validate_chassis(
            "<trackNodes><enable>true</enable></trackNodes>"
        )
        key = "chassis[Chassis_Test]/trackThickness"
        self.assertEqual(report["bad_required_fields"].get(key), 1)

    def test_validator_rejects_non_numeric_track_thickness(self):
        report = self.validate_chassis(
            "<trackNodes><enable>true</enable></trackNodes>"
            "<trackThickness>not-a-number</trackThickness>"
        )
        key = "chassis[Chassis_Test]/trackThickness"
        self.assertEqual(report["bad_required_fields"].get(key), 1)

    def test_validator_accepts_numeric_track_thickness(self):
        report = self.validate_chassis(
            "<trackNodes><enable>true</enable></trackNodes>"
            "<trackThickness>-0.0288139991</trackThickness>"
        )
        key = "chassis[Chassis_Test]/trackThickness"
        self.assertNotIn(key, report["bad_required_fields"])


if __name__ == "__main__":
    unittest.main()
