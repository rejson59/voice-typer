import os
import tempfile
import unittest
from pathlib import Path
from PIL import Image

from tools import create_icon
from voicetyper.icons import resolve_resource_path


class IconAssetTests(unittest.TestCase):
    def test_create_icon_embeds_all_standard_windows_resolutions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "voicetyper").mkdir()
            (root / "voicetyper" / "__init__.py").write_text('__version__ = "1.0.0"\n', encoding="utf-8")
            ico_path = create_icon.main(root)
            self.assertTrue(ico_path.is_file())
            with Image.open(ico_path) as img:
                sizes = set(img.ico.sizes())
            expected = {(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)}
            self.assertTrue(expected.issubset(sizes), f"Missing ICO sizes: {expected - sizes}")

    def test_resolve_resource_path_is_independent_of_current_working_directory(self):
        original_cwd = os.getcwd()
        with tempfile.TemporaryDirectory() as tmp:
            os.chdir(tmp)
            try:
                resolved = resolve_resource_path("VoiceTyper.spec")
                self.assertIsNotNone(resolved)
                self.assertTrue(resolved.is_file())
                self.assertEqual(resolved.name, "VoiceTyper.spec")
            finally:
                os.chdir(original_cwd)


if __name__ == "__main__":
    unittest.main()
