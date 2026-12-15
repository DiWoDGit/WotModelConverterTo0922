import sys
import unittest
from pathlib import Path
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modules.pack_engine import _restore_vehicle_gun_resources


class VehicleGunModelRestorationTests(unittest.TestCase):
    def test_restores_model_resources_for_a_renamed_gun_in_the_same_turret_slot(self):
        current = ET.fromstring(b"""
        <root>
          <turrets0>
            <T-44-100>
              <guns>
                <_85mm_ZiS_S-53>shared
                  <models><undamaged>Gun_03.model</undamaged></models>
                  <hitTester><collisionModelServer>Gun_03.model</collisionModelServer></hitTester>
                </_85mm_ZiS_S-53>
                <_85mm_D5T-85BM>shared
                  <models><undamaged>Gun_04.model</undamaged></models>
                  <hitTester><collisionModelServer>Gun_04.model</collisionModelServer></hitTester>
                </_85mm_D5T-85BM>
                <_100mm_D10T_T_44>shared</_100mm_D10T_T_44>
              </guns>
            </T-44-100>
          </turrets0>
        </root>
        """)
        legacy = ET.fromstring(b"""
        <root>
          <turrets0>
            <T-44-100>
              <guns>
                <_85mm_ZiS_S-53>
                  <models><undamaged>Gun_03.model</undamaged></models>
                  <hitTester><collisionModelServer>Gun_03.model</collisionModelServer></hitTester>
                </_85mm_ZiS_S-53>
                <_85mm_D5T-85BM>
                  <models><undamaged>Gun_04.model</undamaged></models>
                  <hitTester><collisionModelServer>Gun_04.model</collisionModelServer></hitTester>
                </_85mm_D5T-85BM>
                <_100mm_D10T>
                  <models>
                    <undamaged>vehicles/russian/R20_T-44/normal/lod0/Gun_05.model</undamaged>
                    <destroyed>vehicles/russian/R20_T-44/crash/lod0/Gun_05.model</destroyed>
                    <exploded>vehicles/russian/R20_T-44/crash/lod0/Gun_05.model</exploded>
                  </models>
                  <hitTester>
                    <collisionModelServer>vehicles/russian/R20_T-44/collision/Gun_05.model</collisionModelServer>
                    <collisionModelClient>vehicles/russian/R20_T-44/collision_client/Gun_05.model</collisionModelClient>
                  </hitTester>
                </_100mm_D10T>
              </guns>
            </T-44-100>
          </turrets0>
        </root>
        """)

        restored = _restore_vehicle_gun_resources(current, legacy)

        self.assertEqual(restored, 1)
        gun = current.find("./turrets0/T-44-100/guns/_100mm_D10T_T_44")
        self.assertEqual(
            gun.findtext("models/undamaged"),
            "vehicles/russian/R20_T-44/normal/lod0/Gun_05.model",
        )
        self.assertEqual(
            gun.findtext("models/destroyed"),
            "vehicles/russian/R20_T-44/crash/lod0/Gun_05.model",
        )
        self.assertEqual(
            gun.findtext("models/exploded"),
            "vehicles/russian/R20_T-44/crash/lod0/Gun_05.model",
        )
        self.assertEqual(
            gun.findtext("hitTester/collisionModelServer"),
            "vehicles/russian/R20_T-44/collision/Gun_05.model",
        )
        self.assertEqual(
            gun.findtext("hitTester/collisionModelClient"),
            "vehicles/russian/R20_T-44/collision_client/Gun_05.model",
        )

    def test_exact_name_matches_take_priority_over_positional_fallback(self):
        current = ET.fromstring(b"""
        <root><turrets0><Turret_A><guns>
          <Gun_B>shared</Gun_B>
          <Renamed_Gun>shared</Renamed_Gun>
        </guns></Turret_A></turrets0></root>
        """)
        legacy = ET.fromstring(b"""
        <root><turrets0><Turret_A><guns>
          <Old_Gun><models><undamaged>wrong.model</undamaged></models></Old_Gun>
          <Gun_B><models><undamaged>right.model</undamaged></models></Gun_B>
        </guns></Turret_A></turrets0></root>
        """)

        restored = _restore_vehicle_gun_resources(current, legacy)

        self.assertEqual(restored, 1)
        self.assertEqual(
            current.findtext("./turrets0/Turret_A/guns/Gun_B/models/undamaged"),
            "right.model",
        )
        self.assertIsNone(
            current.find("./turrets0/Turret_A/guns/Renamed_Gun/models")
        )

    def test_does_not_guess_a_renamed_gun_when_slot_counts_differ(self):
        current = ET.fromstring(b"""
        <root><turrets0><Turret_A><guns>
          <Renamed_Gun>shared</Renamed_Gun>
        </guns></Turret_A></turrets0></root>
        """)
        legacy = ET.fromstring(b"""
        <root><turrets0><Turret_A><guns>
          <Old_Gun><models><undamaged>not-the-same-gun.model</undamaged></models></Old_Gun>
          <Other_Gun><models><undamaged>other.model</undamaged></models></Other_Gun>
        </guns></Turret_A></turrets0></root>
        """)

        restored = _restore_vehicle_gun_resources(current, legacy)

        self.assertEqual(restored, 0)
        self.assertIsNone(
            current.find("./turrets0/Turret_A/guns/Renamed_Gun/models")
        )


if __name__ == "__main__":
    unittest.main()
