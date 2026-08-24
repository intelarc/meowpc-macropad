"""Encoding tests with known-good byte arrays taken from the vendor binary.

Every expected value here was read out of the decompiled vendor IL
(`reference/decompiled/`), so these lock our encoder to the vendor's own
behaviour.
"""

import unittest

from macropad import protocol
from macropad.actions import (
    CONSUMER, ConsumerAction, KeyboardAction, LedAction, MouseAction, Step,
    parse_keyboard, parse_text,
)
from macropad.controller import Controller
from macropad.model import Control
from macropad.profiles import Profile
from macropad.transport import FakeTransport


def hx(payload: bytes) -> str:
    return " ".join(f"{b:02x}" for b in payload)


class TestCommands(unittest.TestCase):
    def test_switch_layer(self):
        self.assertEqual(hx(protocol.switch_layer(1)), "a1 01 00 00 00 00 00 00")
        self.assertEqual(hx(protocol.switch_layer(3)), "a1 03 00 00 00 00 00 00")

    def test_commits(self):
        self.assertEqual(hx(protocol.commit_keys()), "aa aa 00 00 00 00 00 00")
        self.assertEqual(hx(protocol.commit_led()), "aa a1 00 00 00 00 00 00")

    def test_layer_bounds(self):
        for bad in (0, 4, -1):
            with self.assertRaises(protocol.ProtocolError):
                protocol.switch_layer(bad)

    def test_header_packs_layer_and_type(self):
        # (layer << 4) | type
        self.assertEqual(protocol.header(1, protocol.TYPE_KEYBOARD), 0x11)
        self.assertEqual(protocol.header(2, protocol.TYPE_KEYBOARD), 0x21)
        self.assertEqual(protocol.header(3, protocol.TYPE_LED), 0x38)


class TestKeyboardEncoding(unittest.TestCase):
    def test_ctrl_c_on_key1_layer1(self):
        frames = protocol.encode_keyboard(1, 1, parse_keyboard("ctrl+c"))
        self.assertEqual([hx(f) for f in frames], [
            "01 11 01 00 01 00 00 00",   # priming row: modifier only
            "01 11 01 01 01 06 00 00",   # step 1: Ctrl + 'c' (0x06)
        ])

    def test_alt_f4_uses_correct_usage(self):
        frames = protocol.encode_keyboard(3, 1, parse_keyboard("alt+f4"))
        self.assertEqual(hx(frames[1]), "03 11 01 01 04 3d 00 00")

    def test_sequence_numbers_steps(self):
        frames = protocol.encode_keyboard(2, 2, parse_keyboard("g g"))
        self.assertEqual([hx(f) for f in frames], [
            "02 21 02 00 00 00 00 00",
            "02 21 02 01 00 0a 00 00",
            "02 21 02 02 00 0a 00 00",
        ])

    def test_text_applies_shift(self):
        action = parse_text("Hi!")
        frames = protocol.encode_keyboard(1, 1, action)
        # H = shift+h, i = i, ! = shift+1
        self.assertEqual([hx(f) for f in frames[1:]], [
            "01 11 03 01 02 0b 00 00",
            "01 11 03 02 00 0c 00 00",
            "01 11 03 03 02 1e 00 00",
        ])

    def test_step_limit_enforced(self):
        with self.assertRaises(ValueError):
            KeyboardAction(tuple(Step(0, 4) for _ in range(6)))


class TestConsumerEncoding(unittest.TestCase):
    """Type nibble 2. Values are standard HID Consumer Page usages."""

    def test_standard_usages(self):
        self.assertEqual(CONSUMER["volume_up"], 0xE9)
        self.assertEqual(CONSUMER["volume_down"], 0xEA)
        self.assertEqual(CONSUMER["mute"], 0xE2)
        self.assertEqual(CONSUMER["play_pause"], 0xCD)
        self.assertEqual(CONSUMER["next_track"], 0xB5)
        self.assertEqual(CONSUMER["prev_track"], 0xB6)

    def test_knob_left_volume_down(self):
        frames = protocol.encode_consumer(
            int(Control.KNOB_LEFT), 1, ConsumerAction(CONSUMER["volume_down"]))
        self.assertEqual(hx(frames[0]), "0d 12 ea 00 00 00 00 00")

    def test_knob_press_mute(self):
        frames = protocol.encode_consumer(
            int(Control.KNOB_PRESS), 1, ConsumerAction(CONSUMER["mute"]))
        self.assertEqual(hx(frames[0]), "0e 12 e2 00 00 00 00 00")


class TestMouseEncoding(unittest.TestCase):
    """Type nibble 3: buttons, x, y, wheel, modifiers."""

    def test_buttons(self):
        for action, expect in (
            (MouseAction(buttons=0x01), "01 13 01 00 00 00 00 00"),
            (MouseAction(buttons=0x02), "01 13 02 00 00 00 00 00"),
            (MouseAction(buttons=0x04), "01 13 04 00 00 00 00 00"),
        ):
            self.assertEqual(hx(protocol.encode_mouse(1, 1, action)[0]), expect)

    def test_wheel_down_is_signed(self):
        frames = protocol.encode_mouse(1, 1, MouseAction(wheel=-1))
        self.assertEqual(hx(frames[0]), "01 13 00 00 00 ff 00 00")

    def test_ctrl_wheel_up(self):
        frames = protocol.encode_mouse(1, 1, MouseAction(wheel=1, mods=0x01))
        self.assertEqual(hx(frames[0]), "01 13 00 00 00 01 01 00")


class TestLedEncoding(unittest.TestCase):
    def test_led_targets_pseudo_id_b0(self):
        frames = protocol.encode_led(1, LedAction(1))
        self.assertEqual(hx(frames[0]), "b0 18 01 00 00 00 00 00")

    def test_led_commits_to_led_not_keys(self):
        _, commit = protocol.encode_assignment(Control.KEY1, 1, LedAction(2))
        self.assertEqual(hx(commit), "aa a1 00 00 00 00 00 00")


class TestFraming(unittest.TestCase):
    def test_frame_is_65_bytes_with_report_id_first(self):
        frame = protocol.build_frame(0x03, protocol.commit_keys())
        self.assertEqual(len(frame), 65)
        self.assertEqual(frame[0], 0x03)
        self.assertEqual(frame[1], 0xAA)
        self.assertEqual(frame[2], 0xAA)
        self.assertEqual(set(frame[9:]), {0})


class TestControllerBatching(unittest.TestCase):
    """spec §6.9 — many changes, exactly one flash commit."""

    def setUp(self):
        self.t = FakeTransport()
        self.t.open()
        self.c = Controller(self.t, delay=0, commit_dwell=0)

    def test_single_commit_for_many_keys(self):
        prof = Profile()
        prof.set(1, Control.KEY1, parse_keyboard("ctrl+c"))
        prof.set(1, Control.KEY2, parse_keyboard("ctrl+v"))
        prof.set(1, Control.KEY3, parse_keyboard("ctrl+x"))
        result = self.c.write_assignments(prof, layers=[1])

        commits = [p for p in self.t.payloads if p[0] == protocol.OP_COMMIT]
        self.assertEqual(len(commits), 1, "expected exactly one flash commit")
        self.assertEqual(result.assignments, 3)
        self.assertTrue(result.committed_keys)
        self.assertFalse(result.committed_led)

    def test_layer_switch_precedes_each_layer(self):
        prof = Profile()
        prof.set(1, Control.KEY1, parse_keyboard("a"))
        prof.set(2, Control.KEY1, parse_keyboard("b"))
        self.c.write_assignments(prof, layers=[1, 2])
        switches = [p for p in self.t.payloads if p[0] == protocol.OP_LAYER]
        self.assertEqual([p[1] for p in switches], [1, 2])

    def test_nothing_written_for_empty_profile(self):
        self.c.write_assignments(Profile(), layers=[1, 2, 3])
        self.assertEqual(self.t.payloads, [])

    def test_led_and_keys_commit_separately(self):
        prof = Profile()
        prof.set(1, Control.KEY1, parse_keyboard("a"))
        prof.set(1, Control.KEY2, LedAction(1))
        result = self.c.write_assignments(prof, layers=[1])
        self.assertTrue(result.committed_keys)
        self.assertTrue(result.committed_led)
        self.assertEqual(hx(self.t.payloads[-1]), "aa a1 00 00 00 00 00 00")


if __name__ == "__main__":
    unittest.main()
