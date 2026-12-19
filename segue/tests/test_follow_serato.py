import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ai_dj import follow_serato as fs


class TestFollowSerato(unittest.TestCase):
    def test_spots_serato(self):
        for exe in ("Serato DJ Pro.exe", "serato dj lite.exe", "Serato DJ.exe"):
            self.assertTrue(fs.is_serato(exe), exe)
        for exe in ("Serato Studio.exe", "pythonw.exe", "Serato DJ Pro.log"):
            self.assertFalse(fs.is_serato(exe), exe)

    def test_opens_and_closes_only_when_serato_changes(self):
        self.assertEqual(fs.step(False, True), "open")
        self.assertEqual(fs.step(True, False), "close")
        self.assertIsNone(fs.step(True, True))  # closing Segue by hand while Serato runs sticks
        self.assertIsNone(fs.step(False, False))  # a Segue opened without Serato is left alone

    def test_switch_is_on_until_turned_off_and_keeps_other_settings(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "segue-settings.json"
            self.assertTrue(fs.enabled(f))
            f.write_text("not json", encoding="utf-8")
            self.assertTrue(fs.enabled(f))
            f.write_text(json.dumps({"other": 1}), encoding="utf-8")
            fs.set_enabled(False, f)
            self.assertFalse(fs.enabled(f))
            self.assertEqual(json.loads(f.read_text(encoding="utf-8"))["other"], 1)
            fs.set_enabled(True, f)
            self.assertTrue(fs.enabled(f))

    def test_sign_in_command_runs_the_watcher_from_the_install_folder(self):
        app = Path("C:/Users/Jane O'Neil-Featherstonehaugh/AppData/Local/Segue")
        py = r"C:\Users\Jane O'Neil-Featherstonehaugh\AppData\Local\Programs\Python\Python313\pythonw.exe"
        cmd = fs.watch_command(py, app)
        self.assertEqual(cmd, f'"{py}" "{app / "ai_dj" / "watch.pyw"}"')
        self.assertLess(len(cmd), 260)  # Windows doesn't run longer sign-in commands

    def test_watch_file_starts_the_watcher(self):
        import runpy
        import sys

        script = Path(fs.__file__).with_name("watch.pyw")
        calls = []
        real_run, real_argv, real_path = runpy.run_module, sys.argv[:], sys.path[:]
        runpy.run_module = lambda *a, **k: calls.append((a, k, sys.argv[1:], sys.path[0]))
        try:
            exec(compile(script.read_text(encoding="utf-8"), str(script), "exec"), {"__file__": str(script)})
        finally:
            runpy.run_module, sys.argv[:], sys.path[:] = real_run, real_argv, real_path
        (args, kw, argv, first) = calls[0]
        self.assertEqual((args, kw["run_name"], argv), (("ai_dj",), "__main__", ["--watch"]))
        self.assertEqual(first, str(script.resolve().parent.parent))

    def test_settings_api(self):
        import io
        from ai_dj import app

        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "s.json"
            real = fs.SETTINGS, fs.turn
            turned = []
            fs.turn = lambda on: (turned.append(on), fs.set_enabled(on, f))
            fs.enabled.__defaults__ = (f,)
            try:
                h = object.__new__(app.make_handler(object()))
                body = json.dumps({"follow_serato": False}).encode()
                h.path, h.rfile, h.wfile = "/api/settings", io.BytesIO(body), io.BytesIO()
                h.headers = {"Content-Type": "application/json", "Content-Length": str(len(body)), "Host": "127.0.0.1:8765"}
                h.request_version, h.requestline, h.command = "HTTP/1.1", "", "POST"
                h.do_POST()
                self.assertEqual(turned, [False])
                self.assertIn(b'"follow_serato": false', h.wfile.getvalue())
            finally:
                fs.SETTINGS, fs.turn = real
                fs.enabled.__defaults__ = (fs.SETTINGS,)

    def test_segue_it_opens_still_writes_a_log(self):
        # Its output points at nothing, which Python doesn't count as "no console": the flag
        # tells it to log anyway, or a Segue opened with Serato leaves no segue.log.
        with mock.patch.object(subprocess, "Popen") as popen:
            fs._spawn(["--from-serato"])
        self.assertEqual(popen.call_args.kwargs["env"].get("SEGUE_NO_CONSOLE"), "1")
        self.assertEqual(popen.call_args.args[0][-1], "--from-serato")

    def test_flagged_start_logs_to_file(self):
        with tempfile.TemporaryDirectory() as d:
            app = Path(d)
            (app / "ai_dj").mkdir()
            # Just the logging part of __main__, run as the watcher would start it.
            main = (Path(fs.__file__).with_name("__main__.py")).read_text(encoding="utf-8")
            head = main.split("if sys.platform == \"win32\":")[0].replace("Path(__file__)", f"Path({str(app / 'ai_dj' / 'x.py')!r})")
            code = head + "\nprint('hello from Segue')\n"
            subprocess.run([sys.executable, "-c", code], env={**os.environ, "SEGUE_NO_CONSOLE": "1"},
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
            self.assertIn("hello from Segue", (app / "segue.log").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
