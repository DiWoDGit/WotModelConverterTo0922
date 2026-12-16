import sys
import tempfile
import unittest
from pathlib import Path
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modules.customization_converter import convert_customization_catalogues
from modules.pack_engine import _copy_customization_resources


class CustomizationConverterTests(unittest.TestCase):
    def test_converts_supported_legacy_shaped_fields_and_reports_drops(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "Extracted" / "_catalogues" / "scripts" / "item_defs" / "customization"
            output = root / "Output"

            samples = {
                "camouflages": (
                    "<root><itemGroup><userString>#camo</userString><historical>1</historical>"
                    "<priceGroup>camouflages 50g</priceGroup><camouflage><id>31635</id>"
                    "<texture>vehicles/russian/Camouflage/test.dds</texture>"
                    "<scales>1.2 1 0.7</scales><tilingSettings><type>relative</type>"
                    "<factor>2 2</factor></tilingSettings><rotation><HULL>1</HULL></rotation>"
                    "</camouflage></itemGroup></root>"
                ),
                "decals": (
                    "<root><itemGroup><type>emblem</type><priceGroup>emblems 25g</priceGroup>"
                    "<decal><id>15561</id><texture>gui/maps/vehicles/decals/test.dds</texture>"
                    "<mirror>true</mirror></decal></itemGroup></root>"
                ),
                "modifications": (
                    "<root><itemGroup><historical>0</historical><priceGroup>modifications 300g</priceGroup>"
                    "<modification><id>1</id><effects><effect><type>paint_age</type>"
                    "<value>0.3</value></effect></effects></modification></itemGroup></root>"
                ),
                "paints": (
                    "<root><itemGroup><name>paint group</name><paint><id>31591</id>"
                    "<texture>gui/maps/vehicles/repaints/test.png</texture><color>1 2 3 255</color>"
                    "<gloss>0.5</gloss><metallic>0.2</metallic></paint></itemGroup></root>"
                ),
                "styles": (
                    "<root><itemGroup><style><id>31489</id><outfits><outfit><season>all</season>"
                    "<paints><item><id>31591</id><appliedTo>20753</appliedTo></item></paints>"
                    "<projection_decals><item><id>999</id></item></projection_decals>"
                    "</outfit></outfits><itemFilters><projection_decal/></itemFilters>"
                    "</style></itemGroup></root>"
                ),
                "priceGroups": (
                    "<root><priceGroup><id>42</id><name>paints 20g</name><tags>paints</tags>"
                    "<price>20<gold/></price><notInShop>False</notInShop></priceGroup>"
                    "<priceGroup><id>43</id><name>attachments 50g</name><tags>attachments</tags>"
                    "<price>50<gold/></price><notInShop>False</notInShop></priceGroup></root>"
                ),
            }
            for category, payload in samples.items():
                target_dir = source / category
                target_dir.mkdir(parents=True)
                name = "list.xml"
                (target_dir / name).write_text(payload, encoding="utf-8")

            (source / "priceGroups" / "paints.xml").write_text(
                "<root><priceGroup><id>42</id><name>paints 20g</name>"
                "<tags>paints</tags><price>20<gold/></price>"
                "<notInShop>False</notInShop></priceGroup></root>",
                encoding="utf-8",
            )

            report = convert_customization_catalogues(root / "Extracted", output)
            files = {
                name: output / "scripts" / "item_defs" / "customization" / name
                for name in ("camouflages", "decals", "modifications", "paints", "styles", "priceGroups")
            }
            for category in files:
                self.assertTrue(files[category].is_dir(), category)

            camo = ET.parse(files["camouflages"] / "camouflages.xml").getroot()
            self.assertEqual(camo.findtext("./itemGroup/camouflage/id"), "31635")
            self.assertIsNone(camo.find("./itemGroup/camouflage/tilingSettings"))
            self.assertIsNone(camo.find("./itemGroup/camouflage/rotation"))
            self.assertEqual(camo.findtext("./itemGroup/historical"), "true")

            decals = ET.parse(files["decals"] / "list.xml").getroot()
            self.assertEqual(decals.findtext("./itemGroup/type"), "EMBLEM")

            mods = ET.parse(files["modifications"] / "list.xml").getroot()
            self.assertEqual(mods.findtext("./itemGroup/historical"), "false")
            self.assertEqual(mods.findtext("./itemGroup/modification/effects/effect/type"), "paint_age")
            self.assertEqual(
                ET.parse(files["modifications"] / "modifications.xml").getroot().findtext(
                    "./itemGroup/modification/id"
                ),
                "1",
            )

            styles = ET.parse(files["styles"] / "list.xml").getroot()
            self.assertEqual(styles.findtext("./itemGroup/style/outfits/outfit/paints/item/id"), "31591")
            self.assertIsNone(styles.find("./itemGroup/style/outfits/outfit/projection_decals"))
            self.assertIsNone(styles.find("./itemGroup/style/itemFilters"))

            prices = ET.parse(files["priceGroups"] / "list.xml").getroot()
            self.assertEqual(len(prices.findall("priceGroup")), 1)
            self.assertEqual(prices.findtext("priceGroup/id"), "42")
            self.assertTrue(
                report["categories"]["camouflages"]["dropped_nodes"] >= 2
            )
            self.assertEqual(report["categories"]["pricegroups"]["records"], 1)
            self.assertTrue((output / "customization_conversion_report.json").is_file())

    def test_asset_installer_copies_only_verified_manifest_resources(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            extracted = root / "Extracted"
            asset_root = extracted / "_catalogue_resources"
            source = asset_root / "gui" / "maps" / "vehicles" / "decal.dds"
            source.parent.mkdir(parents=True)
            payload = b"decal texture"
            source.write_bytes(payload)
            import hashlib
            import json
            (asset_root / "manifest.json").write_text(
                json.dumps({
                    "extracted": [{
                        "path": "gui/maps/vehicles/decal.dds",
                        "size": len(payload),
                        "sha256": hashlib.sha256(payload).hexdigest(),
                    }],
                    "missing": ["gui/maps/vehicles/not-found.dds"],
                }),
                encoding="utf-8",
            )
            res_mods = root / "res_mods" / "0.9.22.0.1"
            stats = _copy_customization_resources(extracted, res_mods)
            self.assertEqual(stats[:3], (1, 0, 0))
            self.assertEqual(stats[3], ["gui/maps/vehicles/not-found.dds"])
            self.assertEqual(stats[4], [])
            self.assertEqual(
                (res_mods / "gui/maps/vehicles/decal.dds").read_bytes(),
                payload,
            )

    def test_converts_full_new_client_fixture_to_parseable_legacy_candidates(self):
        fixture_root = (
            Path(__file__).resolve().parent
            / "fixtures" / "xml_demo" / "new" / "scripts.pkg"
        )
        with tempfile.TemporaryDirectory() as temporary:
            report = convert_customization_catalogues(
                fixture_root, Path(temporary) / "Output"
            )
            self.assertGreater(report["categories"]["decals"]["records"], 0)
            self.assertGreater(report["categories"]["paints"]["records"], 0)
            self.assertGreater(report["categories"]["styles"]["records"], 0)
            self.assertGreater(report["categories"]["modifications"]["records"], 0)
            self.assertGreater(report["categories"]["pricegroups"]["records"], 0)
            self.assertGreater(report["categories"]["camouflages"]["records"], 0)
            for category in (
                "camouflages", "decals", "modifications", "paints", "styles", "priceGroups"
            ):
                target_root = (
                    Path(temporary) / "Output" / "scripts" / "item_defs"
                    / "customization" / category
                )
                self.assertTrue(target_root.is_dir(), category)
                for path in target_root.glob("*.xml"):
                    ET.parse(path)


if __name__ == "__main__":
    unittest.main()
