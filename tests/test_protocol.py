"""Encoding tests with known-good byte arrays.

Expected values come from two independent sources that agree:

* the decompiled vendor IL in ``reference/decompiled/``;
* visiuun/VMacropad (MIT), a working third-party driver for this same
  1189:8890 hardware.

Layers are zero-based on the wire. The vendor UI counts from 1, which is why
writing to "layer 1" silently lands on the second layer.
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
        self.assertEqual(hx(protocol.switch_layer(0)), "a1 00 00 00 00 00 00 00")
        self.assertEqual(hx(protocol.switch_layer(2)), "a1 02 00 00 00 00 00 00")

    def test_commit(self):
        self.assertEqual(hx(protocol.commit_keys()), "aa aa 00 00 00 00 00 00")

    def test_layer_bounds(self):
        for bad in (3, 4, -1):
            with self.assertRaises(protocol.ProtocolError):
                protocol.switch_layer(bad)

    def test_header_packs_layer_and_type(self):
        self.assertEqual(protocol.header(0, protocol.TYPE_KEYBOARD), 0x01)
        self.assertEqual(protocol.header(1, protocol.TYPE_KEYBOARD), 0x11)
        self.assertEqual(protocol.header(2, protocol.TYPE_LED), 0x28)


class TestVMacropadParity(unittest.TestCase):
    """Byte-for-byte parity with the known-working reference driver."""

    def test_set_key(self):
        frames = protocol.encode_keyboard(3, 0, parse_keyboard("z"))
        self.assertEqual([hx(f) for f in frames], [
            "03 01 01 00 00 00 00 00",
            "03 01 01 01 00 1d 00 00",
        ])

    def test_set_media(self):
        self.assertEqual(
            hx(protocol.encode_consumer(13, 0, ConsumerAction(0xEA))[0]),
            "0d 02 ea 00 00 00 00 00")

    def test_set_mouse(self):
        self.assertEqual(
            hx(protocol.encode_mouse(1, 0, MouseAction(buttons=1))[0]),
            "01 03 01 00 00 00 00 00")

    def test_set_led(self):
        self.assertEqual(hx(protocol.encode_led(0, LedAction(2))[0]),
                         "b0 08 02 00 00 00 00 00")

    def test_action_ids_match(self):
        # VMacropad's ACTION_IDS = [1, 2, 3, 13, 15, 14]
        self.assertEqual(int(Control.KEY1), 1)
        self.assertEqual(int(Control.KEY2), 2)
        self.assertEqual(int(Control.KEY3), 3)
        self.assertEqual(int(Control.KNOB_LEFT), 13)
        self.assertEqual(int(Control.KNOB_RIGHT), 15)
        self.assertEqual(int(Control.KNOB_PRESS), 14)


class TestKeyboardEncoding(unittest.TestCase):
    def test_ctrl_c_on_key1(self):
        frames = protocol.encode_keyboard(1, 0, parse_keyboard("ctrl+c"))
        self.assertEqual([hx(f) for f in frames], [
            "01 01 01 00 01 00 00 00",
            "01 01 01 01 01 06 00 00",
        ])

    def test_alt_f4_uses_correct_usage(self):
        frames = protocol.encode_keyboard(3, 0, parse_keyboard("alt+f4"))
        self.assertEqual(hx(frames[1]), "03 01 01 01 04 3d 00 00")

    def test_sequence_numbers_steps_on_layer_1(self):
        frames = protocol.encode_keyboard(2, 1, parse_keyboard("g g"))
        self.assertEqual([hx(f) for f in frames], [
            "02 11 02 00 00 00 00 00",
            "02 11 02 01 00 0a 00 00",
            "02 11 02 02 00 0a 00 00",
        ])

    def test_text_applies_shift(self):
        frames = protocol.encode_keyboard(1, 0, parse_text("Hi!"))
        self.assertEqual([hx(f) for f in frames[1:]], [
            "01 01 03 01 02 0b 00 00",
            "01 01 03 02 00 0c 00 00",
            "01 01 03 03 02 1e 00 00",
        ])

    def test_step_limit_enforced(self):
        with self.assertRaises(ValueError):
            KeyboardAction(tuple(Step(0, 4) for _ in range(6)))


class TestConsumerEncoding(unittest.TestCase):
    def test_standard_usages(self):
        self.assertEqual(CONSUMER["volume_up"], 0xE9)
        self.assertEqual(CONSUMER["volume_down"], 0xEA)
        self.assertEqual(CONSUMER["mute"], 0xE2)
        self.assertEqual(CONSUMER["play_pause"], 0xCD)
        self.assertEqual(CONSUMER["next_track"], 0xB5)
        self.assertEqual(CONSUMER["prev_track"], 0xB6)

    def test_knob_left_volume_down(self):
        frames = protocol.encode_consumer(
            int(Control.KNOB_LEFT), 0, ConsumerAction(CONSUMER["volume_down"]))
        self.assertEqual(hx(frames[0]), "0d 02 ea 00 00 00 00 00")


class TestMouseEncoding(unittest.TestCase):
    def test_buttons(self):
        for action, expect in (
            (MouseAction(buttons=0x01), "01 03 01 00 00 00 00 00"),
            (MouseAction(buttons=0x02), "01 03 02 00 00 00 00 00"),
            (MouseAction(buttons=0x04), "01 03 04 00 00 00 00 00"),
        ):
            self.assertEqual(hx(protocol.encode_mouse(1, 0, action)[0]), expect)

    def test_wheel_down_is_signed(self):
        frames = protocol.encode_mouse(1, 0, MouseAction(wheel=-1))
        self.assertEqual(hx(frames[0]), "01 03 00 00 00 ff 00 00")

    def test_ctrl_wheel_up(self):
        frames = protocol.encode_mouse(1, 0, MouseAction(wheel=1, mods=0x01))
        self.assertEqual(hx(frames[0]), "01 03 00 00 00 01 01 00")


class TestFraming(unittest.TestCase):
    def test_frame_is_65_bytes_with_report_id_first(self):
        frame = protocol.build_frame(0x03, protocol.commit_keys())
        self.assertEqual(len(frame), 65)
        self.assertEqual(frame[0], 0x03)
        self.assertEqual(frame[1], 0xAA)
        self.assertEqual(frame[2], 0xAA)
        self.assertEqual(set(frame[9:]), {0})


class TestControllerBatching(unittest.TestCase):
    """spec 6.9 - many changes, exactly one flash commit."""

    def setUp(self):
        self.t = FakeTransport()
        self.t.open()
        self.c = Controller(self.t, delay=0, commit_dwell=0)

    def test_single_commit_for_many_keys(self):
        prof = Profile()
        prof.set(0, Control.KEY1, parse_keyboard("ctrl+c"))
        prof.set(0, Control.KEY2, parse_keyboard("ctrl+v"))
        prof.set(0, Control.KEY3, parse_keyboard("ctrl+x"))
        result = self.c.write_assignments(prof, layers=[0])
        commits = [p for p in self.t.payloads if p[0] == protocol.OP_COMMIT]
        self.assertEqual(len(commits), 1, "expected exactly one flash commit")
        self.assertEqual(result.assignments, 3)

    def test_layer_switch_precedes_each_layer(self):
        prof = Profile()
        prof.set(0, Control.KEY1, parse_keyboard("a"))
        prof.set(1, Control.KEY1, parse_keyboard("b"))
        self.c.write_assignments(prof, layers=[0, 1])
        switches = [p for p in self.t.payloads if p[0] == protocol.OP_LAYER]
        self.assertEqual([p[1] for p in switches], [0, 1])

    def test_nothing_written_for_empty_profile(self):
        self.c.write_assignments(Profile(), layers=[0, 1, 2])
        self.assertEqual(self.t.payloads, [])

    def test_led_shares_the_single_commit(self):
        prof = Profile()
        prof.set(0, Control.KEY1, parse_keyboard("a"))
        prof.set(0, Control.KEY2, LedAction(1))
        self.c.write_assignments(prof, layers=[0])
        commits = [p for p in self.t.payloads if p[0] == protocol.OP_COMMIT]
        self.assertEqual(len(commits), 1)
        self.assertEqual(hx(self.t.payloads[-1]), "aa aa 00 00 00 00 00 00")


if __name__ == "__main__":
    unittest.main()
