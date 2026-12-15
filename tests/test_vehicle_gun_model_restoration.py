import sys
import tempfile
import unittest
from pathlib import Path
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modules.conversion import _promote_shared_modules


class VehicleGunSourceTests(unittest.TestCase):
    def test_vehicle_specific_gun_models_and_collision_stay_in_extracted_vehicle_xml(self):
        with tempfile.TemporaryDirectory() as temporary:
            vehicle = Path(temporary)
            components = vehicle / "components"
            components.mkdir()
            (vehicle / "vehicle.xml").write_text(
                """<root><turrets0><Turret_A><guns>
                  <Gun_A>shared
                    <models><undamaged>vehicles/russian/Test/Gun.model</undamaged></models>
                    <hitTester>
                      <collisionModelClient>vehicles/russian/Test/collision_client/Gun.model</collisionModelClient>
                    </hitTester>
                  </Gun_A>
                </guns></Turret_A></turrets0></root>""",
                encoding="utf-8",
            )
            (components / "guns.xml").write_text(
                "<root><Gun_A><weight>1000</weight><maxAmmo>25</maxAmmo></Gun_A></root>",
                encoding="utf-8",
            )

            _promote_shared_modules(vehicle)

            vehicle_root = ET.parse(vehicle / "vehicle.xml").getroot()
            gun = vehicle_root.find("turrets0/Turret_A/guns/Gun_A")
            catalogue = ET.parse(components / "guns.xml").getroot()

        self.assertEqual(
            gun.findtext("models/undamaged"),
            "vehicles/russian/Test/Gun.model",
        )
        self.assertEqual(
            gun.findtext("hitTester/collisionModelClient"),
            "vehicles/russian/Test/collision_client/Gun.model",
        )
        shared = catalogue.find("shared/Gun_A")
        self.assertEqual(shared.findtext("weight"), "1000")
        self.assertIsNone(shared.find("models"))
        self.assertIsNone(shared.find("hitTester"))


if __name__ == "__main__":
    unittest.main()
