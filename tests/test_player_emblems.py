import sys
import tempfile
import unittest
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modules.pack_engine import (
    SourceMOIndex,
    _base_xml_for_target,
    _install_filtered_player_emblems,
)


class ExtractedOnlySourceTests(unittest.TestCase):
    def test_translation_is_taken_from_extracted_not_stock_scripts_pkg(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            extracted = root / "Extracted"
            extracted_vehicle = extracted / "R144_K_91"
            extracted_vehicle.mkdir(parents=True)
            (extracted_vehicle / "text.po").write_text(
                'msgctxt "vehicle"\n'
                'msgid "Vehicle name"\n'
                'msgstr "Current extracted name"\n',
                encoding="utf-8",
            )

            old_packages = root / "old-client" / "res" / "packages"
            old_packages.mkdir(parents=True)
            with zipfile.ZipFile(old_packages / "scripts.pkg", "w") as archive:
                archive.writestr(
                    "scripts/item_defs/vehicles/ussr/R144_K_91.xml",
                    '<root><userString>Old client value</userString></root>',
                )

            value = SourceMOIndex(extracted).get("vehicle", "R144_K_91")

        self.assertEqual(value.get("Vehicle name"), "Current extracted name")

    def test_new_component_catalogue_ignores_previously_installed_records(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary) / "res_mods" / "scripts" / "components" / "guns.xml"
            target.parent.mkdir(parents=True)
            target.write_text(
                "<root><ids><StockGun>12</StockGun></ids>"
                "<shared><StockGun><weight>999</weight></StockGun></shared></root>",
                encoding="utf-8",
            )
            root = _base_xml_for_target(target)

        self.assertEqual(root.tag, "root")
        self.assertEqual(list(root), [])


class PlayerEmblemPackTests(unittest.TestCase):
    def test_installs_legacy_emblems_filtered_to_installed_vehicle_lists(self):
        with tempfile.TemporaryDirectory() as temporary:
            client_root = Path(temporary) / "legacy-client"
            scripts_package = client_root / "res" / "packages" / "scripts.pkg"
            scripts_package.parent.mkdir(parents=True)
            res_mods = client_root / "res_mods" / "0.9.22.0.1"

            source_xml = (
                "<root>"
                "<group12><allow>ussr:R95_Object_907 ussr:R98_T44_85</allow>"
                "<userString>keep-this-emblem</userString></group12>"
                "<group13><allow>usa:A92_M60</allow></group13>"
                "<group14><userString>unrestricted-emblem</userString></group14>"
                "</root>"
            )
            with zipfile.ZipFile(scripts_package, "w") as archive:
                archive.writestr(
                    "scripts/item_defs/vehicles/common/player_emblems.xml",
                    source_xml,
                )

            ussr_list = res_mods / "scripts" / "item_defs" / "vehicles" / "ussr" / "list.xml"
            ussr_list.parent.mkdir(parents=True)
            ussr_list.write_text(
                "<root><R98_T44_85><id>0</id></R98_T44_85></root>",
                encoding="utf-8",
            )

            status, removed_refs, removed_groups = _install_filtered_player_emblems(
                res_mods, legacy_client_path=client_root
            )

            self.assertEqual(status, "created")
            self.assertEqual(removed_refs, 2)
            self.assertEqual(removed_groups, 1)
            installed = res_mods / "scripts" / "item_defs" / "vehicles" / "common" / "player_emblems.xml"
            root = ET.fromstring(installed.read_bytes())
            self.assertEqual(root.findtext("group12/allow"), "ussr:R98_T44_85")
            self.assertIsNone(root.find("group13"))
            self.assertIsNotNone(root.find("group14"))


if __name__ == "__main__":
    unittest.main()
