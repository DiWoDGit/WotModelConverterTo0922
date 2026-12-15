import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modules.component_validation import validate_vehicle_component_references
from modules.xml_converter import (
    _make_stats,
    _restore_component_required_fields,
    load_embedded_legacy_schema,
)


class ComponentValidationTests(unittest.TestCase):
    def test_bigworld_packed_component_catalogue_is_unpacked_before_validation(self):
        vehicle = b"<root><engines><Engine_A>shared</Engine_A></engines></root>"
        packed_catalogue = bytes.fromhex("454ea162") + b"packed-payload"
        readable_catalogue = (
            b"<root><shared><Engine_A><power>300</power></Engine_A></shared></root>"
        )

        with patch(
            "modules.xml_converter.unpack_xml_with_namespace_recovery",
            return_value=(readable_catalogue, "bigworld-packed-xml-unpacked"),
        ) as unpack:
            validate_vehicle_component_references(
                vehicle,
                {"components/engines.xml": packed_catalogue},
            )

        unpack.assert_called_once_with(packed_catalogue)

    def test_all_shared_catalogue_types_require_full_records(self):
        vehicle = b"""<root>
          <engines><Engine_A>shared</Engine_A></engines>
          <radios><Radio_A>shared</Radio_A></radios>
          <fuelTanks><FuelTank_A>shared</FuelTank_A></fuelTanks>
          <turrets0><Turret_A><id>10</id><guns>
            <Gun_A>shared</Gun_A>
          </guns></Turret_A></turrets0>
        </root>"""
        components = {
            "components/engines.xml": b"<root><shared><Engine_A><power>300</power></Engine_A></shared></root>",
            "components/radios.xml": b"<root><shared><Radio_A><distance>500</distance></Radio_A></shared></root>",
            "components/fuelTanks.xml": b"<root><shared><FuelTank_A><capacity>100</capacity></FuelTank_A></shared></root>",
            "components/guns.xml": b"<root><shared><Gun_A><caliber>100</caliber></Gun_A></shared></root>",
        }
        validate_vehicle_component_references(vehicle, components)

    def test_new_shared_gun_gets_minimum_legacy_armor(self):
        schema = load_embedded_legacy_schema()
        root = ET.fromstring(
            "<root><shared><Gun_New><effects>shot_main_mb</effects></Gun_New></shared></root>"
        )
        stats = _make_stats()

        _restore_component_required_fields(root, "components/guns.xml", schema, stats, "ussr")

        self.assertEqual(
            root.findtext("./shared/Gun_New/armor/gun"),
            schema.legacy_defaults.get("gun_armor", "10"),
        )
        self.assertEqual(
            stats["restored_required_fields"]["armor/gun <- embedded legacy default"],
            1,
        )

    def test_existing_shared_gun_armor_is_preserved(self):
        schema = load_embedded_legacy_schema()
        root = ET.fromstring(
            "<root><shared><Gun_New><armor><gun>30</gun></armor></Gun_New></shared></root>"
        )
        stats = _make_stats()

        _restore_component_required_fields(root, "components/guns.xml", schema, stats, "ussr")

        self.assertEqual(root.findtext("./shared/Gun_New/armor/gun"), "30")
        self.assertEqual(stats["restored_required_fields"].get(
            "armor/gun <- embedded legacy default", 0
        ), 0)

    def test_shared_chassis_is_rejected(self):
        vehicle = b"<root><chassis><Chassis_A>shared</Chassis_A></chassis></root>"
        with self.assertRaisesRegex(ValueError, "must keep its complete definition inline"):
            validate_vehicle_component_references(vehicle, {})

    def test_shared_turret_is_rejected_even_when_catalogue_has_a_record(self):
        vehicle = b"<root><turrets0><Turret_A>shared</Turret_A></turrets0></root>"
        components = {
            "components/turrets.xml": b"<root><ids><Turret_A>24</Turret_A></ids><shared><Turret_A><armor>100</armor></Turret_A></shared></root>"
        }
        with self.assertRaisesRegex(ValueError, "ID-only catalogue"):
            validate_vehicle_component_references(vehicle, components)

    def test_missing_shared_definition_is_rejected_for_each_shared_category(self):
        cases = (
            (b"<root><engines><Engine_A>shared</Engine_A></engines></root>", "engines"),
            (b"<root><radios><Radio_A>shared</Radio_A></radios></root>", "radios"),
            (b"<root><fuelTanks><Tank_A>shared</Tank_A></fuelTanks></root>", "fueltanks"),
            (b"<root><turrets0><Turret_A><guns><Gun_A>shared</Gun_A></guns></Turret_A></turrets0></root>", "guns"),
            (b"<root><turrets8><Turret_A><guns><Gun_A>shared</Gun_A></guns></Turret_A></turrets8></root>", "guns"),
        )
        for vehicle, category in cases:
            with self.subTest(category=category):
                with self.assertRaisesRegex(ValueError, category):
                    validate_vehicle_component_references(vehicle, {})

    def test_nested_self_named_component_wrapper_is_rejected_for_all_slots(self):
        cases = (
            b"<root><chassis><Chassis_A><Chassis_A>shared</Chassis_A><id>1</id></Chassis_A></chassis></root>",
            b"<root><turrets8><Turret_A><Turret_A>shared</Turret_A><id>2</id></Turret_A></turrets8></root>",
            b"<root><engines><Engine_A><Engine_A>shared</Engine_A><power>300</power></Engine_A></engines></root>",
            b"<root><turrets1><Turret_A><mount><guns><Gun_A><Gun_A>shared</Gun_A></Gun_A></guns></mount></Turret_A></turrets1></root>",
            b"<root><turrets2><Turret_A><guns><Gun_A><shells><AP><AP>shared</AP></AP></shells></Gun_A></guns></Turret_A></turrets2></root>",
        )
        for vehicle in cases:
            with self.subTest(vehicle=vehicle):
                with self.assertRaisesRegex(ValueError, "nested self-named component wrapper"):
                    validate_vehicle_component_references(vehicle, {})

    def test_nested_gun_shared_reference_is_checked_independent_of_slot_and_depth(self):
        vehicle = b"""<root><turrets8><Turret_A><mount><guns>
          <Gun_A>shared</Gun_A>
        </guns></mount></Turret_A></turrets8></root>"""
        components = {
            "components/guns.xml": b"<root><shared><Gun_A><caliber>100</caliber></Gun_A></shared></root>"
        }
        validate_vehicle_component_references(vehicle, components)

    def test_shared_reference_needs_full_not_id_only_record(self):
        vehicle = b"<root><engines><Engine_A>shared</Engine_A></engines></root>"
        components = {
            "components/engines.xml": b"<root><shared><Engine_A><id>20</id><userString>#x:y</userString></Engine_A></shared></root>"
        }
        with self.assertRaisesRegex(ValueError, "no full definition"):
            validate_vehicle_component_references(vehicle, components)

    def test_shell_shared_reference_resolves_to_direct_root_record(self):
        vehicle = b"""<root><turrets0><Turret_A><guns>
          <Gun_A><shells><AP>shared</AP></shells></Gun_A>
        </guns></Turret_A></turrets0></root>"""
        components = {
            "components/shells.xml": b"<root><AP><caliber>100</caliber></AP></root>",
        }
        validate_vehicle_component_references(vehicle, components)

    def test_missing_shell_shared_reference_is_rejected(self):
        vehicle = b"""<root><turrets1><Turret_A><guns>
          <Gun_A><shells><AP>shared</AP></shells></Gun_A>
        </guns></Turret_A></turrets1></root>"""
        with self.assertRaisesRegex(ValueError, "shells:ap"):
            validate_vehicle_component_references(vehicle, {})

    def test_shell_catalogue_cannot_use_shared_or_ids_containers(self):
        vehicle = b"<root />"
        components = {
            "components/shells.xml": b"<root><shared /><ids /></root>",
        }
        with self.assertRaisesRegex(ValueError, "shell records directly at the root"):
            validate_vehicle_component_references(vehicle, components)

    def test_inline_chassis_and_turrets_are_accepted(self):
        vehicle = b"""<root>
          <chassis>
            <Chassis_A><id>1</id><maxLoad>100</maxLoad></Chassis_A>
          </chassis>
          <turrets0>
            <Turret_A><id>2</id><armor><front>50</front></armor></Turret_A>
          </turrets0>
        </root>"""
        validate_vehicle_component_references(vehicle, {})


if __name__ == "__main__":
    unittest.main()
