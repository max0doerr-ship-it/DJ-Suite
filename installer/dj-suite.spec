# PyInstaller recipe for DJ Suite.exe (the release workflow and the tests' "exe" job build it):
#   pyinstaller --noconfirm installer/dj-suite.spec
# gives dist/DJ Suite/DJ Suite.exe with its libraries in dist/DJ Suite/_internal. The release puts
# those two next to djsuite.py, shell.html and the tools' folders, which DJ Suite.exe runs as they
# are (see djsuite_exe.py). The tools' own code is never packed: only the libraries they import
# (installer/exe_imports.py, written by installer/exe_deps.py).
import os
import sys

from PyInstaller.utils.hooks import collect_all, collect_submodules

HERE = os.path.dirname(os.path.abspath(SPEC))
ROOT = os.path.dirname(HERE)

datas, binaries, hidden = [], [], ["exe_imports", "djsuite", "suite_update", "crash_reports"]
# Libraries that load parts of themselves by name or carry DLLs and data files
for pkg in ("av", "tkinterdnd2", "sounddevice", "_sounddevice_data", "aalink", "webview", "mutagen"):
    try:
        d, b, h = collect_all(pkg)
        datas += d
        binaries += b
        hidden += h
    except Exception as exc:
        print(f"skipping {pkg}: {exc}")
hidden += collect_submodules("mido")
if sys.platform == "win32":
    hidden += ["clr", "webview.platforms.winforms", "webview.platforms.edgechromium"]

a = Analysis(
    [os.path.join(ROOT, "djsuite_exe.py")],
    pathex=[ROOT, HERE],
    binaries=binaries,
    datas=datas,
    hiddenimports=hidden,
    excludes=["pytest", "PyInstaller", "IPython", "matplotlib", "pandas", "PyQt5", "PyQt6", "PySide2",
              "PySide6", "gi", "cefpython3"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="DJ Suite",
    icon=os.path.join(ROOT, "icon.ico"),
    console=False,  # no console window: DJ Suite and its helpers never flash one up
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="DJ Suite")
