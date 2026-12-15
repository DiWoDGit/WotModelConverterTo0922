import sys
import tempfile
import unittest
from pathlib import Path
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modules.conversion import _promote_shared_modules


class PromoteSharedModulesTests(unittest.TestCase):
    def test_full_gun_catalogue_record_is_kept_and_vehicle_overrides_are_applied(self):
        with tempfile.TemporaryDirectory() as temporary:
            vehicle_dir = Path(temporary)
            components = vehicle_dir / "components"
            components.mkdir()

            vehicle_xml = b"""<root>
  <turrets0>
    <Turret_Test>
      <id>11</id>
      <armor><front>200</front></armor>
      <guns>
        <Gun_Test>shared
          <maxAmmo>25</maxAmmo>
          <pitchLimits><maxPitch>-5 10</maxPitch></pitchLimits>
          <models>
            <undamaged>vehicles/russian/R144_K_91/normal/lod0/Gun_01.model</undamaged>
            <destroyed>vehicles/russian/R144_K_91/crash/lod0/Gun_01.model</destroyed>
            <exploded>vehicles/russian/R144_K_91/crash/lod0/Gun_01.model</exploded>
            <sets><R144_K_91_3dst_MT><undamaged>skin/Gun_01.model</undamaged></R144_K_91_3dst_MT></sets>
          </models>
          <hitTester>
            <collisionModelServer>vehicles/russian/R144_K_91/collision/Gun_01.model</collisionModelServer>
            <collisionModelClient>vehicles/russian/R144_K_91/collision_client/Gun_01.model</collisionModelClient>
          </hitTester>
        </Gun_Test>
      </guns>
    </Turret_Test>
  </turrets0>
</root>
"""
            guns_xml = b"""<root>
  <Gun_Test>
    <id>22</id>
    <userString>#ussr_vehicles:Gun_Test</userString>
    <weight>4300</weight>
    <maxAmmo>40</maxAmmo>
    <recoil><amplitude>0.6</amplitude><recoilEffect>large</recoilEffect></recoil>
    <shots><Shell_Test><speed>1000</speed></Shell_Test></shots>
    <pitchLimits><maxPitch>0 5 1 5</maxPitch></pitchLimits>
  </Gun_Test>
</root>
"""
            turrets_xml = b"""<root><ids><Turret_Test>11</Turret_Test></ids><shared /></root>"""
            (vehicle_dir / "vehicle.xml").write_bytes(vehicle_xml)
            shells_xml = b"""<root>
  <Shell_Test><id>30</id><caliber>130</caliber></Shell_Test>
</root>
"""
            (components / "guns.xml").write_bytes(guns_xml)
            (components / "turrets.xml").write_bytes(turrets_xml)
            (components / "shells.xml").write_bytes(shells_xml)

            _promote_shared_modules(vehicle_dir)

            guns_root = ET.parse(components / "guns.xml").getroot()
            gun = guns_root.find("shared/Gun_Test")
            self.assertIsNotNone(gun)
            self.assertEqual(gun.findtext("id"), "22")
            self.assertEqual(gun.findtext("weight"), "4300")
            self.assertEqual(gun.findtext("maxAmmo"), "25")
            self.assertEqual(gun.findtext("recoil/amplitude"), "0.6")
            self.assertEqual(gun.findtext("recoil/recoilEffect"), "large")
            self.assertEqual(gun.findtext("shots/Shell_Test/speed"), "1000")
            self.assertEqual(gun.findtext("pitchLimits/maxPitch"), "-5 10")
            # Gun models and collision are tied to the owning vehicle, not to
            # the shared gun catalogue.
            self.assertIsNone(gun.find("models"))
            self.assertIsNone(gun.find("hitTester"))

            vehicle_root = ET.parse(vehicle_dir / "vehicle.xml").getroot()
            turret = vehicle_root.find("turrets0/Turret_Test")
            self.assertEqual(turret.findtext("armor/front"), "200")
            vehicle_gun = turret.find("guns/Gun_Test")
            self.assertEqual(vehicle_gun.text, "shared")
            self.assertEqual(
                vehicle_gun.findtext("models/undamaged"),
                "vehicles/russian/R144_K_91/normal/lod0/Gun_01.model",
            )
            self.assertEqual(
                vehicle_gun.findtext("models/sets/R144_K_91_3dst_MT/undamaged"),
                "skin/Gun_01.model",
            )
            self.assertEqual(
                vehicle_gun.findtext("hitTester/collisionModelServer"),
                "vehicles/russian/R144_K_91/collision/Gun_01.model",
            )
            self.assertEqual(
                vehicle_gun.findtext("hitTester/collisionModelClient"),
                "vehicles/russian/R144_K_91/collision_client/Gun_01.model",
            )

            # Turret records are ID-only in the old component catalogue. Their
            # full configuration must remain inline in vehicle.xml.
            self.assertEqual((components / "turrets.xml").read_bytes(), turrets_xml)
            # Shell catalogues in 0.9.22 use direct root records, never <shared>.
            self.assertEqual((components / "shells.xml").read_bytes(), shells_xml)

    def test_complete_inline_gun_is_used_when_no_catalogue_record_exists(self):
        with tempfile.TemporaryDirectory() as temporary:
            vehicle_dir = Path(temporary)
            (vehicle_dir / "vehicle.xml").write_text(
                """<root><turrets0><Turret_Test><guns>
                  <Gun_Inline><weight>900</weight><maxAmmo>12</maxAmmo></Gun_Inline>
                </guns></Turret_Test></turrets0></root>""",
                encoding="utf-8",
            )

            _promote_shared_modules(vehicle_dir)

            guns_root = ET.parse(vehicle_dir / "components" / "guns.xml").getroot()
            self.assertEqual(guns_root.findtext("shared/Gun_Inline/weight"), "900")
            self.assertEqual(guns_root.findtext("shared/Gun_Inline/maxAmmo"), "12")


if __name__ == "__main__":
    unittest.main()
