"""Hardware model for the 1189:8890 macropad.

This device — confirmed with the owner — has **3 keys and 1 knob**. The knob
contributes three separate assignable actions (turn left, press, turn right),
which is what the vendor tool's `K1_Left/Centre/Right` row represents. The
vendor binary also ships `K2_*`, `K3_*` and `KEY4`-`KEY16` controls; those
belong to bigger members of the product family and several are not even wired
to a click handler. We do not model them.

No I/O happens in this module.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum

# Layers are ZERO-based on the wire: 0, 1, 2. The vendor tool's UI counts from
# 1 and packs (layer << 4) into the header, which is the same encoding -- but
# writing to "layer 1" therefore lands on the SECOND layer. Confirmed against
# visiuun/VMacropad, which drives this same hardware with select_layer(0).
LAYER_MIN = 0
LAYER_MAX = 2
LAYERS = range(LAYER_MIN, LAYER_MAX + 1)


def layer_label(layer: int) -> str:
    """Humans count from 1; the wire counts from 0."""
    return f"Layer {layer + 1}"

#: firmware stores at most this many keystrokes per key
MAX_STEPS = 5


class Control(IntEnum):
    """Assignable controls, valued with the firmware's key id."""

    KEY1 = 1
    KEY2 = 2
    KEY3 = 3
    KNOB_LEFT = 13
    KNOB_PRESS = 14
    KNOB_RIGHT = 15

    @property
    def label(self) -> str:
        return _LABELS[self]

    @property
    def is_knob(self) -> bool:
        return self >= Control.KNOB_LEFT


_LABELS = {
    Control.KEY1: "Key 1",
    Control.KEY2: "Key 2",
    Control.KEY3: "Key 3",
    Control.KNOB_LEFT: "Knob left (CCW)",
    Control.KNOB_PRESS: "Knob press",
    Control.KNOB_RIGHT: "Knob right (CW)",
}

#: display order for the UI
CONTROLS: tuple[Control, ...] = tuple(Control)

KEYS: tuple[Control, ...] = (Control.KEY1, Control.KEY2, Control.KEY3)
KNOB: tuple[Control, ...] = (Control.KNOB_LEFT, Control.KNOB_PRESS, Control.KNOB_RIGHT)


def control_by_name(name: str) -> Control:
    """Look up a control by a tolerant name ('key1', 'KNOB_LEFT', 'knob left')."""
    want = name.strip().lower().replace(" ", "_").replace("-", "_")
    for c in Control:
        if c.name.lower() == want:
            return c
    aliases = {
        "knob_ccw": Control.KNOB_LEFT,
        "knob_cw": Control.KNOB_RIGHT,
        "knob_centre": Control.KNOB_PRESS,
        "knob_center": Control.KNOB_PRESS,
        "knob_click": Control.KNOB_PRESS,
    }
    if want in aliases:
        return aliases[want]
    raise ValueError(f"unknown control: {name!r}")


@dataclass(frozen=True)
class LedMode:
    index: int
    name: str


#: the three modes the vendor tool exposes. Nothing in the protocol suggests
#: colour/brightness/speed are settable, so we deliberately expose no control
#: for them (spec 7.3: don't ship dead controls).
LED_MODES: tuple[LedMode, ...] = (
    LedMode(0, "Mode 0"),
    LedMode(1, "Mode 1"),
    LedMode(2, "Mode 2"),
)
