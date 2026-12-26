"""Put a set's tracks into Serato's Prepare panel, in order.

Serato gives other apps no way to add to Prepare, but its own keys do: search for the track
(Ctrl+F), move from the search box to the results (Tab) and press Ctrl+P. That works for
SoundCloud tracks as well as files. Checked by hand on Max's Serato DJ Pro 5.2 (Dec 21 2026):
Ctrl+P (Command+P on a Mac) does nothing while the search box still has the keyboard, so the Tab matters.

Serato 4 and 5 keep what's in Prepare, and which search result is selected, in master.sqlite.
Reading that (never writing it) means Segue only presses Ctrl+P when the selected track is the
right one, since SoundCloud's top result is often another remix, and can say afterwards what
really landed in Prepare. Serato 3 has no such database, so this needs Serato 4 or newer.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Callable

from .serato import _ro_connect, stream_id, stream_service
from .serato_find import CTRL, DOWN, TO_FIRST_RESULT, Keys, keys_here, search_text, serato_keys, take_clipboard, why_not
from .sets import same_track

TAB = 0x09
SEARCH_WAIT = 3.0  # seconds Serato's search, streaming included, gets to show the track
ADD_WAIT = 2.0  # seconds Serato gets to save a track it added to Prepare
STEP_WAIT = 0.4  # seconds for the selection to follow an arrow key
LOOK_DOWN = 8  # search results looked through for the right track
POLL = 0.1

# Serato's track lists (assetlist_context.source_type): a search of the library, and one that
# includes the streaming services, which is the list on screen whenever it's active.
LIBRARY_SEARCH, STREAMING_SEARCH = 4, 9


def in_prepare(db: Path) -> list[dict[str, Any]]:
    """The tracks in Serato's Prepare panel, in order."""
    with _ro_connect(db) as c:
        rows = c.execute(
            "SELECT a.portable_id AS path, a.name AS title, a.artist AS artist FROM container_asset ca"
            " JOIN location_container lc ON lc.id = ca.location_container_id"
            " JOIN container k ON k.id = lc.container_id JOIN space s ON s.id = k.space_id"
            " JOIN asset a ON a.id = ca.asset_id WHERE s.name = 'Prepare' ORDER BY ca.list_order").fetchall()
    return [dict(r) for r in rows]


def selected(db: Path, text: str) -> list[dict[str, Any]]:
    """The tracks selected in the results of a search for text; none if Serato isn't showing
    that search yet."""
    with _ro_connect(db) as c:
        lists = {r["source_type"]: r for r in c.execute(
            "SELECT id, source_type, filter_raw_text FROM assetlist_context WHERE is_active AND source_type IN (?, ?)",
            (LIBRARY_SEARCH, STREAMING_SEARCH))}
        library = lists.get(LIBRARY_SEARCH)
        if not library or (library["filter_raw_text"] or "").split() != text.split():
            return []
        shown = lists.get(STREAMING_SEARCH) or library
        rows = c.execute(
            "SELECT a.portable_id AS path, a.name AS title, a.artist AS artist FROM selection_asset s"
            " JOIN asset a ON a.id = s.asset_id WHERE s.assetlist_id = ?", (shown["id"],)).fetchall()
    return [dict(r) for r in rows]


def is_track(wanted: dict, found: dict) -> bool:
    """The same stream, or a track with the same name."""
    a, b = wanted.get("path"), found.get("path")
    if stream_service(a) and stream_service(b) and stream_id(a) == stream_id(b):
        return True
    return same_track(wanted, found)


class _Stop(Exception):
    """Stop pressing keys; the message is the reason, as in serato_find."""


class Prepare:
    """Adds one set at a time, in the background, and says how far it is."""

    def __init__(self, keys: Keys | None = None, sleep: Callable[[float], None] = time.sleep):
        self._keys, self._sleep = keys, sleep
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._status: dict[str, Any] = {"running": False}
        self._arrows = False  # the last search needed the arrow keys to reach the right track

    def view(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._status)

    def _set(self, **changes) -> None:
        with self._lock:
            self._status = {**self._status, **changes}

    def stop(self) -> None:
        self._cancel.set()

    def start(self, set_id: str, tracks: list[dict], db: Path | None) -> dict[str, Any]:
        """Begin adding tracks. The status has 'result' once it's over: "ok" or why it stopped."""
        why = None
        if self._keys is None and keys_here() is None:
            why = "not_here"
        elif not db:
            why = "old_serato"
        elif not tracks:
            why = "nothing_left"
        with self._lock:
            if self._status["running"]:
                return dict(self._status)
            self._status = {"running": not why, "id": set_id, "at": 0, "total": len(tracks),
                            "added": 0, "missed": [], "result": why}
            self._cancel.clear()
        if not why:
            threading.Thread(target=self._run, args=(tracks, db), daemon=True).start()
        return self.view()

    def _run(self, tracks: list[dict], db: Path) -> None:
        result = "failed"
        try:
            with serato_keys:  # so a find or load doesn't search in the middle of this
                result = self._add_all(tracks, db)
        except sqlite3.Error as exc:  # a Serato that keeps Prepare some other way
            print(f"Add to Prepare: can't read Serato's Prepare: {exc}")
            result = "unreadable"
        except Exception as exc:  # never let this take Segue down
            print(f"Add to Prepare failed: {exc}")
        # What's there now, however it ended, rather than what should be.
        try:
            there = in_prepare(db)
            missed = [t.get("title") or "a track with no name" for t in tracks if not any(is_track(t, p) for p in there)]
            self._set(added=len(tracks) - len(missed), missed=missed)
        except sqlite3.Error:
            pass
        self._set(running=False, result=result)

    def _add_all(self, tracks: list[dict], db: Path) -> str:
        there = in_prepare(db)
        keys = self._keys or keys_here()
        hwnd = keys.find_serato()
        if not hwnd:
            return "no_serato"
        if why := why_not(keys):
            return why
        if not keys.focus(hwnd):
            return "no_focus"

        def press(*chord: int) -> None:
            # Each key only while Serato is in front, so clicking anywhere else stops it and
            # nothing lands in another app.
            if self._cancel.is_set():
                raise _Stop("stopped")
            if not keys.in_front(hwnd):
                raise _Stop("switched_away")
            keys.chord(*chord)

        before = take_clipboard(keys)
        try:
            for i, t in enumerate(tracks):
                self._set(at=i + 1)
                if not any(is_track(t, p) for p in there) and self._select(t, db, keys, press):
                    self._add(t, db, press)
                there = in_prepare(db)
                self._set(added=sum(any(is_track(x, p) for p in there) for x in tracks))
        except _Stop as stop:
            return str(stop)
        finally:
            if before is not None:
                keys.set_clipboard(before)
        return "ok"

    def _add(self, t: dict, db: Path, press) -> bool:
        """Press Ctrl+P on the selected track, and wait until it's in Prepare. The keyboard has to
        be in the results: after a search it's in the search box, so Tab first. The arrow keys may
        have moved it there already, and Tab would then move it on, so without Tab as well."""
        landed = lambda: any(is_track(t, p) for p in in_prepare(db))  # noqa: E731
        for tab in ((False, True) if self._arrows else (True,)):
            if tab:
                press(TAB)
            # Look again before each Ctrl+P: results can still come in.
            if not self._right_one(t, db):
                return False
            press(CTRL, ord("P"))
            if self._wait(landed, ADD_WAIT):
                return True
        return False

    def _right_one(self, t: dict, db: Path) -> bool:
        """Exactly this track is selected. Ctrl+P adds everything that's selected, so more than
        one (all of them, if Ctrl+A ever missed the search box) doesn't count."""
        now = selected(db, search_text(t.get("title"), t.get("artist")))
        return len(now) == 1 and is_track(t, now[0])

    def _select(self, t: dict, db: Path, keys: Keys, press) -> bool:
        """Search for the track and select it in the results."""
        text = search_text(t.get("title"), t.get("artist"))
        self._arrows = False
        if not text:
            return False
        keys.set_clipboard(text)
        press(CTRL, ord("F"))
        press(CTRL, ord("A"))
        press(CTRL, ord("V"))
        if self._wait(lambda: self._right_one(t, db), SEARCH_WAIT):
            return True
        if not selected(db, text):
            return False  # no results
        self._arrows = True
        for chord in TO_FIRST_RESULT:
            press(*chord)
        for _ in range(LOOK_DOWN):
            if self._wait(lambda: self._right_one(t, db), STEP_WAIT):
                return True
            press(DOWN)
        return self._wait(lambda: self._right_one(t, db), STEP_WAIT)

    def _wait(self, ready: Callable[[], bool], seconds: float) -> bool:
        for _ in range(max(1, round(seconds / POLL))):
            if ready():
                return True
            if self._cancel.is_set():
                raise _Stop("stopped")
            self._sleep(POLL)
        return ready()
