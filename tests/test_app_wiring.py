import ast
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
APP_PATH = ROOT / "voicetyper" / "app.py"
UI_PATH = ROOT / "voicetyper" / "ui.py"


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
        self.assertIn('if self.state != "processing" or self._transcript_handled:', source)
        self.assertIn("self._transcript_handled = True", source)

    def test_show_error_never_clobbers_active_state_machine(self):
        tree = ast.parse(APP_PATH.read_text(encoding="utf-8"))
        app_class = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "VoiceTyperApp")
        show_error = next(
            node for node in app_class.body
            if isinstance(node, ast.FunctionDef) and node.name == "_show_error"
        )
        for node in ast.walk(show_error):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if (isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name)
                            and target.value.id == "self" and target.attr == "state"):
                        self.fail("_show_error must not overwrite self.state")

    def test_app_entrypoint_claims_named_single_instance_mutex(self):
        main_path = ROOT / "main.py"
        source = main_path.read_text(encoding="utf-8")
        self.assertIn("def _acquire_single_instance():", source)
        self.assertIn("CreateMutexW", source)
        self.assertIn("Local\\\\VoiceTyper.Singleton.v1", source)
        self.assertIn("Local\\\\VoiceTyper.ShowSettings.v1", source)

    def test_ui_imports_qfont_stops_hidden_pill_timer_and_uses_plain_text_labels(self):
        source = UI_PATH.read_text(encoding="utf-8")
        tree = ast.parse(source)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    imported.add(alias.asname or alias.name)
        self.assertIn("QFont", imported)
        self.assertIn("def hideEvent(self, event):", source)
        self.assertIn("self._timer.stop()", source)
        self.assertIn("Qt.TextFormat.PlainText", source)
        self.assertGreaterEqual(source.count("Qt.TextFormat.PlainText"), 2)
        self.assertIn("Qt.TextElideMode.ElideLeft", source)
        self.assertNotIn("self.record_button.setEnabled(not active and self._audio_seconds", source)

    def test_streaming_signals_and_slots_are_wired(self):
        source = APP_PATH.read_text(encoding="utf-8")
        self.assertIn("stream_chunk = Signal(int, int, str)", source)
        self.assertIn("stream_finished = Signal(int, str)", source)
        self.assertIn("auto_stop = Signal(int)", source)
        self.assertIn("def _on_stream_chunk(", source)
        self.assertIn("def _on_stream_finished(", source)
        self.assertIn("def _on_auto_stop(", source)
        self.assertIn("def _check_release_updates(", source)
        self.assertIn("def _confirm_overlay_healthy(", source)
        self.assertIn("pill_reposition = Signal(int, int, int)", source)
        self.assertIn("def _on_pill_reposition(", source)
        self.assertIn("live_partial = Signal(int, int, str)", source)
        self.assertIn("live_commit = Signal(int, int, str)", source)
        self.assertIn("retranscribe_ready = Signal(str, str)", source)
        self.assertIn("vad_status_ready = Signal(bool, str)", source)
        self.assertIn("def _retranscribe_last_audio(", source)
        self.assertIn("def _on_retranscribe_ready(", source)
        self.assertIn("def _on_vad_status_ready(", source)
        self.assertIn("def _apply_smart_spacing(", source)
        self.assertIn("def _foreground_window_title(", source)

    def test_smart_spacing_and_ram_audio_privacy_guards_are_present(self):
        source = APP_PATH.read_text(encoding="utf-8")
        # Smart spacing tracks target window independently of 7s undo timer.
        self.assertIn("self._last_spacing_hwnd", source)
        self.assertIn("self._last_spacing_at", source)
        # Window title is never logged; last audio is cleared on history clear and app exit.
        self.assertNotIn("LOGGER.info(\"%s\", self._foreground_window_title", source)
        self.assertGreaterEqual(source.count("self._clear_last_audio()"), 3)
        self.assertIn("live_finished = Signal(int, str)", source)
        self.assertIn("def _on_live_partial(", source)
        self.assertIn("def _on_live_commit(", source)
        self.assertIn("def _on_live_finished(", source)
        self.assertIn("edit_key_pressed = Signal()", source)
        self.assertIn("edit_key_released = Signal()", source)
        self.assertIn("edit_key_captured = Signal(str)", source)
        self.assertIn("ai_edit_ready = Signal(int, str, str)", source)
        self.assertIn("live_polish_ready = Signal(int, str, int, bool, bool, int)", source)
        self.assertIn("def _begin_ai_edit(", source)
        self.assertIn("def _on_live_polish_ready(", source)
        self.assertIn("def _reset_stats(", source)
        self.assertIn("def _refresh_recent_tray_menu(", source)
        self.assertIn("def _apply_theme(", source)
        self.assertIn("def _sync_system_theme(", source)
        self.assertIn("def _save_window_geometry(", source)
        self.assertIn("def _open_log_file(", source)
        self.assertIn("def _open_log_folder(", source)
        self.assertIn("def _tray_toggle_dictation(", source)
        self.assertIn("def _tray_check_updates(", source)

    def test_pyinstaller_spec_embeds_icon_and_disables_console(self):
        spec = (ROOT / "VoiceTyper.spec").read_text(encoding="utf-8")
        self.assertIn("console=False", spec)
        self.assertIn('assets" / "voicetyper.ico', spec)
        self.assertIn("datas.append((str(app_ico),", spec)

    def test_no_todo_or_placeholder_markers_in_package(self):
        for py_file in sorted((ROOT / "voicetyper").rglob("*.py")):
            text = py_file.read_text(encoding="utf-8")
            self.assertNotIn("TODO", text, f"Found TODO placeholder in {py_file}")
            self.assertNotIn("FIXME", text, f"Found FIXME placeholder in {py_file}")
            self.assertNotIn("NotImplementedError", text, f"Found NotImplementedError stub in {py_file}")

    def test_all_ui_window_and_dialog_attributes_called_by_app_exist(self):
        ui_tree = ast.parse(UI_PATH.read_text(encoding="utf-8"))
        app_tree = ast.parse(APP_PATH.read_text(encoding="utf-8"))
        main_tree = ast.parse((ROOT / "main.py").read_text(encoding="utf-8"))
        qt_common = {
            "show", "hide", "close", "raise_", "activateWindow", "isVisible",
            "isMinimized", "isActiveWindow", "windowState", "setWindowState",
            "winId", "reject", "rejected", "finished", "width", "height",
        }

        def class_members(tree: ast.Module, class_name: str) -> set[str]:
            cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == class_name)
            names: set[str] = set()
            for node in cls.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    names.add(node.name)
                elif isinstance(node, ast.Assign):
                    for target in node.targets:
                        if isinstance(target, ast.Name):
                            names.add(target.id)
            for node in ast.walk(cls):
                if isinstance(node, ast.Assign):
                    for target in node.targets:
                        if isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name) and target.value.id == "self":
                            names.add(target.attr)
            return names

        onboarding_tree = ast.parse((ROOT / "voicetyper" / "onboarding.py").read_text(encoding="utf-8"))
        file_transcribe_tree = ast.parse((ROOT / "voicetyper" / "file_transcribe_dialog.py").read_text(encoding="utf-8"))

        for attr_name, source_tree, cls_name in (
            ("settings", ui_tree, "SettingsWindow"),
            ("pill", ui_tree, "Pill"),
            ("_benchmark_dialog", ui_tree, "ModelBenchmarkDialog"),
            ("_pending_dialog", ui_tree, "PreviewDialog"),
            ("_onboarding_dialog", onboarding_tree, "OnboardingWizardDialog"),
            ("_file_transcribe_dialog", file_transcribe_tree, "FileTranscribeDialog"),
        ):
            members = class_members(source_tree, cls_name) | qt_common
            used: set[str] = set()
            for tree in (app_tree, main_tree):
                for node in ast.walk(tree):
                    if (
                        isinstance(node, ast.Attribute)
                        and isinstance(node.value, ast.Attribute)
                        and node.value.attr == attr_name
                    ):
                        used.add(node.attr)
            self.assertEqual(used - members, set(), f"Missing members on {cls_name}: {sorted(used - members)}")


if __name__ == "__main__":
    unittest.main()
