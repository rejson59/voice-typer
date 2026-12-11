import ast
import unittest
from pathlib import Path


APP_PATH = Path(__file__).resolve().parents[1] / "voicetyper" / "app.py"


class AppSignalWiringTests(unittest.TestCase):
    def test_connected_instance_slots_exist_on_voice_typer_app(self):
        tree = ast.parse(APP_PATH.read_text(encoding="utf-8"))
        app_class = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "VoiceTyperApp")
        methods = {node.name for node in app_class.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
        connected_methods = set()
        for node in ast.walk(app_class):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute) or node.func.attr != "connect":
                continue
            if not node.args:
                continue
            slot = node.args[0]
            if (isinstance(slot, ast.Attribute) and isinstance(slot.value, ast.Name)
                    and slot.value.id == "self"):
                connected_methods.add(slot.attr)
        self.assertTrue(connected_methods)
        self.assertEqual(connected_methods - methods, set())

    def test_global_hotkey_dispatch_methods_are_present(self):
        source = APP_PATH.read_text(encoding="utf-8")
        self.assertIn("def _hotkey_pressed(self):", source)
        self.assertIn("def _hotkey_released(self):", source)

    def test_duplicate_transcript_signal_cannot_paste_twice(self):
        source = APP_PATH.read_text(encoding="utf-8")
        self.assertIn("if self.state != \"processing\" or self._transcript_handled:", source)
        self.assertIn("self._transcript_handled = True", source)

    def test_app_entrypoint_claims_named_single_instance_mutex(self):
        main_path = APP_PATH.parents[1] / "main.py"
        source = main_path.read_text(encoding="utf-8")
        self.assertIn("def _acquire_single_instance():", source)
        self.assertIn("CreateMutexW", source)
        self.assertIn("Local\\\\VoiceTyper.Singleton.v1", source)


if __name__ == "__main__":
    unittest.main()
