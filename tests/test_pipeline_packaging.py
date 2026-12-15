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
from modules.pack_engine import SourceMOIndex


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
            extracted = root / "Output" / "Extracted"
            extracted.mkdir(parents=True)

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
                    extracted_dir=extracted,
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

    def test_xml_only_pack_preserves_installed_models_and_non_xml_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            converted = root / "Output" / "Converted"
            self._write_vehicle(converted, "R155_Object_277")
            input_csv = root / "input.csv"
            input_csv.write_text("model_id\nR155_Object_277\n", encoding="utf-8")

            res_mods_root = root / "legacy" / "res_mods"
            res_mods = res_mods_root / "0.9.22.0.1"
            model_path = res_mods / "vehicles" / "russian" / "R155_Object_277" / "Hull.model"
            model_path.parent.mkdir(parents=True)
            model_path.write_bytes(b"already-installed-model")
            unrelated = res_mods / "other" / "preserve.bin"
            unrelated.parent.mkdir(parents=True)
            unrelated.write_bytes(b"preserve-binary")
            extracted = root / "Output" / "Extracted"
            extracted.mkdir(parents=True)

            hook_root = root / "hook"
            (hook_root / "gui").mkdir(parents=True)
            (hook_root / "scripts").mkdir(parents=True)
            (hook_root / "gui" / "hook.xml").write_text("<hook />", encoding="utf-8")
            (hook_root / "gui" / "hook.png").write_bytes(b"png")
            (hook_root / "scripts" / "hook.py").write_text("pass", encoding="utf-8")
            (hook_root / "scripts" / "hook.xml").write_text("<hook />", encoding="utf-8")
            (hook_root / "mod_test.py").write_text("pass", encoding="utf-8")

            tree_root = hook_root / "techtree"
            original_tree = tree_root / "original"
            modified_tree = tree_root / "modified"
            original_tree.mkdir(parents=True)
            modified_tree.mkdir(parents=True)
            (original_tree / "ussr-tree.xml").write_text("<tree />", encoding="utf-8")
            (tree_root / "extra.xml").write_text("<extra />", encoding="utf-8")
            (tree_root / "extra.bin").write_bytes(b"binary")

            captured = {}

            def fake_pack_engine(**kwargs):
                captured["xml_only"] = kwargs.get("xml_only")
                captured["staged_files"] = {
                    path.relative_to(kwargs["output_dir"]).as_posix()
                    for path in kwargs["output_dir"].rglob("*")
                    if path.is_file()
                }
                captured["model_bytes"] = model_path.read_bytes()
                captured["unrelated_bytes"] = unrelated.read_bytes()
                return 0

            with (
                patch.object(config, "OUTPUT_DIR", root / "Output"),
                patch.object(config, "INPUT_CSV", input_csv),
                patch.object(config, "PROJECT_ROOT", root),
                patch.object(config, "TECHTREE_ROOT", tree_root),
                patch.object(config, "ORIGINAL_TECHTREE_DIR", original_tree),
                patch.object(config, "MODIFIED_TECHTREE_DIR", modified_tree),
                patch.object(packaging.pack_engine, "run", side_effect=fake_pack_engine),
            ):
                result = packaging.pack_all(
                    converted_dir=converted,
                    res_mods_version=res_mods,
                    extracted_dir=extracted,
                    input_csv=input_csv,
                    xml_only=True,
                )

            self.assertEqual(result, 0)
            self.assertTrue(captured["xml_only"])
            self.assertEqual(captured["model_bytes"], b"already-installed-model")
            self.assertEqual(captured["unrelated_bytes"], b"preserve-binary")
            self.assertEqual(model_path.read_bytes(), b"already-installed-model")
            self.assertEqual(unrelated.read_bytes(), b"preserve-binary")
            self.assertNotIn(
                "vehicles/russian/R155_Object_277/Hull.model",
                captured["staged_files"],
            )
            self.assertNotIn("text/lc_messages/R155_Object_277.mo", captured["staged_files"])
            self.assertTrue((res_mods / "gui" / "flash" / "techtree" / "ussr-tree.xml").is_file())
            self.assertTrue((res_mods / "gui" / "flash" / "techtree" / "extra.xml").is_file())
            self.assertTrue((res_mods / "gui" / "hook.xml").is_file())
            self.assertTrue((res_mods / "scripts" / "hook.xml").is_file())
            self.assertFalse((res_mods / "gui" / "hook.png").exists())
            self.assertFalse((res_mods / "scripts" / "hook.py").exists())
            self.assertFalse((res_mods / "mod_test.py").exists())

    def test_archive_xml_only_skips_models_and_localization_binaries(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive_path = root / "R155_Object_277.zip"
            with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                archive.writestr(
                    config.CONVERTED_SHA_NAME,
                    json.dumps({"sha256": "converted-tree-sha", "metadata": {"nation": "ussr"}}),
                )
                archive.writestr("model/vehicles/russian/R155_Object_277/Hull.model", b"model")
                archive.writestr("model/vehicles/russian/R155_Object_277/config.xml", b"<model />")
                archive.writestr("model/gui/flash/techtree/ussr-extra.xml", b"<tree />")
                archive.writestr("scripts/auxiliary/feature.xml", b"<feature />")
                archive.writestr("model/gui/maps/icons/vehicle/contour/icon.png", b"png")
                archive.writestr("vehicle.xml", b"<root />")
                archive.writestr("components/guns.xml", b"<root />")
                archive.writestr("text/lc_messages/R155_Object_277.mo", b"mo")

            staging = root / "PackInput"
            self.assertTrue(
                packaging._assemble_converted_archive(
                    archive_path, staging, "R155_Object_277",
                    check_sha=True, xml_only=True,
                )
            )
            staged_files = {
                path.relative_to(staging).as_posix()
                for path in staging.rglob("*") if path.is_file()
            }
            self.assertIn("vehicles/russian/R155_Object_277/config.xml", staged_files)
            self.assertIn("gui/flash/techtree/ussr-extra.xml", staged_files)
            self.assertIn("scripts/auxiliary/feature.xml", staged_files)
            self.assertNotIn(
                "gui/maps/icons/vehicle/contour/icon.png", staged_files
            )
            self.assertIn(
                "scripts/item_defs/vehicles/ussr/R155_Object_277.xml", staged_files
            )
            self.assertIn("_guns/R155_Object_277.xml", staged_files)
            self.assertNotIn("vehicles/russian/R155_Object_277/Hull.model", staged_files)
            self.assertNotIn("text/lc_messages/R155_Object_277.mo", staged_files)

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

    def test_source_mo_index_reads_only_extracted_vehicle_translations(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            extracted = root / "Extracted"
            vehicle_source = extracted / "R155_Object_277"
            vehicle_source.mkdir(parents=True)
            (vehicle_source / "text.po").write_text(
                'msgctxt "vehicle"\n'
                'msgid "Vehicle name"\n'
                'msgstr "From Extracted"\n',
                encoding="utf-8",
            )
            # Stock client package values are deliberately different. They are
            # not passed to SourceMOIndex and must never override Extracted.
            stock_packages = root / "legacy" / "res" / "packages"
            stock_packages.mkdir(parents=True)
            with zipfile.ZipFile(stock_packages / "scripts.pkg", "w") as archive:
                archive.writestr(
                    "scripts/item_defs/vehicles/ussr/R155_Object_277.po",
                    'msgctxt "vehicle"\nmsgid "Vehicle name"\nmsgstr "Stock value"\n',
                )

            translations = SourceMOIndex(extracted).get(
                "vehicle", "R155_Object_277"
            )

        self.assertEqual(translations.get("Vehicle name"), "From Extracted")

    def test_packs_only_input_ids_and_reads_po_from_extracted(self):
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
            extracted = root / "Output" / "Extracted"
            extracted_vehicle = extracted / "R155_Object_277"
            extracted_vehicle.mkdir(parents=True)
            (extracted_vehicle / "text.po").write_text(
                'msgctxt "vehicle"\\n'
                'msgid "Vehicle name"\\n'
                'msgstr "Edited extracted name"\\n',
                encoding="utf-8",
            )
            res_mods.mkdir(parents=True)

            captured = {}

            def fake_pack_engine(**kwargs):
                staging = kwargs["output_dir"]
                captured["files"] = {
                    path.relative_to(staging).as_posix()
                    for path in staging.rglob("*")
                    if path.is_file()
                }
                captured["extracted_dir"] = kwargs["extracted_dir"]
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
                captured["extracted_dir"] = kwargs["extracted_dir"]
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
                    extracted_dir=extracted,
                )

            self.assertEqual(result, 0)
            self.assertEqual(captured["extracted_dir"], extracted)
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
            translations = SourceMOIndex(captured["extracted_dir"]).get(
                "vehicle", "R155_Object_277"
            )
            self.assertEqual(translations.get("Vehicle name"), "Edited vehicle name")


if __name__ == "__main__":
    unittest.main()
