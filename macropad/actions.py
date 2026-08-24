"""Actions a control can be assigned, and the catalogue the UI searches.

Pure data + parsing. No I/O, no device, no UI. Encoding to wire bytes lives in
`protocol.py`.

The four action families map onto the firmware's `type` nibble:

    keyboard  -> 1     up to 5 (modifier, keycode) steps
    consumer  -> 2     one HID Consumer Page usage
    mouse     -> 3     button / wheel / modifier
    led       -> 8     backlight mode
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Iterator

from .model import MAX_STEPS

# ---------------------------------------------------------------------------
# HID keyboard usage page 0x07
# ---------------------------------------------------------------------------
MODIFIERS: dict[str, int] = {
    "ctrl": 0x01, "lctrl": 0x01, "control": 0x01,
    "shift": 0x02, "lshift": 0x02,
    "alt": 0x04, "lalt": 0x04,
    "win": 0x08, "gui": 0x08, "cmd": 0x08, "meta": 0x08, "super": 0x08, "lgui": 0x08,
    "rctrl": 0x10, "rshift": 0x20, "ralt": 0x40, "altgr": 0x40, "rwin": 0x80, "rgui": 0x80,
}

MODIFIER_NAMES = {
    0x01: "Ctrl", 0x02: "Shift", 0x04: "Alt", 0x08: "Win",
    0x10: "RCtrl", 0x20: "RShift", 0x40: "RAlt", 0x80: "RWin",
}

KEYCODES: dict[str, int] = {}
for _i, _c in enumerate("abcdefghijklmnopqrstuvwxyz"):
    KEYCODES[_c] = 0x04 + _i
for _i, _c in enumerate("1234567890"):
    KEYCODES[_c] = 0x1E + _i
KEYCODES.update({
    "enter": 0x28, "return": 0x28, "esc": 0x29, "escape": 0x29,
    "backspace": 0x2A, "tab": 0x2B, "space": 0x2C,
    "minus": 0x2D, "-": 0x2D, "equal": 0x2E, "=": 0x2E,
    "[": 0x2F, "]": 0x30, "\\": 0x31, ";": 0x33, "'": 0x34, "`": 0x35,
    ",": 0x36, ".": 0x37, "/": 0x38, "capslock": 0x39,
    "f1": 0x3A, "f2": 0x3B, "f3": 0x3C, "f4": 0x3D, "f5": 0x3E, "f6": 0x3F,
    "f7": 0x40, "f8": 0x41, "f9": 0x42, "f10": 0x43, "f11": 0x44, "f12": 0x45,
    "printscreen": 0x46, "prtsc": 0x46, "scrolllock": 0x47, "pause": 0x48,
    "insert": 0x49, "home": 0x4A, "pageup": 0x4B, "delete": 0x4C,
    "end": 0x4D, "pagedown": 0x4E,
    "right": 0x4F, "left": 0x50, "down": 0x51, "up": 0x52,
    "numlock": 0x53, "kp/": 0x54, "kp*": 0x55, "kp-": 0x56, "kp+": 0x57,
    "kpenter": 0x58, "kp1": 0x59, "kp2": 0x5A, "kp3": 0x5B, "kp4": 0x5C,
    "kp5": 0x5D, "kp6": 0x5E, "kp7": 0x5F, "kp8": 0x60, "kp9": 0x61,
    "kp0": 0x62, "kp.": 0x63, "menu": 0x65, "app": 0x65,
})

KEYCODE_NAMES = {v: k for k, v in reversed(list(KEYCODES.items()))}

SHIFTED = {
    "!": "1", "@": "2", "#": "3", "$": "4", "%": "5", "^": "6", "&": "7",
    "*": "8", "(": "9", ")": "0", "_": "-", "+": "=", "{": "[", "}": "]",
    "|": "\\", ":": ";", '"': "'", "~": "`", "<": ",", ">": ".", "?": "/",
}

# ---------------------------------------------------------------------------
# HID Consumer Page 0x0C usages the firmware accepts (verified in the vendor
# binary's report-id-3 code path)
# ---------------------------------------------------------------------------
CONSUMER = {
    "play_pause": 0xCD,
    "next_track": 0xB5,
    "prev_track": 0xB6,
    "stop": 0xB7,
    "mute": 0xE2,
    "volume_up": 0xE9,
    "volume_down": 0xEA,
}

CONSUMER_LABELS = {
    "play_pause": "Play / Pause", "next_track": "Next track",
    "prev_track": "Previous track", "stop": "Stop", "mute": "Mute",
    "volume_up": "Volume up", "volume_down": "Volume down",
}

MOUSE_BUTTONS = {"left": 0x01, "right": 0x02, "middle": 0x04}


# ---------------------------------------------------------------------------
# Action types
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Step:
    """One keystroke: a modifier bitmask plus a HID keycode."""

    mod: int = 0
    code: int = 0

    def describe(self) -> str:
        parts = [n for bit, n in MODIFIER_NAMES.items() if self.mod & bit]
        if self.code:
            parts.append(KEYCODE_NAMES.get(self.code, f"0x{self.code:02X}").upper())
        return "+".join(parts) or "—"


@dataclass(frozen=True)
class KeyboardAction:
    steps: tuple[Step, ...]

    def __post_init__(self):
        if not self.steps:
            raise ValueError("a keyboard action needs at least one step")
        if len(self.steps) > MAX_STEPS:
            raise ValueError(f"at most {MAX_STEPS} steps (got {len(self.steps)})")

    def describe(self) -> str:
        return " ".join(s.describe() for s in self.steps)


@dataclass(frozen=True)
class ConsumerAction:
    usage: int

    def describe(self) -> str:
        for k, v in CONSUMER.items():
            if v == self.usage:
                return CONSUMER_LABELS[k]
        return f"Consumer 0x{self.usage:02X}"


@dataclass(frozen=True)
class MouseAction:
    buttons: int = 0
    x: int = 0
    y: int = 0
    wheel: int = 0
    mods: int = 0

    def describe(self) -> str:
        bits = [n.capitalize() for n, b in MOUSE_BUTTONS.items() if self.buttons & b]
        if self.wheel:
            bits.append("Wheel up" if self.wheel > 0 else "Wheel down")
        pre = [n for bit, n in MODIFIER_NAMES.items() if self.mods & bit]
        return "+".join(pre + (bits or ["Mouse"]))


@dataclass(frozen=True)
class LedAction:
    mode: int

    def describe(self) -> str:
        return f"LED mode {self.mode}"


Action = KeyboardAction | ConsumerAction | MouseAction | LedAction


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------
def parse_chord(token: str) -> Step:
    """Parse one chord: 'ctrl+shift+c', 'alt+f4', 'a', 'F5', '!'."""
    mod = 0
    code = 0
    parts = [token] if token in ("+", "=") else token.split("+")
    if token.endswith("+") and len(token) > 1 and not token.endswith("++"):
        parts = token[:-1].split("+") + ["="]
    for raw in parts:
        p = raw.strip()
        if not p:
            continue
        low = p.lower()
        if low in MODIFIERS:
            mod |= MODIFIERS[low]
        elif low in KEYCODES:
            code = KEYCODES[low]
        elif p in KEYCODES:
            code = KEYCODES[p]
        elif len(p) == 1 and p.isupper() and p.lower() in KEYCODES:
            mod |= MODIFIERS["shift"]
            code = KEYCODES[p.lower()]
        elif p in SHIFTED:
            mod |= MODIFIERS["shift"]
            code = KEYCODES[SHIFTED[p]]
        else:
            raise ValueError(f"unknown key: {raw!r}")
    if not mod and not code:
        raise ValueError(f"empty key spec: {token!r}")
    return Step(mod, code)


def parse_keyboard(spec: str) -> KeyboardAction:
    """'ctrl+c' -> one step; 'g g' -> two steps."""
    steps = tuple(parse_chord(t) for t in spec.split() if t)
    if not steps:
        raise ValueError("no keys given")
    return KeyboardAction(steps)


def parse_text(text: str) -> KeyboardAction:
    """Turn a short literal string into keystrokes (max 5 characters)."""
    steps = []
    for ch in text:
        if ch in SHIFTED:
            steps.append(Step(MODIFIERS["shift"], KEYCODES[SHIFTED[ch]]))
        elif ch.isupper() and ch.lower() in KEYCODES:
            steps.append(Step(MODIFIERS["shift"], KEYCODES[ch.lower()]))
        elif ch in KEYCODES:
            steps.append(Step(0, KEYCODES[ch]))
        else:
            raise ValueError(f"cannot type character {ch!r}")
    return KeyboardAction(tuple(steps))


# ---------------------------------------------------------------------------
# Searchable catalogue (spec 7.1)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class CatalogEntry:
    category: str
    name: str
    action: Action


def _catalog() -> list[CatalogEntry]:
    out: list[CatalogEntry] = []
    add = out.append

    for name, code in KEYCODES.items():
        if len(name) == 1 or name.startswith(("f", "kp")) or name in (
            "enter", "esc", "tab", "space", "backspace", "delete", "insert",
            "home", "end", "pageup", "pagedown", "up", "down", "left", "right",
            "capslock", "printscreen", "menu",
        ):
            add(CatalogEntry("Basic keys", name.upper(),
                             KeyboardAction((Step(0, code),))))

    for combo in ("ctrl+c", "ctrl+v", "ctrl+x", "ctrl+z", "ctrl+y", "ctrl+s",
                  "ctrl+a", "ctrl+f", "alt+tab", "alt+f4", "win+d", "win+l",
                  "win+e", "ctrl+shift+esc", "ctrl+alt+delete", "win+shift+s"):
        add(CatalogEntry("Hotkeys", combo.title(), parse_keyboard(combo)))

    for key, usage in CONSUMER.items():
        add(CatalogEntry("Multimedia", CONSUMER_LABELS[key], ConsumerAction(usage)))

    add(CatalogEntry("Mouse", "Left click", MouseAction(buttons=0x01)))
    add(CatalogEntry("Mouse", "Right click", MouseAction(buttons=0x02)))
    add(CatalogEntry("Mouse", "Middle click", MouseAction(buttons=0x04)))
    add(CatalogEntry("Mouse", "Wheel up", MouseAction(wheel=1)))
    add(CatalogEntry("Mouse", "Wheel down", MouseAction(wheel=-1)))
    for mod_name, bit in (("Ctrl", 0x01), ("Shift", 0x02), ("Alt", 0x04)):
        add(CatalogEntry("Mouse", f"{mod_name}+Wheel up",
                         MouseAction(wheel=1, mods=bit)))
        add(CatalogEntry("Mouse", f"{mod_name}+Wheel down",
                         MouseAction(wheel=-1, mods=bit)))

    for mode in (0, 1, 2):
        add(CatalogEntry("System", f"LED mode {mode}", LedAction(mode)))
    return out


CATALOG: tuple[CatalogEntry, ...] = tuple(_catalog())


def search(query: str, limit: int = 60) -> list[CatalogEntry]:
    """Filter the catalogue by a free-text query ('vol' -> volume actions)."""
    q = query.strip().lower()
    if not q:
        return list(CATALOG[:limit])
    scored: list[tuple[int, CatalogEntry]] = []
    for e in CATALOG:
        hay = f"{e.name} {e.category}".lower()
        if q in hay:
            scored.append((0 if hay.startswith(q) else 1, e))
    scored.sort(key=lambda t: (t[0], t[1].name))
    return [e for _, e in scored[:limit]]


# ---------------------------------------------------------------------------
# Knob presets (spec 7.2)
# ---------------------------------------------------------------------------
KNOB_PRESETS: dict[str, tuple[Action, Action, Action]] = {
    "Volume": (ConsumerAction(CONSUMER["volume_down"]),
               ConsumerAction(CONSUMER["mute"]),
               ConsumerAction(CONSUMER["volume_up"])),
    "Media": (ConsumerAction(CONSUMER["prev_track"]),
              ConsumerAction(CONSUMER["play_pause"]),
              ConsumerAction(CONSUMER["next_track"])),
    "Scroll": (MouseAction(wheel=-1), MouseAction(buttons=0x04),
               MouseAction(wheel=1)),
    "Zoom": (MouseAction(wheel=-1, mods=0x01),
             parse_keyboard("ctrl+0"),
             MouseAction(wheel=1, mods=0x01)),
}
