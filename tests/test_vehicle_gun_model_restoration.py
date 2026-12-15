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
                  <unlocks>
                    <gun>_100mm_LB-1<cost>19100</cost></gun>
                  </unlocks>
                  <maxAmmo>56</maxAmmo>
                  <pitchLimits>
                    <minPitch>0 -23 1 -23</minPitch>
                    <maxPitch>0 7 0.380783 7 0.444444 5 0.555556 5 0.619218 7 1 7</maxPitch>
                  </pitchLimits>
                  <armor>
                    <armor_1>190<vehicleDamageFactor>0.0</vehicleDamageFactor></armor_1>
                    <armor_2>180<vehicleDamageFactor>0.0</vehicleDamageFactor></armor_2>
                    <gun>40</gun>
                  </armor>
                  <shotDispersionRadius>0.42</shotDispersionRadius>
                  <reloadTime>9.1</reloadTime>
                  <shotDispersionFactors>
                    <turretRotation>0.14</turretRotation>
                    <afterShot>4.0</afterShot>
                    <whileGunDamaged>2.0</whileGunDamaged>
                  </shotDispersionFactors>
                  <aimingTime>2.9</aimingTime>
                  <invisibilityFactorAtShot>0.22</invisibilityFactorAtShot>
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
        self.assertEqual(gun.findtext("maxAmmo"), "56")
        self.assertEqual(gun.findtext("armor/armor_1"), "190")
        self.assertEqual(gun.findtext("armor/armor_1/vehicleDamageFactor"), "0.0")
        self.assertEqual(gun.findtext("armor/armor_2"), "180")
        self.assertEqual(gun.findtext("armor/gun"), "40")
        self.assertEqual(gun.findtext("reloadTime"), "9.1")
        self.assertEqual(gun.findtext("shotDispersionFactors/afterShot"), "4.0")

    def test_merges_missing_children_into_an_existing_legacy_section(self):
        current = ET.fromstring(b"""
        <root><turrets0><Turret_A><guns>
          <Gun><armor><armor_1>190</armor_1></armor></Gun>
        </guns></Turret_A></turrets0></root>
        """)
        legacy = ET.fromstring(b"""
        <root><turrets0><Turret_A><guns>
          <Gun><armor>
            <armor_1>190<vehicleDamageFactor>0.0</vehicleDamageFactor></armor_1>
            <armor_2>180<vehicleDamageFactor>0.0</vehicleDamageFactor></armor_2>
          </armor></Gun>
        </guns></Turret_A></turrets0></root>
        """)

        restored = _restore_vehicle_gun_resources(current, legacy)

        self.assertEqual(restored, 1)
        self.assertEqual(
            current.findtext("./turrets0/Turret_A/guns/Gun/armor/armor_1/vehicleDamageFactor"),
            "0.0",
        )
        self.assertEqual(
            current.findtext("./turrets0/Turret_A/guns/Gun/armor/armor_2"),
            "180",
        )

    def test_restores_a_gun_referenced_by_unlocks_when_missing_from_current_turret(self):
        current = ET.fromstring(b"""
        <root><turrets0><BT-5_cylindrical><guns>
          <_45mm_20K>shared
            <unlocks><gun>_23mm_VJA<cost>140</cost></gun></unlocks>
            <models><undamaged>Gun_02.model</undamaged></models>
            <hitTester><collisionModelServer>Gun_02.model</collisionModelServer></hitTester>
          </_45mm_20K>
        </guns></BT-5_cylindrical></turrets0></root>
        """)
        legacy = ET.fromstring(b"""
        <root><turrets0><BT-5_cylindrical><guns>
          <_45mm_20K>
            <unlocks><gun>_23mm_VJA<cost>140</cost></gun></unlocks>
            <models><undamaged>Gun_02.model</undamaged></models>
            <hitTester><collisionModelServer>Gun_02.model</collisionModelServer></hitTester>
          </_45mm_20K>
          <_23mm_VJA>
            <maxAmmo>300</maxAmmo>
            <armor><armor_1>25</armor_1><gun>10</gun></armor>
            <models>
              <undamaged>vehicles/russian/R03_BT-7/normal/lod0/Gun_01.model</undamaged>
            </models>
            <hitTester>
              <collisionModelServer>vehicles/russian/R03_BT-7/collision/Gun_01.model</collisionModelServer>
            </hitTester>
          </_23mm_VJA>
        </guns></BT-5_cylindrical></turrets0></root>
        """)

        restored = _restore_vehicle_gun_resources(current, legacy)

        self.assertEqual(restored, 1)
        unlocked_gun = current.find(
            "./turrets0/BT-5_cylindrical/guns/_23mm_VJA"
        )
        self.assertIsNotNone(unlocked_gun)
        self.assertEqual(unlocked_gun.findtext("maxAmmo"), "300")
        self.assertEqual(unlocked_gun.findtext("armor/armor_1"), "25")
        self.assertEqual(
            unlocked_gun.findtext("models/undamaged"),
            "vehicles/russian/R03_BT-7/normal/lod0/Gun_01.model",
        )
        self.assertEqual(
            unlocked_gun.findtext("hitTester/collisionModelServer"),
            "vehicles/russian/R03_BT-7/collision/Gun_01.model",
        )

        # A second conversion pass must not duplicate the restored gun.
        self.assertEqual(_restore_vehicle_gun_resources(current, legacy), 0)
        self.assertEqual(
            len(current.findall("./turrets0/BT-5_cylindrical/guns/_23mm_VJA")),
            1,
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
