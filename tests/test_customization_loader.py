import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modules.customization_library import (
    LEGACY_CUSTOMIZATION_LIBRARY,
    NO_LEGACY_CUSTOMIZATION_COUNTERPART,
)
from modules.customization_loader import load_customization_library


class CustomizationLibraryTests(unittest.TestCase):
    def test_registry_is_based_on_legacy_catalogue_families(self):
        old_root = (
            Path(__file__).resolve().parent
            / "fixtures" / "xml_demo" / "old" / "scripts.pkg"
            / "scripts" / "item_defs" / "customization"
        )
        self.assertTrue(old_root.is_dir())
        for spec in LEGACY_CUSTOMIZATION_LIBRARY.values():
            self.assertTrue(
                any(
                    (old_root / target.replace("{nation}", "ussr")).is_file()
                    for target in spec.legacy_targets
                ),
                spec.source_category,
            )

        self.assertIn("projection_decals", NO_LEGACY_CUSTOMIZATION_COUNTERPART)
        self.assertIn("attachments", NO_LEGACY_CUSTOMIZATION_COUNTERPART)

    def test_loader_indexes_records_and_resolves_style_dependencies(self):
        with tempfile.TemporaryDirectory() as temporary:
            extracted = Path(temporary) / "Extracted"
            root = (
                extracted / "_catalogues" / "scripts" / "item_defs"
                / "customization"
            )
            (root / "camouflages").mkdir(parents=True)
            (root / "paints").mkdir(parents=True)
            (root / "decals").mkdir(parents=True)
            (root / "styles").mkdir(parents=True)
            (root / "attachments").mkdir(parents=True)
            (root / "priceGroups").mkdir(parents=True)

            (root / "camouflages" / "list.xml").write_text(
                "<root><itemGroup><name>camo</name>"
                "<camouflage><id>100</id><texture>camo.dds</texture></camouflage>"
                "</itemGroup></root>",
                encoding="utf-8",
            )
            (root / "paints" / "list.xml").write_text(
                "<root><itemGroup><paint><id>200</id></paint></itemGroup></root>",
                encoding="utf-8",
            )
            (root / "decals" / "list.xml").write_text(
                "<root><itemGroup><decal><id>300</id></decal></itemGroup></root>",
                encoding="utf-8",
            )
            (root / "styles" / "list.xml").write_text(
                "<root><itemGroup><name>test style</name><style><id>400</id>"
                "<outfits><outfit><paints><item><id>200</id></item></paints>"
                "<camouflages><item><id>100</id></item></camouflages>"
                "<decals><item><id>300</id></item></decals></outfit></outfits>"
                "</style></itemGroup></root>",
                encoding="utf-8",
            )
            common = (
                extracted / "_catalogues" / "scripts" / "item_defs"
                / "vehicles" / "common"
            )
            common.mkdir(parents=True)
            (common / "player_emblems.xml").write_text(
                "<root><auto><emblems><ussr_star><id>1</id>"
                "<texName>gui/maps/vehicles/decals/ussr_star.dds</texName>"
                "</ussr_star></emblems></auto></root>",
                encoding="utf-8",
            )
            (common / "customization.xml").write_text(
                "<root><armorColor>1 2 3 4</armorColor></root>",
                encoding="utf-8",
            )
            ussr = (
                extracted / "_catalogues" / "scripts" / "item_defs"
                / "vehicles" / "ussr"
            )
            ussr.mkdir(parents=True)
            (ussr / "customization.xml").write_text("<root/>", encoding="utf-8")
            (root / "attachments" / "list.xml").write_text(
                "<root><itemGroup><attachment><id>900</id></attachment>"
                "</itemGroup></root>",
                encoding="utf-8",
            )
            (root / "priceGroups" / "list.xml").write_text(
                "<root><priceGroup><id>500</id><name>paint price</name>"
                "</priceGroup></root>",
                encoding="utf-8",
            )

            library = load_customization_library(extracted)
            self.assertEqual(library.get("styles", "400").group_name, "test style")
            self.assertEqual(library.get("pricegroups", "500").group_name, "paint price")
            self.assertEqual(library.get("player_emblems", "1").group_name, "auto")
            self.assertEqual(
                library.report["vehicle_catalogues"]["player_emblems"]["indexed_ids"],
                1,
            )
            self.assertTrue(
                library.report["vehicle_catalogues"]["common_customization"]["valid"]
            )
            self.assertEqual(
                library.report["vehicle_catalogues"]["national_customization"]["valid"],
                1,
            )
            self.assertEqual(
                library.get("camouflages", "100").source_path, "camouflages/list.xml"
            )
            report = library.report
            self.assertEqual(report["xml_files"], 6)
            self.assertEqual(report["style_references_checked"], 3)
            self.assertEqual(report["unresolved_style_references"], [])
            self.assertEqual(
                report["categories"]["attachments"]["status"],
                "no-confirmed-legacy-counterpart",
            )
            self.assertEqual(
                report["categories"]["styles"]["legacy_targets"],
                list(LEGACY_CUSTOMIZATION_LIBRARY["styles"].legacy_targets),
            )

    def test_loader_indexes_full_new_client_customization_fixture(self):
        fixture_root = (
            Path(__file__).resolve().parent
            / "fixtures" / "xml_demo" / "new" / "scripts.pkg"
        )
        report = load_customization_library(fixture_root).report

        self.assertGreater(report["xml_files"], 4000)
        self.assertEqual(report["valid_xml_files"], report["xml_files"])
        self.assertEqual(report["invalid_xml_files"], [])
        self.assertGreater(report["categories"]["styles"]["indexed_ids"], 0)
        self.assertGreater(report["categories"]["paints"]["indexed_ids"], 0)
        self.assertGreater(report["categories"]["decals"]["indexed_ids"], 0)
        self.assertGreater(report["categories"]["pricegroups"]["indexed_ids"], 0)
        self.assertGreater(
            report["vehicle_catalogues"]["player_emblems"]["indexed_ids"], 0
        )
        self.assertTrue(
            report["vehicle_catalogues"]["common_customization"]["valid"]
        )
        self.assertGreater(
            report["vehicle_catalogues"]["national_customization"]["files"], 0
        )

    def test_loader_reports_fields_missing_from_legacy_schema(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = (
                Path(temporary) / "_catalogues" / "scripts" / "item_defs"
                / "customization"
            )
            (root / "camouflages").mkdir(parents=True)
            (root / "camouflages" / "list.xml").write_text(
                "<root><itemGroup><camouflage><id>51</id>"
                "<tilingSettings><type>relative</type><factor>2 2</factor>"
                "</tilingSettings></camouflage></itemGroup></root>",
                encoding="utf-8",
            )

            report = load_customization_library(Path(temporary)).report
            unknown = {
                item["path"]
                for item in report["unmatched_legacy_reference_paths"]["camouflages"]
            }
            self.assertIn("root/itemGroup/camouflage/tilingSettings", unknown)
            self.assertIn(
                "root/itemGroup/camouflage/tilingSettings/type", unknown
            )

    def test_loader_reports_unresolved_style_references_and_conflicting_ids(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = (
                Path(temporary) / "_catalogues" / "scripts" / "item_defs"
                / "customization"
            )
            (root / "paints").mkdir(parents=True)
            (root / "styles").mkdir(parents=True)
            (root / "paints" / "list.xml").write_text(
                "<root><itemGroup><paint><id>20</id><color>1</color></paint>"
                "</itemGroup></root>",
                encoding="utf-8",
            )
            (root / "paints" / "extra.xml").write_text(
                "<root><itemGroup><paint><id>20</id><color>2</color></paint>"
                "</itemGroup></root>",
                encoding="utf-8",
            )
            (root / "styles" / "list.xml").write_text(
                "<root><itemGroup><style><id>40</id><outfits><outfit>"
                "<paints><item><id>999</id></item></paints>"
                "</outfit></outfits></style></itemGroup></root>",
                encoding="utf-8",
            )

            report = load_customization_library(Path(temporary)).report
            self.assertEqual(len(report["conflicting_ids"]), 1)
            self.assertEqual(len(report["unresolved_style_references"]), 1)
            self.assertEqual(
                report["unresolved_style_references"][0]["target_id"], "999"
            )

    def test_loader_verifies_extracted_resource_assets(self):
        import hashlib
        import json

        with tempfile.TemporaryDirectory() as temporary:
            extracted = Path(temporary)
            root = (
                extracted / "_catalogues" / "scripts" / "item_defs"
                / "customization" / "styles"
            )
            root.mkdir(parents=True)
            (root / "list.xml").write_text(
                "<root><itemGroup><style><id>10</id></style></itemGroup></root>",
                encoding="utf-8",
            )
            asset_root = extracted / "_catalogue_resources"
            asset = asset_root / "gui" / "maps" / "style.dds"
            asset.parent.mkdir(parents=True)
            payload = b"dds test payload"
            asset.write_bytes(payload)
            (asset_root / "manifest.json").write_text(
                json.dumps({
                    "referenced": 2,
                    "extracted": [{
                        "path": "gui/maps/style.dds",
                        "size": len(payload),
                        "sha256": hashlib.sha256(payload).hexdigest(),
                    }],
                    "missing": ["gui/maps/missing.dds"],
                }),
                encoding="utf-8",
            )

            report = load_customization_library(extracted).report
            self.assertEqual(report["resources"]["referenced"], 2)
            self.assertEqual(report["resources"]["extracted"], 1)
            self.assertEqual(report["resources"]["verified"], 1)
            self.assertEqual(
                report["resources"]["missing_in_source"], ["gui/maps/missing.dds"]
            )
            self.assertEqual(report["resources"]["missing_on_disk"], [])
            self.assertEqual(report["resources"]["integrity_errors"], [])

    def test_loader_reports_malformed_xml_instead_of_skipping_it(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = (
                Path(temporary) / "_catalogues" / "scripts" / "item_defs"
                / "customization" / "styles"
            )
            root.mkdir(parents=True)
            (root / "list.xml").write_text("<root><style>", encoding="utf-8")

            report = load_customization_library(Path(temporary)).report
            self.assertEqual(len(report["invalid_xml_files"]), 1)
            self.assertEqual(report["valid_xml_files"], 0)


if __name__ == "__main__":
    unittest.main()
