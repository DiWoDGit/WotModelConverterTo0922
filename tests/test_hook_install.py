from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from modules import packaging


class HookInstallTests(unittest.TestCase):
    def test_installs_tree_overlay_html_assets_and_python_mods(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            hook = root / "hook"
            tech = hook / "techtree"
            original = tech / "original"
            modified = tech / "modified"
            html = tech / "html"
            gui = hook / "gui" / "maps" / "icons" / "test"
            scripts = hook / "scripts" / "client" / "custom"
            vehicle_scripts = hook / "scripts" / "common" / "items"
            for folder in (original, modified, html / "assets", gui, scripts, vehicle_scripts):
                folder.mkdir(parents=True, exist_ok=True)

            (original / "tree-shared.xml").write_text("stock", encoding="utf-8")
            (original / "ussr-tree.xml").write_text("ussr-stock", encoding="utf-8")
            (modified / "tree-shared.xml").write_text("modified", encoding="utf-8")
            (html / "index.html").write_text("html", encoding="utf-8")
            (html / "assets" / "node.png").write_bytes(b"png")
            (gui / "icon.png").write_bytes(b"gui")
            (scripts / "helper.py").write_text("pass", encoding="utf-8")
            (vehicle_scripts / "vehicles.pyc").write_bytes(b"vehicle-bytecode")
            (hook / "mod_html_techtree.py").write_text("source", encoding="utf-8")
            (hook / "mod_html_techtree.pyc").write_bytes(b"compiled")
            (hook / "mod_contour_png_fallback.pyc").write_bytes(b"contour")
            (hook / "__init__.py").write_text("# package", encoding="utf-8")

            destination = root / "res_mods" / "0.9.22.0.1"
            with patch.object(packaging.config, "PROJECT_ROOT", root), \
                 patch.object(packaging.config, "TECHTREE_ROOT", tech), \
                 patch.object(packaging.config, "ORIGINAL_TECHTREE_DIR", original), \
                 patch.object(packaging.config, "MODIFIED_TECHTREE_DIR", modified):
                copied = packaging.install_hook_files(destination)

            tree_dest = destination / "gui" / "flash" / "techtree"
            self.assertEqual((tree_dest / "tree-shared.xml").read_text(encoding="utf-8"), "modified")
            self.assertEqual((tree_dest / "ussr-tree.xml").read_text(encoding="utf-8"), "ussr-stock")
            self.assertEqual((tree_dest / "html" / "index.html").read_text(encoding="utf-8"), "html")
            self.assertEqual((tree_dest / "html" / "assets" / "node.png").read_bytes(), b"png")
            self.assertEqual(
                (destination / "gui" / "maps" / "icons" / "test" / "icon.png").read_bytes(),
                b"gui"
            )
            self.assertEqual(
                (destination / "scripts" / "client" / "custom" / "helper.py").read_text(encoding="utf-8"),
                "pass"
            )
            self.assertEqual(
                (destination / "scripts" / "common" / "items" / "vehicles.pyc").read_bytes(),
                b"vehicle-bytecode"
            )
            mods_dest = destination / "scripts" / "client" / "gui" / "mods"
            self.assertEqual((mods_dest / "mod_html_techtree.py").read_text(encoding="utf-8"), "source")
            self.assertEqual((mods_dest / "mod_html_techtree.pyc").read_bytes(), b"compiled")
            self.assertEqual((mods_dest / "mod_contour_png_fallback.pyc").read_bytes(), b"contour")
            self.assertFalse((mods_dest / "__init__.py").exists())
            self.assertGreaterEqual(copied, 9)


if __name__ == "__main__":
    unittest.main()
