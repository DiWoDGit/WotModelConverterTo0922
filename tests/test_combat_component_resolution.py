import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modules.xml_converter import _raise_on_unresolved_combat_components


class CombatComponentResolutionTests(unittest.TestCase):
    def test_missing_shared_gun_definition_fails_conversion(self):
        with self.assertRaisesRegex(ValueError, "guns:_130mm_M_65"):
            _raise_on_unresolved_combat_components(
                "R155_Object_277",
                ["radios:R113M", "guns:_130mm_M_65"],
            )

    def test_missing_shared_turret_definition_fails_conversion(self):
        with self.assertRaisesRegex(ValueError, "turrets:Turret_1_R155_Object_277"):
            _raise_on_unresolved_combat_components(
                "R155_Object_277",
                ["turrets:Turret_1_R155_Object_277"],
            )

    def test_non_combat_metadata_does_not_trigger_combat_failure(self):
        _raise_on_unresolved_combat_components(
            "R155_Object_277",
            ["radios:R113M", "fueltanks:Large"],
        )

    def test_resolved_vehicle_has_no_unresolved_entries(self):
        _raise_on_unresolved_combat_components("R155_Object_277", [])


if __name__ == "__main__":
    unittest.main()
