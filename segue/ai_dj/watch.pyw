"""What Windows starts at sign-in for Open with Serato: the small watcher (see follow_serato.py).

A file, not code on the command line, because Windows only runs sign-in commands up to 260
characters, and a long user folder name made the code version longer than that."""
import runpy
import sys
from pathlib import Path

# The install folder, not this one, so the app's modules can't stand in for Python's own.
sys.path[0] = str(Path(__file__).resolve().parent.parent)
sys.argv[1:] = ["--watch"]
runpy.run_module("ai_dj", run_name="__main__", alter_sys=True)
