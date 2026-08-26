"""Wire encoding for the 1189:8890 macropad.

Pure functions over bytes. This module never touches a device, so it is fully
unit-testable with no hardware present (spec §5).

See ``docs/PROTOCOL.md`` for how this was derived.
"""

from __future__ import annotations

from .actions import (
    Action, ConsumerAction, KeyboardAction, LedAction, MouseAction,
)
from .model import LAYER_MAX, LAYER_MIN, MAX_STEPS, Control

VID = 0x1189
PID = 0x8890
VENDOR_USAGE_PAGE = 0xFF00

#: report ids the firmware may accept, in probe order. Hardware here answers 0x03.
REPORT_ID_CANDIDATES = (0x03, 0x02, 0x00)

FRAME_LEN = 65      # report id + 64 payload bytes
PAYLOAD_LEN = 8     # only the first 8 payload bytes are meaningful

OP_LAYER = 0xA1
OP_COMMIT = 0xAA
COMMIT_KEYS = 0xAA
COMMIT_LED = 0xA1

TYPE_KEYBOARD = 0x1
TYPE_CONSUMER = 0x2
TYPE_MOUSE = 0x3
TYPE_LED = 0x8

#: LED settings are addressed to this pseudo key id rather than a physical key
LED_TARGET_ID = 0xB0


class ProtocolError(ValueError):
    pass


def _payload(*values: int) -> bytes:
    if len(values) > PAYLOAD_LEN:
        raise ProtocolError("payload longer than 8 bytes")
    out = bytearray(PAYLOAD_LEN)
    for i, v in enumerate(values):
        out[i] = v & 0xFF
    return bytes(out)


def _check_layer(layer: int) -> int:
    if not LAYER_MIN <= layer <= LAYER_MAX:
        raise ProtocolError(f"layer must be {LAYER_MIN}..{LAYER_MAX}, got {layer}")
    return layer


def header(layer: int, type_nibble: int) -> int:
    """Byte 1 of every assignment payload: (layer << 4) | type."""
    return ((_check_layer(layer) << 4) | (type_nibble & 0x0F)) & 0xFF


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------
def switch_layer(layer: int) -> bytes:
    return _payload(OP_LAYER, _check_layer(layer))


def commit_keys() -> bytes:
    return _payload(OP_COMMIT, COMMIT_KEYS)


def commit_led() -> bytes:
    return _payload(OP_COMMIT, COMMIT_LED)


# ---------------------------------------------------------------------------
# Assignments
# ---------------------------------------------------------------------------
def encode_keyboard(key_id: int, layer: int, action: KeyboardAction) -> list[bytes]:
    """Priming row (step 0, modifier only) then one frame per keystroke."""
    steps = action.steps
    if len(steps) > MAX_STEPS:
        raise ProtocolError(f"at most {MAX_STEPS} steps")
    h = header(layer, TYPE_KEYBOARD)
    n = len(steps)
    frames = [_payload(key_id, h, n, 0, steps[0].mod, 0)]
    for index, st in enumerate(steps, start=1):
        frames.append(_payload(key_id, h, n, index, st.mod, st.code))
    return frames


def encode_consumer(key_id: int, layer: int, action: ConsumerAction) -> list[bytes]:
    usage = action.usage
    return [_payload(key_id, header(layer, TYPE_CONSUMER),
                     usage & 0xFF, (usage >> 8) & 0xFF)]


def encode_mouse(key_id: int, layer: int, action: MouseAction) -> list[bytes]:
    return [_payload(key_id, header(layer, TYPE_MOUSE),
                     action.buttons, action.x, action.y,
                     action.wheel, action.mods)]


def encode_led(layer: int, action: LedAction) -> list[bytes]:
    return [_payload(LED_TARGET_ID, header(layer, TYPE_LED), action.mode)]


def encode_assignment(control: Control, layer: int,
                      action: Action) -> tuple[list[bytes], bytes]:
    """
    Encode one assignment.

    Returns ``(payloads, commit_payload)``. The caller is responsible for
    sending a :func:`switch_layer` first and the commit last — batching many
    assignments into a single commit is what keeps flash writes down (spec §6.9).
    """
    key_id = int(control)
    if isinstance(action, KeyboardAction):
        return encode_keyboard(key_id, layer, action), commit_keys()
    if isinstance(action, ConsumerAction):
        return encode_consumer(key_id, layer, action), commit_keys()
    if isinstance(action, MouseAction):
        return encode_mouse(key_id, layer, action), commit_keys()
    if isinstance(action, LedAction):
        # VMacropad commits LED with the ordinary AA AA too; the vendor tool also
        # had AA A1, but the plain commit is the path proven on real hardware.
        return encode_led(layer, action), commit_keys()
    raise ProtocolError(f"unsupported action type: {type(action).__name__}")


# ---------------------------------------------------------------------------
# Framing
# ---------------------------------------------------------------------------
def build_frame(report_id: int, payload: bytes) -> bytes:
    """Wrap an 8-byte payload into the 65-byte output report."""
    if len(payload) > PAYLOAD_LEN:
        raise ProtocolError("payload longer than 8 bytes")
    frame = bytearray(FRAME_LEN)
    frame[0] = report_id & 0xFF
    frame[1:1 + len(payload)] = payload
    return bytes(frame)


def hexdump(payload: bytes) -> str:
    return " ".join(f"{b:02x}" for b in payload)
