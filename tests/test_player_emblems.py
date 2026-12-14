import sys
import tempfile
import unittest
import zipfile
from unittest.mock import patch
from pathlib import Path
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modules.pack_engine import (
    LegacyPackageIndex,
    PLAYER_EMBLEMS_MEMBER,
    _active_vehicle_names,
    _install_player_emblems,
    _install_vehicle_customizations,
    _parse_xml,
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
                {"ussr:r01_is", "r01_is", "usa:a01_t1", "a01_t1"},
            )


    def test_installs_customizations_and_filters_nested_vehicle_references(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            res_mods = root / "res_mods" / "0.9.22.0.1"
            self._write_national_list(res_mods, "ussr", ("R01_IS", "R04_T-34"))
            self._write_national_list(res_mods, "usa", ("A01_T1",))

            common_xml = b"""<?xml version="1.0"?>
<root>
  <group><allow>ussr:R01_IS ussr:R95_Object_907</allow><deny>usa:A_missing</deny></group>
  <unrestricted><allow /></unrestricted>
</root>
"""
            nation_xml = b"""<?xml version="1.0"?>
<root>
  <inscriptions>
    <available><allow>R01_IS R95_Object_907 usa:A01_T1</allow><deny>R04_T-34 R_missing</deny></available>
    <obsolete><allow>R95_Object_907</allow><deny>R01_IS</deny></obsolete>
    <unrestricted><allow /></unrestricted>
  </inscriptions>
  <camouflages>
    <available><allow>R04_T-34</allow></available>
    <obsolete><allow>R_missing</allow></obsolete>
  </camouflages>
</root>
"""
            packages = root / "legacy" / "res" / "packages"
            packages.mkdir(parents=True)
            with zipfile.ZipFile(packages / "scripts.pkg", "w") as archive:
                archive.writestr(
                    "scripts/item_defs/vehicles/common/customization.xml",
                    common_xml,
                )
                archive.writestr(
                    "scripts/item_defs/vehicles/ussr/customization.xml",
                    nation_xml,
                )

            package_index = LegacyPackageIndex(packages)
            installed, removed, removed_groups = _install_vehicle_customizations(
                res_mods, package_index
            )

            self.assertEqual(
                installed,
                [
                    "scripts/item_defs/vehicles/common/customization.xml",
                    "scripts/item_defs/vehicles/ussr/customization.xml",
                ],
            )
            common = ET.parse(
                res_mods / "scripts/item_defs/vehicles/common/customization.xml"
            ).getroot()
            self.assertEqual(common.findtext("group/allow"), "ussr:R01_IS")
            self.assertIsNone(common.find("group/deny"))
            self.assertIsNotNone(common.find("unrestricted"))

            nation = ET.parse(
                res_mods / "scripts/item_defs/vehicles/ussr/customization.xml"
            ).getroot()
            self.assertEqual(
                nation.findtext("inscriptions/available/allow"),
                "R01_IS usa:A01_T1",
            )
            self.assertEqual(
                nation.findtext("inscriptions/available/deny"),
                "R04_T-34",
            )
            self.assertIsNone(nation.find("inscriptions/obsolete"))
            self.assertIsNotNone(nation.find("inscriptions/unrestricted"))
            self.assertIsNotNone(nation.find("camouflages/available"))
            self.assertIsNone(nation.find("camouflages/obsolete"))
            self.assertEqual(
                removed_groups,
                [
                    "scripts/item_defs/vehicles/ussr/customization.xml:inscriptions/obsolete",
                    "scripts/item_defs/vehicles/ussr/customization.xml:camouflages/obsolete",
                ],
            )
            self.assertEqual(
                removed,
                [
                    ("scripts/item_defs/vehicles/common/customization.xml:group/allow", "ussr:R95_Object_907"),
                    ("scripts/item_defs/vehicles/common/customization.xml:group/deny", "usa:A_missing"),
                    ("scripts/item_defs/vehicles/ussr/customization.xml:inscriptions/available/allow", "R95_Object_907"),
                    ("scripts/item_defs/vehicles/ussr/customization.xml:inscriptions/available/deny", "R_missing"),
                    ("scripts/item_defs/vehicles/ussr/customization.xml:inscriptions/obsolete/allow", "R95_Object_907"),
                    ("scripts/item_defs/vehicles/ussr/customization.xml:camouflages/obsolete/allow", "R_missing"),
                ],
            )
            with zipfile.ZipFile(packages / "scripts.pkg", "r") as archive:
                self.assertIn(b"R95_Object_907", archive.read(
                    "scripts/item_defs/vehicles/ussr/customization.xml"
                ))


    def test_packed_xml_namespace_aliases_are_normalized(self):
        readable = (
            b'<?xml version="1.0" encoding="utf-8"?>'
            b"<root>"
            b"<xmlns:ussr>ussr</xmlns:ussr>"
            b"<inscriptions><xmlns:usa>usa</xmlns:usa></inscriptions>"
            b"</root>"
        )
        with patch(
            "modules.xml_converter.unpack_xml_with_namespace_recovery",
            return_value=(readable, "bigworld-packed-xml-unpacked"),
        ):
            root = _parse_xml(b"packed-xml-payload", "packed customization")

        self.assertEqual(root.findtext("ussr"), "ussr")
        self.assertEqual(root.findtext("inscriptions/usa"), "usa")
        self.assertEqual([child.tag for child in list(root)], ["ussr", "inscriptions"])


if __name__ == "__main__":
    unittest.main()
