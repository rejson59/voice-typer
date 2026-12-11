# PyInstaller one-file build. Runtime dependencies and the default tiny model
# are bundled so the target Windows computer needs no Python installation.
from pathlib import Path
from PyInstaller.utils.hooks import collect_all

project = Path(SPECPATH)
datas = []
binaries = []
hiddenimports = [
    "pynput.keyboard._win32",
    "pynput.mouse._win32",
    "pynput._util.win32",
    "win32clipboard",
    "win32con",
    "win32api",
    "win32gui",
    "win32process",
    "win32crypt",
    "pywintypes",
    "faster_whisper.vad",
    "faster_whisper.transcribe",
    "av",
    "sounddevice",
]

# These packages load native libraries, package data, or submodules dynamically.
# collect_all includes each package's data, binaries, and importable modules.
for package in (
    "faster_whisper",
    "ctranslate2",
    "av",
    "tokenizers",
    "huggingface_hub",
    "sounddevice",
    "pynput",
):
    package_datas, package_binaries, package_hiddenimports = collect_all(package)
    datas += package_datas
    binaries += package_binaries
    hiddenimports += package_hiddenimports

# sounddevice's Windows wheel can ship PortAudio outside the module's import tree.
# Include the actual DLL and preserve its relative location for sounddevice._libname.
import importlib.util
sounddevice_spec = importlib.util.find_spec("sounddevice")
if sounddevice_spec and sounddevice_spec.origin:
    site_root = Path(sounddevice_spec.origin).parent
    search_roots = (site_root, site_root / "_sounddevice_data", site_root.parent / "_sounddevice_data")
    seen_portaudio = set()
    for search_root in search_roots:
        if not search_root.exists():
            continue
        for dll in search_root.rglob("*portaudio*.dll"):
            relative_parent = dll.parent.relative_to(site_root)
            destination = "" if str(relative_parent) == "." else str(relative_parent)
            entry = (str(dll), destination)
            if entry not in seen_portaudio:
                binaries.append(entry)
                seen_portaudio.add(entry)

model_dir = project / "assets" / "models" / "tiny"
required_model_files = ("config.json", "model.bin", "tokenizer.json", "vocabulary.json")
missing_model_files = [name for name in required_model_files if not (model_dir / name).is_file()]
if not missing_model_files:
    datas.append((str(model_dir), "assets/models/tiny"))
else:
    print(
        "Model weights are not bundled (missing " + ", ".join(missing_model_files) + "). "
        "VoiceTyper will download tiny on first launch."
    )

build_info = project / "assets" / "build_info.json"
if build_info.is_file():
    datas.append((str(build_info), "assets"))

# Remove duplicates while keeping order, which keeps the spec reproducible.
hiddenimports = list(dict.fromkeys(hiddenimports))

a = Analysis(
    [str(project / "main.py")],
    pathex=[str(project)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "unittest", "pytest"],
    noarchive=False,
    optimize=1,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="VoiceTyper",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(project / "assets" / "voicetyper.ico"),
)
