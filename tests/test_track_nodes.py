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
        ("root", "chassis", "*", "groundNodes"),
        ("root", "chassis", "*", "groundNodes", "group"),
        ("root", "chassis", "*", "groundNodes", "group", "template"),
        ("root", "chassis", "*", "groundNodes", "group", "startIndex"),
        ("root", "chassis", "*", "groundNodes", "group", "count"),
        ("root", "chassis", "*", "groundNodes", "group", "isLeft"),
        ("root", "chassis", "*", "groundNodes", "group", "minOffset"),
        ("root", "chassis", "*", "groundNodes", "group", "maxOffset"),
    }
    schema.paths = {"vehicle": paths}
    schema.tags = {
        "vehicle": {
            "root", "chassis", "trackThickness", "trackNodes",
            "maxAmplitude", "node", "name", "groundNodes", "group",
            "template", "startIndex", "count", "isLeft", "minOffset", "maxOffset",
        }
    }
    schema.attributes = {"vehicle": {}}
    schema.tag_values = {"vehicle": {}}
    return schema


class TrackNodesTests(unittest.TestCase):
    def test_embedded_legacy_schema_uses_ground_node_groups(self):
        schema = load_embedded_legacy_schema()
        self.assertIn(
            ("root", "chassis", "*", "groundNodes", "group"),
            schema.paths["vehicle"],
        )
        self.assertNotIn(
            ("root", "chassis", "*", "groundNodes", "node"),
            schema.paths["vehicle"],
        )

    def test_modern_ground_nodes_are_converted_to_legacy_left_and_right_groups(self):
        source = ET.fromstring(
            """
            <root>
              <chassis>
                <Chassis_Test>
                  <groundNodes>
                    <node>
                      <name>Track_L0</name>
                      <collisionSamplesCount>1</collisionSamplesCount>
                      <isLeft>true</isLeft>
                      <minOffset>-0.06</minOffset>
                      <maxOffset>0.06</maxOffset>
                      <trackPairIdx>0</trackPairIdx>
                    </node>
                    <node>
                      <name>Track_L1</name>
                      <collisionSamplesCount>1</collisionSamplesCount>
                      <isLeft>true</isLeft>
                      <minOffset>-0.06</minOffset>
                      <maxOffset>0.06</maxOffset>
                      <trackPairIdx>0</trackPairIdx>
                    </node>
                    <node>
                      <name>Track_R0</name>
                      <collisionSamplesCount>1</collisionSamplesCount>
                      <isLeft>false</isLeft>
                      <minOffset>-0.06</minOffset>
                      <maxOffset>0.06</maxOffset>
                      <trackPairIdx>0</trackPairIdx>
                    </node>
                    <node>
                      <name>Track_R1</name>
                      <collisionSamplesCount>1</collisionSamplesCount>
                      <isLeft>false</isLeft>
                      <minOffset>-0.06</minOffset>
                      <maxOffset>0.06</maxOffset>
                      <trackPairIdx>0</trackPairIdx>
                    </node>
                  </groundNodes>
                </Chassis_Test>
              </chassis>
            </root>
            """
        )
        schema = minimal_vehicle_schema()
        stats = _make_stats()

        _flatten_modern_wrappers(source, (), stats)
        converted = _filter_node(source, (), "vehicle", schema, stats)

        ground_nodes = converted.find("./chassis/Chassis_Test/groundNodes")
        self.assertEqual(len(ground_nodes.findall("node")), 0)
        groups = ground_nodes.findall("group")
        self.assertEqual(len(groups), 2)
        self.assertEqual(
            [
                (
                    group.findtext("template"),
                    group.findtext("startIndex"),
                    group.findtext("count"),
                    group.findtext("isLeft"),
                    group.findtext("minOffset"),
                    group.findtext("maxOffset"),
                )
                for group in groups
            ],
            [
                ("Track_L", "0", "2", "true", "-0.06", "0.06"),
                ("Track_R", "0", "2", "false", "-0.06", "0.06"),
            ],
        )
        self.assertEqual(
            stats["aliases"][
                "groundNodes/node -> groundNodes/group (template/index ranges)"
            ],
            2,
        )
        self.assertEqual(
            stats["consumed_source_paths"]["groundNodes/node -> groundNodes/group"],
            4,
        )
        self.assertEqual(
            validate_legacy_xml(
                ET.tostring(converted, encoding="utf-8"),
                schema,
                "scripts/item_defs/vehicles/ussr/Test.xml",
            )["valid"],
            True,
        )

    def test_ground_node_index_gaps_are_split_into_separate_legacy_groups(self):
        source = ET.fromstring(
            """
            <root>
              <chassis>
                <Chassis_Test>
                  <groundNodes>
                    <node><name>Track_L0</name><isLeft>true</isLeft><minOffset>-0.1</minOffset><maxOffset>0.07</maxOffset></node>
                    <node><name>Track_L2</name><isLeft>true</isLeft><minOffset>-0.1</minOffset><maxOffset>0.07</maxOffset></node>
                  </groundNodes>
                </Chassis_Test>
              </chassis>
            </root>
            """
        )
        schema = minimal_vehicle_schema()
        stats = _make_stats()

        _flatten_modern_wrappers(source, (), stats)
        converted = _filter_node(source, (), "vehicle", schema, stats)
        groups = converted.findall("./chassis/Chassis_Test/groundNodes/group")

        self.assertEqual(
            [(group.findtext("startIndex"), group.findtext("count")) for group in groups],
            [("0", "1"), ("2", "1")],
        )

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
