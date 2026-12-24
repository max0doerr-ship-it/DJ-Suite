import json
import re
import tempfile
import threading
import unittest
from pathlib import Path

from ai_dj import controller
from ai_dj.app import controller_post
from ai_dj.controller import Controller, PortKeeper, decode


def note_on(number, channel=1, velocity=127):
    return (0x90 | (channel - 1)) | number << 8 | velocity << 16


def note_off(number, channel=1):
    return (0x80 | (channel - 1)) | number << 8 | 64 << 16


def cc(number, value, channel=1):
    return (0xB0 | (channel - 1)) | number << 8 | value << 16


def tap(ctl, number, channel=1, port="c"):
    ctl.handle(port, note_on(number, channel))
    ctl.handle(port, note_off(number, channel))


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


class Decode(unittest.TestCase):
    def test_presses(self):
        self.assertEqual(decode(note_on(14)), ("note", 1, 14, 127))
        self.assertEqual(decode(0xB6 | 31 << 8 | 127 << 16), ("cc", 7, 31, 127))

    def test_releases(self):
        self.assertEqual(decode(note_on(14, velocity=0)), ("note", 1, 14, 0))
        self.assertEqual(decode(note_off(14)), ("note", 1, 14, 0))
        self.assertEqual(decode(0xB0 | 31 << 8), ("cc", 1, 31, 0))  # control back to zero

    def test_not_buttons(self):
        self.assertIsNone(decode(0xF8))  # clock
        self.assertIsNone(decode(0xE0 | 0x40 << 16))  # pitch bend


class Learning(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.file = Path(self.dir.name) / "segue-controller.json"
        self.clock = Clock()
        self.ctl = Controller(self.file, clock=self.clock)

    def tearDown(self):
        self.dir.cleanup()

    def types(self, after=0):
        return [e["type"] for e in self.ctl.wait(after, timeout=0)["events"]]

    def test_off_until_set_up(self):
        self.assertFalse(self.ctl.listening())
        self.ctl.enable()
        self.assertTrue(self.ctl.listening())
        self.assertTrue(Controller(self.file).listening())  # remembered

    def test_learn_then_press(self):
        self.ctl.learn("next")
        tap(self.ctl, 20, 8, port="DDJ-GRV6")
        self.assertIsNone(self.ctl.learning)
        self.assertEqual(self.ctl.status()["buttons"]["next"], "button 20")
        seq = self.ctl.seq
        self.ctl.handle("DDJ-GRV6", note_on(20, channel=8))
        self.ctl.handle("DDJ-GRV6", note_on(20, channel=8, velocity=0))  # its release does nothing
        self.ctl.handle("DDJ-GRV6", note_on(21, channel=8))  # a button that isn't set
        self.assertEqual(self.types(seq), ["next"])

    def test_survives_restart_and_port_rename(self):
        self.ctl.learn("find")
        tap(self.ctl, 5, port="DDJ-GRV6")
        again = Controller(self.file, clock=self.clock)
        again.handle("MIDIIN2 (DDJ-GRV6)", note_on(5))
        self.assertEqual([e["type"] for e in again.wait(0, timeout=0)["events"]], ["find"])

    def test_one_button_one_action(self):
        self.ctl.learn("next")
        tap(self.ctl, 5, port="c")
        self.ctl.learn("prev")
        tap(self.ctl, 5, port="c")
        buttons = self.ctl.status()["buttons"]
        self.assertIsNone(buttons["next"])
        self.assertIsNotNone(buttons["prev"])

    def test_bounce_counts_once(self):
        self.ctl.learn("next")
        tap(self.ctl, 5, port="c")
        seq = self.ctl.seq
        self.ctl.handle("c", note_on(5))
        self.clock.t += 0.05
        self.ctl.handle("c", note_on(5))
        self.clock.t += 0.3
        self.ctl.handle("c", note_on(5))
        self.assertEqual(self.types(seq), ["next", "next"])

    def test_clear_and_bad_action(self):
        self.ctl.learn("next")
        tap(self.ctl, 5, port="c")
        self.assertTrue(controller_post(self.ctl, "/api/controller/clear", {"action": "next"})["ok"])
        self.assertIsNone(self.ctl.status()["buttons"]["next"])
        self.assertIn("error", controller_post(self.ctl, "/api/controller/learn", {"action": "eject"}))
        self.assertEqual(json.loads(self.file.read_text())["buttons"], {})

    def test_wait_returns_when_pressed(self):
        self.ctl.learn("next")
        tap(self.ctl, 5, port="c")
        seq = self.ctl.seq
        threading.Timer(0.05, self.ctl.handle, args=("c", note_on(5))).start()
        got = self.ctl.wait(seq, timeout=5)
        self.assertEqual([e["type"] for e in got["events"]], ["next"])

    def test_shift_and_a_button(self):
        SHIFT, PAD, SHIFTED_PAD = 63, 20, 20  # on DDJs Shift + pad is its own message, on its own channel
        self.ctl.learn("find")
        self.ctl.handle("c", note_on(SHIFT, 7))
        self.ctl.handle("c", note_on(SHIFTED_PAD, 9))
        self.assertEqual(self.ctl.learning, "find")  # not Shift: still waiting for the pad
        self.ctl.handle("c", note_off(SHIFTED_PAD, 9))
        self.ctl.handle("c", note_off(SHIFT, 7))
        self.assertEqual(self.ctl.status()["buttons"]["find"], "Shift + push browse knob")
        tap(self.ctl, SHIFT, 7)  # Shift alone does nothing
        tap(self.ctl, PAD, 8)  # nor does the pad without Shift
        seq = self.ctl.seq
        self.ctl.handle("c", note_on(SHIFT, 7))
        tap(self.ctl, SHIFTED_PAD, 9)
        self.assertEqual(self.types(seq), ["find"])

    def test_shift_on_controllers_that_send_the_same_pad(self):
        # Some controllers leave Shift to the software: the pad sends the same either way.
        self.ctl.learn("next")
        tap(self.ctl, 20, 8)
        self.ctl.learn("find")
        self.ctl.handle("c", note_on(63, 7))
        tap(self.ctl, 20, 8)
        self.ctl.handle("c", note_off(63, 7))
        buttons = self.ctl.status()["buttons"]
        self.assertEqual((buttons["next"], buttons["find"]), ("button 20", "Shift + push browse knob"))
        seq = self.ctl.seq
        tap(self.ctl, 20, 8)
        self.clock.t += 1
        self.ctl.handle("c", note_on(63, 7))
        tap(self.ctl, 20, 8)
        self.assertEqual(self.types(seq), ["next", "find"])

    def test_shift_and_the_browse_knob(self):
        # Pioneer's browse knob: control 64, 1 for each click right, 127 for each click left.
        def turn(value, clicks=3):
            for _ in range(clicks):
                self.ctl.handle("c", cc(64, value, 7))
        tap(self.ctl, 20, 8)  # an ordinary pad press first must not count as held later
        self.ctl.learn("next")
        self.ctl.handle("c", note_on(63, 7))  # Shift
        turn(1)
        self.ctl.learn("prev")
        turn(127)
        self.ctl.handle("c", note_off(63, 7))
        buttons = self.ctl.status()["buttons"]
        self.assertEqual(buttons["next"], "Shift + turn browse knob right")
        self.assertEqual(buttons["prev"], "Shift + turn browse knob left")
        seq = self.ctl.seq
        turn(1)  # browsing in Serato without Shift: nothing
        self.ctl.handle("c", note_on(63, 7))
        turn(1, clicks=3)  # every click counts, however fast
        turn(127, clicks=1)
        self.assertEqual(self.types(seq), ["next", "next", "next", "prev"])

    def test_one_click_of_a_knob(self):
        self.ctl.learn("next")
        self.ctl.handle("c", cc(64, 65, 7))  # a knob that counts from 64 (rare; Pioneer doesn't)
        self.assertEqual(self.ctl.learning, "next")  # could still be a button
        self.ctl._knob_wait(self.ctl.candidate)  # nothing let go after a moment: a knob
        # Named after what setup asked for, whichever way the knob counts.
        self.assertEqual(self.ctl.status()["buttons"]["next"], "turn browse knob right")
        seq = self.ctl.seq
        self.ctl.handle("c", cc(64, 63, 7))
        self.ctl.handle("c", cc(64, 66, 7))
        self.assertEqual(self.types(seq), ["next"])

    def test_a_control_that_is_a_button(self):
        self.ctl.learn("find")
        self.ctl.handle("c", cc(31, 127, 7))
        self.ctl.handle("c", cc(31, 0, 7))
        self.assertEqual(self.ctl.status()["buttons"]["find"], "push browse knob")

    def test_a_fader_is_not_shift(self):
        # A channel fader rests at 0 and moves through every value: it must never count as a
        # held Shift, or the pad learned next would need the fader up to work.
        self.ctl.handle("c", cc(51, 0, 1))
        self.ctl.handle("c", cc(51, 57, 1))
        self.ctl.learn("next")
        tap(self.ctl, 20, 8)
        self.assertEqual(self.ctl.status()["buttons"]["next"], "button 20")
        self.ctl.handle("c", cc(51, 0, 1))
        seq = self.ctl.seq
        tap(self.ctl, 20, 8)
        self.assertEqual(self.types(seq), ["next"])

    def test_a_normal_knob_goes_the_way_it_turns(self):
        self.ctl.learn("next")
        self.ctl.handle("c", cc(22, 30))
        self.ctl.handle("c", cc(22, 31))  # turned right
        self.assertEqual(self.ctl.bindings["next"]["turn"], "low")  # stored as clockwise
        seq = self.ctl.seq
        for v in range(40, 20, -1):  # all the way left
            self.ctl.handle("c", cc(22, v))
        self.clock.t += 1
        for v in range(21, 30):  # and right again
            self.ctl.handle("c", cc(22, v))
        # Left never fires right's action once the knob shows it's a normal knob (a few values in).
        self.assertLessEqual(self.types(seq).count("next"), 13)
        self.assertGreaterEqual(self.types(seq).count("next"), 9)

    def test_a_knob_through_zero_is_not_learned_as_a_button(self):
        self.ctl.learn("find")
        for v in (3, 2, 1, 0):
            self.ctl.handle("c", cc(23, v))
        self.assertNotEqual(self.ctl.status()["buttons"]["find"], "Control 23 · ch 1")

    def test_broken_saved_button_is_skipped(self):
        self.file.write_text(json.dumps({"enabled": True, "buttons": {"next": {"channel": 1}, "find": {
            "kind": "note", "channel": 1, "number": 5}}}))
        ctl = Controller(self.file, clock=self.clock)
        self.assertEqual(set(ctl.bindings), {"find"})
        tap(ctl, 5)  # and pressing anything doesn't fail
        tap(ctl, 6)

    def test_unfinished_learning_stops(self):
        self.ctl.learn("next")
        self.ctl._learn_timeout(self.ctl._learn_seq)
        self.assertIsNone(self.ctl.learning)

    def test_named_after_the_control_setup_asked_for(self):
        self.ctl.learn("load1")
        self.ctl.handle("c", note_on(63, 1))  # Shift
        tap(self.ctl, 70, 7)
        self.ctl.learn("load2")
        tap(self.ctl, 71, 7)
        self.ctl.learn("next")
        tap(self.ctl, 72, 7)  # a button where a knob turn was asked for: not named after it
        self.ctl.handle("c", note_off(63, 1))
        rows = {tuple(r["actions"]): r for r in self.ctl.status()["rows"]}
        self.assertEqual(rows[("load1", "load2")]["control"], "Shift + Load on deck 1 / 2")
        self.assertEqual(rows[("next", "prev")]["control"], "Shift + button 72")
        self.assertEqual(rows[("next", "prev")]["missing"], ["Previous suggestion"])
        self.assertIsNone(rows[("clear",)]["control"])

    def test_turn_off_and_on(self):
        self.ctl.learn("find")
        tap(self.ctl, 5)
        self.ctl.disable()
        self.assertFalse(self.ctl.listening())
        seq = self.ctl.seq
        tap(self.ctl, 5)
        self.assertEqual(self.types(seq), [])
        self.assertTrue(Controller(self.file).bindings)  # kept for turning back on
        self.ctl.enable()
        tap(self.ctl, 5)
        self.assertEqual(self.types(seq)[-1], "find")

    def test_after_a_restart_of_segue(self):
        got = self.ctl.wait(999, timeout=5)  # the panel's count is from before: answer at once
        self.assertEqual(got["events"], [])
        self.assertEqual(got["seq"], self.ctl.seq)

    def test_messages(self):
        self.ctl.supported = True
        self.assertIn("Open Serato", self.ctl.status()["message"])
        self.ctl.set_ports([{"name": "DDJ-GRV6", "state": "busy"}], True)
        self.assertIn("Serato is keeping DDJ-GRV6 to itself", self.ctl.status()["message"])
        self.ctl.set_ports([{"name": "DDJ-GRV6", "state": "listening"}], True)
        self.assertEqual(self.ctl.status()["message"], "Listening to DDJ-GRV6.")


class FakeMidi:
    def __init__(self, ports, busy=()):
        self.ports, self.busy, self.serato = list(ports), set(busy), True
        self.opened, self.closed, self.next = [], [], 1

    def list_ports(self):
        return list(self.ports)

    def open(self, i):
        if self.ports[i] in self.busy:
            return (controller.MMSYSERR_ALLOCATED,)
        self.next += 1
        self.opened.append(self.ports[i])
        return self.next

    def close(self, h):
        self.closed.append(h)

    def serato_running(self):
        return self.serato


class Ports(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.clock = Clock()
        self.ctl = Controller(Path(self.dir.name) / "c.json")
        self.ctl.enable()

    def tearDown(self):
        self.dir.cleanup()

    def states(self):
        return {p["name"]: p["state"] for p in self.ctl.ports}

    def test_does_nothing_until_set_up(self):
        ctl = Controller(Path(self.dir.name) / "other.json")
        midi = FakeMidi(["DDJ-GRV6"])
        keeper = PortKeeper(ctl, midi, self.clock)
        self.clock.t += 60
        keeper.scan()
        keeper.scan()
        self.assertEqual(midi.opened, [])

    def test_waits_for_serato_to_connect_first(self):
        midi = FakeMidi(["DDJ-GRV6"])
        keeper = PortKeeper(self.ctl, midi, self.clock)
        keeper.scan()
        self.assertEqual((midi.opened, self.states()), ([], {"DDJ-GRV6": "waiting"}))
        self.clock.t += controller.SETTLE
        keeper.scan()
        self.assertEqual((midi.opened, self.states()), (["DDJ-GRV6"], {"DDJ-GRV6": "listening"}))
        keeper.scan()
        self.assertEqual(midi.opened, ["DDJ-GRV6"])  # opened once

    def test_never_opens_without_serato(self):
        midi = FakeMidi(["DDJ-GRV6"])
        midi.serato = False
        keeper = PortKeeper(self.ctl, midi, self.clock)
        for _ in range(3):
            self.clock.t += 60
            keeper.scan()
        self.assertEqual(midi.opened, [])
        self.assertFalse(self.ctl.serato)

    def test_lets_go_when_serato_closes(self):
        midi = FakeMidi(["DDJ-GRV6"])
        keeper = PortKeeper(self.ctl, midi, self.clock)
        keeper.scan()
        self.clock.t += controller.SETTLE
        keeper.scan()
        midi.serato = False
        keeper.scan()
        self.assertEqual(len(midi.closed), 1)
        midi.serato = True  # Serato again: it gets the head start again
        keeper.scan()
        self.assertEqual(self.states(), {"DDJ-GRV6": "waiting"})

    def test_busy_stays_busy(self):
        midi = FakeMidi(["DDJ-GRV6"], busy={"DDJ-GRV6"})
        keeper = PortKeeper(self.ctl, midi, self.clock)
        keeper.scan()
        self.clock.t += controller.SETTLE
        keeper.scan()
        self.assertEqual(self.states(), {"DDJ-GRV6": "busy"})
        midi.busy.clear()  # Serato let go for a moment: Segue mustn't grab it
        keeper.scan()
        self.assertEqual(midi.opened, [])

    def test_replugged(self):
        midi = FakeMidi(["DDJ-GRV6"])
        keeper = PortKeeper(self.ctl, midi, self.clock)
        keeper.scan()
        self.clock.t += controller.SETTLE
        keeper.scan()
        midi.ports = ["Other", "DDJ-GRV6"]  # something else plugged in: the numbers shift
        keeper.scan()
        self.assertEqual(len(midi.closed), 1)  # closed and opened again under its new number
        self.assertEqual(self.states(), {"Other": "waiting", "DDJ-GRV6": "listening"})
        midi.ports = []  # unplugged
        keeper.scan()
        midi.ports = ["DDJ-GRV6"]  # and back: Serato gets the head start again
        keeper.scan()
        self.assertEqual(self.states(), {"DDJ-GRV6": "waiting"})


@unittest.skipUnless(controller.platform.system() == "Windows", "Windows MIDI calls")
class WindowsCalls(unittest.TestCase):
    def test_lists_ports(self):
        self.assertIsInstance(controller.WinMidi().list_ports(), list)


if __name__ == "__main__":
    unittest.main()


class ControllerCardTest(unittest.TestCase):
    """The setup card opens above the list; in a small or docked panel Done ended up below the
    window and there was no way out (1.3.0). It needs a way out that's always on screen."""

    def test_card_can_always_be_closed(self):
        ui = (Path(controller.__file__).parent / "ui.html").read_text(encoding="utf-8")
        card = ui[ui.index('id="ctl"'):ui.index('id="ctl-body"')]
        self.assertIn('id="ctl-x"', card[:900])  # a close button at the top of the card
        self.assertIn('$("#ctl-x").onclick = closeCtl', ui)
        self.assertIn('e.key === "Escape" && !$("#ctl").hidden', ui)
        self.assertIn(".ctl { max-height:", ui)  # the card scrolls instead of running off the window

    def test_the_page_leaves_pywebviews_own_names_alone(self):
        """pywebview answers the page with a script of its own that has "var value" and "var keys". A const
        or let with that name in the page makes the browser refuse the whole script: Find never got its
        answer, and the pop-out stopped listening to the controller after the first press."""
        ui = (Path(controller.__file__).parent / "ui.html").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"^(?:const|let|class)\s+(?:.*?,\s*)?(value|keys)\b\s*(?:=|,|;|\{)", ui, re.M), [])
