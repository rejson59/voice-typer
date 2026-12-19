import importlib.metadata
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from voicetyper.runtime_guards import (
    install_frozen_metadata_guard,
    uninstall_frozen_metadata_guard,
)

ROOT = Path(__file__).resolve().parents[1]


class RuntimeMetadataGuardTests(unittest.TestCase):
    def tearDown(self):
        uninstall_frozen_metadata_guard()

    def test_guard_is_noop_when_not_frozen_unless_forced(self):
        with patch.object(sys, "frozen", False, create=True):
            self.assertFalse(install_frozen_metadata_guard())

    def test_guard_rescues_bundled_module_missing_dist_info_without_hiding_absent_packages(self):
        fake_mod = types.ModuleType("fake_httpx2")
        with patch.dict(sys.modules, {"fake_httpx2": fake_mod}):
            self.assertTrue(install_frozen_metadata_guard(force=True))
            # Idempotent on repeated calls.
            self.assertFalse(install_frozen_metadata_guard(force=True))

            # Present module missing .dist-info resolves safely (exact & hyphenated distribution names).
            self.assertEqual(importlib.metadata.version("fake_httpx2"), "0.0.0")
            self.assertEqual(importlib.metadata.version("fake-httpx2"), "0.0.0")

            # Real installed distributions keep their real version.
            real_numpy = importlib.metadata.version("numpy")
            self.assertTrue(real_numpy and real_numpy != "0.0.0")

            # Absent optional frameworks still raise PackageNotFoundError so runtime probes stay accurate.
            with self.assertRaises(importlib.metadata.PackageNotFoundError):
                importlib.metadata.version("nonexistent-optional-framework-xyz")

        uninstall_frozen_metadata_guard()
        with self.assertRaises(importlib.metadata.PackageNotFoundError):
            importlib.metadata.version("fake_httpx2")


class FrozenPackagingGuardsTests(unittest.TestCase):
    def test_pyinstaller_spec_bundles_all_runtime_metadata_and_http_transports(self):
        spec = (ROOT / "VoiceTyper.spec").read_text(encoding="utf-8")
        build_ps1 = (ROOT / "build.ps1").read_text(encoding="utf-8")
        self.assertIn("importlib.metadata.distributions()", spec)
        self.assertIn("copy_metadata(raw_name)", spec)
        for pkg in ("httpx2", "httpcore2", "httpx", "httpcore", "hf_xet", "truststore"):
            self.assertIn(f'"{pkg}"', spec)
        # Systran/faster-whisper-tiny ships vocabulary.txt (not vocabulary.json).
        self.assertIn("vocabulary.txt", spec)
        self.assertIn("vocabulary.txt", build_ps1)

    def test_ci_workflow_and_main_enforce_frozen_deps_smoke_test_before_guard(self):
        main_src = (ROOT / "main.py").read_text(encoding="utf-8")
        workflow = (ROOT / ".github" / "workflows" / "build-windows.yml").read_text(encoding="utf-8")

        self.assertIn('if "--smoke-test-frozen-deps" in sys.argv:', main_src)
        self.assertIn("def _frozen_deps_smoke_test()", main_src)
        self.assertIn("get_session", main_src)
        self.assertIn("get_vad_model", main_src)
        self.assertIn("onnx_asr.resolver", main_src)
        # Smoke test must execute BEFORE the fallback guard so missing .dist-info fails CI.
        smoke_pos = main_src.index('if "--smoke-test-frozen-deps" in sys.argv:')
        guard_pos = main_src.index("install_frozen_metadata_guard()")
        self.assertLess(smoke_pos, guard_pos)

        self.assertIn("--smoke-test-frozen-deps", workflow)
        self.assertIn("needs_windows_build", workflow)
        self.assertIn("concurrency:", workflow)

        iss = (ROOT / "installer" / "VoiceTyper.iss").read_text(encoding="utf-8")
        self.assertIn("LZMANumBlockThreads=", iss)
        self.assertNotIn("lzma2/ultra64", iss)

    def test_model_switch_falls_back_to_bundled_tiny_when_previous_restore_also_fails(self):
        app_src = (ROOT / "voicetyper" / "app.py").read_text(encoding="utf-8")
        self.assertIn('tiny_fallback = SpeechEngine("tiny")', app_src)
        self.assertIn("recovered_with_tiny", app_src)


if __name__ == "__main__":
    unittest.main()
