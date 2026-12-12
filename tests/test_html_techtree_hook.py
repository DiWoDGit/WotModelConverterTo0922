from __future__ import annotations

import ast
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / "hook" / "mod_html_techtree.py"
JS = ROOT / "hook" / "techtree" / "html" / "techtree.js"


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


    def test_python_hook_resets_game_root_html_log_on_module_initialization(self):
        tree = ast.parse(HOOK.read_text(encoding="utf-8"))
        path_function = next(
            node for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "_html_log_path"
        )
        path_constants = [
            node.value for node in ast.walk(path_function)
            if isinstance(node, ast.Constant)
        ]
        self.assertIn("html.log", path_constants)

        reset_function = next(
            node for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "_html_log_reset"
        )
        open_calls = [
            node for node in ast.walk(reset_function)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id == "open"
        ]
        self.assertTrue(open_calls)
        self.assertTrue(any(
            len(call.args) > 1 and isinstance(call.args[1], ast.Constant)
            and call.args[1].value == "wb"
            for call in open_calls
        ))
        self.assertTrue(any(
            isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id == "_html_log" for node in ast.walk(reset_function)
        ))
        self.assertTrue(any(
            isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id == "_html_log_reset"
            for node in ast.walk(tree)
        ))

    def test_game_root_and_html_asset_path_match_packaging_layout(self):
        source = HOOK.read_text(encoding="utf-8")
        self.assertIn("def _game_root():", source)
        self.assertIn("if parent_name == 'res_mods':", source)
        self.assertIn("return os.path.dirname(os.path.dirname(install_root))", source)
        self.assertIn("return install_root", source)
        self.assertIn("def _html_page_path():", source)
        self.assertIn("res_mods_root = os.path.join(game_root, 'res_mods')", source)
        self.assertIn("'gui', 'flash', 'techtree', 'html', 'index.html'", source)
        self.assertIn("return os.path.join(_game_root(), 'html.log')", source)

    def test_browser_view_creation_callback_is_logged(self):
        tree = ast.parse(HOOK.read_text(encoding="utf-8"))
        view_class = next(
            node for node in tree.body
            if isinstance(node, ast.ClassDef) and node.name == "HTMLTechTreeView"
        )
        view_size = next(
            node for node in view_class.body
            if isinstance(node, ast.FunctionDef) and node.name == "viewSize"
        )
        calls = [
            node for node in ast.walk(view_size)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        ]
        self.assertTrue(any(node.func.id == "_html_log" for node in calls))
        self.assertTrue(any(
            isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr == "viewSize"
            for node in ast.walk(view_size)
        ))

    def test_node_renderer_uses_extracted_swf_sprite_dimensions(self):
        css = (ROOT / "hook" / "techtree" / "html" / "techtree.css").read_text(encoding="utf-8")
        js = JS.read_text(encoding="utf-8")
        self.assertIn("width:128px;height:36px", css)
        self.assertIn("left:-62px;top:-54px;width:251px;height:143px", css)
        self.assertIn("maxX + 128", js)
        self.assertIn("maxY + 54", js)
        self.assertIn("renderLevelColumns", js)
        self.assertIn("200 + (level - 1) * 184", js)
        self.assertIn("viewportHeight / 768", js)
        self.assertIn("logicalWidth - 85 - 72", js)
        self.assertIn("SWF LEVEL DELIMITERS RENDERED", js)
        self.assertIn("width:100%;height:768px", css)
        self.assertIn("right-edge-background", css)
        self.assertIn("NODE SWF SPRITE FAILED TO LOAD", js)
        self.assertIn("LEVEL_IMAGES", js)
        self.assertIn("'10':34", js)
        self.assertIn("NATIVE TIER IMAGE FAILED TO LOAD", js)
        self.assertIn("DefineSprite_48_NationsButtonBarSkinned", html if "html" in locals() else (ROOT / "hook" / "techtree" / "html" / "index.html").read_text(encoding="utf-8"))

    def test_native_swf_layout_dimensions_and_asset_paths(self):
        css = (ROOT / "hook" / "techtree" / "html" / "techtree.css").read_text(encoding="utf-8")
        js = JS.read_text(encoding="utf-8")
        self.assertIn("width:142px;height:768px", css)
        self.assertIn("width:111px;height:68px", css)
        self.assertIn("left:85px;top:0;width:867px;height:605px", css)
        self.assertIn("width:128px;height:54px", css)
        self.assertIn("left:-19px;top:16px;width:114px;height:57px", css)
        self.assertIn("../../../../../../gui/", js)
        self.assertIn("maxY + 54", js)

    def test_html_page_shows_script_load_failure(self):
        source = (ROOT / "hook" / "techtree" / "html" / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="load-error"', source)
        self.assertIn("Failed to load techtree.js", source)
        self.assertIn('onerror="htmlTreeScriptFailed()"', source)

    def test_browser_async_load_completion_and_dom_ready_are_logged(self):
        source = HOOK.read_text(encoding="utf-8")
        self.assertIn("def _BrowserView__configureBrowser(self):", source)
        self.assertIn("BrowserView._BrowserView__configureBrowser(self)", source)
        self.assertIn("CEF MAIN FRAME LOAD START", source)
        self.assertIn("CEF MAIN FRAME LOAD END", source)
        self.assertIn("CEF DOM READY", source)
        self.assertIn("CEF BROWSER EVENT HANDLERS ATTACHED", source)

    def test_html_resources_are_verified_before_loading(self):
        source = HOOK.read_text(encoding="utf-8")
        for marker in (
            "HTML RESOURCE FOUND",
            "HTML RESOURCE MISSING",
            "assets', 'frames', '1.png",
            "assets', 'nodes', 'node', '1.png",
            "techtree.js",
            "techtree.css",
        ):
            self.assertIn(marker, source)

    def test_exception_logger_records_traceback_and_exception_type(self):
        tree = ast.parse(HOOK.read_text(encoding="utf-8"))
        logger = next(
            node for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "_html_log_exception"
        )
        attributes = [
            node.attr for node in ast.walk(logger)
            if isinstance(node, ast.Attribute)
        ]
        self.assertIn("format_exc", attributes)
        self.assertIn("__class__", attributes)
        self.assertIn("ERROR", [
            node.value for node in ast.walk(logger)
            if isinstance(node, ast.Constant) and isinstance(node.value, str)
        ])

    def test_lifecycle_and_cef_failure_stages_are_logged(self):
        source = HOOK.read_text(encoding="utf-8")
        for marker in (
            "IMPORT START",
            "VIEW INIT FAILED stage=",
            "VIEW POPULATE FAILED",
            "VIEW DISPOSE FAILED",
            "TREE LOAD FAILED inside NationTreeData.load",
            "CEF SEND EXCEPTION",
            "CEF NAVIGATION FILTER FAILED",
            "HOOK INSTALL FAILED",
        ):
            self.assertIn(marker, source)

    def test_browser_javascript_errors_are_forwarded_to_html_log(self):
        source = JS.read_text(encoding="utf-8")
        self.assertIn("window.onerror", source)
        self.assertIn("request('log'", source)
        self.assertIn("HTML TECH TREE PAGE LOADED", source)
        self.assertIn("CEF JS RESPONSE RECEIVED", source)
        self.assertIn("CEF JS UNCAUGHT ERROR", source)
        self.assertIn("TREE RENDER COMPLETE", source)

    def test_python_response_uses_supported_browser_message_bridge(self):
        tree = ast.parse(HOOK.read_text(encoding="utf-8"))
        send_method = next(
            node for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef) and node.name == "_send"
        )
        calls = [
            node for node in ast.walk(send_method)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
        ]
        self.assertTrue(any(node.func.attr == "sendMessage" for node in calls))
        self.assertFalse(any(node.func.attr == "executeJavascript" for node in calls))


if __name__ == "__main__":
    unittest.main()
