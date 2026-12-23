import os
import sys
from pathlib import Path


class Log:
    """The log file, for a Segue with no console. On a full disk it just misses lines: a print
    that failed there kept Segue from starting."""

    encoding, errors = "utf-8", "replace"

    def __init__(self, path, mode):
        try:
            self.f = open(path, mode, encoding=self.encoding, errors=self.errors, buffering=1)
        except OSError:
            self.f = open(os.devnull, "w", encoding=self.encoding)

    def write(self, s):
        try:
            self.f.write(s)
        except OSError:
            pass
        return len(s)

    def flush(self):
        try:
            self.f.flush()
        except OSError:
            pass

    def fileno(self):
        return self.f.fileno()

    def isatty(self):
        return False


WATCHER = "--watch" in sys.argv  # the small background helper that opens Segue with Serato
WINDOW = "--window" in sys.argv  # only Live's window, for the Segue that Setwing runs

# Started with pythonw (no console): keep a log next to the app. A Segue the watcher opens has
# its output pointed at nothing rather than missing, so the watcher marks it (SEGUE_NO_CONSOLE)
# and it logs too; before, a Segue opened with Serato left no log at all.
if sys.stdout is None or os.environ.get("SEGUE_NO_CONSOLE"):
    log_file = Path(__file__).resolve().parent.parent / (
        "segue-watch.log" if WATCHER else "segue-window.log" if WINDOW else "segue.log")
    mode = "w" if WINDOW else "a"  # the watcher adds to its log: a second one starting (and quitting) mustn't wipe it
    if not WATCHER and not WINDOW:
        try:  # keep the previous run's log, so a crash is still there after reopening Segue
            log_file.replace(log_file.with_name("segue-previous.log"))
            mode = "w"
        except FileNotFoundError:
            mode = "w"
        except OSError:
            pass  # another Segue is still writing it (it's about to close): add to it, don't wipe it
    log = Log(log_file, mode)
    sys.stdout = sys.stderr = log
    import faulthandler  # a hard crash in Windows or the web view still leaves a trace

    faulthandler.enable(log)

if sys.platform == "win32":
    # The Segue shortcuts carry this ID too, so Windows shows the panel under the Segue icon
    # and "Pin to taskbar" pins the shortcut instead of Python. See shortcuts.ps1.
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            os.environ.get("DJSUITE_APP_ID") or "Segue.Panel")
    except Exception as exc:
        print(f"App ID: {exc}")

if WATCHER:
    from .follow_serato import watch

    sys.exit(watch())

if WINDOW:  # no server, no update check: Setwing's Segue does all that
    from .app import main

    main()
    sys.exit(0)

from .migrate import move_old_install, remove_old_install  # noqa: E402
from .updater import check_and_update, restart  # noqa: E402

if move_old_install():  # a pre-rename "AI DJ" install: the Segue copy takes over from here
    sys.exit(0)
remove_old_install()

if "--no-update" not in sys.argv and check_and_update():
    restart()

from .app import main  # noqa: E402

main()
