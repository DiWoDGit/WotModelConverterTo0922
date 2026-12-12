from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from modules import packaging


SERVER_PATH = ROOT / "ASSET EDITOR" / "server.py"
SPEC = importlib.util.spec_from_file_location("wot_asset_editor_server", SERVER_PATH)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError("Cannot load Wot Asset Editor server module")
asset_server = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = asset_server
SPEC.loader.exec_module(asset_server)


class AssetEditorArchiveTests(unittest.TestCase):
    def test_editor_archives_are_written_without_compression(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary) / "vehicle.zip"
            asset_server._write_stored_zip(
                target,
                {
                    "vehicle.xml": b"<vehicle/>",
                    "model/normal/hull.model": b"model-data",
                },
            )
            with zipfile.ZipFile(target) as archive:
                self.assertEqual(
                    archive.getinfo("vehicle.xml").compress_type,
                    zipfile.ZIP_STORED,
                )
                self.assertEqual(
                    archive.getinfo("model/normal/hull.model").compress_type,
                    zipfile.ZIP_STORED,
                )

    def test_technical_id_override_changes_resource_path_only(self):
        with tempfile.TemporaryDirectory() as temporary:
            archive_path = Path(temporary) / "vehicle.zip"
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr(
                    "editor.json",
                    json.dumps({"technicalId": "G10_PzIII_AusfJ"}),
                )
            with zipfile.ZipFile(archive_path) as archive:
                technical_id = packaging._technical_identity(
                    archive, "R155_Object_277"
                )

        self.assertEqual(technical_id, "G10_PzIII_AusfJ")
        self.assertEqual(
            packaging._renamed_resource_path(
                "model/vehicles/russian/R155_Object_277/normal/Hull.model",
                "vehicles/russian/R155_Object_277",
                technical_id,
            ),
            "model/vehicles/russian/G10_PzIII_AusfJ/normal/Hull.model",
        )

    def test_empty_resource_root_does_not_corrupt_model_path(self):
        path = "model/vehicles/russian/R155_Object_277/normal/Hull.model"
        self.assertEqual(
            packaging._renamed_resource_path(path, "", "G10_PzIII_AusfJ"),
            path,
        )

    def test_invalid_technical_id_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            archive_path = Path(temporary) / "vehicle.zip"
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr(
                    "editor.json",
                    json.dumps({"technicalId": "../outside"}),
                )
            with zipfile.ZipFile(archive_path) as archive:
                with self.assertRaises(ValueError):
                    packaging._technical_identity(archive, "R155_Object_277")

    def test_shared_module_selection_reads_nested_turret_gun_and_shell_ids(self):
        vehicle = asset_server.ET.fromstring(
            """<root><turrets0><Turret_A>shared</Turret_A></turrets0></root>"""
        )
        components = {
            "components/turrets.xml": b"""<root><shared><Turret_A><guns>
                <Gun_A>shared</Gun_A>
            </guns></Turret_A></shared></root>""",
            "components/guns.xml": b"""<root><shared><Gun_A><shells>
                <Shell_A>shared</Shell_A>
            </shells></Gun_A></shared></root>""",
        }
        selections = asset_server._vehicle_module_selections(vehicle, components)
        self.assertEqual(
            selections,
            {"turrets": "Turret_A", "guns": "Gun_A", "shells": "Shell_A"},
        )

    def test_shared_gun_and_shell_references_update_inside_parent_modules(self):
        files = {
            "components/turrets.xml": b"""<root><shared><Turret_A><guns>
                <Gun_A>shared</Gun_A>
            </guns></Turret_A></shared></root>""",
            "components/guns.xml": b"""<root><shared><Gun_A><shells>
                <Shell_A>shared</Shell_A>
            </shells></Gun_A></shared></root>""",
        }
        asset_server._replace_nested_shared_reference(
            files, "turrets", "Turret_A", "guns", "Gun_A", "Gun_B"
        )
        asset_server._replace_nested_shared_reference(
            files, "guns", "Gun_A", "shells", "Shell_A", "Shell_B"
        )
        turret_root = asset_server.ET.fromstring(files["components/turrets.xml"])
        gun_root = asset_server.ET.fromstring(files["components/guns.xml"])
        self.assertEqual(turret_root.findtext("shared/Turret_A/guns/Gun_B"), "shared")
        self.assertEqual(gun_root.findtext("shared/Gun_A/shells/Shell_B"), "shared")
        self.assertIsNone(turret_root.find("shared/Turret_A/guns/Gun_A"))
        self.assertIsNone(gun_root.find("shared/Gun_A/shells/Shell_A"))

    def test_job_log_writer_flushes_each_complete_line(self):
        written = []
        with patch.object(asset_server, "_append_log", side_effect=written.append):
            writer = asset_server._JobLogWriter()
            writer.write("first line\nsecond")
            writer.write(" line\n")
            writer.flush()
        self.assertEqual(written, ["first line", "second line"])

    def test_full_res_mods_replacement_removes_old_tree_after_success(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            converted = root / "Output" / "Converted"
            converted.mkdir(parents=True)
            old_packages = root / "res" / "packages"
            old_packages.mkdir(parents=True)
            input_csv = root / "input.csv"
            input_csv.write_text(
                "model_id\nR155_Object_277\n", encoding="utf-8"
            )
            res_mods_root = root / "res_mods"
            res_mods_version = res_mods_root / "0.9.22.0.1"
            res_mods_version.mkdir(parents=True)
            (res_mods_root / "old-mod.txt").write_text("old", encoding="utf-8")

            def install_hooks(destination):
                destination.mkdir(parents=True, exist_ok=True)
                (destination / "hook.py").write_text("hook", encoding="utf-8")
                return 1

            def write_pack(**kwargs):
                version = kwargs["res_mods_version"]
                version.mkdir(parents=True, exist_ok=True)
                (version / "packed.xml").write_text("new", encoding="utf-8")
                return 0

            with (
                patch.object(packaging, "_selected_techtree_files", return_value=[]),
                patch.object(packaging, "_assemble_converted", return_value=1),
                patch.object(packaging, "install_hook_files", side_effect=install_hooks),
                patch.object(packaging.pack_engine, "run", side_effect=write_pack),
            ):
                result = packaging.pack_all(
                    converted_dir=converted,
                    res_mods_version=res_mods_version,
                    old_packages_dir=old_packages,
                    input_csv=input_csv,
                    clean_res_mods_root=True,
                )

            self.assertEqual(result, 0)
            self.assertFalse((res_mods_root / "old-mod.txt").exists())
            self.assertEqual(
                (res_mods_version / "hook.py").read_text(encoding="utf-8"),
                "hook",
            )
            self.assertEqual(
                (res_mods_version / "packed.xml").read_text(encoding="utf-8"),
                "new",
            )

    def test_full_res_mods_replacement_preserves_old_tree_on_pack_failure(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            converted = root / "Output" / "Converted"
            converted.mkdir(parents=True)
            old_packages = root / "res" / "packages"
            old_packages.mkdir(parents=True)
            input_csv = root / "input.csv"
            input_csv.write_text(
                "model_id\nR155_Object_277\n", encoding="utf-8"
            )
            res_mods_root = root / "res_mods"
            res_mods_version = res_mods_root / "0.9.22.0.1"
            res_mods_version.mkdir(parents=True)
            marker = res_mods_root / "preserve-me.txt"
            marker.write_text("original", encoding="utf-8")

            def install_hooks(destination):
                destination.mkdir(parents=True, exist_ok=True)
                return 0

            def fail_pack(**_kwargs):
                raise RuntimeError("fixture failure")

            with (
                patch.object(packaging, "_selected_techtree_files", return_value=[]),
                patch.object(packaging, "_assemble_converted", return_value=1),
                patch.object(packaging, "install_hook_files", side_effect=install_hooks),
                patch.object(packaging.pack_engine, "run", side_effect=fail_pack),
            ):
                with self.assertRaisesRegex(RuntimeError, "fixture failure"):
                    packaging.pack_all(
                        converted_dir=converted,
                        res_mods_version=res_mods_version,
                        old_packages_dir=old_packages,
                        input_csv=input_csv,
                        clean_res_mods_root=True,
                    )

            self.assertEqual(marker.read_text(encoding="utf-8"), "original")
            self.assertTrue(res_mods_version.is_dir())


if __name__ == "__main__":
    unittest.main()
