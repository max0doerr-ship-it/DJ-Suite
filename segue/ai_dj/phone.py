"""Open the set builder on your phone over your home Wi-Fi.

When it's turned on (Sets tab > Use on your phone), Segue also listens on the local network,
on its own port, and the panel shows a QR code with a secret link. Only a phone that opened
that link (it keeps a cookie) gets in, and only to the set builder and what it needs: the
tracks, sets, waveforms and covers. Nothing else Segue does is reachable from the network.
"""
from __future__ import annotations

import json
import os
import secrets
import socket
import socketserver
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .updater import APP_DIR

PORT = 8768  # not 8766: Segue itself listens there, and Windows and Linux refuse the same port twice
CONFIG = APP_DIR / "phone.json"
COOKIE = "segue_phone"
# What the set builder uses. Everything else (settings, update key, quitting) stays local.
ALLOWED_GET = {"/builder", "/icon.ico", "/api/catalog", "/api/sets", "/api/set", "/api/track-meta", "/api/art"}
ALLOWED_POST = {"/api/sets/save", "/api/sets/delete"}


def lan_ip() -> str | None:
    """This computer's address on the local network (no data is sent anywhere)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.168.0.1", 9))
            ip = s.getsockname()[0]
        return None if ip.startswith("127.") else ip
    except OSError:
        return None


class _Exclusive(ThreadingHTTPServer):
    """Like Segue's own server: on Windows, address reuse would let a second program listen on
    the same port too, and phones would reach either one at random."""
    allow_reuse_address = os.name != "nt"

    def server_bind(self):
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        # Not HTTPServer's own: it looks this computer's name up first, which can take half a minute on a Mac
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


class Phone:
    def __init__(self, config: Path = CONFIG, port: int = PORT):
        self.config, self.port = config, port
        self.server: ThreadingHTTPServer | None = None
        self.error = ""
        self.lock = threading.Lock()
        try:
            c = json.loads(config.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            c = {}
        if not isinstance(c, dict):  # a damaged file mustn't stop Segue from opening
            c = {}
        self.token = str(c.get("token") or "") or secrets.token_urlsafe(12)
        self.on = bool(c.get("on"))

    def _save(self) -> None:
        try:
            tmp = self.config.with_name(self.config.name + ".tmp")  # half a file would unpair the phone
            tmp.write_text(json.dumps({"token": self.token, "on": self.on}), encoding="utf-8")
            os.replace(tmp, self.config)
        except OSError:
            pass

    def link(self) -> str | None:
        ip = lan_ip()
        return f"http://{ip}:{self.port}/builder?k={self.token}" if ip else None

    def view(self) -> dict:
        running = self.server is not None
        return {"on": self.on, "running": running, "url": self.link() if running else None, "error": self.error}

    def start(self, handler) -> None:
        """Listen on the network with a gated copy of Segue's handler."""
        with self.lock:
            self.on = True
            self._save()
            if self.server:
                return
            try:
                self.server = _Exclusive(("0.0.0.0", self.port), gate(handler, self))
            except OSError as exc:
                self.error = f"Couldn't open port {self.port} for your phone ({exc.strerror or exc})."
                return
            self.error = ""
            self.port = self.server.server_address[1]
            threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self) -> None:
        with self.lock:
            self.on = False
            self._save()
            if self.server:
                self.server.shutdown()
                self.server.server_close()
                self.server = None

    def new_link(self) -> None:
        """A new secret, so phones paired before have to scan again."""
        self.token = secrets.token_urlsafe(12)
        self._save()


def gate(handler, phone: Phone):
    """Segue's handler, letting in only a paired phone, and only to the set builder."""

    class Gated(handler):
        _cookie = None
        timeout = 15  # anything on the Wi-Fi can connect: idle connections mustn't pile up

        def _paired(self) -> bool:
            url = urlparse(self.path)
            key = parse_qs(url.query).get("k", [""])[0]
            if key and secrets.compare_digest(key.encode(), phone.token.encode()):
                self._cookie = phone.token
                return True
            for part in self.headers.get("Cookie", "").split(";"):
                name, _, value = part.strip().partition("=")
                if name == COOKIE and secrets.compare_digest(value.encode(), phone.token.encode()):
                    return True
            return False

        def end_headers(self):
            if self._cookie:
                self.send_header("Set-Cookie", f"{COOKIE}={self._cookie}; Max-Age=31536000; Path=/; HttpOnly; SameSite=Strict")
            super().end_headers()

        def _local(self) -> bool:
            return True  # the phone reaches Segue by this computer's address: the key is the check

        def _refuse(self) -> None:
            # Take in what the phone sent, or a Mac cuts the line before the phone has read the answer
            try:
                self.rfile.read(max(0, min(int(self.headers.get("Content-Length") or 0), 65536)))
            except (OSError, ValueError):
                pass
            body = ("<!doctype html><meta name=viewport content='width=device-width'><body style='font:16px system-ui;padding:24px'>"
                    "<h2>Not paired</h2><p>Open Segue on your computer, go to <b>Sets</b>, press <b>Use on your phone</b> "
                    "and scan the code with this phone's camera.</p>").encode()
            self.send_response(403)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if urlparse(self.path).path not in ALLOWED_GET or not self._paired():
                return self._refuse()
            super().do_GET()

        def do_POST(self):
            if urlparse(self.path).path not in ALLOWED_POST or not self._paired():
                return self._refuse()
            super().do_POST()

    return Gated
