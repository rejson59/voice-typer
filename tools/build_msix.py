"""Stage VoiceTyper's standalone onedir bundle as a desktop MSIX package."""
from __future__ import annotations

import argparse
import re
import shutil
from pathlib import Path
from xml.etree.ElementTree import Element, SubElement, register_namespace, tostring

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
STAGING = ROOT / "dist" / "msix"


def _package_version(run_number: int) -> str:
    init_file = ROOT / "voicetyper" / "__init__.py"
    major, minor = 1, 0
    if init_file.is_file():
        match = re.search(r'__version__\s*=\s*["\'](\d+)\.(\d+)', init_file.read_text(encoding="utf-8"))
        if match:
            major, minor = int(match.group(1)), int(match.group(2))
    return f"{major}.{minor}.{run_number}.0"


def build(publisher: str, run_number: int) -> Path:
    if not publisher.strip() or "__" in publisher:
        raise ValueError("A certificate publisher subject is required for MSIX identity.")
    if not 0 <= run_number <= 65535:
        raise ValueError("MSIX build number must fit in a 16-bit version component.")
    bundle_dir = ROOT / "dist" / "VoiceTyper"
    exe = bundle_dir / "VoiceTyper.exe"
    internal_dir = bundle_dir / "_internal"
    icon = ROOT / "assets" / "voicetyper.ico"
    if not exe.is_file() or not internal_dir.is_dir() or not icon.is_file():
        raise FileNotFoundError(
            "Build the onedir bundle (dist/VoiceTyper/VoiceTyper.exe + _internal/) "
            "and assets/voicetyper.ico before staging MSIX.",
        )

    if STAGING.exists():
        shutil.rmtree(STAGING)
    shutil.copytree(bundle_dir, STAGING)
    assets = STAGING / "Assets"
    assets.mkdir(parents=True, exist_ok=True)
    with Image.open(icon) as source:
        image = source.convert("RGBA")
        for filename, size in (("StoreLogo.png", 50), ("Square44x44Logo.png", 44), ("Square150x150Logo.png", 150)):
            image.resize((size, size), Image.Resampling.LANCZOS).save(assets / filename, format="PNG")

    register_namespace("", "http://schemas.microsoft.com/appx/manifest/foundation/windows10")
    register_namespace("uap", "http://schemas.microsoft.com/appx/manifest/uap/windows10")
    register_namespace("desktop", "http://schemas.microsoft.com/appx/manifest/desktop/windows10")
    register_namespace("rescap", "http://schemas.microsoft.com/appx/manifest/foundation/windows10/restrictedcapabilities")
    package = Element("{http://schemas.microsoft.com/appx/manifest/foundation/windows10}Package", {
        "IgnorableNamespaces": "uap desktop rescap",
    })
    SubElement(package, "{http://schemas.microsoft.com/appx/manifest/foundation/windows10}Identity", {
        "Name": "Rejson59.VoiceTyper",
        "Publisher": publisher,
        "Version": _package_version(run_number),
        "ProcessorArchitecture": "x64",
    })
    properties = SubElement(package, "{http://schemas.microsoft.com/appx/manifest/foundation/windows10}Properties")
    SubElement(properties, "{http://schemas.microsoft.com/appx/manifest/foundation/windows10}DisplayName").text = "VoiceTyper"
    SubElement(properties, "{http://schemas.microsoft.com/appx/manifest/foundation/windows10}PublisherDisplayName").text = "VoiceTyper"
    SubElement(properties, "{http://schemas.microsoft.com/appx/manifest/foundation/windows10}Logo").text = "Assets/StoreLogo.png"
    dependencies = SubElement(package, "{http://schemas.microsoft.com/appx/manifest/foundation/windows10}Dependencies")
    SubElement(dependencies, "{http://schemas.microsoft.com/appx/manifest/foundation/windows10}TargetDeviceFamily", {
        "Name": "Windows.Desktop", "MinVersion": "10.0.19041.0", "MaxVersionTested": "10.0.26100.0",
    })
    applications = SubElement(package, "{http://schemas.microsoft.com/appx/manifest/foundation/windows10}Applications")
    app = SubElement(applications, "{http://schemas.microsoft.com/appx/manifest/foundation/windows10}Application", {
        "Id": "VoiceTyper", "Executable": "VoiceTyper.exe", "EntryPoint": "Windows.FullTrustApplication",
    })
    SubElement(app, "{http://schemas.microsoft.com/appx/manifest/uap/windows10}VisualElements", {
        "DisplayName": "VoiceTyper",
        "Description": "Lokalne dyktowanie po polsku i angielsku",
        "BackgroundColor": "#22262B",
        "Square44x44Logo": "Assets/Square44x44Logo.png",
        "Square150x150Logo": "Assets/Square150x150Logo.png",
    })
    extensions = SubElement(app, "{http://schemas.microsoft.com/appx/manifest/foundation/windows10}Extensions")
    extension = SubElement(extensions, "{http://schemas.microsoft.com/appx/manifest/desktop/windows10}Extension", {
        "Category": "windows.fullTrustProcess",
        "Executable": "VoiceTyper.exe",
    })
    SubElement(extension, "{http://schemas.microsoft.com/appx/manifest/desktop/windows10}FullTrustProcess")
    capabilities = SubElement(package, "{http://schemas.microsoft.com/appx/manifest/foundation/windows10}Capabilities")
    SubElement(capabilities, "{http://schemas.microsoft.com/appx/manifest/foundation/windows10/restrictedcapabilities}Capability", {
        "Name": "runFullTrust",
    })
    SubElement(capabilities, "{http://schemas.microsoft.com/appx/manifest/foundation/windows10}Capability", {
        "Name": "internetClient",
    })
    SubElement(capabilities, "{http://schemas.microsoft.com/appx/manifest/foundation/windows10}DeviceCapability", {
        "Name": "microphone",
    })

    manifest = STAGING / "AppxManifest.xml"
    manifest.write_bytes(tostring(package, encoding="utf-8", xml_declaration=True))
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--publisher", required=True, help="Subject of the signing certificate (for example CN=Publisher)")
    parser.add_argument("--run-number", required=True, type=int)
    args = parser.parse_args()
    print(build(args.publisher, args.run_number))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
