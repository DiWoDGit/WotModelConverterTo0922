from __future__ import annotations

import ast
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / "hook" / "mod_html_techtree.py"


class HtmlTechTreeHookTests(unittest.TestCase):
    def test_conditional_view_settings_uses_a_class_factory(self):
        tree = ast.parse(HOOK.read_text(encoding="utf-8"))
        calls = [
            node for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "ConditionalViewSettings"
        ]

        self.assertEqual(len(calls), 1)
        self.assertGreaterEqual(len(calls[0].args), 2)
        factory = calls[0].args[1]
        self.assertIsInstance(factory, ast.Lambda)
        self.assertIsInstance(factory.body, ast.Name)
        self.assertEqual(factory.body.id, "HTMLTechTreeView")

    def test_html_tree_replaces_only_the_nation_tree_view(self):
        tree = ast.parse(HOOK.read_text(encoding="utf-8"))
        hook_function = next(
            node for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "_install_hook"
        )
        patched_view = any(
            isinstance(node, ast.Subscript)
            and isinstance(node.value, ast.Name)
            and node.value.id == "settings"
            and isinstance(node.slice, ast.Constant)
            and node.slice.value == 0
            for node in ast.walk(hook_function)
        )
        self.assertTrue(patched_view)


if __name__ == "__main__":
    unittest.main()
