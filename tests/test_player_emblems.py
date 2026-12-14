import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modules.pack_engine import (
    LegacyPackageIndex,
    PLAYER_EMBLEMS_MEMBER,
    _active_vehicle_names,
    _install_player_emblems,
)


class PlayerEmblemVehicleFilterTests(unittest.TestCase):
    def _write_national_list(self, res_mods: Path, nation: str, vehicle_names: tuple[str, ...]) -> None:
        root = ET.Element("root")
        for index, vehicle_name in enumerate(vehicle_names):
            entry = ET.SubElement(root, vehicle_name)
            ET.SubElement(entry, "id").text = str(index)
        target = res_mods / "scripts" / "item_defs" / "vehicles" / nation / "list.xml"
        target.parent.mkdir(parents=True, exist_ok=True)
        ET.ElementTree(root).write(target, encoding="utf-8", xml_declaration=True)

    def test_installs_legacy_catalogue_and_removes_only_unavailable_vehicle_references(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            res_mods = root / "res_mods" / "0.9.22.0.1"
            self._write_national_list(
                res_mods, "ussr", ("R01_IS", "R04_T-34")
            )
            self._write_national_list(
                res_mods, "usa", ("A01_T1",)
            )

            source_xml = b"""<?xml version="1.0" encoding="utf-8"?>
<root>
  <group12>
    <allow>ussr:R95_Object_907 ussr:R01_IS usa:A01_T1</allow>
    <deny>usa:Missing_Vehicle ussr:R04_T-34</deny>
    <emblems><emblem><id>1201</id><texName>special/sticker.dds</texName></emblem></emblems>
  </group12>
  <group13><allow>ussr:R04_T-34</allow></group13>
  <group14><allow>ussr:R95_Object_907</allow><emblems><emblem><id>1401</id></emblem></emblems></group14>
</root>
"""
            packages = root / "legacy" / "res" / "packages"
            packages.mkdir(parents=True)
            with zipfile.ZipFile(packages / "scripts.pkg", "w") as archive:
                archive.writestr(PLAYER_EMBLEMS_MEMBER, source_xml)

            package_index = LegacyPackageIndex(packages)
            removed, removed_groups = _install_player_emblems(res_mods, package_index)

            target = res_mods / PLAYER_EMBLEMS_MEMBER
            self.assertTrue(target.is_file())
            installed = ET.parse(target).getroot()
            self.assertEqual(
                installed.findtext("group12/allow"),
                "ussr:R01_IS usa:A01_T1",
            )
            self.assertEqual(
                installed.findtext("group12/deny"),
                "ussr:R04_T-34",
            )
            self.assertEqual(
                installed.findtext("group13/allow"),
                "ussr:R04_T-34",
            )
            self.assertIsNone(installed.find("group14"))
            self.assertEqual(removed_groups, ["group14"])
            self.assertEqual(
                installed.findtext("group12/emblems/emblem/id"),
                "1201",
            )
            self.assertEqual(
                removed,
                [
                    ("group12/allow", "ussr:R95_Object_907"),
                    ("group12/deny", "usa:Missing_Vehicle"),
                    ("group14/allow", "ussr:R95_Object_907"),
                ],
            )

            # The original package data remains unchanged for subsequent runs.
            with zipfile.ZipFile(packages / "scripts.pkg", "r") as archive:
                self.assertIn(b"ussr:R95_Object_907", archive.read(PLAYER_EMBLEMS_MEMBER))

    def test_active_vehicle_names_are_taken_from_all_national_lists(self):
        with tempfile.TemporaryDirectory() as temporary:
            res_mods = Path(temporary) / "res_mods" / "0.9.22.0.1"
            self._write_national_list(res_mods, "ussr", ("R01_IS",))
            self._write_national_list(res_mods, "usa", ("A01_T1",))

            self.assertEqual(
                _active_vehicle_names(res_mods),
                {"ussr:r01_is", "usa:a01_t1"},
            )


if __name__ == "__main__":
    unittest.main()
