"""Lists every module the tools' code imports, for DJ Suite.exe (installer/exe_imports.py).

DJ Suite.exe runs fxbox, Segue and QueSet from their plain .py files in DJ Suite's folder (see
djsuite_exe.py), so PyInstaller never sees their code. It only packs what installer/exe_imports.py
imports: this script writes that file from the tools' own imports (the standard library and the
libraries they use), leaving the tools' own modules out so the files on disk are what runs.

    python installer/exe_deps.py           write installer/exe_imports.py
    python installer/exe_deps.py --beta F  write the Beta's to file F: without fxbox (dj-suite.spec does this)
    python installer/exe_deps.py --check   fail if it's out of date (the suite's tests run this)
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = Path(__file__).resolve().parent / "exe_imports.py"
# The tools' code that DJ Suite.exe runs, and where each tool's own modules live
TOOLS = {
    "segue": ROOT / "segue",
    "fxbox": ROOT / "fxbox",
    "queset": ROOT / "queset",
}
SKIP_DIRS = {"tests", "tools", "docs", "dist", "build", "__pycache__", "samples", "assets"}
# Imported by name at run time, so not seen in the code: mido picks its MIDI backend by name
EXTRA = ["mido.backends.rtmidi", "mido.backends.backend"]
# Only for development or other platforms: never needed inside DJ Suite.exe on Windows
NEVER = {"pytest", "setuptools", "pip", "PyInstaller", "objc", "AppKit", "Foundation", "Quartz",
         "gi", "fcntl", "termios", "pwd", "grp", "resource", "posix", "_posixsubprocess", "synth",
         "System"}  # System: .NET namespaces (pythonnet), there once `clr` is loaded


def tool_files(without: tuple[str, ...] = ()) -> list[Path]:
    out = []
    for name, folder in TOOLS.items():
        if name in without:
            continue
        for f in sorted(folder.rglob("*.py")) + sorted(folder.rglob("*.pyw")):
            if not SKIP_DIRS.intersection(f.relative_to(folder).parts[:-1]):
                out.append(f)
    return out


def own_names() -> set[str]:
    """Top-level names that are the tools' own modules (never packed: their files run)."""
    names = set()
    for folder in TOOLS.values():
        for f in folder.iterdir():
            if f.suffix in (".py", ".pyw"):
                names.add(f.stem)
            elif f.is_dir() and (f / "__init__.py").is_file():
                names.add(f.name)
    return names


def imports(without: tuple[str, ...] = ()) -> list[str]:
    own = own_names()
    found: set[str] = set()
    for f in tool_files(without):
        tree = ast.parse(f.read_text(encoding="utf-8"), str(f))
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                for a in n.names:
                    found.add(a.name)
            elif isinstance(n, ast.ImportFrom) and n.level == 0 and n.module:
                found.add(n.module)
                for a in n.names:  # `from scipy import signal`: signal may be a submodule
                    if a.name != "*":
                        found.add(f"{n.module}.{a.name}")
    keep = {m for m in found if m.split(".")[0] not in own | NEVER | {"__future__"}}
    return sorted(keep | (set() if "fxbox" in without else set(EXTRA)))


def render(mods: list[str]) -> str:
    lines = ['"""Written by installer/exe_deps.py: every module fxbox, Segue and QueSet import, so',
             'PyInstaller packs them into DJ Suite.exe. Don\'t edit: run `python installer/exe_deps.py`."""',
             "# flake8: noqa", "# fmt: off", ""]
    for m in mods:
        top, _, rest = m.rpartition(".")
        if top:  # a submodule, or a name inside a module: both are fine
            lines += ["try:", f"    from {top} import {rest}", "except Exception:", "    pass"]
        else:
            lines += ["try:", f"    import {m}", "except Exception:", "    pass"]
    return "\n".join(lines) + "\n"


def main(argv: list[str]) -> int:
    if "--beta" in argv:
        Path(argv[argv.index("--beta") + 1]).write_text(render(imports(without=("fxbox",))), encoding="utf-8")
        return 0
    text = render(imports())
    if "--check" in argv:
        if not OUT.is_file() or OUT.read_text(encoding="utf-8") != text:
            print("installer/exe_imports.py is out of date: run python installer/exe_deps.py", file=sys.stderr)
            return 1
        return 0
    OUT.write_text(text, encoding="utf-8")
    print(f"wrote {OUT} ({text.count('try:')} modules)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
