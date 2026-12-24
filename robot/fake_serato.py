"""A stand-in Serato for the robot tester: a real window called "Serato DJ Pro" that answers the
same keys, keeps the same kind of database, shares its beat over Link and listens to fxbox's MIDI
port, so Setwing can be tested from the outside on a computer without Serato.

It copies what was seen on a real Serato DJ Pro 5.x (segue/ai_dj/prepare.py, segue/ai_dj/serato.py,
fxbox/serato_preset.py). It makes no sound. Whatever real Serato does that isn't copied here, the
robot can't test: when real Serato turns out to behave differently, change this file first.

    python fake_serato.py <Serato/Library folder> <_Serato_ folder> <control folder>

The control folder is how the robot plays the DJ's hands and ears:
  cmd-*.json    in:  {"load": id, "deck": 1} | {"bpm": 132} | {"link": false} | {"quit": true}
  state.json    out: what's in the search box, which stems and effects are on, per deck
  midi.jsonl    out: every MIDI message from fxbox, with the beat it arrived on
  keys.jsonl    out: every key press that reached this window
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import threading
import time
import tkinter as tk
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "segue"), str(ROOT / "fxbox")]
from tests.test_ai_dj import write_db_v2  # noqa: E402
from tests.test_serato5 import SCHEMA  # noqa: E402

LISTS = """
CREATE TABLE space (id INTEGER PRIMARY KEY, name TEXT);
CREATE TABLE container (id INTEGER PRIMARY KEY, name TEXT, space_id INTEGER);
CREATE TABLE location_container (id INTEGER PRIMARY KEY, container_id INTEGER, location_id INTEGER);
CREATE TABLE container_asset (id INTEGER PRIMARY KEY, asset_id INTEGER, location_container_id INTEGER, list_order INTEGER);
CREATE TABLE assetlist_context (id INTEGER PRIMARY KEY, source_type INTEGER, filter_raw_text TEXT, is_active INTEGER);
CREATE TABLE selection_asset (selection_asset_id INTEGER PRIMARY KEY, assetlist_id INTEGER, asset_id INTEGER);
INSERT INTO space VALUES (3, 'Prepare');
INSERT INTO container VALUES (16, 'Prepare', 3);
INSERT INTO location_container VALUES (190, 16, 3);
INSERT INTO assetlist_context VALUES (1, 4, NULL, 1), (3, 9, NULL, 0);
"""
# id: (path, title, artist, bpm, key)
TRACKS = {
    1: ("streaming://soundcloud/11", "Sugar (feat. Wynter)", "Flo Rida", 128.0, "Cm"),
    2: ("Users/max/Music/Losing It.mp3", "Losing It", "FISHER", 125.0, "Gm"),
    3: ("streaming://soundcloud/33", "Delilah x Food For The Soul", "halley", 130.0, "Am"),
    4: ("streaming://soundcloud/44", "Delilah (pull me out of this)", "Fred again..", 130.0, "Am"),
    5: ("streaming://soundcloud/55", "Space Jam (Extended Mix)", "Merk & Kremont", 128.0, "Gm"),
}
PORT = "fxbox"
BPM = 128.0
CHANNELS = {13: 1, 14: 2}  # MIDI channel (from 0) -> deck
STEMS = {30: "vocals", 31: "melody", 32: "bass", 33: "drums"}
FX = {0: "fx1", 1: "fx2", 2: "fx3"}


class Serato:
    def __init__(self, library: Path, legacy: Path, control: Path):
        self.control = control
        for d in (library, legacy, control):
            d.mkdir(parents=True, exist_ok=True)
        self.db = library / "master.sqlite"
        if not self.db.exists():
            self.make_library(legacy)
        self.lock = threading.Lock()  # MIDI arrives on its own thread
        self.decks = {d: self.new_deck() for d in (1, 2)}
        self.midi = self.lights = self.link = None

        self.root = tk.Tk()
        self.root.title("Serato DJ Pro")
        self.root.geometry("560x900+1340+20")
        self.box = tk.Entry(self.root)
        self.box.pack(fill="x")
        self.list = tk.Listbox(self.root, exportselection=False)
        self.list.pack(fill="both", expand=True)
        self.shown: list[int] = []
        self.text = ""
        self.root.bind_all("<Control-f>", lambda e: self.focus(self.box))
        self.box.bind("<Control-a>", lambda e: (self.box.select_range(0, "end"), "break")[1])
        self.box.bind("<Tab>", lambda e: self.focus(self.list))
        self.list.bind("<Tab>", lambda e: self.focus(self.box))
        self.list.bind("<Control-p>", self.prepare)  # from the search box it does nothing, like Serato
        self.list.bind("<Shift-Left>", lambda e: self.load_selected(1))
        self.list.bind("<Shift-Right>", lambda e: self.load_selected(2))
        self.list.bind("<<ListboxSelect>>", lambda e: self.select())
        for key in ("Down", "Up"):  # from the search box the arrows move into the results
            self.box.bind(f"<{key}>", lambda e: self.focus(self.list))
        self.root.bind_all("<Key>", lambda e: self.note({"key": e.keysym, "state": e.state}, "keys.jsonl"), add="+")
        self.list.focus_force()  # Serato listens to its shortcuts from the start, also the very first Ctrl+F
        self.save_state()
        self.root.after(100, self.look)
        self.root.after(100, self.connect)

    @staticmethod
    def new_deck() -> dict:
        return {"title": None, **{s: True for s in STEMS.values()}, **{f: False for f in FX.values()}}

    def make_library(self, legacy: Path) -> None:
        c = sqlite3.connect(self.db)
        c.executescript(SCHEMA + LISTS)
        for i, (path, title, artist, bpm, key) in TRACKS.items():
            c.execute("INSERT INTO asset (id, location_id, portable_id, file_name, name, artist, bpm, key)"
                      " VALUES (?,1,?,?,?,?,?,?)", (i, path, path, title, artist, bpm, key))
        c.execute("INSERT INTO history_session (start_time, name) VALUES (?, 'today')", (int(time.time()),))
        c.commit()
        c.close()
        write_db_v2(legacy / "database V2", [
            {"path": p, "title": t, "artist": a, "bpm": str(b), "key": k}
            for p, t, a, b, k in TRACKS.values() if not p.startswith("streaming")])

    def run(self, sql: str, *a) -> list:
        c = sqlite3.connect(self.db, timeout=5)
        try:
            with c:
                return c.execute(sql, a).fetchall()
        finally:
            c.close()

    # ---- telling the robot
    def note(self, what: dict, file: str) -> None:
        with self.lock, open(self.control / file, "a", encoding="utf-8") as f:
            f.write(json.dumps(what) + "\n")

    def save_state(self) -> None:
        with self.lock:
            tmp = self.control / "state.tmp"
            tmp.write_text(json.dumps({"search": self.text, "decks": self.decks, "midi": self.midi is not None}))
            for _ in range(20):
                try:
                    os.replace(tmp, self.control / "state.json")
                    return
                except PermissionError:  # Windows: the robot is reading it right now
                    time.sleep(0.01)

    # ---- the library: search, select, Prepare
    def focus(self, widget) -> str:
        widget.focus_set()
        return "break"

    def search(self) -> None:
        self.text = self.box.get()
        words = self.text.lower().split()
        self.shown = [i for i, t in TRACKS.items() if words and all(w in f"{t[2]} {t[1]}".lower() for w in words)]
        self.list.delete(0, "end")
        for i in self.shown:
            self.list.insert("end", f"{TRACKS[i][2]} - {TRACKS[i][1]}")
        if self.shown:
            self.list.selection_set(0)
            self.list.activate(0)
        self.run("UPDATE assetlist_context SET filter_raw_text = ? WHERE id = 1", self.text)
        self.select()
        self.save_state()

    def selected(self) -> list[int]:
        return [self.shown[n] for n in self.list.curselection()]

    def select(self) -> None:
        self.run("DELETE FROM selection_asset")
        for i in self.selected():
            self.run("INSERT INTO selection_asset (assetlist_id, asset_id) VALUES (1, ?)", i)

    def prepare(self, _) -> str:
        for i in self.selected():
            self.run("INSERT INTO container_asset (asset_id, location_container_id, list_order)"
                     " SELECT ?, 190, count(*) + 1 FROM container_asset", i)
        return "break"

    # ---- the decks
    def load_selected(self, deck: int) -> str:
        if self.selected():
            self.load(self.selected()[0], deck)
        return "break"

    def load(self, track: int, deck: int) -> None:
        path, title, artist, bpm, key = TRACKS[track]
        self.run("INSERT INTO history_entry (location_id, portable_id, file_name, name, artist, bpm, key,"
                 " session_id, start_time, played, deck, app_name, app_version)"
                 " VALUES (1,?,?,?,?,?,?,1,?,1,?,'Serato DJ','5.2.0')",
                 path, path, title, artist, bpm, key, int(time.time()), str(deck))
        self.decks[deck] = {**self.new_deck(), "title": title}  # a new track plays all its stems
        self.save_state()
        if self.lights:  # output lighting: all four stem buttons at once
            import mido
            ch = next(c for c, d in CHANNELS.items() if d == deck)
            for n in STEMS:
                self.lights.send(mido.Message("note_on", channel=ch, note=n, velocity=127))

    # ---- what the robot asks for
    def look(self) -> None:
        if self.box.get() != self.text:
            self.search()
        for f in sorted(self.control.glob("cmd-*.json")):
            try:
                want = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue  # still being written
            if "load" in want:
                self.load(want["load"], want["deck"])
            if want.get("clear"):  # the DJ empties the search box
                self.box.delete(0, "end")
                self.search()
            if "bpm" in want:
                self.link.link.tempo = float(want["bpm"])
            if "link" in want:
                self.link.link.enabled = bool(want["link"])
            f.unlink()
            if want.get("quit"):
                self.root.destroy()
                return
        self.root.after(100, self.look)

    # ---- MIDI from fxbox, and Link
    def connect(self) -> None:
        """Real Serato looks for MIDI ports only when it starts. This one keeps looking, so the
        robot can open the two in either order."""
        try:
            if self.link is None:
                import fxbox
                self.link = fxbox.LinkClock(BPM)
            import mido
            find = lambda names: next((n for n in names if PORT in n.lower()), None)  # noqa: E731
            name = find(mido.get_input_names())
            if self.midi and not name:  # Setwing closed: its port is gone
                self.midi = self.lights = None
                self.save_state()
            elif name and not self.midi:
                self.midi = mido.open_input(name, callback=self.heard)
                self.lights = mido.open_output(find(mido.get_output_names()))
                self.save_state()
        except Exception as e:
            self.note({"error": repr(e)}, "errors.jsonl")
        self.root.after(1000, self.connect)

    def heard(self, m) -> None:
        now = self.link.tempo_beat() if self.link else None
        self.note({"midi": m.bytes(), "at": time.perf_counter(), "bpm": now and now[0], "beat": now and now[1]}, "midi.jsonl")
        if m.type == "note_on" and m.velocity and m.channel in CHANNELS:
            name = STEMS.get(m.note) or FX.get(m.note)
            if name:  # on/off buttons: each press flips them
                deck = self.decks[CHANNELS[m.channel]]
                deck[name] = not deck[name]
                self.save_state()


if __name__ == "__main__":
    Serato(*map(Path, sys.argv[1:4])).root.mainloop()
