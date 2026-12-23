"""DJ Suite.exe's entry point (built by installer/dj-suite.spec).

DJ Suite.exe is the whole app: it opens DJ Suite's window, and it also runs fxbox, Segue and
QueSet, as hidden helpers of itself. For that it acts like Python for the tools' own code, which
stays as plain files in DJ Suite's folder (segue/, fxbox/, queset/), exactly as in a git checkout:

    DJ Suite.exe                      the suite and its window
    DJ Suite.exe -m ai_dj --headless  Segue (in segue/)
    DJ Suite.exe hub.py --no-browser  fxbox (in fxbox/)
    DJ Suite.exe main.py --web        QueSet's page (in queset/)

So a tool that starts a copy of itself with sys.executable (Segue moving an old install, fxbox
restarting) gets DJ Suite.exe, which does the right thing. The Python libraries the tools need
(numpy, scipy, sounddevice, mido, av, Tk...) are inside DJ Suite.exe: no Python on the computer.
"""

from __future__ import annotations

import multiprocessing
import os
import runpy
import sys
import time
import traceback
from pathlib import Path

FLAGS = {"-u", "-B", "-E", "-s", "-I", "-O", "-OO", "-q", "-X"}  # Python flags a tool may pass: no effect here


def helper_log(name: str) -> Path:
    """Where a helper's errors go (a windowless exe has nowhere to print)."""
    d = Path(os.environ.get("APPDATA") or Path.home() / ".config") / "DJ Suite" / "logs"
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"{name}.log"
    try:
        if f.exists() and f.stat().st_size > 300_000:
            f.replace(f.with_suffix(".log.1"))
    except OSError:
        pass
    return f


def python_args(argv: list[str]) -> tuple[str, str, list[str]] | None:
    """("module", name, args) / ("script", path, args) / ("code", text, args) when DJ Suite.exe
    is asked to run Python code; None for DJ Suite itself."""
    args = list(argv)
    while args and (args[0] in FLAGS or (args[0].startswith("-X") and len(args[0]) > 2)):
        flag = args.pop(0)
        if flag == "-X" and args:
            args.pop(0)  # -X takes a value
    if len(args) >= 2 and args[0] == "-m":
        return "module", args[1], args[2:]
    if len(args) >= 2 and args[0] == "-c":
        return "code", args[1], args[2:]
    if args and args[0].lower().endswith((".py", ".pyw")):
        return "script", args[0], args[1:]
    return None


def run_python(kind: str, what: str, rest: list[str]) -> int:
    name = Path(what).stem if kind == "script" else what.split(".")[0]
    name = {"hub": "fxbox", "ai_dj": "segue", "main": "queset"}.get(name, name)
    if sys.stdout is None:  # windowless: print() goes nowhere, errors go to the helper's log
        sys.stdout = open(os.devnull, "w")
    # Started by the suite, stderr isn't missing but points at nothing: DJSUITE_HELPER says so
    if sys.stderr is None or (kind != "code" and os.environ.get("DJSUITE_HELPER")):
        try:
            sys.stderr = open(helper_log(name), "a", encoding="utf-8", buffering=1)
            sys.stderr.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} {kind} {what} {' '.join(rest)}\n")
        except OSError:
            sys.stderr = open(os.devnull, "w")
    errors = sys.stderr
    try:
        if kind == "module":
            sys.argv = [what, *rest]
            sys.path.insert(0, os.getcwd())  # like python -m: the current folder first
            runpy.run_module(what, run_name="__main__", alter_sys=True)
        elif kind == "script":
            script = os.path.abspath(what)
            sys.argv = [script, *rest]
            sys.path.insert(0, os.path.dirname(script))  # like python script.py: its folder first
            runpy.run_path(script, run_name="__main__")
        else:
            sys.argv = ["-c", *rest]
            sys.path.insert(0, "")
            exec(compile(what, "<string>", "exec"), {"__name__": "__main__"})
    except SystemExit as exc:
        code = exc.code
        if code is None:
            return 0
        if isinstance(code, int):
            return code
        print(code, file=sys.stderr)
        return 1
    except BaseException:
        traceback.print_exc(file=errors)
        if sys.stderr not in (errors, None):  # Segue keeps a log of its own too
            traceback.print_exc()
        return 1
    return 0


def main() -> int:
    # QueSet's analysis runs in worker processes: those are DJ Suite.exe too, and stop here
    multiprocessing.freeze_support()
    py = python_args(sys.argv[1:])
    if py:
        return run_python(*py)
    if sys.stdout is None:  # windowless: nowhere to print
        sys.stdout = sys.stderr = open(os.devnull, "w")
    import djsuite
    return djsuite.main(sys.argv[1:])


if __name__ == "__main__":
    sys.exit(main())  # like Python: waits for a tool's own (non-daemon) threads, as python would
