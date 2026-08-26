"""Orchestration: turn a :class:`Profile` into device writes.

Batches every pending change into **one** flash commit (spec §6.9 — flash has
finite write cycles), and never writes anything unless explicitly asked.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable, Iterable

from . import protocol
from .actions import Action, LedAction
from .model import LAYERS, Control
from .profiles import Profile
from .transport import Transport, TransportError

#: the firmware needs a short gap between frames; measured against the vendor
#: tool's own pacing
INTER_FRAME_DELAY = 0.008

#: A flash erase/write takes far longer than a frame gap. The vendor tool never
#: closes the device, so it never had to think about this; we do, and dropping
#: the handle mid-erase can abandon the commit. Hold still afterwards.
COMMIT_DWELL = 0.4

ProgressFn = Callable[[str], None]


@dataclass
class WriteResult:
    frames: int
    assignments: int
    committed_keys: bool
    committed_led: bool


class Controller:
    """Stateless-ish façade over a :class:`Transport`."""

    def __init__(self, transport: Transport, delay: float = INTER_FRAME_DELAY,
                 commit_dwell: float = COMMIT_DWELL):
        self.transport = transport
        self.delay = delay
        self.commit_dwell = commit_dwell

    # -- low level -------------------------------------------------------
    def _send(self, payload: bytes) -> None:
        self.transport.write_payload(payload)
        if self.delay:
            time.sleep(self.delay)

    def _commit(self, payload: bytes) -> None:
        """Send a flash-commit and give the firmware time to finish erasing."""
        self.transport.write_payload(payload)
        if self.commit_dwell:
            time.sleep(self.commit_dwell)

    # -- operations ------------------------------------------------------
    def switch_layer(self, layer: int) -> None:
        """Change the device's active layer. Does not touch flash."""
        self._send(protocol.switch_layer(layer))

    def write_assignments(
        self,
        profile: Profile,
        layers: Iterable[int] | None = None,
        led_mode: int | None = None,
        progress: ProgressFn | None = None,
        cancel: Callable[[], bool] | None = None,
    ) -> WriteResult:
        """
        Write the given layers of ``profile`` to the device and commit once.

        ``cancel`` is polled between frames so a wedged or long write can be
        abandoned from the UI (spec §6.7).
        """
        layers = list(layers) if layers is not None else list(LAYERS)
        frames = 0
        assignments = 0
        needs_key_commit = False
        needs_led_commit = False

        for layer in layers:
            table = profile.assignments.get(layer) or {}
            if not table:
                continue
            if cancel and cancel():
                raise TransportError("Write cancelled.")
            if progress:
                progress(f"Layer {layer}...")
            self._send(protocol.switch_layer(layer))
            frames += 1

            for control, action in sorted(table.items(), key=lambda kv: int(kv[0])):
                if cancel and cancel():
                    raise TransportError("Write cancelled.")
                payloads, commit = protocol.encode_assignment(control, layer, action)
                for payload in payloads:
                    self._send(payload)
                    frames += 1
                assignments += 1
                if isinstance(action, LedAction):
                    needs_led_commit = True
                else:
                    needs_key_commit = True

        # backlight is a device-wide setting, not per control
        if led_mode is not None:
            self._send(protocol.switch_layer(layers[0] if layers else 0))
            for payload in protocol.encode_led(layers[0] if layers else 0,
                                               LedAction(led_mode)):
                self._send(payload)
                frames += 1
            needs_led_commit = True

        # one commit at the very end
        if needs_key_commit or needs_led_commit:
            if progress:
                progress("Saving to flash...")
            self._commit(protocol.commit_keys())
            frames += 1

        return WriteResult(frames, assignments, needs_key_commit, needs_led_commit)

    def write_single(self, control: Control, layer: int, action: Action) -> WriteResult:
        """Assign one control and commit — used by the PoC and the key tester."""
        prof = Profile()
        prof.set(layer, control, action)
        return self.write_assignments(prof, layers=[layer])
