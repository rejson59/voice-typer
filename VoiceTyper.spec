# PyInstaller onedir build. Runtime dependencies and the default tiny model
# are installed together so the target Windows computer needs no Python installation.
from pathlib import Path
import importlib.metadata
import importlib.util
import os
import sys
from PyInstaller.utils.hooks import (
    collect_all,
    collect_data_files,
    collect_dynamic_libs,
    collect_submodules,
    copy_metadata,
)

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
    "onnxruntime",
    "onnxruntime.capi",
    "onnxruntime.capi.onnxruntime_pybind11_state",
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
    "uiautomation",
    "comtypes",
):
    package_datas, package_binaries, package_hiddenimports = collect_all(package)
    datas += package_datas
    binaries += package_binaries
    hiddenimports += package_hiddenimports

# onnx_asr ships small ONNX feature-extraction preprocessors (nemo128.onnx, etc.)
# and reads its own package metadata at import time; onnxruntime only needs its
# runtime capi package + native DLLs (not quantization/training tools).
datas += collect_data_files("onnx_asr")
hiddenimports += collect_submodules("onnx_asr")
hiddenimports += collect_submodules("onnxruntime.capi")
binaries += collect_dynamic_libs("onnxruntime")

# Collect HTTP/Hub transport packages dynamically imported by huggingface_hub
# or model downloaders whenever present in the build virtualenv.
for optional_pkg in (
    "httpx2",
    "httpcore2",
    "httpx",
    "httpcore",
    "hf_xet",
    "truststore",
    "certifi",
    "anyio",
    "tqdm",
    "filelock",
    "fsspec",
):
    if importlib.util.find_spec(optional_pkg) is not None:
        pkg_datas, pkg_binaries, pkg_hidden = collect_all(optional_pkg)
        datas += pkg_datas
        binaries += pkg_binaries
        hiddenimports += pkg_hidden

# Bundle .dist-info metadata for EVERY runtime distribution in the build venv so
# importlib.metadata.version(...) never crashes with PackageNotFoundError (e.g.
# httpx2, httpcore2, huggingface-hub, onnx-asr, tqdm, or future PyPI upgrades).
_BUILD_ONLY_DISTS = {
    "pip",
    "setuptools",
    "wheel",
    "pyinstaller",
    "pyinstaller-hooks-contrib",
    "altgraph",
    "pefile",
    "pywin32-ctypes",
    "pillow",
    "ruff",
    "pytest",
}
bundled_metadata = []
seen_dists = set()
for dist in importlib.metadata.distributions():
    raw_name = (dist.metadata.get("Name") or "").strip()
    if not raw_name:
        continue
    norm_name = raw_name.lower().replace("_", "-")
    if norm_name in _BUILD_ONLY_DISTS or norm_name in seen_dists:
        continue
    seen_dists.add(norm_name)
    try:
        datas += copy_metadata(raw_name)
        bundled_metadata.append(raw_name)
    except Exception as exc:
        print(f"Skipping metadata for {raw_name}: {exc}")
print("Bundled package metadata: " + ", ".join(sorted(bundled_metadata, key=str.lower)))

# Bundle the Microsoft C/C++ runtime beside python311.dll. Windows machines
# without the VC Redistributable otherwise fail very early with a misleading
# "Failed to load Python DLL" error before the app can start.
# Prefer the newest redistributable (VCToolsRedistDir / System32) so recent
# native wheels like onnxruntime and ctranslate2 load cleanly alongside Python.
crt_names = (
    "vcruntime140.dll",
    "vcruntime140_1.dll",
    "msvcp140.dll",
    "msvcp140_1.dll",
    "msvcp140_atomic_wait.dll",
)
crt_roots = []
redist = os.environ.get("VCToolsRedistDir")
if redist:
    crt_roots.extend(Path(redist).glob("**/x64"))
crt_roots.extend([
    Path(os.environ.get("WINDIR", r"C:\Windows")) / "System32",
    Path(sys.executable).resolve().parent,
    Path(sys.base_prefix),
    Path(sys.base_prefix) / "DLLs",
    Path(sys.prefix),
    Path(sys.prefix) / "DLLs",
])

bundled_crt = set()
for dll_name in crt_names:
    dll = next((root / dll_name for root in crt_roots if (root / dll_name).is_file()), None)
    if dll is None:
        raise RuntimeError(f"Required Microsoft runtime DLL not found for standalone build: {dll_name}")
    # Force the chosen redistributable into the one-file extraction root so
    # python311.dll and native inference wheels resolve the same runtime copy.
    binaries = [entry for entry in binaries if Path(entry[0]).name.casefold() != dll_name.casefold()]
    binaries.append((str(dll), "."))
    bundled_crt.add(dll_name.lower())
print("Bundled Microsoft C/C++ runtime: " + ", ".join(sorted(bundled_crt)))

# sounddevice's Windows wheel can ship PortAudio outside the module's import tree.
# Include the actual DLL and preserve its relative location for sounddevice._libname.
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
required_model_files = ("config.json", "model.bin", "tokenizer.json")
missing_model_files = [name for name in required_model_files if not (model_dir / name).is_file()]
if not ((model_dir / "vocabulary.txt").is_file() or (model_dir / "vocabulary.json").is_file()):
    missing_model_files.append("vocabulary.txt|vocabulary.json")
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

app_ico = project / "assets" / "voicetyper.ico"
if app_ico.is_file():
    datas.append((str(app_ico), "assets"))

# Remove duplicates while keeping order, which keeps the spec reproducible.
datas = list(dict.fromkeys(datas))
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
# Ensure only our selected top-level Microsoft CRT DLLs ship (no stale copies
# hidden inside PySide6/ or other wheels that could conflict with onnxruntime).
a.binaries = [
    entry for entry in a.binaries
    if not (
        Path(entry[0]).name.casefold() in bundled_crt
        and Path(entry[0]).parent != Path(".")
    )
]
pyz = PYZ(a.pure)
# Install as an onedir bundle instead of extracting every launch into a random
# %TEMP%\\_MEI... folder. That avoids Python DLL loading failures on systems
# whose temp-directory policy, antivirus, or loader search path blocks a DLL's
# dependencies; all native DLLs sit beside the app in the installed _internal dir.
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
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
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="VoiceTyper",
)
