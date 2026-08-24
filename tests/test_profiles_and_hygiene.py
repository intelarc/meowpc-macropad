"""Profile round-tripping, plus the engineering-hygiene assertions from §6/§8."""

import json
import unittest
from unittest import mock

from macropad import transport as transport_mod
from macropad.actions import (
    CONSUMER, ConsumerAction, LedAction, MouseAction, parse_keyboard,
)
from macropad.controller import Controller
from macropad.model import Control, control_by_name
from macropad.profiles import Profile, action_from_dict, action_to_dict
from macropad.transport import FakeTransport


class TestProfileRoundTrip(unittest.TestCase):
    def _sample(self) -> Profile:
        p = Profile(name="Editing")
        p.layer_names[1] = "Main"
        p.set(1, Control.KEY1, parse_keyboard("ctrl+c"))
        p.set(1, Control.KEY2, parse_keyboard("ctrl+shift+v"))
        p.set(1, Control.KEY3, parse_keyboard("g g"))
        p.set(1, Control.KNOB_LEFT, ConsumerAction(CONSUMER["volume_down"]))
        p.set(1, Control.KNOB_PRESS, ConsumerAction(CONSUMER["mute"]))
        p.set(1, Control.KNOB_RIGHT, ConsumerAction(CONSUMER["volume_up"]))
        p.set(2, Control.KEY1, MouseAction(wheel=1, mods=0x01))
        p.set(2, Control.KEY2, LedAction(2))
        return p

    def test_round_trips_through_json(self):
        original = self._sample()
        restored = Profile.from_json(original.to_json())
        self.assertEqual(restored.name, original.name)
        self.assertEqual(restored.to_dict(), original.to_dict())

    def test_assignments_survive_exactly(self):
        original = self._sample()
        restored = Profile.from_json(original.to_json())
        for layer in (1, 2):
            for control in Control:
                self.assertEqual(restored.get(layer, control),
                                 original.get(layer, control),
                                 f"layer {layer} {control.name}")

    def test_json_is_human_readable(self):
        data = json.loads(self._sample().to_json())
        self.assertEqual(data["layers"]["1"]["keys"]["KEY1"],
                         {"type": "keyboard", "keys": "Ctrl+C"})
        self.assertEqual(data["layers"]["1"]["keys"]["KNOB_LEFT"],
                         {"type": "media", "action": "volume_down"})

    def test_every_action_kind_round_trips(self):
        for action in (parse_keyboard("ctrl+alt+delete"),
                       ConsumerAction(CONSUMER["play_pause"]),
                       MouseAction(buttons=4),
                       MouseAction(wheel=-1, mods=0x02),
                       LedAction(0)):
            self.assertEqual(action_from_dict(action_to_dict(action)), action)

    def test_copy_layer(self):
        p = self._sample()
        p.copy_layer(1, 3)
        self.assertEqual(p.get(3, Control.KEY1), p.get(1, Control.KEY1))
        # and it is a copy, not an alias
        p.set(3, Control.KEY1, parse_keyboard("z"))
        self.assertNotEqual(p.get(3, Control.KEY1), p.get(1, Control.KEY1))


class TestControlNames(unittest.TestCase):
    def test_only_three_keys_and_one_knob(self):
        """The pad has 3 keys + 1 knob; no K2/K3 knob, no KEY4+."""
        self.assertEqual(len(list(Control)), 6)
        self.assertEqual([c.value for c in Control], [1, 2, 3, 13, 14, 15])

    def test_tolerant_lookup(self):
        self.assertIs(control_by_name("key1"), Control.KEY1)
        self.assertIs(control_by_name("KNOB_LEFT"), Control.KNOB_LEFT)
        self.assertIs(control_by_name("knob click"), Control.KNOB_PRESS)
        with self.assertRaises(ValueError):
            control_by_name("key9")


class TestNoPolling(unittest.TestCase):
    """spec §6.2/§6.3 and §8 — enumeration must not happen during normal work."""

    def test_writing_never_enumerates(self):
        t = FakeTransport()
        t.open()
        c = Controller(t, delay=0, commit_dwell=0)
        prof = Profile()
        prof.set(1, Control.KEY1, parse_keyboard("ctrl+c"))
        prof.set(1, Control.KNOB_LEFT, ConsumerAction(CONSUMER["volume_up"]))

        with mock.patch.object(transport_mod, "hid") as fake_hid:
            c.switch_layer(2)
            c.write_assignments(prof, layers=[1])
            fake_hid.enumerate.assert_not_called()

    def test_enumeration_is_confined_to_one_function(self):
        """Only find_device/enumerate_interfaces may call hid.enumerate."""
        import inspect
        src = inspect.getsource(transport_mod)
        # the literal call appears exactly once, inside enumerate_interfaces
        self.assertEqual(src.count("hid.enumerate("), 1)


class TestDisconnectHandling(unittest.TestCase):
    """spec §6.8 — a mid-write unplug surfaces a clear message, not a crash."""

    def test_mid_write_failure_raises_readable_error(self):
        t = FakeTransport()
        t.open()
        t.fail_after = 2
        c = Controller(t, delay=0, commit_dwell=0)
        prof = Profile()
        for ctrl in (Control.KEY1, Control.KEY2, Control.KEY3):
            prof.set(1, ctrl, parse_keyboard("ctrl+c"))
        with self.assertRaises(transport_mod.TransportError) as ctx:
            c.write_assignments(prof, layers=[1])
        self.assertIn("disconnected", str(ctx.exception).lower())

    def test_write_without_connection_is_rejected(self):
        t = FakeTransport()
        c = Controller(t, delay=0, commit_dwell=0)
        with self.assertRaises(transport_mod.TransportError):
            c.switch_layer(1)


class TestCancellation(unittest.TestCase):
    """spec §6.7 — all I/O is cancellable."""

    def test_cancel_stops_the_write(self):
        t = FakeTransport()
        t.open()
        c = Controller(t, delay=0, commit_dwell=0)
        prof = Profile()
        for ctrl in Control:
            prof.set(1, ctrl, parse_keyboard("ctrl+c"))
        with self.assertRaises(transport_mod.TransportError):
            c.write_assignments(prof, layers=[1], cancel=lambda: True)
        self.assertEqual(t.payloads, [], "nothing should be sent once cancelled")


if __name__ == "__main__":
    unittest.main()
