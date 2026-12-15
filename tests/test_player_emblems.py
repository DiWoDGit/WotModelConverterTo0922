import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modules.pack_engine import SourceMOIndex, _base_xml_for_target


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


if __name__ == "__main__":
    unittest.main()
