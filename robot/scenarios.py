"""What the robot DJ does. Each scenario starts on a fresh computer: Setwing just installed, an
unused Serato, nothing open. Write one for each bug that a person had to find.

Say what a DJ does and what they should see. A step's name is what the report shows."""

from __future__ import annotations

import json
import shutil
import subprocess
import time
from pathlib import Path

from dj import DJ, EXES, PLAIN, PORTS, REPORTS, WORK, Build, Failed, Window, install, port_open, wait_for

SUGAR, LOSING_IT, DELILAH_X, DELILAH, SPACE_JAM = 1, 2, 3, 4, 5  # the stand-in's tracks
SNARE, KICK = 50, 51  # the Sampler slots fxbox plays them from
ROBOT_SET = {"segue_set": 1, "id": "robotset", "name": "Robot set", "tracks": [
    {"title": "Losing It", "artist": "FISHER", "bpm": 125, "key": "Gm"},
    {"title": "Delilah (pull me out of this)", "artist": "Fred again..", "bpm": 130, "key": "Am", "path": "streaming://soundcloud/44"},
    {"title": "Space Jam (Extended Mix)", "artist": "Merk & Kremont", "bpm": 128, "key": "Gm", "path": "streaming://soundcloud/55"}]}


def first_night(dj: DJ, _):
    """Open Setwing for the first time, look at every tab, open Serato, close it all."""
    with dj.step("Open Setwing"):
        dj.open(answer=False)
        dj.app.sees("How Live works", "Serato closed", seconds=30)
    with dj.step("Say no to crash reports: the question goes away"):
        dj.no_reports()
    with dj.step("Look at Sets"):
        dj.tab("Sets")
        dj.app.sees("No sets yet", "Plan a set")
    with dj.step("Look at FX"):
        dj.tab("FX")
        dj.app.sees(*(("Tempo", "PANIC", "KICK 1/4") if dj.build.has_fx else ("Coming later",)), seconds=30)
    with dj.step("Look at Cues"):
        dj.tab("Cues")
        dj.app.sees("Add tracks to cue", seconds=40)
    with dj.step("Switch tabs with Ctrl+1 to Ctrl+4"):
        for key, words in (("1", "How Live works"), ("2", "No sets yet"), ("3", "PANIC" if dj.build.has_fx else "Coming later"), ("4", "Add tracks to cue")):
            dj.keys("^" + key)
            dj.app.sees(words)
    with dj.step("Open Serato"):
        dj.serato.open()
        dj.app.sees("Serato open", seconds=20)
    with dj.step("Close Serato"):
        dj.serato.close()
        dj.app.sees("Serato closed", seconds=20)
    with dj.step("Close Setwing: no question asked, nothing left running"):
        dj.press_close()
        dj.closed()
    with dj.step("Open it again: it doesn't ask what was answered"):
        dj.open()
        time.sleep(4)
        if REPORTS in dj.app.text():
            raise Failed("it asks about crash reports again")
    with dj.step("Press Feedback: the form opens in the browser"):  # never sent from here
        dj.app.click("Feedback", "Hyperlink")
        form = Window(".*(Edge|Chrome|Firefox)$")
        if not wait_for(form.exists, 30):
            raise Failed("no browser opened")
        form.sees("Report a Setwing problem", "What were you doing?", seconds=30)


def playing_a_gig(dj: DJ, _):
    """Follow a set from the phone through a gig, and use Live's suggestions."""
    with dj.step("Open Serato and Setwing, load a track on deck 1"):
        dj.serato.open()
        dj.open()
        dj.serato.load(SUGAR, deck=1)
        dj.app.sees("Sugar (feat. Wynter)", "Deck 1", "Space Jam (Extended Mix)")
    with dj.step("Click a suggestion: Serato's search finds it"):
        dj.app.click("Space Jam (Extended Mix)")
        if not wait_for(lambda: "Space Jam" in dj.serato.state().get("search", ""), 10):
            raise Failed(f"Serato's search box says {dj.serato.state().get('search')!r}")
    with dj.step("Load it on deck 2: Live follows"):
        dj.serato.load(SPACE_JAM, deck=2)
        dj.app.sees("Deck 2")
    with dj.step("Save a set to Downloads: it shows up in Sets"):
        (dj.downloads() / "robot.segue-set.json").write_text(json.dumps(ROBOT_SET), encoding="utf-8")
        dj.tab("Sets")
        dj.app.sees("Robot set", seconds=20)
    with dj.step("Open the set and press Play"):
        dj.app.click("Robot set")
        dj.app.click("Play", "Button")
        dj.app.sees("Up next · 1 of 3")
    for n, (track, deck) in enumerate(((LOSING_IT, 1), (DELILAH, 2)), 2):
        with dj.step(f"Load track {n - 1} of the set on deck {deck}: it's ticked off"):
            time.sleep(1.1)  # Serato keeps whole seconds
            dj.serato.load(track, deck)
            dj.app.sees(f"Up next · {n} of 3")
    with dj.step("Live shows the set's next track too"):
        dj.tab("Live")
        dj.app.sees("Delilah (pull me out of this)", "Space Jam (Extended Mix)")
    with dj.step("Load the last track: the set is done"):
        time.sleep(1.1)
        dj.serato.load(SPACE_JAM, deck=1)
        dj.tab("Sets")
        dj.app.sees("All 3 tracks played")


def before_serato(dj: DJ, _):
    """Setwing is installed and open before Serato was ever used on this computer."""
    with dj.step("Open Setwing, then Serato for the first time ever"):
        dj.open()
        time.sleep(5)
        dj.serato.open()
        dj.app.sees("Serato open", seconds=20)
    with dj.step("Load a track: Live follows"):
        dj.serato.load(SUGAR, deck=1)
        dj.app.sees("Sugar (feat. Wynter)", "Space Jam (Extended Mix)", seconds=30)


def in_front_of_serato(dj: DJ, _):
    """Live's own window: it comes and goes with Serato, and works like the Live tab."""
    s, live = dj.serato, dj.pop_out
    s.open()  # used before: before_serato is about the first time
    s.close()
    with dj.step("Open Setwing, then Serato: Live's own window opens in front of it"):
        dj.open()
        s.open()
        if not wait_for(live.exists, 40):
            raise Failed("Live's own window didn't open")
    with dj.step("Load a track: the window follows"):
        s.load(SUGAR, deck=1)
        live.click("Got it", "Button")
        live.sees("Sugar (feat. Wynter)", "Space Jam (Extended Mix)", seconds=30)
        time.sleep(5)  # it slides into Serato's corner first, and gives Serato the keyboard back
    with dj.step("Click a suggestion in it: Serato's search finds it"):
        live.click("Space Jam (Extended Mix)")
        if not wait_for(lambda: "Space Jam" in s.state().get("search", ""), 10):
            raise Failed(f"Serato's search box says {s.state().get('search')!r}")
    with dj.step("Press Ctrl+Alt+Space: it becomes a strip along Serato's bottom, and again: it's back"):
        dj.keys("^%{SPACE}")
        live.sees("Back to the corner", seconds=10)
        live.gone("Mixes well", seconds=5)
        dj.keys("^%{SPACE}")
        live.sees("Mixes well", "Space Jam (Extended Mix)", seconds=10)
    with dj.step("Close it from Setwing: it stays closed, and the Live tab still works"):
        dj.app.click("Close pop-out", "Button")
        if not wait_for(lambda: not live.exists(), 10):
            raise Failed("the window is still there")
        s.load(SPACE_JAM, deck=2)
        dj.app.sees("Deck 2")
        time.sleep(6)
        if live.exists():
            raise Failed("the window came back by itself")
    with dj.step("Press Pop out: it's back"):
        dj.app.click("Pop out", "Button")
        if not wait_for(live.exists, 30):
            raise Failed("the window didn't open")
        live.sees("Space Jam (Extended Mix)", seconds=30)
    with dj.step("Close Serato: the window goes with it, Setwing stays"):
        s.close()
        if not wait_for(lambda: not live.exists(), 30):
            raise Failed("Live's own window is still there without Serato")
        dj.app.sees("Serato closed", seconds=20)


def controller_buttons(dj: DJ, _):
    """Buttons on the DJ controller work Live: its own window while that's open, else the Live tab."""
    s, live = dj.serato, dj.pop_out
    (dj.build.folder / "segue" / "segue-controller.json").write_text(json.dumps(dj.controller.LEARNED))

    def find(where: str) -> None:
        s.tell(clear=True)
        dj.controller.press("find")
        if not wait_for(lambda: s.state().get("search"), 8):
            raise Failed(f"pressing the button for Find did nothing, {where}")

    with dj.step("Plug the controller in, open Serato and Setwing, load a track"):
        dj.controller.plug_in()
        s.open()
        dj.open()
        s.load(SUGAR, deck=1)
        if not wait_for(live.exists, 40):
            raise Failed("Live's own window didn't open")
        live.click("Got it", "Button")  # its list is under the help
        live.sees("Space Jam (Extended Mix)", seconds=30)
        time.sleep(15)  # Serato gets 10 seconds to take the controller first
    with dj.step("Press the button for Find three times: Serato searches the suggestion each time"):
        for n in ("first", "second", "third"):
            find(f"the {n} time, with Live's own window open")
    with dj.step("Close Live's own window, press it again at once: the Live tab takes over"):
        live.click("Close", "Button")
        if not wait_for(lambda: not live.exists(), 10):
            raise Failed("the window is still there")
        find("right after Live's own window closed")


def planning_a_set(dj: DJ, _):
    """Build a set in the set builder, then add it to Serato's Prepare, with an interruption."""
    with dj.step("Click Sets while Setwing is still opening: it stays on Sets", carry_on=True):
        dj.serato.open()
        dj.open()
        dj.tab("Sets")
        time.sleep(4)
        dj.app.sees("No sets yet", seconds=5)
    with dj.step("Press Plan a set"):
        dj.tab("Sets")
        dj.app.click("Plan a set", "Button")
    builder = Window("^(Setwing|Segue) Sets.*")
    with dj.step("The set builder opens in the browser with your tracks"):
        if not wait_for(builder.exists, 40):
            raise Failed("the set builder didn't open in the browser")
        builder.sees("Losing It", "Delilah x Food For The Soul", "Start your set", seconds=30)
    with dj.step("Add three tracks and name the set"):
        for n in range(3):
            builder.click("Add to the set", "Button")
            time.sleep(1)
        builder.click("Set name", "Edit")
        dj.keys("Friday")
        time.sleep(2)
    with dj.step("The set is in Setwing"):
        dj.app.front()
        dj.app.sees("Friday")
        dj.app.click("Friday")
        dj.app.sees("3 tracks")
    with dj.step("Press Add to Prepare, then click away after the first track"):
        dj.app.click("Add to Prepare", "Button")
        if not wait_for(dj.serato.prepared, 20, every=0.02):
            raise Failed("nothing reached Prepare")
        dj.app.front()
        dj.app.sees("Stopped", seconds=20)
        if len(dj.serato.prepared()) == 3:
            raise Failed("it didn't stop when the DJ clicked away")
    with dj.step("Press Add to Prepare again: the rest follow, none twice"):
        dj.app.click("Add to Prepare", "Button")
        wait_for(lambda: len(dj.serato.prepared()) >= 3, 40)
        dj.app.sees("All 3 tracks are in Serato's Prepare")
        got = dj.serato.prepared()
        if len(got) != 3 or len(set(got)) != 3:
            raise Failed(f"Prepare holds {got}")


def off_beat(hits: list[dict], step: float) -> list[float]:
    """How far each hit is from where fxbox means it, in ms. It sends 20 ms early (LINK_AHEAD),
    since that's how long Serato's Sampler takes."""
    out = []
    for h in hits:
        at = (h["beat"] + 0.020 * h["bpm"] / 60) / step
        out.append(round((at - round(at)) * step * 60000 / h["bpm"], 1))
    return out


def on_the_beat(hits: list[dict], step: float, at_least: int, nudge: float = 0) -> None:
    if len(hits) < at_least:
        raise Failed(f"only {len(hits)} hits, expected {at_least} or more")
    late = [round(x - nudge, 1) for x in off_beat(hits[1:], step)]  # the first plays as soon as the pad goes down
    print("   ms off the beat:", late, flush=True)
    bad = [x for x in late if abs(x) > 12]  # a busy test computer hiccups; a DJ hears 20 ms
    if len(bad) > len(late) * 0.15:
        raise Failed(f"off the beat by (ms) {late}")


def ready_for_pads(dj: DJ) -> None:
    dj.lpd8.plug_in()
    dj.serato.open()
    dj.open()
    dj.tab("FX")
    dj.app.sees("LPD8 connected", "Serato connected", "Link linked", seconds=40)
    if not wait_for(dj.serato.connected, 20):
        raise Failed("Serato never saw fxbox's MIDI port")


def pads(dj: DJ, _):
    """Drum build-ups on the beat, stems, a new song, and PANIC."""
    s, lpd8 = dj.serato, dj.lpd8
    with dj.step("Plug in the LPD8, open Serato and Setwing"):
        ready_for_pads(dj)
        dj.app.sees("locked to Serato's beat", "128.0")
    with dj.step("Hold the 1/4 kick for 5 seconds: every hit is on Serato's beat"):
        since = len(s.midi())
        lpd8.down(1)
        time.sleep(5)
        on_the_beat(s.hits(KICK, since), 1, 9)
    with dj.step("Slide to the 1/16 kick: four times as fast, still on the beat"):
        lpd8.down(3)
        lpd8.up(1)
        time.sleep(0.5)
        since = len(s.midi())
        time.sleep(3)
        on_the_beat(s.hits(KICK, since), 0.25, 22)
    with dj.step("Let go: the kick rolls out and stops"):
        lpd8.up(3)
        time.sleep(3)
        since = len(s.midi())
        time.sleep(2)
        if s.hits(KICK, since):
            raise Failed("the kick keeps playing 3 seconds after letting go")
    with dj.step("Serato speeds up to 132: the snare follows"):
        s.tell(bpm=132)
        dj.app.sees("132.0")
        since = len(s.midi())
        lpd8.down(5)
        time.sleep(4)
        lpd8.up(5)
        on_the_beat(s.hits(SNARE, since), 1, 7)
    with dj.step("Take deck 1's vocals out with the stem pads"):
        lpd8.down(5, lpd8.STEMS)
        if not wait_for(lambda: not s.stem(1, "vocals"), 5):
            raise Failed("Serato still plays the vocals")
        dj.app.sees("Tap a pad to take a stem out", seconds=5)  # the pad brings up the Stems screen
        dj.app.click("Effects", "Button")  # the screen that says it in words
        dj.app.sees("Vocals OUT", seconds=5)
    with dj.step("Load a new song on deck 1: its vocals stay out"):
        s.load(LOSING_IT, deck=1)
        if not wait_for(lambda: not s.stem(1, "vocals"), 5):
            raise Failed("the new song plays its vocals, though the pad is still red")
    with dj.step("PANIC with pads 4 and 8: everything is back"):
        lpd8.down(4)
        lpd8.down(8)
        time.sleep(0.2)
        lpd8.up(4)
        lpd8.up(8)
        if not wait_for(lambda: s.stem(1, "vocals"), 5):
            raise Failed("the vocals are still out after PANIC")
        time.sleep(3)
        since = len(s.midi())
        time.sleep(1.5)
        if s.hits(KICK, since) or s.hits(SNARE, since):
            raise Failed("drums still play after PANIC")


def make_tracks(folder: Path) -> dict[Path, list[float]]:
    """Two house tracks whose every section is known: {file: when each section starts}."""
    import sys

    import soundfile
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "queset" / "tests"))
    import synth
    folder.mkdir(parents=True, exist_ok=True)
    out = {}
    for name, bpm in (("Robot One", 124.0), ("Robot Two", 128.0)):
        audio, starts, _ = synth.make_track(bpm)
        soundfile.write(folder / f"{name}.wav", audio, synth.SR)
        out[folder / f"{name}.wav"] = starts
    return out


def cues_in(file: Path) -> list:
    """The hotcues Serato would find in a track."""
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "queset"))
    from queset import serato
    return serato.read_cues(file)


def cueing_tracks(dj: DJ, _):
    """Pick tracks in Windows' own file window, analyze, write the cues, undo."""
    folder = WORK / "music"
    shutil.rmtree(folder, ignore_errors=True)
    tracks = make_tracks(folder)
    with dj.step("Open Cues and press Files"):
        dj.open()
        dj.tab("Cues")
        dj.app.sees("Add tracks to cue", seconds=40)
        dj.app.click("Files", "Button")
    with dj.step("Pick two tracks in Windows' file window"):
        files = Window("^Choose tracks$", Window.POPUP)
        if not wait_for(files.exists, 15):
            raise Failed("the window to choose tracks didn't open")
        files.front()
        dj.keys("%n")  # File name
        dj.keys(" ".join(f'"{t}"' for t in tracks).replace("(", "{(}").replace(")", "{)}"))
        dj.keys("{ENTER}")
        dj.app.sees("Robot One", "Robot Two", "Not analyzed")
    with dj.step("Analyze all"):
        dj.app.click("Analyze all", "Button")
        dj.app.sees("All tracks analyzed", "124.0", "128.0", seconds=150)
    with dj.step("Write all: the cues are in the files, on the sections"):
        dj.app.click("Write all", "Button")
        dj.app.click("Write", "Button")
        if not wait_for(lambda: all(cues_in(t) for t in tracks), 40):
            raise Failed("no cues in the files")
        dj.app.sees("Wrote cues to 2 track(s)")
        for t, starts in tracks.items():
            off = [min(abs(c.position_ms / 1000 - s) for s in starts) for c in cues_in(t)]
            print(f"   {t.name}: {len(off)} cues, ms from a section start {[round(o * 1000) for o in off]}", flush=True)
            if sum(o < 0.04 for o in off) < 4:
                raise Failed(f"{t.name}: too few cues on a section start, seconds away: {[round(o, 2) for o in off]}")
    with dj.step("Undo last write: the files are as they were"):
        dj.app.click("Undo last write", "Button")
        dj.app.click("Put them back", "Button")
        if not wait_for(lambda: not any(cues_in(t) for t in tracks), 30):
            raise Failed(f"cues left after Undo: {[len(cues_in(t)) for t in tracks]}")


def crash(part: str) -> None:
    """End one of the app's parts the hard way, by a word in how it's started."""
    import psutil
    found = [p for p in psutil.process_iter(["name", "cmdline"])
             if p.info["name"] in EXES and any(part in a for a in p.info["cmdline"] or [])
             and "--window" not in p.info["cmdline"]]  # not Live's own window
    if not found:
        raise RuntimeError(f"couldn't find the {part} process to crash")
    for p in found:
        p.kill()


def fx_goes_wrong(dj: DJ, _):
    """An old tapped tempo, FX crashing mid-gig, and Serato closing."""
    settings = dj.build.folder / "fxbox" / "settings.json"
    settings.write_text(json.dumps({"tempo": "manual", "manual_bpm": 134.0}))  # one TAP, weeks ago (fixed in 0.5.3)
    s = dj.serato
    with dj.step("Open with a tempo tapped weeks ago: FX still follows Serato"):
        ready_for_pads(dj)
        dj.app.sees("locked to Serato's beat", "128.0")
    with dj.step("FX crashes: it comes back by itself"):
        crash("hub.py")
        time.sleep(3)
        dj.app.sees("LPD8 connected", "Link linked", "locked to Serato's beat", seconds=60)
    with dj.step("Restart Serato, as it only looks for MIDI ports when it opens: the pads work"):
        s.close()
        s.open()
        dj.app.sees("Serato open", "locked to Serato's beat", seconds=30)
        if not wait_for(s.connected, 20):
            raise Failed("Serato doesn't see fxbox's MIDI port any more")
        since = len(s.midi())
        dj.lpd8.down(1)
        time.sleep(4)
        dj.lpd8.up(1)
        on_the_beat(s.hits(KICK, since), 1, 7)
    with dj.step("Serato closes: FX says so"):
        s.close()
        dj.app.sees("Serato closed", "not linked", seconds=30)
    with dj.step("Serato comes back: FX picks it up again"):
        s.open()
        dj.app.sees("Serato open", "Link linked", seconds=30)


def things_go_wrong(dj: DJ, _):
    """Live crashing mid-gig, Serato closing, and closing Setwing by mistake."""
    s = dj.serato
    with dj.step("Open Serato and Setwing, load a track"):
        s.open()
        dj.open()
        s.load(SUGAR, deck=1)
        dj.app.sees("Sugar (feat. Wynter)", "Space Jam (Extended Mix)")
    with dj.step("Live crashes: it comes back by itself and follows Serato again"):
        crash("ai_dj")
        time.sleep(5)
        s.load(LOSING_IT, deck=2)
        dj.app.sees("Losing It", "Deck 2", seconds=60)
    with dj.step("Close Setwing while Serato is open: it asks, No keeps it open"):
        dj.press_close()
        if not wait_for(dj.question.exists, 10):
            raise Failed("it didn't ask")
        dj.question.sees("Serato is open")
        dj.question.click("No", "Button")
        time.sleep(2)
        dj.app.sees("Losing It")
    with dj.step("Serato closes: Setwing stays open and says so"):
        s.close()
        dj.app.sees("Serato closed", seconds=30)
    with dj.step("Serato comes back"):
        s.open()
        dj.app.sees("Serato open", seconds=30)
    with dj.step("Close and answer Yes: everything closes"):
        dj.press_close()
        if not wait_for(dj.question.exists, 10):
            raise Failed("it didn't ask")
        dj.question.click("Yes", "Button")
        dj.closed()


def set_it_up(dj: DJ) -> str:
    """Change what a DJ changes: Live's help closed, FX's nudge moved, a set saved. Gives the nudge."""
    dj.open()
    dj.app.click("Got it", "Button")
    kept = ""
    if dj.build.has_fx:
        dj.tab("FX")
        dj.app.sees("0 ms", seconds=30)
        nudge = next((e for t, _, e in dj.app.things("Text") if t == "Nudge"), None)
        sliders = [e for e in dj.app.spec().descendants(control_type="Slider")]
        y = nudge.rectangle().mid_point().y
        min(sliders, key=lambda e: abs(e.rectangle().mid_point().y - y)).click_input()
        dj.keys("{RIGHT}{RIGHT}{RIGHT}")
        dj.app.sees("ms later")
        kept = next(t for t, _, _ in dj.app.things("Text") if t.endswith("ms later"))
    save_robot_set(dj)
    dj.tab("Sets")
    dj.app.sees("Robot set", seconds=20)
    time.sleep(1)
    return kept


def save_robot_set(dj: DJ) -> None:
    (dj.downloads() / "robot.segue-set.json").write_text(json.dumps(ROBOT_SET), encoding="utf-8")


def still_set_up(dj: DJ, nudge: str) -> None:
    with dj.step("The set is still there"):
        dj.open()
        time.sleep(5)  # clicking Sets sooner went back to Live up to 0.5.3; planning_a_set checks that
        dj.tab("Sets")
        dj.app.sees("Robot set", seconds=30)
    if dj.build.has_fx:
        with dj.step(f"FX still has its nudge ({nudge})"):
            dj.tab("FX")
            dj.app.sees(nudge, seconds=30)
    with dj.step("Cues opens"):
        dj.tab("Cues")
        dj.app.sees("Add tracks to cue", seconds=40)


def no_help_in_live(dj: DJ) -> None:
    with dj.step("Live doesn't explain itself again"):
        dj.tab("Live")
        dj.app.sees("Serato closed")
        time.sleep(2)
        if "How Live works" in dj.app.text():
            raise Failed("Live forgot that Got it was pressed")


def updating(dj: DJ, options):
    """Go from this build's last release to this version and keep what the DJ set up."""
    with dj.step("Install the last release and set it up"):
        shutil.rmtree(dj.build.folder, ignore_errors=True)
        install(options.last_release)
        nudge = set_it_up(dj)
    with dj.step("Close it and install this version over it"):
        dj.press_close()
        dj.closed()
        install(options.setup)
    still_set_up(dj, nudge)
    no_help_in_live(dj)


def going_back(dj: DJ, options):
    """This version doesn't please: install the last release over it, and keep what the DJ set up."""
    with dj.step("Set this version up"):
        nudge = set_it_up(dj)
    with dj.step("Close it and install the last release over it"):
        dj.press_close()
        dj.closed()
        install(options.last_release)
    still_set_up(dj, nudge)
    no_help_in_live(dj)
    if dj.build.has_fx:
        with dj.step("With Serato and the LPD8, the pads play on the beat, nudge included"):
            dj.press_close()
            dj.closed()
            ready_for_pads(dj)
            hold_a_kick(dj, nudge)


def moving_over(dj: DJ, options):
    """Install Setwing next to the older DJ Suite: it takes the settings over, and the old one still works."""
    new = dj.build
    with dj.step("Set the older DJ Suite up"):
        install(options.older)
        dj.use(PLAIN)
        nudge = set_it_up(dj)
    with dj.step("Open Setwing too soon: it says to close DJ Suite first"):
        dj.use(new)
        dj.start()
        if not wait_for(dj.question.exists, 30):
            raise Failed("it didn't say anything")
        dj.question.sees("DJ Suite is open. Close it first")
        dj.question.click("OK", "Button")
        dj.use(PLAIN)
        dj.app.sees("Robot set")
    with dj.step("Close DJ Suite"):
        dj.press_close()
        dj.closed()
        (dj.downloads() / "robot.segue-set.json").unlink()  # so the set can only come from the old one
    dj.use(new)
    still_set_up(dj, nudge)
    no_help_in_live(dj)
    with dj.step("Close Setwing: DJ Suite still works as before"):
        dj.press_close()
        dj.closed()
    dj.use(PLAIN)
    still_set_up(dj, nudge)
    no_help_in_live(dj)


def moving_over_after_a_crash(dj: DJ, options):
    """The older DJ Suite crashed and left its parts running: Setwing asks to close them, then opens."""
    import psutil
    new = dj.build
    with dj.step("Set the older DJ Suite up, then crash its window"):
        install(options.older)
        dj.use(PLAIN)
        nudge = set_it_up(dj)
        for p in psutil.process_iter(["name", "cmdline"]):
            if p.info["name"] == PLAIN.exe and len(p.info["cmdline"] or []) == 1:  # the parts are started with more
                p.kill()
        if not wait_for(lambda: not dj.app.exists(), 10) or not port_open(8766):
            raise RuntimeError("that didn't leave the parts running without a window")
        (dj.downloads() / "robot.segue-set.json").unlink()
    with dj.step("Open Setwing: it asks to close what's left, Yes opens it"):
        dj.use(new)
        dj.start()
        if not wait_for(dj.question.exists, 40):
            raise Failed("it didn't ask")
        dj.question.sees("still run in the background")
        dj.question.click("Yes", "Button")
        if not wait_for(dj.app.exists, 60):
            raise Failed("Setwing didn't open")
        dj.no_reports()
    with dj.step("The set came along"):
        time.sleep(5)
        dj.tab("Sets")
        dj.app.sees("Robot set", seconds=30)
    if new.has_fx:
        with dj.step(f"FX has the nudge ({nudge})"):
            dj.tab("FX")
            dj.app.sees(nudge, seconds=30)


def hold_a_kick(dj: DJ, nudge: str) -> None:
    dj.app.sees("locked to Serato's beat", "128.0")
    since = len(dj.serato.midi())
    dj.lpd8.down(1)
    time.sleep(4)
    dj.lpd8.up(1)
    on_the_beat(dj.serato.hits(KICK, since), 1, 7, nudge=float(nudge.split()[0]))


def moving_over_from_041(dj: DJ, options):
    """Come from 0.4.1, which ran on the computer's own Python, with the tempo tapped by hand there."""
    import sys
    import urllib.request

    import psutil

    def old_parts():
        """0.4.1 and the parts it started (it ran them with Python, not with DJ Suite.exe)."""
        out = []
        for p in psutil.process_iter(["name", "cmdline"]):
            cmd = " ".join(p.info["cmdline"] or [])
            if (p.info["name"] or "").lower().startswith("python") and (str(PLAIN.folder) in cmd or "-m ai_dj" in cmd):
                out.append(p)
        return out

    with dj.step("Install 0.4.1 and use it, with a tapped tempo, a nudge and a set"):
        install(options.oldest)
        settings = PLAIN.folder / "fxbox" / "settings.json"
        settings.write_text(json.dumps({"tempo": "manual", "manual_bpm": 134.0, "sync_nudge": 5}))
        save_robot_set(dj)
        subprocess.Popen([sys.executable, str(PLAIN.folder / "djsuite.py"), "--no-window"], cwd=PLAIN.folder)
        if not wait_for(lambda: port_open(8765) and port_open(8766), 60):
            raise RuntimeError(f"0.4.1 didn't start: FX {port_open(8765)}, Live {port_open(8766)}")
        with urllib.request.urlopen("http://127.0.0.1:8766/api/sets", timeout=20) as sets:  # its Sets tab
            if "Robot set" not in sets.read().decode():
                raise RuntimeError("0.4.1 didn't pick the set up")
        time.sleep(3)
    with dj.step("Close it, for Setwing to take over"):
        def gone():
            for p in old_parts():
                try:
                    p.kill()
                except psutil.NoSuchProcess:
                    pass
            return not any(port_open(p) for p in PORTS)
        if not wait_for(gone, 30, every=1):  # again and again: one may only just have started
            print("   still there:", [(c.laddr.port, c.pid, psutil.Process(c.pid).cmdline()) for c in psutil.net_connections("tcp")
                                      if c.status == "LISTEN" and c.laddr.port in PORTS], flush=True)
            raise RuntimeError("0.4.1 is still running")
        (dj.downloads() / "robot.segue-set.json").unlink()  # so the set can only come from 0.4.1's folder
    nudge = "5 ms later"
    still_set_up(dj, nudge)
    if not dj.build.has_fx:
        return
    with dj.step("With Serato and the LPD8, FX follows Serato instead of the old tapped tempo"):
        dj.press_close()
        dj.closed()
        ready_for_pads(dj)
        hold_a_kick(dj, nudge)


ALL = {f.__name__: f for f in (first_night, before_serato, playing_a_gig, in_front_of_serato, controller_buttons,
                               planning_a_set, pads, cueing_tracks, fx_goes_wrong, things_go_wrong,
                               updating, going_back, moving_over,
                               moving_over_after_a_crash, moving_over_from_041)}


def fits(name: str, build: Build, options) -> bool:
    """Can this scenario be played with this build and the setups that were given?"""
    needs = {"updating": options.last_release, "going_back": options.last_release, "moving_over": options.older,
             "moving_over_after_a_crash": options.older, "moving_over_from_041": options.oldest}
    if name in ("pads", "fx_goes_wrong"):
        return build.has_fx
    return bool(needs.get(name, True))
