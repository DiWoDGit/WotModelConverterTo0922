from __future__ import print_function

import tempfile
import unittest
from unittest.mock import patch
import zipfile
from pathlib import Path
import sys

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY_ROOT))

from modules import pack_engine as merge_files
from modules import model_converter
from hook.mod_contour_png_fallback import resolve_contour_icon_path


CONTOUR_RESOURCE_ROOT = 'gui/maps/icons/vehicle/contour/'
CONTOUR_SCALEFORM_ROOT = '../maps/icons/vehicle/contour/'
UNKNOWN_PATH = CONTOUR_SCALEFORM_ROOT + 'unknown.png'


class ContourPngFallbackTests(unittest.TestCase):

    def test_exact_png_path_is_checked_first(self):
        original = CONTOUR_SCALEFORM_ROOT + 'ussr-R155_Object_277.png'
        checked = []

        def is_file(path):
            checked.append(path)
            return path == CONTOUR_RESOURCE_ROOT + 'ussr-R155_Object_277.png'

        result = resolve_contour_icon_path(
            'ussr-R155_Object_277', original, is_file, UNKNOWN_PATH
        )

        self.assertEqual(result, original)
        self.assertEqual(
            checked,
            [CONTOUR_RESOURCE_ROOT + 'ussr-R155_Object_277.png']
        )

    def test_unprefixed_png_is_used_before_placeholder(self):
        original = CONTOUR_SCALEFORM_ROOT + 'ussr-R155_Object_277.png'
        alias = CONTOUR_RESOURCE_ROOT + 'R155_Object_277.png'
        checked = []

        def is_file(path):
            checked.append(path)
            return path == alias

        result = resolve_contour_icon_path(
            'ussr-R155_Object_277', original, is_file, UNKNOWN_PATH
        )

        self.assertEqual(
            result,
            CONTOUR_SCALEFORM_ROOT + 'R155_Object_277.png'
        )
        self.assertEqual(checked, [
            CONTOUR_RESOURCE_ROOT + 'ussr-R155_Object_277.png',
            alias
        ])

    def test_unknown_placeholder_is_last_fallback(self):
        checked = []

        result = resolve_contour_icon_path(
            'ussr-R144_K_91',
            CONTOUR_SCALEFORM_ROOT + 'ussr-R144_K_91.png',
            lambda path: checked.append(path) or False,
            UNKNOWN_PATH
        )

        self.assertEqual(result, UNKNOWN_PATH)
        self.assertTrue(checked)
        self.assertTrue(all(path.lower().endswith('.png') for path in checked))

    def test_converter_extracts_only_png_vehicle_icons(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            package = root / 'gui-new.pkg'
            output = root / 'output'

            with zipfile.ZipFile(package, 'w', zipfile.ZIP_DEFLATED) as archive:
                prefix = 'res/gui/maps/icons/vehicle/'
                png = b'\x89PNG\r\n\x1a\n'
                archive.writestr(
                    prefix + 'contour/ussr-R155_Object_277.PNG', png
                )
                archive.writestr(
                    prefix + 'contour/ussr-R155_Object_277.dds', b'DDS '
                )
                archive.writestr(
                    prefix + 'contour/ussr-R155_Object_277.tga', b'TGA '
                )
                archive.writestr(
                    prefix + 'small/ussr-R155_Object_277.png', png
                )
                archive.writestr(
                    prefix + 'small/ussr-R155_Object_277.jpg', b'JPG '
                )
                archive.writestr(
                    prefix + 'ussr-R155_Object_277.webp', b'WEBP'
                )

            icon_index = model_converter.build_vehicle_icon_index(
                [package], ['R155_Object_277']
            )
            records = icon_index['r155_object_277']

            self.assertEqual(len(records), 2)
            self.assertTrue(all(item[1].lower().endswith('.png') for item in records))
            self.assertEqual({item[2] for item in records}, {'contour', 'small'})

            report = {}
            model_converter.write_vehicle_icons(
                'R155_Object_277', output, icon_index, report
            )

            output_contour = (
                output / 'gui' / 'maps' / 'icons' / 'vehicle' /
                'contour' / 'ussr-R155_Object_277.png'
            )
            output_small = (
                output / 'gui' / 'maps' / 'icons' / 'vehicle' /
                'small' / 'ussr-R155_Object_277.png'
            )
            self.assertTrue(output_contour.is_file())
            self.assertTrue(output_small.is_file())
            self.assertEqual(output_contour.read_bytes(), png)
            self.assertEqual(output_small.read_bytes(), png)
            self.assertEqual(len(report['vehicle_icons']), 2)

    def test_copying_contour_png_installs_missing_hook_only_once(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            output = root / 'output'
            res_mods = root / 'res_mods' / '0.9.22.0'
            contour_dir = (
                output / 'gui' / 'maps' / 'icons' / 'vehicle' / 'contour'
            )
            contour_dir.mkdir(parents=True)
            (contour_dir / 'ussr-R155_Object_277.png').write_bytes(
                b'\x89PNG\r\n\x1a\n'
            )

            (contour_dir / 'must-not-copy.dds').write_bytes(b'DDS ')

            hook_source = root / 'hook' / 'mod_contour_png_fallback.pyc'
            hook_source.parent.mkdir(parents=True)
            hook_payload = b'compiled-python-27-hook'
            hook_source.write_bytes(hook_payload)

            with patch.object(merge_files, 'SCRIPT_DIR', root):
                merge_files._copy_gui_resources(output, res_mods)

                target = (
                    res_mods / 'scripts' / 'client' / 'gui' / 'mods' /
                    'mod_contour_png_fallback.pyc'
                )
                self.assertTrue(target.is_file())
                self.assertEqual(target.read_bytes(), hook_payload)
                self.assertFalse(
                    (res_mods / 'gui' / 'maps' / 'icons' / 'vehicle' /
                     'contour' / 'must-not-copy.dds').exists()
                )

                hook_source.write_bytes(b'changed-source')
                merge_files._copy_gui_resources(output, res_mods)
                self.assertEqual(target.read_bytes(), hook_payload)



if __name__ == '__main__':
    unittest.main()
