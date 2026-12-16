import json
import sys
import tempfile
import unittest
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modules.extractor import _extract_catalogue_sources
from modules.pack_engine import (
    _copy_remaining_xml_resources,
    _filter_catalogue_vehicle_refs,
    _install_filtered_vehicle_catalogues,
)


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
                    "scripts/item_defs/vehicles/ussr/list.xml",
                    "<root/>",
                )
                archive.writestr(
                    "scripts/item_defs/vehicles/common/player_emblems.xml",
                    "<root><group12><allow>ussr:R95_Object_907</allow></group12></root>",
                )
                archive.writestr(
                    "scripts/item_defs/customization/styles/list.xml",
                    "<root><itemGroup><style><id>31653</id>"
                    "<texture>gui/maps/vehicles/styles/146/test.png</texture>"
                    "<texture>vehicles/russian/Camouflage/test.dds</texture>"
                    "</style></itemGroup></root>",
                )
                archive.writestr(
                    "res/gui/maps/vehicles/styles/146/test.png",
                    b"style texture bytes",
                )
                archive.writestr(
                    "res/vehicles/russian/Camouflage/test.dds",
                    b"camouflage texture bytes",
                )
                archive.writestr(
                    "scripts/item_defs/customization/attachments/list.xml",
                    "<root><itemGroup><attachment><id>18001</id></attachment></itemGroup></root>",
                )
                archive.writestr(
                    "scripts/item_defs/customization/styles/list.dds",
                    b"not XML and must not be extracted",
                )

            extracted = root / "Extracted"
            sources = _extract_catalogue_sources(
                extracted, {"RU": [package]}, ["RU"]
            )

            catalogue_root = extracted / "_catalogues"
            self.assertEqual(len(sources), 4)
            self.assertTrue(
                (catalogue_root / "scripts/item_defs/vehicles/ussr/customization.xml").is_file()
            )
            self.assertTrue(
                (catalogue_root / "scripts/item_defs/vehicles/common/player_emblems.xml").is_file()
            )
            self.assertTrue(
                (catalogue_root / "scripts/item_defs/customization/styles/list.xml").is_file()
            )
            self.assertTrue(
                (catalogue_root / "scripts/item_defs/customization/attachments/list.xml").is_file()
            )
            self.assertFalse(
                (catalogue_root / "scripts/item_defs/customization/styles/list.dds").exists()
            )
            self.assertFalse(
                (catalogue_root / "scripts/item_defs/vehicles/ussr/list.xml").exists()
            )
            asset_root = extracted / "_catalogue_resources"
            self.assertEqual(
                (asset_root / "gui/maps/vehicles/styles/146/test.png").read_bytes(),
                b"style texture bytes",
            )
            self.assertEqual(
                (asset_root / "vehicles/russian/Camouflage/test.dds").read_bytes(),
                b"camouflage texture bytes",
            )
            asset_manifest = json.loads(
                (asset_root / "manifest.json").read_text(encoding="utf-8")
            )
            self.assertEqual(asset_manifest["referenced"], 2)
            self.assertEqual(len(asset_manifest["extracted"]), 2)
            self.assertEqual(asset_manifest["missing"], [])


class ExtractedCataloguePackagingTests(unittest.TestCase):
    def test_source_catalogues_are_not_installed_as_game_resources(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            output = root / "Output"
            extracted_catalogue = (
                output / "Extracted" / "_catalogues" / "scripts"
                / "item_defs" / "customization" / "styles" / "list.xml"
            )
            extracted_catalogue.parent.mkdir(parents=True)
            extracted_catalogue.write_text(
                "<root><itemGroup><style><id>31653</id></style></itemGroup></root>",
                encoding="utf-8",
            )
            converted_resource = (
                output / "scripts" / "client" / "gui" / "resource.xml"
            )
            converted_resource.parent.mkdir(parents=True)
            converted_resource.write_text("<root/>", encoding="utf-8")

            destination = root / "res_mods" / "0.9.22.0.1"
            stats = _copy_remaining_xml_resources(output, destination)

            self.assertEqual(sum(stats), 1)
            self.assertFalse(
                (destination / "Extracted" / "_catalogues" / "scripts"
                 / "item_defs" / "customization" / "styles" / "list.xml").exists()
            )
            self.assertTrue(
                (destination / "scripts" / "client" / "gui" / "resource.xml").is_file()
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

    def test_filters_common_player_emblem_references_with_explicit_nation(self):
        source = (
            "<root>"
            "<group12><allow>ussr:R95_Object_907</allow></group12>"
            "<group13><allow>ussr:R95_Object_907 ussr:R98_T44_85</allow></group13>"
            "</root>"
        )
        installed = {("ussr", "R98_T44_85")}

        payload, removed_refs, removed_groups = _filter_catalogue_vehicle_refs(
            source.encode("utf-8"),
            installed,
            description="scripts/item_defs/vehicles/common/player_emblems.xml",
        )
        root = ET.fromstring(payload)

        self.assertIsNone(root.find("group12"))
        self.assertEqual(root.findtext("group13/allow"), "ussr:R98_T44_85")
        self.assertEqual(removed_refs, 2)
        self.assertEqual(removed_groups, 1)


class CatalogueInstallTests(unittest.TestCase):
    def test_installs_catalogues_from_extracted_without_opening_client_packages(self):
        fixture_root = Path(__file__).resolve().parent / "fixtures" / "xml_demo" / "new" / "scripts.pkg" / "scripts" / "item_defs" / "vehicles"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            extracted = root / "Extracted"
            catalogue_root = extracted / "_catalogues"
            for member in (
                "ussr/customization.xml",
            ):
                source = fixture_root / member
                target = catalogue_root / "scripts" / "item_defs" / "vehicles" / member
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(source.read_bytes())

            common_emblems = (
                catalogue_root / "scripts" / "item_defs" / "vehicles" / "common" / "player_emblems.xml"
            )
            common_emblems.parent.mkdir(parents=True, exist_ok=True)
            common_emblems.write_text(
                "<root><group12><allow>ussr:R95_Object_907</allow></group12>"
                "<group13><allow>ussr:R98_T44_85</allow></group13></root>",
                encoding="utf-8",
            )

            res_mods = root / "res_mods" / "0.9.22.0.1"
            vehicle_list = res_mods / "scripts" / "item_defs" / "vehicles" / "ussr" / "list.xml"
            vehicle_list.parent.mkdir(parents=True)
            vehicle_list.write_text(
                "<root><R98_T44_85><id>0</id></R98_T44_85></root>",
                encoding="utf-8",
            )

            stats = _install_filtered_vehicle_catalogues(
                res_mods, extracted
            )

            self.assertEqual(stats[0] + stats[1] + stats[2], 2)
            installed = (
                res_mods / "scripts" / "item_defs" / "vehicles" / "ussr" / "customization.xml"
            )
            self.assertTrue(installed.is_file())
            root = ET.fromstring(installed.read_bytes())
            installed_refs = {("ussr", "R98_T44_85")}
            for node in root.iter():
                if node.tag not in {"allow", "deny"}:
                    continue
                for token in (node.text or "").split():
                    nation, separator, vehicle = token.partition(":")
                    if not separator:
                        nation, vehicle = "ussr", token
                    self.assertIn((nation.casefold(), vehicle.casefold()), installed_refs)

            installed_emblems = (
                res_mods / "scripts" / "item_defs" / "vehicles" / "common" / "player_emblems.xml"
            )
            self.assertTrue(installed_emblems.is_file())
            emblems_root = ET.fromstring(installed_emblems.read_bytes())
            self.assertIsNone(emblems_root.find("group12"))
            self.assertEqual(
                emblems_root.findtext("group13/allow"), "ussr:R98_T44_85"
            )


if __name__ == "__main__":
    unittest.main()
