import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree

try:
    from PIL import Image
except ModuleNotFoundError as exc:
    raise unittest.SkipTest("Install build-requirements.txt to test MSIX icon staging.") from exc


SCRIPT = Path(__file__).resolve().parents[1] / "tools" / "build_msix.py"
SPEC = importlib.util.spec_from_file_location("build_msix", SCRIPT)
msix = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(msix)


class MsixStagingTests(unittest.TestCase):
    def test_manifest_and_onedir_bundle_are_staged(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bundle = root / "dist" / "VoiceTyper"
            internal = bundle / "_internal"
            internal.mkdir(parents=True)
            (root / "assets").mkdir()
            (bundle / "VoiceTyper.exe").write_bytes(b"sample exe")
            (internal / "python311.dll").write_bytes(b"sample dll")
            Image.new("RGBA", (64, 64), (35, 40, 45, 255)).save(root / "assets" / "voicetyper.ico")
            with patch.object(msix, "ROOT", root), patch.object(msix, "STAGING", root / "dist" / "msix"):
                manifest = msix.build("CN=VoiceTyper Test", 73)
                xml = ElementTree.parse(manifest).getroot()
                namespaces = {
                    "a": "http://schemas.microsoft.com/appx/manifest/foundation/windows10",
                    "uap": "http://schemas.microsoft.com/appx/manifest/uap/windows10",
                    "desktop": "http://schemas.microsoft.com/appx/manifest/desktop/windows10",
                    "rescap": "http://schemas.microsoft.com/appx/manifest/foundation/windows10/restrictedcapabilities",
                }
                identity = xml.find("a:Identity", namespaces)
                self.assertEqual(identity.attrib["Publisher"], "CN=VoiceTyper Test")
                self.assertEqual(identity.attrib["Version"], "1.0.73.0")
                self.assertEqual(xml.find(".//a:Application", namespaces).attrib["Executable"], "VoiceTyper.exe")
                self.assertIsNotNone(xml.find(".//desktop:Extension[@Category='windows.fullTrustProcess']", namespaces))
                self.assertEqual(xml.find("a:Capabilities/rescap:Capability", namespaces).attrib["Name"], "runFullTrust")
                self.assertEqual(xml.find("a:Capabilities/a:Capability", namespaces).attrib["Name"], "internetClient")
                self.assertEqual(xml.find("a:Capabilities/a:DeviceCapability", namespaces).attrib["Name"], "microphone")
                self.assertTrue((root / "dist" / "msix" / "Assets" / "StoreLogo.png").is_file())
                self.assertTrue((root / "dist" / "msix" / "VoiceTyper.exe").is_file())
                self.assertTrue((root / "dist" / "msix" / "_internal" / "python311.dll").is_file())

    def test_missing_internal_dir_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bundle = root / "dist" / "VoiceTyper"
            bundle.mkdir(parents=True)
            (root / "assets").mkdir()
            (bundle / "VoiceTyper.exe").write_bytes(b"sample exe")
            Image.new("RGBA", (64, 64), (35, 40, 45, 255)).save(root / "assets" / "voicetyper.ico")
            with patch.object(msix, "ROOT", root), patch.object(msix, "STAGING", root / "dist" / "msix"):
                with self.assertRaises(FileNotFoundError):
                    msix.build("CN=VoiceTyper Test", 73)

    def test_publisher_and_version_are_validated(self):
        with self.assertRaises(ValueError):
            msix.build("", 1)
        with self.assertRaises(ValueError):
            msix.build("CN=VoiceTyper", 65536)


if __name__ == "__main__":
    unittest.main()
