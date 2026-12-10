from __future__ import print_function

import tempfile
import unittest
import zipfile
from pathlib import Path
import sys

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY_ROOT))

import model_converter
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

    def test_converter_extracts_only_png_contour_assets(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            package = root / 'gui-new.pkg'
            output = root / 'output'

            with zipfile.ZipFile(package, 'w', zipfile.ZIP_DEFLATED) as archive:
                prefix = 'res/gui/maps/icons/vehicle/contour/'
                archive.writestr(
                    prefix + 'ussr-R155_Object_277.PNG',
                    b'\\x89PNG\\r\\n\\x1a\\n'
                )
                archive.writestr(
                    prefix + 'ussr-R155_Object_277.dds',
                    b'DDS '
                )
                archive.writestr(
                    prefix + 'ussr-R155_Object_277.tga',
                    b'TGA '
                )

            icon_index = model_converter.build_vehicle_icon_index(
                [package], ['R155_Object_277']
            )
            records = icon_index['r155_object_277']
            contour_records = [item for item in records if item[2] == 'contour']

            self.assertEqual(len(contour_records), 1)
            self.assertTrue(contour_records[0][1].lower().endswith('.png'))

            report = {}
            model_converter.write_vehicle_icons(
                'R155_Object_277', output, icon_index, report
            )

            output_png = (
                output / 'gui' / 'maps' / 'icons' / 'vehicle' /
                'contour' / 'ussr-R155_Object_277.png'
            )
            self.assertTrue(output_png.is_file())
            self.assertEqual(output_png.read_bytes(), b'\\x89PNG\\r\\n\\x1a\\n')


if __name__ == '__main__':
    unittest.main()
