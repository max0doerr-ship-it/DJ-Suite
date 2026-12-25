# PyInstaller recipe for Setwing.exe (the release workflow and the tests' "exe" job build it):
#   pyinstaller --noconfirm installer/dj-suite.spec
# gives dist/Setwing/Setwing.exe with its libraries in dist/Setwing/_internal. The release puts
# those two next to djsuite.py, shell.html and the tools' folders, which Setwing.exe runs as they
# are (see djsuite_exe.py). The tools' own code is never packed: only the libraries they import
# (installer/exe_imports.py, written by installer/exe_deps.py).
# On a Mac (installer/build-mac.sh runs it there) it gives dist/Setwing Dev.app or Setwing Beta.app instead.
import os
import subprocess
import sys

from PyInstaller.utils.hooks import collect_all, collect_submodules

HERE = os.path.dirname(os.path.abspath(SPEC))
ROOT = os.path.dirname(HERE)

# Which build (installer/build.ps1 sets it). Beta has no FX: nothing only fxbox needs may get in
BETA = os.environ.get("DJSUITE_BUILD", "dev") == "beta"
FX_ONLY = ["aalink", "sounddevice", "_sounddevice", "_sounddevice_data", "mido", "rtmidi"]
imports_dir = HERE
if BETA:
    imports_dir = os.path.join(ROOT, "build", "beta-imports")
    os.makedirs(imports_dir, exist_ok=True)
    subprocess.run([sys.executable, os.path.join(HERE, "exe_deps.py"), "--beta",
                    os.path.join(imports_dir, "exe_imports.py")], check=True)

datas, binaries, hidden = [], [], ["exe_imports", "djsuite", "suite_update", "edition", "mac", "crash_reports"]
# Libraries that load parts of themselves by name or carry DLLs and data files
for pkg in ("av", "tkinterdnd2", "sounddevice", "_sounddevice_data", "aalink", "webview", "mutagen"):
    if BETA and pkg in FX_ONLY:
        continue
    try:
        d, b, h = collect_all(pkg)
        datas += d
        binaries += b
        hidden += h
    except Exception as exc:
        print(f"skipping {pkg}: {exc}")
if not BETA:
    hidden += collect_submodules("mido")
if sys.platform == "win32":
    hidden += ["clr", "webview.platforms.winforms", "webview.platforms.edgechromium"]

if sys.platform == "darwin":
    hidden += ["webview.platforms.cocoa", "Foundation"]

a = Analysis(
    [os.path.join(ROOT, "djsuite_exe.py")],
    pathex=[ROOT, imports_dir],
    binaries=binaries,
    datas=datas,
    hiddenimports=hidden,
    excludes=["pytest", "PyInstaller", "IPython", "matplotlib", "pandas", "PyQt5", "PyQt6", "PySide2",
              "PySide6", "gi", "cefpython3"] + (FX_ONLY if BETA else []),
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Setwing",
    icon=os.path.join(ROOT, "icon.ico" if BETA else "icon-dev.ico") if sys.platform == "win32" else None,
    console=False,  # no console window: Setwing and its helpers never flash one up
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="Setwing")

if sys.platform == "darwin":
    import re

    name = "Setwing Beta" if BETA else "Setwing Dev"
    with open(os.path.join(ROOT, "djsuite.py"), encoding="utf-8") as f:
        version = re.search(r'^VERSION = "([^"]+)"', f.read(), re.M).group(1)
    why = "Setwing reads the tracks you add there and writes your cues to them."
    app = BUNDLE(
        coll,
        name=name + ".app",
        icon=os.path.join(ROOT, "logo.png" if BETA else "logo-dev.png"),
        bundle_identifier="com.setwing." + ("beta" if BETA else "dev"),
        version=version,
        info_plist={
            "CFBundleDisplayName": name,
            "CFBundleName": name,
            "LSMinimumSystemVersion": "14.0",  # what the libraries inside need (numpy, scipy, av)
            "LSApplicationCategoryType": "public.app-category.music",
            "NSHighResolutionCapable": True,
            "NSAppSleepDisabled": True,  # it stays awake behind Serato
            "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},  # its pages come from this computer
            "NSLocalNetworkUsageDescription":
                "Setwing uses this for the set builder on your phone" + ("." if BETA else " and to follow Serato's beat with Link."),
            "NSDesktopFolderUsageDescription": why,
            "NSDocumentsFolderUsageDescription": why,
            "NSDownloadsFolderUsageDescription": why,
            "NSRemovableVolumesUsageDescription": why,
            "NSNetworkVolumesUsageDescription": why,
        },
    )
