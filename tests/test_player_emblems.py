import sys
import tempfile
import unittest
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modules.extractor import _extract_catalogue_sources
from modules.pack_engine import (
    _filter_catalogue_vehicle_refs,
    _install_filtered_vehicle_catalogues,
)
from modules.xml_converter import load_embedded_legacy_schema


class ExtractedCatalogueSourceTests(unittest.TestCase):
    def test_extracts_only_supported_shared_catalogues_into_extracted(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            package = root / "scripts.pkg"
            with zipfile.ZipFile(package, "w") as archive:
                archive.writestr(
                    "scripts/item_defs/vehicles/ussr/customization.xml",
                    "<root><inscriptions/></root>",
                )
                archive.writestr(
                    "scripts/item_defs/vehicles/common/customization.xml",
                    "<root/>",
                )
                archive.writestr(
                    "scripts/item_defs/vehicles/common/player_emblems.xml",
                    "<root/>",
                )
                archive.writestr(
                    "scripts/item_defs/vehicles/ussr/list.xml",
                    "<root/>",
                )

            extracted = root / "Extracted"
            sources = _extract_catalogue_sources(
                extracted, {"RU": [package]}, ["RU"]
            )

            catalogue_root = extracted / "_catalogues"
            self.assertEqual(len(sources), 3)
            self.assertTrue(
                (catalogue_root / "scripts/item_defs/vehicles/ussr/customization.xml").is_file()
            )
            self.assertTrue(
                (catalogue_root / "scripts/item_defs/vehicles/common/player_emblems.xml").is_file()
            )
            self.assertFalse(
                (catalogue_root / "scripts/item_defs/vehicles/ussr/list.xml").exists()
            )


class CatalogueReferenceFilterTests(unittest.TestCase):
    def test_filters_allow_and_deny_references_and_removes_empty_allow_groups(self):
        source = (
            "<root><inscriptions>"
            "<ussr><allow>R95_Object_907 R98_T44_85</allow>"
            "<deny>R61_Object252_BF R20_T-44</deny></ussr>"
            "<usa><allow>A92_M60</allow></usa>"
            "</inscriptions></root>"
        )
        installed = {("ussr", "R98_T44_85"), ("ussr", "R20_T-44")}

        payload, removed_refs, removed_groups = _filter_catalogue_vehicle_refs(
            source.encode("utf-8"),
            installed,
            description="synthetic customization.xml",
            default_nation="ussr",
        )
        root = ET.fromstring(payload)

        self.assertEqual(root.findtext("inscriptions/ussr/allow"), "R98_T44_85")
        self.assertEqual(root.findtext("inscriptions/ussr/deny"), "R20_T-44")
        self.assertIsNone(root.find("inscriptions/usa"))
        self.assertEqual(removed_refs, 3)
        self.assertEqual(removed_groups, 1)


class CatalogueInstallTests(unittest.TestCase):
    def test_installs_catalogues_from_extracted_without_opening_client_packages(self):
        fixture_root = Path(__file__).resolve().parent / "fixtures" / "xml_demo" / "new" / "scripts.pkg" / "scripts" / "item_defs" / "vehicles"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            extracted = root / "Extracted"
            catalogue_root = extracted / "_catalogues"
            for member in (
                "common/customization.xml",
                "common/player_emblems.xml",
                "ussr/customization.xml",
            ):
                source = fixture_root / member
                target = catalogue_root / "scripts" / "item_defs" / "vehicles" / member
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(source.read_bytes())

            res_mods = root / "res_mods" / "0.9.22.0.1"
            vehicle_list = res_mods / "scripts" / "item_defs" / "vehicles" / "ussr" / "list.xml"
            vehicle_list.parent.mkdir(parents=True)
            vehicle_list.write_text(
                "<root><R98_T44_85><id>0</id></R98_T44_85></root>",
                encoding="utf-8",
            )

            stats = _install_filtered_vehicle_catalogues(
                res_mods, extracted, load_embedded_legacy_schema()
            )

            self.assertEqual(stats[0] + stats[1] + stats[2], 3)
            for member in (
                "common/customization.xml",
                "common/player_emblems.xml",
                "ussr/customization.xml",
            ):
                installed = res_mods / "scripts" / "item_defs" / "vehicles" / member
                self.assertTrue(installed.is_file(), member)
                ET.fromstring(installed.read_bytes())


if __name__ == "__main__":
    unittest.main()
