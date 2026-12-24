"""Live's own window inside Setwing: only a window, for the Segue that Setwing already runs."""

import http.client
import json
import socket
import sys
import threading
import time
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

from ai_dj import app, controller, follow_serato, panel


class LiveWindow(unittest.TestCase):
    def test_window_starts_no_server_and_reads_no_library(self):
        with mock.patch.object(sys, "argv", ["ai_dj", "--window", "--port", "8799", "--from-serato"]), \
                mock.patch.object(app, "State", side_effect=AssertionError("read the library")), \
                mock.patch.object(app, "run_window") as run:
            app.main()
        run.assert_called_once_with("http://127.0.0.1:8799", focus=False)

    def test_only_library_files_can_be_dragged_out(self):
        class State:
            window = None

            def drag_file(self, path):
                return Path("/music/a.mp3") if path == "a" else None

        srv = app._Server(("127.0.0.1", 0), app.make_handler(State()))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        url = f"http://127.0.0.1:{srv.server_address[1]}"
        self.assertEqual(panel._suite_file(url, "a"), Path("/music/a.mp3"))
        self.assertIsNone(panel._suite_file(url, "C:/secret.txt"))

    def test_segue_knows_when_the_window_listens(self):
        w = app.LiveWindow(gap=0)
        here, page = socket.socketpair()
        self.addCleanup(here.close)
        self.addCleanup(page.close)
        with w.listening(False, here):
            self.assertFalse(w.open())  # the tab's page isn't the window
        with w.listening(True, here):
            self.assertTrue(w.open())
        self.assertFalse(w.open())
        w.gap = 5  # between two waits
        self.assertTrue(w.open())

    def test_a_press_right_after_the_window_closed_reaches_the_tab(self):
        class State:
            window, controller = app.LiveWindow(), controller.Controller()

        srv = app._Server(("127.0.0.1", 0), app.make_handler(State()))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        port, ctl = srv.server_address[1], State.controller

        def wait(more=""):  # what both pages do all the time
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
            self.addCleanup(c.close)
            c.request("GET", f"/api/controller?after={ctl.seq}{more}")
            return c

        def press():
            time.sleep(0.3)  # both waits have begun
            with ctl.cond:
                ctl._emit("load")

        window, tab = wait("&window=1"), wait()
        press()
        self.assertTrue(json.loads(tab.getresponse().read())["window"])  # open: only the window acts
        window.getresponse().read()
        State.window.last = None  # it goes straight into its next wait, and is closed in the middle of it
        window, tab = wait("&window=1"), wait()
        time.sleep(0.3)
        window.close()
        press()
        self.assertFalse(json.loads(tab.getresponse().read())["window"])
        tab = wait()
        press()
        self.assertFalse(json.loads(tab.getresponse().read())["window"])  # nor in the seconds after

    def follow(self, answers, run="mine"):
        """What follow_suite does over a few looks. answers: (Setwing, Segue) at each look."""
        stop, closed, looks = threading.Event(), [], iter(answers)
        now = {}

        def whoami(url):
            if url == "suite":
                now["at"] = next(looks, None)
                if now["at"] is None:
                    stop.set()
                    return {"app": "djsuite", "run": run}
            return now["at"][0 if url == "suite" else 1]
        with mock.patch.object(panel, "_whoami", whoami):
            panel.follow_suite(lambda: closed.append(1), stop, "segue", "suite", run, every=0.001, alone=0)
        return bool(closed)

    def test_window_outlives_a_crashed_setwing_but_not_the_next_one(self):
        mine, next_one, segue = {"app": "djsuite", "run": "mine"}, {"app": "djsuite", "run": "other"}, {"app": "segue"}
        self.assertFalse(self.follow([(mine, segue)] * 3))
        self.assertFalse(self.follow([(mine, None)] * 3))  # Segue restarts: Setwing looks after that
        self.assertFalse(self.follow([(mine, segue), (None, segue), (None, segue)]))  # mid-set: stays up
        self.assertTrue(self.follow([(None, segue), (next_one, segue)]))
        self.assertTrue(self.follow([(None, None)]))

    def test_the_switch_starts_no_watcher_inside_setwing(self):
        with mock.patch.object(follow_serato, "in_dj_suite", return_value=True), \
                mock.patch.object(follow_serato.sys, "platform", "win32"), \
                mock.patch.object(follow_serato, "set_enabled") as saved, \
                mock.patch.object(follow_serato, "_register") as reg, mock.patch.object(follow_serato, "_spawn") as spawn:
            follow_serato.turn(True)
            saved.assert_called_once_with(True)
            reg.assert_not_called()
            spawn.assert_not_called()
            self.assertEqual(follow_serato.watch(), 0)  # one an older Setwing left: takes itself out
            reg.assert_called_once_with(False)


if __name__ == "__main__":
    unittest.main()
