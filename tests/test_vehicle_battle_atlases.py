from __future__ import annotations

import tempfile
import unittest
import zipfile
from pathlib import Path
import sys

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY_ROOT))

import model_converter


class VehicleBattleAtlasTests(unittest.TestCase):
    def _write_package(
        self,
        path: Path,
        *,
        texture_extension: str,
        subtextures: tuple[str, ...],
        use_dds: bool = False,
    ) -> None:
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            for atlas_name in ("BattleAtlas", "vehicleMarkerAtlas"):
                descriptor = "<root>" + "".join(
                    f'<SubTexture name="{name}" x="0" y="0" width="1" height="1"/>'
                    for name in subtextures
                ) + "</root>"
                root = f"gui/flash/atlases/{atlas_name}"
                archive.writestr(root + ".xml", descriptor.encode("utf-8"))
                if use_dds:
                    rgba = bytes((
                        255, 0, 0, 255,
                        0, 255, 0, 255,
                        0, 0, 255, 255,
                        255, 255, 255, 255,
                    ) * 4)
                    texture, _fmt = model_converter._encode_dds_from_mips([(4, 4, rgba)])
                else:
                    texture = model_converter._encode_rgba_png(1, 1, bytes((255, 255, 255, 255)))
                archive.writestr(root + texture_extension, texture)

    def test_dds_source_is_written_as_legacy_png_for_both_battle_atlases(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            new_package = root / "gui-new.pkg"
            old_package = root / "gui-old.pkg"
            output = root / "output"
            self._write_package(
                new_package,
                texture_extension=".dds",
                use_dds=True,
                subtextures=(
                    "legacy_marker",
                    "ussr-R155_Object_277",
                    "ussr-R144_K_91",
                ),
            )
            self._write_package(
                old_package,
                texture_extension=".png",
                subtextures=("legacy_marker",),
            )

            result = model_converter.write_vehicle_battle_atlases(
                [new_package],
                [old_package],
                output,
                ["R155_Object_277", "R144_K_91"],
            )

            self.assertEqual(result["status"], "installed")
            for atlas_name in ("BattleAtlas", "vehicleMarkerAtlas"):
                atlas_dir = output / "gui" / "flash" / "atlases"
                png = atlas_dir / f"{atlas_name}.png"
                xml = atlas_dir / f"{atlas_name}.xml"
                self.assertTrue(png.is_file())
                self.assertTrue(xml.is_file())
                self.assertTrue(png.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))
                record = next(item for item in result["atlases"] if item["atlas"] == atlas_name.casefold())
                self.assertEqual(record["status"], "installed")
                self.assertIn("R155_Object_277", record["vehicles_found"])
                self.assertIn("R144_K_91", record["vehicles_found"])

    def test_new_atlas_is_not_installed_when_legacy_subtexture_is_missing(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            new_package = root / "gui-new.pkg"
            old_package = root / "gui-old.pkg"
            output = root / "output"
            self._write_package(
                new_package,
                texture_extension=".png",
                subtextures=("ussr-R155_Object_277", "ussr-R144_K_91"),
            )
            self._write_package(
                old_package,
                texture_extension=".png",
                subtextures=("legacy_marker",),
            )

            result = model_converter.write_vehicle_battle_atlases(
                [new_package],
                [old_package],
                output,
                ["R155_Object_277", "R144_K_91"],
            )

            self.assertEqual(result["status"], "skipped")
            self.assertFalse((output / "gui" / "flash" / "atlases" / "BattleAtlas.png").exists())
            for atlas in result["atlases"]:
                self.assertIn("legacy SubTexture entries are missing", atlas["reason"])

    def test_new_atlas_is_not_installed_when_a_selected_vehicle_entry_is_missing(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            new_package = root / "gui-new.pkg"
            old_package = root / "gui-old.pkg"
            output = root / "output"
            self._write_package(
                new_package,
                texture_extension=".png",
                subtextures=("legacy_marker", "ussr-R155_Object_277"),
            )
            self._write_package(
                old_package,
                texture_extension=".png",
                subtextures=("legacy_marker",),
            )

            result = model_converter.write_vehicle_battle_atlases(
                [new_package],
                [old_package],
                output,
                ["R155_Object_277", "R144_K_91"],
            )

            self.assertEqual(result["status"], "skipped")
            for atlas in result["atlases"]:
                self.assertIn("R144_K_91", atlas["missing_vehicle_ids"])


if __name__ == "__main__":
    unittest.main()
