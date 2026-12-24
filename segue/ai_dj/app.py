"""Local web app: watches Serato and serves live suggestions at http://localhost:8766."""

from __future__ import annotations

import argparse
import contextlib
import datetime as _dt
import json
import os
import select
import socket
import threading
import time
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .learning import StyleModel
from . import mashup
from .matching import Settings, camelot_str, energy_of, suggest, to_bpm, to_camelot
from .panel import run_panel, run_window
from .serato import SeratoSource, stream_service
from . import controller, follow_serato, phone, prepare, recap, sets, setprep, stats
from .serato_meta import art_file, sc_id, summaries, track_meta
from . import __version__, changelog, updater

MAX_BODY = 25_000_000  # bytes
UI = (Path(__file__).parent / "ui.html").read_bytes()
BUILDER = (Path(__file__).parent / "builder.html").read_bytes()
if updater.in_dj_suite():  # testers only know Setwing, and this page is also the one on their phone
    BUILDER = BUILDER.replace(b"Segue", b"Setwing")
ICON = (Path(__file__).parent / "icon.ico").read_bytes()
QRCODE = (Path(__file__).parent / "qrcode.js").read_bytes()  # MIT, Kazuhiko Arase


class State:
    def __init__(self, source: SeratoSource, set_store: sets.SetStore | None = None,
                 ctl: controller.Controller | None = None):
        self.source = source
        self.controller = ctl or controller.Controller()
        self.window = LiveWindow()
        self.sets = set_store or sets.SetStore(downloads=sets.downloads_dir())
        self.loaded: list[dict] = []  # every track loaded onto a deck this session
        self.lock = threading.Lock()
        self.library: list[dict] = []
        self.files: list[dict] = []
        self.library_streams: list[dict] = []
        self.library_mark = None
        self.history_mark = None
        self.now: tuple = (None, {}, [])
        self.style = StyleModel([])
        self.generation = 0  # goes up whenever the library or what's playing changes
        self._memo: dict = {}
        self.prepare = prepare.Prepare()  # puts a set into Serato's Prepare panel
        self.phone: phone.Phone | None = None  # set builder on the phone; main() sets it up
        self.recaps = recap.Recaps()
        self.closing_at = 0.0  # Serato closed after a gig: quit at this time unless the recap is used

    def refresh(self) -> None:
        with self.lock:
            mark = self.source.library_marker()
            hmark = self.source.change_marker()
            files_changed = mark != self.library_mark
            if files_changed:
                try:
                    everything = self.source.load_library()
                except OSError as exc:  # locked or half there: keep what we had, try again next time
                    print(f"Library: {exc}")
                    everything = None
                # Serato rewrote the library while it was being read, so the read may be cut
                # short: keep the last full one and read again on the next refresh.
                first = self.library_mark is None
                if everything is not None and (self.source.library_marker() == mark or first):
                    # 'database V2' also lists streams Serato has seen; those join the stream catalog.
                    self.files = [t for t in everything if not stream_service(t.get("path"))]
                    self.library_streams = [t for t in everything if stream_service(t.get("path"))]
                    self.library_mark = mark
                else:
                    files_changed = first  # nothing new to show yet
            if files_changed or hmark != self.history_mark:
                # Streamed tracks only exist in the history, so re-merge them when it changes.
                have = {(t.get("title") or "").lower() + "\0" + (t.get("artist") or "").lower() for t in self.files}
                catalog = self.source.streamed_catalog(self.library_streams)
                streams = [
                    t for t in catalog
                    if (t.get("title") or "").lower() + "\0" + (t.get("artist") or "").lower() not in have
                ]
                self.library = self.files + streams
                self.now = self.source.now_playing(catalog)
                self.loaded = self.source.session_history()
                self.style = StyleModel(self.source.history_sessions())
                self.history_mark = hmark
                self.generation += 1
                self._memo = {}

    def snapshot(self) -> tuple:
        """(generation, now playing, library, style), all from the same read of Serato."""
        with self.lock:
            return self.generation, self.now, self.library, self.style

    def memo(self, generation: int, key: tuple, make, keep: int = 8):
        """make(), worked out again only when Serato's data has changed since. The panel asks
        for the same suggestions every 2 seconds, and they only change when something does.
        Keeps the latest few answers of each kind (key[0]), so trying lots of settings
        doesn't pile up memory."""
        k = (generation, key)
        hit = self._memo.get(k)
        if hit is None:
            hit = make()
            with self.lock:
                if generation == self.generation:
                    same_kind = [old for old in self._memo if old[1][0] == key[0]]
                    for old in same_kind[: max(0, len(same_kind) - keep + 1)]:
                        del self._memo[old]
                    self._memo[k] = hit
        return hit

    def drag_file(self, path: str) -> Path | None:
        """The file to drag into Serato, only for tracks in the library."""
        with self.lock:
            known = any(t.get("path") == path for t in self.files)
        return self.source.local_file(path) if known else None


class LiveWindow:
    """Whether Live's own window (Setwing) is open: its page is always waiting for a controller
    button, apart from a moment between two waits. A wait whose connection is gone doesn't count:
    the window was closed, and the Live tab has to act on the very next press."""

    def __init__(self, gap: float = 5.0):
        self.gap, self.last, self.lock = gap, None, threading.Lock()
        self.waiting: list[socket.socket] = []

    @contextlib.contextmanager
    def listening(self, is_window: bool, conn: socket.socket):
        if not is_window:
            yield
            return
        with self.lock:
            self.waiting.append(conn)
        try:
            yield
        finally:
            with self.lock:
                self.waiting.remove(conn)
                self.last = None if _hung_up(conn) else time.monotonic()

    def open(self) -> bool:
        with self.lock:
            if self.waiting:  # it went into its next wait: only a closed window hangs up on that
                return any(not _hung_up(c) for c in self.waiting)
            return self.last is not None and time.monotonic() - self.last < self.gap


def _hung_up(conn: socket.socket) -> bool:
    """The page on the other end is gone. Never waits."""
    try:
        return bool(select.select([conn], [], [], 0)[0]) and not conn.recv(1, socket.MSG_PEEK)
    except (OSError, ValueError):
        return True


TAGGED_MIN = 5  # fewer tagged tracks than this and a filter on that tag does next to nothing


def _genre(t: dict) -> bool:
    return bool((t.get("genre") or "").strip())


def library_tags(library: list[dict]) -> dict[str, bool]:
    """Whether enough tracks have an energy or a genre tag for those filters to matter."""
    counts = {"energy": 0, "genre": 0}
    for t in library:
        if counts["energy"] < TAGGED_MIN and energy_of(t) is not None:
            counts["energy"] += 1
        if counts["genre"] < TAGGED_MIN and _genre(t):
            counts["genre"] += 1
        if min(counts.values()) >= TAGGED_MIN:
            break
    return {k: n >= TAGGED_MIN for k, n in counts.items()}


def _track_view(t: dict | None) -> dict | None:
    if not t:
        return None
    return {
        "title": t.get("title") or str(t.get("path", "")).replace("\\", "/").rsplit("/", 1)[-1],
        "artist": t.get("artist") or "",
        "bpm": to_bpm(t.get("bpm")),
        "key": t.get("key"),
        "camelot": camelot_str(t.get("key")),
        "energy": energy_of(t),
        "genre": t.get("genre") or "",
        "deck": t.get("deck"),
        "stream": t.get("stream"),
        "file": None if t.get("stream") else t.get("path"),  # what the panel drags into Serato
    }


def _settings(q: dict[str, str]) -> Settings:
    s = Settings()
    for crit in s.filters:
        if crit in q:
            s.filters[crit] = q[crit] == "1"
    try:
        s.bpm_tolerance_pct = min(20.0, max(1.0, float(q.get("tol", s.bpm_tolerance_pct))))
        s.energy_max_step = min(9, max(0, int(q.get("estep", s.energy_max_step))))
    except ValueError:
        pass  # keep the defaults rather than fail the whole panel
    s.use_style = q.get("style", "1") == "1"
    return s


def _serato_dirs(state: State) -> list[Path]:
    return [state.source.legacy_dir, *state.source.extra_dirs]


def _crate_tracks(state: State, crate: str) -> list[dict]:
    state.refresh()
    return setprep.source_tracks(_serato_dirs(state), crate, state.library)


def _int(v) -> int | None:
    """A whole number from a query or a body, or None for anything else ("²", "1e400", null)."""
    try:
        return int(v) if isinstance(v, (int, str)) and not isinstance(v, bool) and str(v).strip().isdecimal() else None
    except (ValueError, OverflowError):
        return None


def setprep_view(state: State, q: dict[str, str]) -> dict:
    state.refresh()
    gen, _, library, style = state.snapshot()
    full = setprep.source_tracks(_serato_dirs(state), q.get("crate", ""), library)
    # Remembered until Serato's data or the crate changes, so going back to a set is instant.
    crate = (q.get("crate", ""), tuple(t.get("path") for t in full))
    return state.memo(gen, ("setprep", crate, tuple(sorted(q.items()))), lambda: _setprep_plan(state, gen, style, crate, full, q))


def _setprep_plan(state: State, gen: int, style, crate: tuple, full: list[dict], q: dict[str, str]) -> dict:
    tracks = full[: setprep.MAX_TRACKS]
    start = _int(q.get("start"))
    length = _int(q.get("length"))
    s = _settings(q)
    # Scoring every pair is the slow half, and trying another arc, length or opener reuses it.
    matching = tuple(sorted((k, v) for k, v in q.items() if k not in ("arc", "start", "length")))
    # Each one holds a score for every pair, which is a lot for a big crate, so keep only two.
    tables = state.memo(gen, ("pairs", crate, matching), lambda: setprep.pair_tables(tracks, s, style), keep=2)
    plan = setprep.plan_set(tracks, s, style, q.get("arc", "peak"), start, length=length, tables=tables)
    return {
        "crate": q.get("crate", ""),
        "size": len(tracks),
        "truncated": len(full) > len(tracks),
        "tracks": [
            {**_track_view(tracks[i]), "id": i, "level": lv, "target": tg}
            for i, lv, tg in zip(plan["order"], plan["levels"], plan["targets"])
        ],
        "transitions": [{k: v for k, v in t.items() if k != "parts"} for t in plan["transitions"]],
        "basis": plan["basis"],
    }


def setprep_export(state: State, body: dict) -> dict:
    crate = str(body.get("crate", ""))
    tracks = _crate_tracks(state, crate)[: setprep.MAX_TRACKS]
    order = body.get("order") or []
    ok_ids = isinstance(order, list) and all(isinstance(i, int) and 0 <= i < len(tracks) for i in order) and len(set(order)) == len(order)
    if body.get("size") != len(tracks) or not order or not ok_ids:
        return {"error": "The crate changed since the set was built. Build it again, then save."}
    try:
        return setprep.export_crate([tracks[i] for i in order], crate, _serato_dirs(state), str(body.get("name") or "") or None)
    except ValueError as e:
        return {"error": str(e)}
    except OSError as e:
        return {"error": f"Couldn't save the crate: {e}"}


def set_view(state: State, set_id: str) -> dict:
    state.refresh()
    with state.lock:
        loaded = list(state.loaded)
    s = state.sets.follow(set_id, loaded)
    if not s:
        return {"error": "That set isn't here any more."}
    return {**s, "tracks": [{**t, "camelot": t.get("camelot") or camelot_str(t.get("key"))} for t in s["tracks"]]}


def set_next(state: State) -> dict | None:
    """The next track of the set being played, for the Live tab."""
    set_id = state.sets.active_id()
    if not set_id:
        return None
    with state.lock:
        loaded = list(state.loaded)
    s = state.sets.follow(set_id, loaded)
    if not s:
        return None
    i = s["up_next"]
    return {"id": s["id"], "name": s["name"], "index": i, "count": len(s["tracks"]),
            "played": len(s["done"]), "track": s["tracks"][i] if i is not None else None}


def catalog_with_serato(state: State, library: list[dict]) -> dict:
    """The set builder's tracks, with each SoundCloud track's length, play count and artwork
    from Serato's saved metadata."""
    out = sets.tracks_file(library)
    extra = summaries(state.source.legacy_dir)
    for t in out["tracks"]:
        info = extra.get(sc_id(t) or "")
        if info:
            t.update({k: v for k, v in info.items() if v})
    return out


def sets_post(state: State, path: str, body: dict) -> dict:
    """Sets tab and set builder actions."""
    if not isinstance(body, dict):
        return {"error": "Bad request"}
    action = path.rsplit("/", 1)[-1]
    set_id = str(body.get("id", ""))
    try:
        if action == "save":  # a set from the builder, or a set file opened in the panel
            base = body.get("base")
            s = state.sets.save(body.get("set"), base if isinstance(base, str) else None)
            return {"ok": True, "id": s["id"], "name": s["name"], "updated": s["updated"]}
        if action == "start":
            state.refresh()
            with state.lock:
                loaded = list(state.loaded)
            state.sets.start(set_id, loaded)
        elif action == "stop":
            state.sets.stop()
        elif action == "restart":
            state.sets.reset(set_id)
        elif action == "mark":
            index = _int(body.get("index"))
            if index is None:
                raise ValueError("Bad track number")
            state.sets.mark(set_id, index, bool(body.get("done")))
        elif action == "delete":
            state.sets.delete(set_id)
        elif action == "prepare":  # the ones you haven't played yet, in order
            s = set_view(state, set_id)
            if s.get("error"):
                return s
            left = [t for i, t in enumerate(s["tracks"]) if i not in s["done"]]
            return state.prepare.start(set_id, left, state.source.master_db)
        elif action == "prepare-stop":
            state.prepare.stop()
            return state.prepare.view()
        elif action == "tracks-file":
            state.refresh()
            with state.lock:
                library = list(state.library)
            data = catalog_with_serato(state, library)
            for t in data["tracks"]:
                t.pop("art", None)  # the covers stay on this computer
            return {"ok": True, "path": str(sets.save_tracks_file(library, data=data))}
        else:
            return {"error": "Unknown action"}
    except ValueError as e:
        return {"error": str(e)}
    except OSError as e:
        return {"error": f"Couldn't save: {e}"}
    return {"ok": True}


def stats_view(state: State, period: str) -> dict:
    """Remembered until Serato's data changes (or the day does, for "this month"): the tab
    reloads every minute and reading every set again took most of a second each time."""
    state.refresh()
    gen, _, library, _ = state.snapshot()
    day = _dt.date.today().isoformat()
    return state.memo(gen, ("stats", period, day),
                      lambda: stats.build(library, state.source.history_sessions(), period), keep=4)


def _gigs(state: State) -> list[tuple[str, list[dict]]]:
    """Every gig, remembered until Serato's history changes. Working them out reads every set
    and took many seconds with a big library and a long history."""
    state.refresh()
    gen, _, library, _ = state.snapshot()
    return state.memo(gen, ("gigs",), lambda: recap.gigs(state.source.history_session_files(), library), keep=1)


def recap_view(state: State, gid: str) -> dict:
    """A gig's recap (the latest when no id is given) and the gig history."""
    all_gigs = _gigs(state)
    names = state.recaps.names()
    found = next((g for g in all_gigs if g[0] == gid), None) or (all_gigs[-1] if all_gigs and not gid else None)
    return {
        "recap": recap.build(found[0], found[1], names) if found else None,
        "gigs": recap.history(all_gigs, names),
    }


def recap_pending(state: State) -> dict:
    """The gig to offer a recap for, once Serato has closed after it."""
    state.refresh()  # cheap when nothing changed, and the gig that just ended must be in
    gen, _, library, _ = state.snapshot()
    latest = state.memo(gen, ("latest-gig",),
                        lambda: recap.gigs(state.source.history_session_files()[-1:], library), keep=1)
    gid = state.recaps.pending(latest)
    return {"gig": recap.summary(gid, latest[-1][1], state.recaps.names()) if gid else None,
            "closing": bool(state.closing_at)}


CLOSE_GRACE = 60  # seconds the recap offer keeps Segue open after Serato closes
MIN_GIG = 3  # tracks: a shorter session isn't worth holding Segue open for


def close_with_serato(state: State) -> bool:
    """Serato closed and the watcher wants Segue to close too. After a gig, hold off so the
    recap offer can be seen: close once it's dismissed, or after CLOSE_GRACE seconds untouched.
    True when Segue is holding off, False when it should quit now."""
    try:
        gig = recap_pending(state)["gig"]
    except Exception as exc:  # never keep Segue open because the recap broke
        print(f"Recap on close: {exc}")
        gig = None
    if not gig or gig.get("tracks", 0) < MIN_GIG:
        return False
    state.closing_at = time.time() + CLOSE_GRACE
    threading.Thread(target=_quit_when_due, args=(state,), daemon=True).start()
    return True


def _quit_when_due(state: State, sleep=time.sleep, quit=lambda: os._exit(0)) -> None:
    while state.closing_at:
        if state.recaps.serato_running():  # Serato is back: stay open after all
            state.closing_at = 0.0
            return
        if time.time() >= state.closing_at:
            quit()
            return
        sleep(1)


def recap_post(state: State, path: str, body: dict) -> dict:
    """Recap actions: name a gig, dismiss the offer, save it as a set, save a share card."""
    if not isinstance(body, dict):
        return {"error": "Bad request"}
    action = path.rsplit("/", 1)[-1]
    if not isinstance(body.get("id", ""), str) or ("name" in body and not isinstance(body["name"], (str, type(None)))):
        return {"error": "Bad request"}
    gid = recap.gid_safe(body.get("id", ""))
    if not gid and action in ("seen", "rename", "save-set", "card"):
        return {"error": "That gig isn't in Serato's history any more."}
    try:
        if action == "seen":
            state.recaps.mark_seen(gid)
            return {"ok": True}
        if action == "stay":  # used the recap after Serato closed: stay open
            state.closing_at = 0.0
            return {"ok": True}
        if action == "hold":  # the offer just showed: give it the full minute from now
            if state.closing_at:
                state.closing_at = time.time() + CLOSE_GRACE
            return {"ok": True}
        if action == "rename":
            state.recaps.rename(gid, str(body.get("name") or ""))
            return {"ok": True}
        if action not in ("save-set", "card"):
            return {"error": "Unknown action"}
        r = recap_view(state, gid)["recap"]
        if not r or r["id"] != gid:
            return {"error": "That gig isn't in Serato's history any more."}
        if action == "save-set":
            s = state.sets.save(recap.as_set(r))
            return {"ok": True, "id": s["id"], "name": s["name"]}
        path_out = recap.save_card(r, str(body.get("png", "")))
        return {"ok": True, "path": str(path_out), "file": path_out.name}
    except ValueError as e:
        return {"error": str(e)}
    except OSError as e:
        return {"error": f"Couldn't save: {e}"}


def controller_post(ctl: controller.Controller, path: str, body: dict) -> dict:
    """Controller setup in the panel: start listening, learn a button, forget one."""
    action = path.rsplit("/", 1)[-1]
    try:
        if action == "enable":
            ctl.enable()
        elif action == "learn":
            ctl.learn(str(body.get("action", "")))
        elif action == "cancel":
            ctl.cancel()
        elif action == "disable":
            ctl.disable()
        elif action == "clear":
            ctl.clear(str(body.get("action", "")))
        else:
            return {"error": "Unknown action"}
    except ValueError as e:
        return {"error": str(e)}
    return {"ok": True, "status": ctl.status()}


def make_handler(state: State):
    class Handler(BaseHTTPRequestHandler):
        timeout = 30  # a request that stops halfway mustn't hold a thread for good

        def log_message(self, *a):  # keep the console quiet
            pass

        def _send(self, body: bytes, ctype: str) -> None:
            try:
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
            except ConnectionError:  # the page stopped waiting (WinError 10053 in Max's log)
                self.close_connection = True

        def _json(self) -> dict | None:
            # JSON-only, so a web page in a normal browser can't post here (needs a CORS preflight).
            if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                self.send_error(415)
                return None
            try:
                size = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                size = -1
            if not 0 <= size <= MAX_BODY:  # a share card is the biggest thing posted, a few MB
                self.send_error(413)
                return None
            try:
                body = json.loads(self.rfile.read(size) or b"{}")
            except (ValueError, UnicodeDecodeError):
                body = None
            if not isinstance(body, dict):
                self.send_error(400)
                return None
            return body

        def _local(self) -> bool:
            """Only this computer's own pages. A web page that points its own domain at 127.0.0.1
            (DNS rebinding) would otherwise count as Segue itself and could use everything."""
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
            return host in ("127.0.0.1", "localhost", "::1")

        def do_POST(self):
            if not self._local():
                return self.send_error(403)
            path = urlparse(self.path).path
            if path not in ("/api/update-key", "/api/setprep/export", "/api/whats-new/seen", "/api/quit", "/api/settings") and not path.startswith(("/api/sets/", "/api/controller/", "/api/phone/", "/api/recap/", "/api/serato/")):
                self.send_error(404)
                return
            body = self._json()
            if body is None:
                return
            if path == "/api/quit":  # a newer start of Segue is taking over, or Serato closed
                # Inside Setwing, Segue is a part of the app: it stays open after Serato closes
                if body.get("from_serato") and (updater.in_dj_suite() or close_with_serato(state)):
                    return self._send(b'{"held": true}', "application/json")
                self._send(b"{}", "application/json")
                self.wfile.flush()
                threading.Timer(0.2, os._exit, args=(0,)).start()
                return
            if path == "/api/settings":  # switches that Segue itself needs, not just the page
                if "follow_serato" in body:
                    follow_serato.turn(bool(body["follow_serato"]))
                return self._send(json.dumps({"follow_serato": follow_serato.enabled()}).encode(), "application/json")
            if path == "/api/whats-new/seen":
                changelog.mark_seen(__version__)
                return self._send(b"{}", "application/json")
            if path.startswith("/api/serato/"):  # the panel's Find / Load, for Segue inside Setwing
                if path == "/api/serato/file":  # Live's window drags a file out: only one from the library
                    file = state.drag_file(str(body.get("path") or ""))
                    return self._send(json.dumps({"result": str(file or "")}).encode(), "application/json")
                return self._send(json.dumps({"result": serato_post(path, body)}).encode(), "application/json")
            if path.startswith("/api/controller/"):
                return self._send(json.dumps(controller_post(state.controller, path, body)).encode(), "application/json")
            if path.startswith("/api/recap/"):
                return self._send(json.dumps(recap_post(state, path, body)).encode(), "application/json")
            if path.startswith("/api/sets/"):
                return self._send(json.dumps(sets_post(state, path, body)).encode(), "application/json")
            if path.startswith("/api/phone/"):
                return self._send(json.dumps(phone_post(state, path, handler)).encode(), "application/json")
            if path == "/api/setprep/export":
                return self._send(json.dumps(setprep_export(state, body)).encode(), "application/json")
            updater.save_key(str(body.get("key", "")))
            updated = updater.check_and_update()
            return self._send(json.dumps({**updater.status, "restart": updated}).encode(), "application/json")

        def do_GET(self):
            if not self._local():
                return self.send_error(403)
            url = urlparse(self.path)
            if url.path == "/":
                return self._send(UI, "text/html; charset=utf-8")
            if url.path == "/builder":
                return self._send(BUILDER, "text/html; charset=utf-8")
            if url.path == "/qrcode.js":
                return self._send(QRCODE, "text/javascript; charset=utf-8")
            if url.path == "/api/phone":
                return self._send(json.dumps(state.phone.view() if state.phone else {"on": False, "error": "Not available"}).encode(), "application/json")
            if url.path == "/api/whoami":  # so other apps on this computer can tell it's Segue
                return self._send(json.dumps({"app": "segue", "version": __version__,
                                              "edition": os.environ.get("DJSUITE_EDITION", "")}).encode(), "application/json")
            if url.path == "/icon.ico":
                return self._send(ICON, "image/x-icon")
            q = {k: v[0] for k, v in parse_qs(url.query).items()}
            if url.path == "/api/crates":
                crates = setprep.list_crates(_serato_dirs(state))
                streams = setprep.list_streams(state.library)
                return self._send(json.dumps({"crates": crates, "streams": streams}).encode(), "application/json")
            if url.path == "/api/sets":
                return self._send(json.dumps({"sets": state.sets.list(), "active": state.sets.active_id()}).encode(), "application/json")
            if url.path == "/api/prepare":  # how far adding a set to Serato's Prepare is
                return self._send(json.dumps(state.prepare.view()).encode(), "application/json")
            if url.path == "/api/set":
                return self._send(json.dumps(set_view(state, q.get("id", "")), default=str).encode(), "application/json")
            if url.path == "/api/catalog":
                state.refresh()
                with state.lock:
                    library = list(state.library)
                return self._send(json.dumps(catalog_with_serato(state, library), default=str).encode(), "application/json")
            if url.path == "/api/art":  # a SoundCloud track's cover, as Serato saved it
                art = art_file(state.source.legacy_dir, q.get("sc", ""))
                if not art:
                    self.send_error(404)
                    return
                return self._send(art.read_bytes(), "image/jpeg")
            if url.path == "/api/track-meta":  # Serato's waveform, beatgrid and cues for a preview
                return self._send(json.dumps(track_meta(state.source.legacy_dir, q.get("sc", ""))).encode(), "application/json")
            if url.path == "/api/controller":  # waits for the next button press, up to 20 seconds
                try:
                    after = int(q.get("after", "-1"))
                except ValueError:
                    after = -1
                # Setwing's Live tab and Live's own window both listen: only the window acts then
                with state.window.listening(q.get("window") == "1", self.connection):
                    got = state.controller.wait(after)
                return self._send(json.dumps({**got, "window": state.window.open()}).encode(), "application/json")
            if url.path == "/api/stats":
                return self._send(json.dumps(stats_view(state, q.get("period", "all")), default=str).encode(), "application/json")
            if url.path == "/api/recap":
                return self._send(json.dumps(recap_view(state, q.get("id", "")), default=str).encode(), "application/json")
            if url.path == "/api/recap/pending":
                return self._send(json.dumps(recap_pending(state), default=str).encode(), "application/json")
            if url.path == "/api/setprep":
                return self._send(json.dumps(setprep_view(state, q), default=str).encode(), "application/json")
            if url.path != "/api/state":
                self.send_error(404)
                return
            s = _settings(q)
            state.refresh()
            gen, (latest, decks, played), library, style = state.snapshot()
            playing = decks.get(q["deck"]) if q.get("deck") else latest
            # A stream Serato hasn't analysed yet has no key or BPM, so nothing can be matched to it,
            # unless it's in your past sets: then what you played around it still says what goes next.
            unanalysed = bool(playing) and not (to_camelot(playing.get("key")) or to_bpm(playing.get("bpm"))) \
                and not (s.use_style and style.knows(playing))
            matches = state.memo(gen, ("state", tuple(sorted(q.items()))), lambda: {
                "streamed_size": sum(1 for t in library if t.get("stream")),
                "suggestions": (
                    suggest(playing, library, s, [*played, *decks.values()], style)
                    if playing and not unanalysed and q.get("mode") != "mash" else []
                ),
                "mashups": (
                    mashup.find_mashups(playing, library, list(decks.values()), s.bpm_tolerance_pct)
                    if playing and q.get("mode") == "mash" else None
                ),
                "roles": mashup.library_roles(library) if q.get("mode") == "mash" else None,
                "tags": library_tags(library),
            })
            body = {
                "source": state.source.describe(),
                "library_size": len(library),
                "streamed_size": matches["streamed_size"],
                "playing": _track_view(playing),
                "decks": {d: _track_view(t) for d, t in sorted(decks.items())},
                "suggestions": matches["suggestions"],
                "mashups": matches["mashups"],
                "playing_unanalysed": unanalysed,
                "playing_role": mashup.role_of(playing) if playing else None,
                "roles": matches["roles"],
                # Which filters can change anything: streams carry no energy or genre tags.
                "tags": {k: v or bool(playing and (energy_of(playing) if k == "energy" else _genre(playing)))
                         for k, v in matches["tags"].items()},
                "set_next": set_next(state),
                "style": style.summary(),
                "update": updater.status,
                # Only Windows can open Segue with Serato, so elsewhere the switch stays hidden.
                "follow_serato": follow_serato.enabled() if os.name == "nt" else None,
                "whats_new": (
                    {"version": __version__, "notes": notes}
                    if (notes := changelog.whats_new(__version__)) else None
                ),
                "updated": _dt.datetime.now().strftime("%H:%M:%S"),
            }
            return self._send(json.dumps(body, default=str).encode(), "application/json")

    handler = Handler
    return Handler


def serato_post(path: str, body: dict) -> str:
    """Find a track in Serato's search, load it onto a deck, or clear the search: what the
    floating panel does through pywebview, for a Segue shown inside another window."""
    from . import serato_find

    action = path.rsplit("/", 1)[-1]
    title, artist = str(body.get("title") or ""), str(body.get("artist") or "")
    if os.name != "nt":
        return "unavailable"
    try:
        if action == "find":
            return serato_find.find_in_serato(title, artist)
        if action == "load":
            deck = int(body.get("deck") or 0)
            if deck not in (1, 2, 3, 4):
                return "failed"
            return serato_find.load_in_serato(title, artist, deck)
        if action == "clear":
            return serato_find.clear_serato_search()
    except Exception as exc:  # never let this take Segue down
        print(f"Serato {action} failed: {exc}")
        return "failed"
    return "unknown"


def phone_post(state: State, path: str, handler) -> dict:
    """Sets tab: turn the set builder on the phone on or off, or make a new link."""
    if not state.phone:
        return {"error": "Not available"}
    action = path.rsplit("/", 1)[-1]
    if action == "on":
        state.phone.start(handler)
    elif action == "off":
        state.phone.stop()
    elif action == "new-link":
        state.phone.new_link()
    else:
        return {"error": "Unknown action"}
    return state.phone.view()


class _Server(ThreadingHTTPServer):
    # On Windows, the address reuse that Python's HTTP server turns on lets a second program
    # listen on the same port at the same time, so two Segues would answer at random.
    allow_reuse_address = os.name != "nt"

    def server_bind(self):
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def _bind(port: int, handler) -> ThreadingHTTPServer:
    """The server on our port. If Segue is already running there (opened twice, or set up
    again over a running copy), that copy is asked to close so this, newer, start takes over.
    Anything else on the port is left alone: only a Segue is ever asked to quit."""
    if port == follow_serato.PORT and follow_serato.who(follow_serato.OLD_PORT) == "segue":
        _quit_old(follow_serato.OLD_PORT)  # a Segue from before 1.6, still on fxbox's port
    try:
        return _Server(("127.0.0.1", port), handler)
    except OSError:
        pass
    there = follow_serato.who(port)
    if there == "other":
        raise SystemExit(f"Port {port} is in use by another program, so Segue can't start.")
    if there == "segue":
        _quit_old(port)  # None: whatever held the port is closing right now, so just wait
    for _ in range(25):
        time.sleep(0.2)
        try:
            return _Server(("127.0.0.1", port), handler)
        except OSError:
            continue
    raise SystemExit(f"Port {port} is in use by another program, so Segue can't start.")


def _quit_old(port: int) -> None:
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/quit", data=b"{}", method="POST",
                                     headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=3).read()
        print("Closed the Segue that was already running")
    except Exception as exc:
        print(f"Couldn't close the Segue on port {port}: {exc}")


def main() -> None:
    ap = argparse.ArgumentParser(description="Live mix suggestions from your Serato library")
    ap.add_argument("--serato-dir", type=Path, help="Serato 3 '_Serato_' folder")
    ap.add_argument("--serato4-dir", type=Path, help="Serato 4 'Serato/Library' folder")
    ap.add_argument("--port", type=int, default=follow_serato.PORT)
    ap.add_argument("--browser", action="store_true", help="open in a browser tab instead of the floating panel")
    ap.add_argument("--headless", action="store_true", help="just run the server")
    ap.add_argument("--no-update", action="store_true", help="skip the update check")
    ap.add_argument("--from-serato", action="store_true", help="opened because Serato started: don't take focus")
    ap.add_argument("--window", action="store_true", help="only the floating window, for a Segue that already runs (Setwing)")
    a = ap.parse_args()
    if a.window:
        return run_window(f"http://127.0.0.1:{a.port}", focus=not a.from_serato)

    state = State(SeratoSource(a.serato_dir, a.serato4_dir))
    state.refresh()
    print(f"Serato data: {state.source.describe()}")
    print(f"Library: {len(state.library)} tracks")
    url = f"http://127.0.0.1:{a.port}"
    handler = make_handler(state)
    server = _bind(a.port, handler)
    state.phone = phone.Phone()
    if state.phone.on:
        state.phone.start(handler)
    controller.start(state.controller)
    print(f"Running at {url}  (Ctrl+C to stop)")
    try:
        if a.headless or a.browser:
            if a.browser:
                threading.Timer(0.5, lambda: webbrowser.open(url)).start()
            server.serve_forever()
        else:
            if not a.from_serato:
                follow_serato.ensure()
            run_panel(server, url, state.drag_file, focus=not a.from_serato)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
