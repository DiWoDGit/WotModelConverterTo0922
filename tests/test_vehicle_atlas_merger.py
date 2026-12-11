import struct
import tempfile
import unittest
import zipfile
import zlib
import xml.etree.ElementTree as ET
from pathlib import Path
import sys

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY_ROOT))

from modules import model_converter
from modules.vehicle_atlas_merger import merge_vehicle_icon_atlases


def _png_chunk(kind, payload):
    crc = zlib.crc32(kind + payload) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", crc)


def _make_rgba_png(width, height, rgba):
    rows = b"".join(
        b"\x00" + rgba[row * width * 4:(row + 1) * width * 4]
        for row in range(height)
    )
    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n" +
        _png_chunk(b"IHDR", header) +
        _png_chunk(b"IDAT", zlib.compress(rows)) +
        _png_chunk(b"IEND", b"")
    )


def _make_old_atlas_dds():
    width = height = 32
    pixels = bytes(width * height * 4)
    return model_converter._encode_dds_from_mips([(width, height, pixels)])[0]


def _write_old_gui_package(packages_dir, atlas_dds, atlas_xml):
    package = packages_dir / "gui.pkg"
    with zipfile.ZipFile(package, "w", zipfile.ZIP_DEFLATED) as archive:
        for atlas in ("vehicleMarkerAtlas", "battleAtlas"):
            archive.writestr("gui/flash/atlases/%s.dds" % atlas, atlas_dds)
            archive.writestr("gui/flash/atlases/%s.xml" % atlas, atlas_xml)
    return package


class VehicleAtlasMergerTests(unittest.TestCase):
    def test_adds_missing_contours_to_both_atlases_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            packages_dir = root / "old" / "res" / "packages"
            packages_dir.mkdir(parents=True)
            contour_dir = root / "output" / "gui" / "maps" / "icons" / "vehicle" / "contour"
            contour_dir.mkdir(parents=True)
            res_mods = root / "old" / "res_mods" / "0.9.22.0.1"

            atlas_dds = _make_old_atlas_dds()
            atlas_xml = (
                b"<root><SubTexture><name> old_sprite </name><x> 0 </x>"
                b"<y> 0 </y><width> 4 </width><height> 4 </height>"
                b"</SubTexture></root>"
            )
            _write_old_gui_package(packages_dir, atlas_dds, atlas_xml)

            rgba = bytes((255, 0, 0, 255)) * (8 * 4)
            (contour_dir / "ussr-R155_Object_277.png").write_bytes(
                _make_rgba_png(8, 4, rgba)
            )

            result = merge_vehicle_icon_atlases(contour_dir, res_mods, packages_dir)

            self.assertEqual(result, {
                "vehicleMarkerAtlas": 1,
                "battleAtlas": 1,
            })
            for atlas in ("vehicleMarkerAtlas", "battleAtlas"):
                atlas_dir = res_mods / "gui" / "flash" / "atlases"
                installed_dds = (atlas_dir / (atlas + ".dds")).read_bytes()
                info = model_converter._parse_dds(installed_dds)
                self.assertEqual(info["format"], "BC3")
                self.assertEqual((info["width"], info["height"]), (32, 64))

                installed_xml = (atlas_dir / (atlas + ".xml")).read_text(encoding="utf-8")
                self.assertIn("ussr-R155_Object_277", installed_xml)
                self.assertIn("old_sprite", installed_xml)

                xml_root = ET.fromstring(installed_xml)
                sprite = next(
                    item for item in xml_root.findall("SubTexture")
                    if (item.findtext("name") or "").strip() == "ussr-R155_Object_277"
                )
                x = int(sprite.findtext("x").strip())
                y = int(sprite.findtext("y").strip())
                _decoded_info, decoded_mips = model_converter._decode_dds_mips(installed_dds)
                decoded_width, _decoded_height, decoded_rgba = decoded_mips[0]
                pixel_offset = (y * decoded_width + x) * 4
                pixel = decoded_rgba[pixel_offset:pixel_offset + 4]
                self.assertGreater(pixel[0], 200)
                self.assertLess(pixel[1], 80)
                self.assertLess(pixel[2], 80)
                self.assertEqual(pixel[3], 255)

            self.assertEqual(
                merge_vehicle_icon_atlases(contour_dir, res_mods, packages_dir),
                {"vehicleMarkerAtlas": 0, "battleAtlas": 0},
            )

    def test_no_contour_folder_is_a_noop(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            result = merge_vehicle_icon_atlases(
                root / "missing", root / "res_mods", root / "packages"
            )
        self.assertEqual(result, {"vehicleMarkerAtlas": 0, "battleAtlas": 0})


if __name__ == "__main__":
    unittest.main()
