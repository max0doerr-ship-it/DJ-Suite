"""Serato's keys and the controller on a Mac. The key presses themselves, with a stand-in for Serato that
takes them, are tried by installer/test_mac.py."""
import ctypes
import struct
import sys
import time
import unittest
from unittest import mock

from ai_dj import mac_keys, mac_midi, serato_find
from ai_dj.serato_find import CTRL, LEFT, SHIFT

CMD, SHF = 1 << 20, 1 << 17


class Keys(unittest.TestCase):
    def test_finds_serato_and_not_its_helpers(self):
        ps = ("  1 /sbin/launchd\n 20 /Applications/Serato DJ Pro.app/Contents/Frameworks/Serato DJ Pro Helper\n"
              " 21 /Applications/Serato DJ Pro.app/Contents/MacOS/Serato DJ Pro\n 22 /bin/zsh\nodd line\n\n")
        found = mac_keys.serato_in(mac_keys.programs_in(ps))
        self.assertEqual(found, (21, "/Applications/Serato DJ Pro.app/Contents/MacOS/Serato DJ Pro"))
        self.assertEqual(mac_keys.app_of(found[1]), "/Applications/Serato DJ Pro.app")
        self.assertIsNone(mac_keys.app_of("/usr/local/bin/Serato DJ Pro"))
        self.assertIsNone(mac_keys.serato_in(mac_keys.programs_in("9 /Applications/Safari.app/Contents/MacOS/Safari")))
        self.assertIsNone(mac_keys.serato_in([]))

    def test_a_chord_holds_command_and_lets_go(self):
        plan = mac_keys.plan_of((CTRL, ord("F")), {ord("F"): 3})
        self.assertEqual(plan, [(55, True, CMD), (3, True, CMD), (3, False, CMD), (55, False, 0)])
        plan = mac_keys.plan_of((SHIFT, LEFT), mac_keys._FIXED)
        self.assertEqual([(k, d) for k, d, _ in plan], [(56, True), (123, True), (123, False), (56, False)])
        self.assertTrue(plan[1][2] & SHF and not plan[1][2] & CMD)

    def test_a_letter_it_cant_place_presses_nothing(self):
        with self.assertRaises(KeyError):  # before Command goes down
            mac_keys.plan_of((CTRL, ord("A")), mac_keys._FIXED)

    def test_odd_answers_about_the_keyboard_count_as_none(self):
        for said in ("", "{}", "null", "[1]", '{"F": 3}', '{"F": "x", "A": 0, "P": 1, "V": 2}', "Traceback"):
            with mock.patch.object(mac_keys.subprocess, "run", return_value=mock.Mock(stdout=said)):
                self.assertEqual(mac_keys.ask_layout(), {}, said)
        with mock.patch.object(mac_keys.subprocess, "run", side_effect=mac_keys.subprocess.TimeoutExpired("x", 5)):
            self.assertEqual(mac_keys.ask_layout(), {})

    def test_says_why_when_the_mac_doesnt_allow_it(self):
        keys = mock.Mock(**{"find_serato.return_value": 7, "why_not.return_value": "no_permission"})
        self.assertEqual(serato_find.find_in_serato("T", "A", keys), "no_permission")
        self.assertEqual(serato_find.load_in_serato("T", "A", 1, keys, wait=0), "no_permission")
        self.assertEqual(serato_find.clear_serato_search(keys), "no_permission")
        keys.focus.assert_not_called()
        keys.chord.assert_not_called()
        keys.set_clipboard.assert_not_called()

    def test_the_permission_question(self):
        """Asked once per start; and when it was given but macOS doesn't tell this program, say to reopen."""
        asked = []
        with mock.patch.object(mac_keys, "allowed", lambda ask=False: asked.append(ask)), \
                mock.patch.object(mac_keys.MacKeys, "_asked", False), \
                mock.patch.object(mac_keys, "allowed_after_reopening", lambda: len(asked) > 4):
            self.assertEqual([mac_keys.MacKeys().why_not() for _ in range(3)], ["no_permission", "no_permission", "reopen"])
        self.assertEqual(asked.count(True), 1)

    @unittest.skipUnless(sys.platform == "darwin", "asks macOS")
    def test_this_macs_keyboard(self):
        got = mac_keys.ask_layout()
        self.assertEqual({chr(c) for c in got}, set("AFPV"))
        self.assertEqual(len(set(got.values())), 4)


def packet_list(*packets, aligned):
    out = struct.pack("=I", len(packets))
    for data in packets:
        out += struct.pack("=QH", 1, len(data)) + data
        if aligned:
            out += b"\0" * (-len(out) % 4)
    return out


class Midi(unittest.TestCase):
    def test_messages(self):
        self.assertEqual(mac_midi.messages(b"\x96\x41\x7f"), [0x7F4196])
        self.assertEqual(mac_midi.messages(b"\x96\x41\x7f\xf8\xb6\x40\x01\xc0\x05\x86\x41\x00"), [0x7F4196, 0x0140B6, 0x004186])
        self.assertEqual(mac_midi.messages(b"\xf0\x01\x41\x7f\xf7\x96\x41\x7f"), [0x7F4196])  # a long message first
        for odd in (b"", b"\x96", b"\x96\x41", b"\x41\x7f", b"\xf0\x01", b"\xf7", b"\xff" * 300):
            self.assertEqual(mac_midi.messages(odd), [], odd)

    def test_packets_on_both_kinds_of_mac(self):
        want = [b"\x96\x41\x7f", b"\xf8", b"", b"\xb6\x40\x01\xb6\x40\x01"]
        for aligned in (True, False):
            raw = ctypes.create_string_buffer(packet_list(*want, aligned=aligned))
            start = ctypes.create_string_buffer(len(raw) + 8)  # macOS starts it at a multiple of 4
            at = (ctypes.addressof(start) + 3) & ~3
            ctypes.memmove(at, raw, len(raw))
            self.assertEqual(mac_midi.packets(at, aligned), want)

    @unittest.skipUnless(sys.platform == "darwin", "asks macOS")
    def test_lists_ports(self):
        midi = mac_midi.MacMidi()
        self.assertIsInstance(midi.list_ports(), list)
        self.assertIsInstance(midi.open(9999), tuple)  # an error, not a crash
        midi.close(12345)
        time.sleep(0.1)


if __name__ == "__main__":
    unittest.main()
