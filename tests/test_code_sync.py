import base64
import importlib
import importlib.util
import io
import json
import py_compile
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

import main as app_main
from voicetyper.code_sync import (
    RemoteTree,
    apply_code_update,
    fetch_main_tree,
    git_blob_sha,
    is_safe_package_path,
    load_active_overlay_manifest,
    load_overlay_state,
    mark_overlay_healthy,
    plan_code_sync,
)


class FakeSyncResponse:
    def __init__(self, data: bytes, url: str = "https://raw.githubusercontent.com/rejson59/voice-typer/main/x.py"):
        self._data = data
        self._pos = 0
        self.url = url

    def read(self, count: int = -1) -> bytes:
        if count is None or count < 0:
            chunk = self._data[self._pos :]
        else:
            chunk = self._data[self._pos : self._pos + count]
        self._pos += len(chunk)
        return chunk

    def geturl(self) -> str:
        return self.url

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


class CodeSyncTests(unittest.TestCase):
    def test_git_blob_sha_normalizes_crlf_and_matches_git_format(self):
        lf = b"print('hello')\n"
        crlf = b"print('hello')\r\n"
        self.assertEqual(git_blob_sha(lf), git_blob_sha(crlf))
        self.assertEqual(len(git_blob_sha(lf)), 40)

    def test_safe_package_path_blocks_traversal_and_non_package_files(self):
        self.assertTrue(is_safe_package_path("voicetyper/app.py"))
        self.assertTrue(is_safe_package_path("voicetyper/sub/helper.py"))
        for bad in (
            "main.py",
            "requirements.txt",
            "voicetyper/../main.py",
            "/voicetyper/app.py",
            "voicetyper\\app.py",
            "voicetyper/app.exe",
            "voicetyper/__pycache__/app.py",
        ):
            self.assertFalse(is_safe_package_path(bad), bad)

    def test_plan_code_sync_distinguishes_up_to_date_delta_and_native_changes(self):
        sha_a = "1" * 40
        sha_b = "2" * 40
        sha_c = "3" * 40
        native = {
            "requirements.txt": "a" * 40,
            "main.py": "b" * 40,
            "VoiceTyper.spec": "c" * 40,
        }
        remote = RemoteTree(
            commit_sha="9" * 40,
            py_files={
                "voicetyper/__init__.py": sha_a,
                "voicetyper/app.py": sha_b,
                "voicetyper/ui.py": sha_c,
            },
            py_sizes={
                "voicetyper/__init__.py": 60,
                "voicetyper/app.py": 5000,
                "voicetyper/ui.py": 4000,
            },
            native_files=dict(native),
        )

        # Identical files -> up_to_date
        plan_same = plan_code_sync(remote, dict(remote.py_files), dict(native))
        self.assertEqual(plan_same.status, "up_to_date")

        # Only app.py changed and old.py deleted, while __init__.py and ui.py are reusable from active overlay
        local_py = {
            "voicetyper/__init__.py": sha_a,
            "voicetyper/app.py": "0" * 40,
            "voicetyper/ui.py": sha_c,
            "voicetyper/old.py": "8" * 40,
        }
        plan_delta = plan_code_sync(
            remote,
            local_py,
            dict(native),
            reusable_overlay_files=local_py,
        )
        self.assertEqual(plan_delta.status, "code_update")
        self.assertEqual(plan_delta.changed_files, ["voicetyper/app.py"])
        self.assertEqual(plan_delta.reused_files, ["voicetyper/__init__.py", "voicetyper/ui.py"])
        self.assertEqual(plan_delta.deleted_files, ["voicetyper/old.py"])
        self.assertEqual(plan_delta.download_bytes, 5000)

        # requirements.txt changed -> needs full GitHub Release installer
        changed_native = dict(native)
        changed_native["requirements.txt"] = "f" * 40
        plan_native = plan_code_sync(remote, local_py, changed_native)
        self.assertEqual(plan_native.status, "needs_release")
        self.assertIn("requirements.txt", plan_native.reason)

        # Previously crashed SHA -> force release fallback instead of retry loop
        plan_failed = plan_code_sync(remote, local_py, dict(native), failed_shas=["9" * 40])
        self.assertEqual(plan_failed.status, "needs_release")

    def test_fetch_main_tree_parses_blobs_and_native_boundary(self):
        payload = {
            "sha": "4" * 40,
            "truncated": False,
            "tree": [
                {"path": "voicetyper/__init__.py", "type": "blob", "sha": "a" * 40, "size": 50},
                {"path": "voicetyper/app.py", "type": "blob", "sha": "b" * 40, "size": 1000},
                {"path": "voicetyper/ui.py", "type": "blob", "sha": "c" * 40, "size": 900},
                {"path": "requirements.txt", "type": "blob", "sha": "d" * 40, "size": 120},
                {"path": "README.md", "type": "blob", "sha": "e" * 40, "size": 500},
            ],
        }
        with patch("voicetyper.code_sync.sync_urlopen", return_value=FakeSyncResponse(json.dumps(payload).encode())):
            tree = fetch_main_tree()
        self.assertEqual(tree.commit_sha, "4" * 40)
        self.assertEqual(set(tree.py_files), {"voicetyper/__init__.py", "voicetyper/app.py", "voicetyper/ui.py"})
        self.assertEqual(tree.native_files, {"requirements.txt": "d" * 40})

    def test_apply_code_update_reuses_unchanged_files_verifies_sha_and_falls_back_to_blob_api(self):
        init_src = b'__version__ = "1.0.0"\n'
        app_v1 = b"VALUE = 1\n"
        app_v2 = b"VALUE = 2\n"
        ui_src = b"UI = True\n"
        native = {
            "requirements.txt": "a" * 40,
            "main.py": "b" * 40,
            "VoiceTyper.spec": "c" * 40,
        }
        commit_v1 = "1" * 40
        commit_v2 = "2" * 40

        with tempfile.TemporaryDirectory() as directory:
            updates_dir = Path(directory) / "code_updates"

            # First update (v1): downloads all 3 files.
            tree_v1 = RemoteTree(
                commit_sha=commit_v1,
                py_files={
                    "voicetyper/__init__.py": git_blob_sha(init_src),
                    "voicetyper/app.py": git_blob_sha(app_v1),
                    "voicetyper/ui.py": git_blob_sha(ui_src),
                },
                py_sizes={"voicetyper/__init__.py": len(init_src), "voicetyper/app.py": len(app_v1), "voicetyper/ui.py": len(ui_src)},
                native_files=dict(native),
            )
            plan_v1 = plan_code_sync(tree_v1, {}, dict(native))
            raw_v1 = {
                f"https://raw.githubusercontent.com/rejson59/voice-typer/{commit_v1}/voicetyper/__init__.py": init_src,
                f"https://raw.githubusercontent.com/rejson59/voice-typer/{commit_v1}/voicetyper/app.py": app_v1,
                f"https://raw.githubusercontent.com/rejson59/voice-typer/{commit_v1}/voicetyper/ui.py": ui_src,
            }
            with patch(
                "voicetyper.code_sync.sync_urlopen",
                side_effect=lambda req, timeout=12: FakeSyncResponse(raw_v1[req.full_url], req.full_url),
            ):
                apply_code_update(plan_v1, updates_dir, base_build_number=41)

            active_sha, manifest = load_active_overlay_manifest(updates_dir)
            self.assertEqual(active_sha, commit_v1)
            self.assertEqual(manifest["voicetyper/app.py"], git_blob_sha(app_v1))

            # Second update (v2): ONLY app.py changed; simulate raw 404 -> Git Blob API fallback.
            tree_v2 = RemoteTree(
                commit_sha=commit_v2,
                py_files={
                    "voicetyper/__init__.py": git_blob_sha(init_src),
                    "voicetyper/app.py": git_blob_sha(app_v2),
                    "voicetyper/ui.py": git_blob_sha(ui_src),
                },
                py_sizes={"voicetyper/__init__.py": len(init_src), "voicetyper/app.py": len(app_v2), "voicetyper/ui.py": len(ui_src)},
                native_files=dict(native),
            )
            plan_v2 = plan_code_sync(tree_v2, manifest, dict(native), reusable_overlay_files=manifest)
            self.assertEqual(plan_v2.changed_files, ["voicetyper/app.py"])

            requested_urls = []

            def fake_open_v2(req, timeout=12):
                requested_urls.append(req.full_url)
                if "raw.githubusercontent.com" in req.full_url:
                    raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, io.BytesIO(b""))
                blob = {"encoding": "base64", "content": base64.b64encode(app_v2).decode("ascii")}
                return FakeSyncResponse(json.dumps(blob).encode(), req.full_url)

            with patch("voicetyper.code_sync.sync_urlopen", side_effect=fake_open_v2):
                apply_code_update(plan_v2, updates_dir, base_build_number=41)

            # Unchanged __init__.py and ui.py must NOT have hit the network at all!
            self.assertEqual(len(requested_urls), 2)  # raw 404 + blob fallback for app.py only
            self.assertTrue(all("app.py" in u or git_blob_sha(app_v2) in u for u in requested_urls))
            state = load_overlay_state(updates_dir)
            self.assertEqual(state["active_sha"], commit_v2)
            self.assertEqual(state["previous_sha"], commit_v1)
            self.assertEqual(state["pending_sha"], commit_v2)

            # Add a stale 3rd snapshot and verify mark_overlay_healthy prunes only obsolete ones.
            stale_dir = updates_dir / "versions" / ("0" * 40)
            stale_dir.mkdir(parents=True)
            mark_overlay_healthy(updates_dir)
            self.assertFalse(stale_dir.exists())
            self.assertTrue((updates_dir / "versions" / commit_v2).is_dir())
            self.assertTrue((updates_dir / "versions" / commit_v1).is_dir())
            self.assertIsNone(load_overlay_state(updates_dir)["pending_sha"])

    def test_apply_code_update_rejects_bad_sha_and_syntax_errors_atomically(self):
        bad_syntax = b"def broken(:\n"
        init_src = b'__version__ = "1.0.0"\n'
        ui_src = b"UI = True\n"
        native = {"requirements.txt": "a" * 40, "main.py": "b" * 40, "VoiceTyper.spec": "c" * 40}
        commit_sha = "5" * 40
        tree = RemoteTree(
            commit_sha=commit_sha,
            py_files={
                "voicetyper/__init__.py": git_blob_sha(init_src),
                "voicetyper/app.py": git_blob_sha(bad_syntax),
                "voicetyper/ui.py": git_blob_sha(ui_src),
            },
            py_sizes={},
            native_files=native,
        )
        plan = plan_code_sync(tree, {}, native)
        with tempfile.TemporaryDirectory() as directory:
            updates_dir = Path(directory) / "code_updates"
            # Case 1: tampered payload fails SHA check before py_compile
            with patch(
                "voicetyper.code_sync.sync_urlopen",
                return_value=FakeSyncResponse(b"tampered bytes"),
            ):
                with self.assertRaisesRegex(ValueError, "Suma kontrolna"):
                    apply_code_update(plan, updates_dir, base_build_number=41)
            self.assertIsNone(load_overlay_state(updates_dir)["active_sha"])

            # Case 2: matching SHA but Python SyntaxError fails py_compile
            responses = {
                f"https://raw.githubusercontent.com/rejson59/voice-typer/{commit_sha}/voicetyper/__init__.py": init_src,
                f"https://raw.githubusercontent.com/rejson59/voice-typer/{commit_sha}/voicetyper/app.py": bad_syntax,
                f"https://raw.githubusercontent.com/rejson59/voice-typer/{commit_sha}/voicetyper/ui.py": ui_src,
            }
            with patch(
                "voicetyper.code_sync.sync_urlopen",
                side_effect=lambda req, timeout=12: FakeSyncResponse(responses[req.full_url], req.full_url),
            ):
                with self.assertRaises(py_compile.PyCompileError):
                    apply_code_update(plan, updates_dir, base_build_number=41)
            self.assertIsNone(load_overlay_state(updates_dir)["active_sha"])
            self.assertFalse((updates_dir / "versions" / commit_sha).exists())


class OverlayBootstrapTests(unittest.TestCase):
    def test_prepare_code_overlay_rolls_back_crash_loops_and_resets_after_exe_upgrade(self):
        good_sha = "a" * 40
        bad_sha = "b" * 40
        with tempfile.TemporaryDirectory() as directory:
            updates_dir = Path(directory) / "code_updates"
            for sha in (good_sha, bad_sha):
                pkg = updates_dir / "versions" / sha / "voicetyper"
                pkg.mkdir(parents=True)
                (pkg / "__init__.py").write_text('__version__ = "1.0.0"\n', encoding="utf-8")

            app_main._write_state(updates_dir, {
                "active_sha": bad_sha,
                "previous_sha": good_sha,
                "pending_sha": bad_sha,
                "boot_attempts": 0,
                "base_build_number": 41,
                "failed_shas": [],
            })

            # Attempt 1 & 2 try bad_sha; attempt 3 rolls back automatically to good_sha!
            sha1, _ = app_main._prepare_code_overlay(updates_dir, base_build_number=41)
            self.assertEqual(sha1, bad_sha)
            sha2, _ = app_main._prepare_code_overlay(updates_dir, base_build_number=41)
            self.assertEqual(sha2, bad_sha)
            sha3, dir3 = app_main._prepare_code_overlay(updates_dir, base_build_number=41)
            self.assertEqual(sha3, good_sha)
            self.assertEqual(dir3, updates_dir / "versions" / good_sha)
            self.assertIn(bad_sha, app_main._read_state(updates_dir)["failed_shas"])

            # Installing a newer EXE (build 45 > 41) invalidates older overlays cleanly.
            sha4, dir4 = app_main._prepare_code_overlay(updates_dir, base_build_number=45)
            self.assertIsNone(sha4)
            self.assertIsNone(dir4)
            self.assertIsNone(app_main._read_state(updates_dir)["active_sha"])

    def test_overlay_finder_shadows_voicetyper_module_and_restores_cleanly(self):
        with tempfile.TemporaryDirectory() as directory:
            overlay_root = Path(directory)
            pkg = overlay_root / "voicetyper"
            pkg.mkdir()
            (pkg / "__init__.py").write_text('__version__ = "9.9.9-overlay"\n', encoding="utf-8")
            (pkg / "_overlay_probe.py").write_text('MARKER = "loaded-from-overlay"\n', encoding="utf-8")

            saved_modules = {
                name: mod
                for name, mod in sys.modules.items()
                if name == "voicetyper" or name.startswith("voicetyper.")
            }
            finder = app_main._install_overlay_finder(overlay_root)
            try:
                probe = importlib.import_module("voicetyper._overlay_probe")
                self.assertEqual(probe.MARKER, "loaded-from-overlay")
                self.assertEqual(sys.modules["voicetyper"].__version__, "9.9.9-overlay")
            finally:
                app_main._remove_overlay_finder(finder)
                sys.modules.update(saved_modules)

            restored = importlib.import_module("voicetyper")
            self.assertNotEqual(restored.__version__, "9.9.9-overlay")

    def test_create_icon_writes_build_manifest_hashes(self):
        script = Path(__file__).resolve().parents[1] / "tools" / "create_icon.py"
        spec = importlib.util.spec_from_file_location("create_icon_manifest_test", script)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "voicetyper").mkdir()
            (root / "voicetyper" / "__init__.py").write_text('__version__ = "1.0.0"\n', encoding="utf-8")
            (root / "requirements.txt").write_text("PySide6==6.8.0\n", encoding="utf-8")
            (root / "main.py").write_text("print('ok')\n", encoding="utf-8")
            (root / "VoiceTyper.spec").write_text("# spec\n", encoding="utf-8")
            mod.main(root)
            info = json.loads((root / "assets" / "build_info.json").read_text(encoding="utf-8"))
            self.assertIn("voicetyper/__init__.py", info["files"])
            self.assertEqual(set(info["native_hashes"]), {"requirements.txt", "main.py", "VoiceTyper.spec"})


if __name__ == "__main__":
    unittest.main()
