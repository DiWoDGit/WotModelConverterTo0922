import sys
import unittest
from pathlib import Path
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from xml_converter import LegacySchema, _filter_node, _make_stats, validate_legacy_xml


def minimal_vehicle_schema():
    schema = LegacySchema()
    paths = {
        ("root",),
        ("root", "chassis"),
        ("root", "chassis", "*"),
        ("root", "chassis", "*", "trackNodes"),
        ("root", "chassis", "*", "trackNodes", "trackThickness"),
        ("root", "chassis", "*", "trackNodes", "maxAmplitude"),
        ("root", "chassis", "*", "trackNodes", "node"),
        ("root", "chassis", "*", "trackNodes", "node", "name"),
    }
    schema.paths = {"vehicle": paths}
    schema.tags = {
        "vehicle": {
            "root", "chassis", "trackNodes", "trackThickness",
            "maxAmplitude", "node", "name",
        }
    }
    schema.attributes = {"vehicle": {}}
    schema.tag_values = {"vehicle": {}}
    return schema


class TrackNodesTests(unittest.TestCase):
    def test_track_pair_is_flattened_inside_track_nodes(self):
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

        converted = _filter_node(source, (), "vehicle", schema, stats)

        track_nodes = converted.find("./chassis/Chassis_Test/trackNodes")
        self.assertIsNotNone(track_nodes)
        self.assertIsNone(track_nodes.find("trackPair"))
        self.assertEqual(track_nodes.findtext("trackThickness"), "-0.0288139991")
        self.assertEqual(track_nodes.findtext("maxAmplitude"), "0.1")
        self.assertEqual(track_nodes.findtext("node/name"), "Track_VD_L0")
        self.assertIsNone(track_nodes.find("node/trackPairIdx"))
        self.assertEqual(
            stats["aliases"]["trackNodes/trackPair -> trackNodes (flatten)"],
            1,
        )

    def validate_track_nodes(self, track_nodes_xml):
        xml = (
            "<root><chassis><Chassis_Test>"
            + track_nodes_xml
            + "</Chassis_Test></chassis></root>"
        ).encode("utf-8")
        return validate_legacy_xml(
            xml,
            minimal_vehicle_schema(),
            "scripts/item_defs/vehicles/ussr/Test.xml",
        )

    def test_validator_rejects_missing_track_thickness(self):
        report = self.validate_track_nodes("<trackNodes><enable>true</enable></trackNodes>")
        key = "chassis[Chassis_Test]/trackNodes/trackThickness"
        self.assertEqual(report["bad_required_fields"].get(key), 1)

    def test_validator_rejects_non_numeric_track_thickness(self):
        report = self.validate_track_nodes(
            "<trackNodes><trackThickness>not-a-number</trackThickness></trackNodes>"
        )
        key = "chassis[Chassis_Test]/trackNodes/trackThickness"
        self.assertEqual(report["bad_required_fields"].get(key), 1)

    def test_validator_accepts_numeric_track_thickness(self):
        report = self.validate_track_nodes(
            "<trackNodes><trackThickness>-0.0288139991</trackThickness></trackNodes>"
        )
        key = "chassis[Chassis_Test]/trackNodes/trackThickness"
        self.assertNotIn(key, report["bad_required_fields"])


if __name__ == "__main__":
    unittest.main()
