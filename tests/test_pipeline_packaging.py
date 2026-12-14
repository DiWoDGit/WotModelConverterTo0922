import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY_ROOT))

from modules import packaging, config
from modules.pack_engine import LegacyPackageIndex, SourceMOIndex


class ConvertedPackagingTests(unittest.TestCase):
    def _write_vehicle(self, converted_root: Path, model_id: str) -> None:
        vehicle_dir = converted_root / model_id
        (vehicle_dir / "components").mkdir(parents=True)
        (vehicle_dir / "model" / "vehicles").mkdir(parents=True)
        (vehicle_dir / "sha.json").write_text(
            json.dumps({"sha256": "converted-tree-sha", "metadata": {"nation": "ussr"}}),
            encoding="utf-8",
        )
        (vehicle_dir / "vehicle.xml").write_text("<vehicle />", encoding="utf-8")
        (vehicle_dir / "list.xml").write_text("<vehicle />", encoding="utf-8")
        (vehicle_dir / "components" / "guns.xml").write_text("<root />", encoding="utf-8")
        (vehicle_dir / "model" / "vehicles" / f"{model_id}.model").write_bytes(b"model")
        (vehicle_dir / "text.mo").write_bytes(b"compiled-mo")
        (vehicle_dir / "text.po").write_text(
            'msgctxt "vehicle"\n'
            'msgid "Vehicle name"\n'
            'msgstr "Edited vehicle name"\n',
            encoding="utf-8",
        )

    def test_clean_pack_writes_directly_to_res_mods(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            converted = root / "Output" / "Converted"
            self._write_vehicle(converted, "R155_Object_277")
            input_csv = root / "input.csv"
            input_csv.write_text("model_id\nR155_Object_277\n", encoding="utf-8")

            res_mods_root = root / "legacy" / "res_mods"
            res_mods = res_mods_root / "0.9.22.0.1"
            res_mods.mkdir(parents=True)
            (res_mods_root / "stale.bin").write_bytes(b"parent must stay untouched")
            (res_mods / "stale-version.bin").write_bytes(b"only this version is cleared")
            sibling_version = res_mods_root / "0.9.22.0.2"
            sibling_version.mkdir()
            (sibling_version / "sibling.bin").write_bytes(b"sibling version must stay")
            git_objects = res_mods_root / ".git" / "objects"
            git_objects.mkdir(parents=True)
            (git_objects / "test-object").write_bytes(b"git metadata")
            old_packages = root / "legacy" / "res" / "packages"
            old_packages.mkdir(parents=True)

            original_tree = root / "techtree" / "original"
            modified_tree = root / "techtree" / "modified"
            original_tree.mkdir(parents=True)
            modified_tree.mkdir(parents=True)
            (original_tree / "ussr-tree.xml").write_text("tree", encoding="utf-8")

            captured = {}

            def fake_pack_engine(**kwargs):
                captured["res_mods_version"] = kwargs["res_mods_version"]
                captured["parent_stale_exists"] = (res_mods_root / "stale.bin").exists()
                captured["version_stale_exists"] = (res_mods / "stale-version.bin").exists()
                captured["sibling_stale_exists"] = (sibling_version / "sibling.bin").exists()
                return 0

            with (
                patch.object(config, "OUTPUT_DIR", root / "Output"),
                patch.object(config, "INPUT_CSV", input_csv),
                patch.object(config, "ORIGINAL_TECHTREE_DIR", original_tree),
                patch.object(config, "MODIFIED_TECHTREE_DIR", modified_tree),
                patch.object(packaging.pack_engine, "run", side_effect=fake_pack_engine),
            ):
                result = packaging.pack_all(
                    converted_dir=converted,
                    res_mods_version=res_mods,
                    old_packages_dir=old_packages,
                    clean_res_mods_root=True,  # legacy option must not widen cleanup scope
                )

            self.assertEqual(result, 0)
            self.assertEqual(captured["res_mods_version"], res_mods)
            self.assertTrue(captured["parent_stale_exists"])
            self.assertFalse(captured["version_stale_exists"])
            self.assertTrue(captured["sibling_stale_exists"])
            self.assertTrue((res_mods_root / "stale.bin").is_file())
            self.assertTrue((sibling_version / "sibling.bin").is_file())
            self.assertTrue((git_objects / "test-object").is_file())
            self.assertFalse((root / "Output" / "PackWork").exists())

    def test_archive_copies_generated_per_vehicle_mo_catalog(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive_path = root / "R155_Object_277.zip"
            mo_payload = b"compiled vehicle localization catalog"
            with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                archive.writestr(
                    config.CONVERTED_SHA_NAME,
                    json.dumps({"sha256": "converted-tree-sha", "metadata": {"nation": "ussr"}}),
                )
                archive.writestr("text/lc_messages/R155_Object_277.mo", mo_payload)

            staging = root / "PackInput"
            self.assertTrue(
                packaging._assemble_converted_archive(
                    archive_path, staging, "R155_Object_277", check_sha=True
                )
            )
            installed_mo = staging / "text" / "lc_messages" / "R155_Object_277.mo"
            self.assertTrue(installed_mo.is_file())
            self.assertEqual(installed_mo.read_bytes(), mo_payload)

    def test_legacy_package_index_reads_exact_component_record(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            packages = root / "packages"
            packages.mkdir()
            package_path = packages / "scripts.pkg"
            catalog = (
                b"<?xml version='1.0' encoding='utf-8'?>"
                b"<root><ids><ExampleGun>7</ExampleGun></ids><shared>"
                b"<ExampleGun><weight>1234</weight><power>900</power></ExampleGun>"
                b"</shared></root>"
            )
            with zipfile.ZipFile(package_path, "w") as archive:
                archive.writestr(
                    "scripts/item_defs/vehicles/usa/components/guns.xml",
                    catalog,
                )

            index = LegacyPackageIndex(packages)
            record = index.component_record("usa", "guns", "ExampleGun")
            self.assertIsNotNone(record)
            self.assertEqual(record.findtext("weight"), "1234")
            self.assertEqual(record.findtext("power"), "900")
            self.assertIsNone(index.component_record("usa", "guns", "MissingGun"))

    def test_packs_only_input_ids_and_reads_po_from_converted(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            converted = root / "Output" / "Converted"
            self._write_vehicle(converted, "R155_Object_277")
            self._write_vehicle(converted, "R144_K_91")

            input_csv = root / "input.csv"
            input_csv.write_text(
                "model_id\nR155_Object_277\n",
                encoding="utf-8",
            )
            res_mods = root / "legacy" / "res_mods" / "0.9.22.0.1"
            old_packages = root / "legacy" / "res" / "packages"
            res_mods.mkdir(parents=True)
            old_packages.mkdir(parents=True)

            captured = {}

            def fake_pack_engine(**kwargs):
                staging = kwargs["output_dir"]
                captured["files"] = {
                    path.relative_to(staging).as_posix()
                    for path in staging.rglob("*")
                    if path.is_file()
                }
                captured["source_catalog_dir"] = kwargs["source_catalog_dir"]
                return 0

            original_tree = root / "techtree" / "original"
            modified_tree = root / "techtree" / "modified"
            original_tree.mkdir(parents=True)
            modified_tree.mkdir(parents=True)
            (original_tree / "ussr-tree.xml").write_text("original", encoding="utf-8")
            (original_tree / "usa-tree.xml").write_text("usa", encoding="utf-8")
            (modified_tree / "ussr-tree.xml").write_text("modified", encoding="utf-8")
            (modified_tree / "custom-tree.xml").write_text("custom", encoding="utf-8")
            (res_mods / "stale.bin").write_bytes(b"old installation")

            def fake_pack_engine(**kwargs):
                installed_tree = res_mods / "gui" / "flash" / "techtree"
                captured["tree"] = {
                    path.name: path.read_text(encoding="utf-8")
                    for path in installed_tree.iterdir()
                    if path.is_file()
                }
                captured["stale_exists"] = (res_mods / "stale.bin").exists()
                staging = kwargs["output_dir"]
                captured["files"] = {
                    path.relative_to(staging).as_posix()
                    for path in staging.rglob("*")
                    if path.is_file()
                }
                captured["source_catalog_dir"] = kwargs["source_catalog_dir"]
                return 0

            with patch.object(config, "OUTPUT_DIR", root / "Output"), patch.object(
                config, "INPUT_CSV", input_csv
            ), patch.object(config, "ORIGINAL_TECHTREE_DIR", original_tree), patch.object(
                config, "MODIFIED_TECHTREE_DIR", modified_tree
            ), patch.object(
                packaging.pack_engine, "run", side_effect=fake_pack_engine
            ):
                result = packaging.pack_all(
                    converted_dir=converted,
                    res_mods_version=res_mods,
                    old_packages_dir=old_packages,
                )

            self.assertEqual(result, 0)
            self.assertEqual(captured["source_catalog_dir"], converted)
            self.assertEqual(
                captured["tree"],
                {
                    "ussr-tree.xml": "modified",
                    "usa-tree.xml": "usa",
                    "custom-tree.xml": "custom",
                },
            )
            self.assertFalse(captured["stale_exists"])
            self.assertIn(
                "scripts/item_defs/vehicles/ussr/R155_Object_277.xml",
                captured["files"],
            )
            self.assertIn("text/lc_messages/R155_Object_277.mo", captured["files"])
            self.assertNotIn(
                "scripts/item_defs/vehicles/ussr/R144_K_91.xml",
                captured["files"],
            )
            translations = SourceMOIndex(captured["source_catalog_dir"]).get(
                "vehicle", "R155_Object_277"
            )
            self.assertEqual(translations.get("Vehicle name"), "Edited vehicle name")


if __name__ == "__main__":
    unittest.main()
