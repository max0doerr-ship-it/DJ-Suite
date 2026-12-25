import json
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from ai_dj import follow_serato, phone, sets
from ai_dj.app import State, make_handler
from ai_dj.phone import Phone
from ai_dj.serato import SeratoSource


class TestPhone(unittest.TestCase):
    def setUp(self):
        d = Path(tempfile.mkdtemp())
        self.state = State(SeratoSource(legacy_dir=d / "_Serato_", v4_dir=d / "none", extra_dirs=[]),
                           sets.SetStore(d / "sets", downloads=d / "Downloads"))
        self.phone = Phone(config=d / "phone.json", port=0)
        self.phone.start(make_handler(self.state))
        self.addCleanup(self.phone.stop)
        self.base = f"http://127.0.0.1:{self.phone.port}"

    def call(self, path, body=None, cookie=None):
        req = urllib.request.Request(self.base + path, None if body is None else json.dumps(body).encode(),
                                     {"Content-Type": "application/json", **({"Cookie": cookie} if cookie else {})})
        try:
            r = urllib.request.urlopen(req)
            return r.status, r.read(), r.headers
        except urllib.error.HTTPError as e:
            return e.code, e.read(), e.headers

    def test_its_port_is_free_while_the_tools_run(self):
        """It was Segue's own port, so turning it on always failed: "Couldn't open port 8766"."""
        self.assertNotIn(phone.PORT, (8765, follow_serato.PORT, 8767, 8770))  # fxbox, Segue, QueSet, Setwing

    def test_only_a_paired_phone_gets_in(self):
        self.assertEqual(self.call("/builder")[0], 403)
        self.assertEqual(self.call("/builder?k=wrong")[0], 403)
        status, page, headers = self.call("/builder?k=" + self.phone.token)
        self.assertEqual(status, 200)
        self.assertIn(b"Segue Sets", page)
        cookie = headers["Set-Cookie"].split(";")[0]
        self.assertEqual(self.call("/api/sets", cookie=cookie)[0], 200)
        saved = self.call("/api/sets/save", {"set": {"segue_set": 1, "name": "Phone", "tracks": [{"title": "T"}]}}, cookie)
        self.assertEqual(saved[0], 200)
        self.assertEqual([s["name"] for s in self.state.sets.list()], ["Phone"])

    def test_nothing_else_is_reachable(self):
        cookie = f"segue_phone={self.phone.token}"
        for path in ("/", "/api/state", "/api/phone", "/api/stats"):
            self.assertEqual(self.call(path, cookie=cookie)[0], 403, path)
        for path in ("/api/quit", "/api/update-key", "/api/phone/off", "/api/sets/tracks-file", "/api/controller/learn"):
            self.assertEqual(self.call(path, {}, cookie)[0], 403, path)

    def test_it_opens_without_looking_the_computers_name_up(self):
        """That lookup takes half a minute on some Macs, and Setwing waited for it."""
        from ai_dj.app import _Server
        with mock.patch("socket.getfqdn", side_effect=AssertionError("looked the name up")):
            for server in (_Server, phone._Exclusive):
                server(("127.0.0.1", 0), None).server_close()

    def test_odd_keys_are_refused_not_crashed_on(self):
        self.assertEqual(self.call("/builder?k=%C3%A9")[0], 403)
        self.assertEqual(self.call("/api/sets", cookie="segue_phone=\u00e9".encode().decode("latin-1"))[0], 403)

    def test_segue_itself_only_answers_this_computer(self):
        from http.server import ThreadingHTTPServer
        import threading

        srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.state))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        self.assertEqual(urllib.request.urlopen(base + "/api/phone").status, 200)
        # A web page whose own domain points at 127.0.0.1 (DNS rebinding) gets nothing.
        req = urllib.request.Request(base + "/api/phone", headers={"Host": "evil.example"})
        with self.assertRaises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req)
        self.assertEqual(e.exception.code, 403)

    def test_new_link_unpairs_and_settings_persist(self):
        old = self.phone.token
        self.phone.new_link()
        self.assertEqual(self.call("/api/sets", cookie=f"segue_phone={old}")[0], 403)
        again = Phone(config=self.phone.config)
        self.assertEqual((again.token, again.on), (self.phone.token, True))
        self.phone.stop()
        self.assertFalse(Phone(config=self.phone.config).on)


if __name__ == "__main__":
    unittest.main()
