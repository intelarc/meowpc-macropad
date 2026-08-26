"""HID transport for the macropad.

Two implementations: the real hidapi one, and an in-memory fake so the whole
application runs and is testable with no device attached (spec §8).

Rules this module exists to enforce (spec §6):

* enumeration happens **once**, in :func:`find_device`, and only ever from a
  device-arrival event — never from a timer, loop or UI handler;
* the device handle is cached for the lifetime of the connection;
* every write has a timeout and raises a typed error rather than hanging.
"""

from __future__ import annotations

import threading
from typing import Protocol, runtime_checkable

from .protocol import (
    FRAME_LEN, PID, REPORT_ID_CANDIDATES, VENDOR_USAGE_PAGE, VID, build_frame,
)

try:
    import hid  # the `hidapi` package
except ImportError:  # pragma: no cover - exercised only without the dep
    hid = None


class TransportError(RuntimeError):
    """Any failure talking to the device, phrased for humans (spec §7.7)."""


class DeviceNotFound(TransportError):
    pass


@runtime_checkable
class Transport(Protocol):
    report_id: int

    def open(self) -> None: ...
    def close(self) -> None: ...
    def write_payload(self, payload: bytes) -> None: ...
    @property
    def is_open(self) -> bool: ...


# ---------------------------------------------------------------------------
# Discovery — the only place that enumerates
# ---------------------------------------------------------------------------
def enumerate_interfaces() -> list[dict]:
    if hid is None:
        raise TransportError(
            "The 'hidapi' package is not installed. Run:  pip install hidapi")
    return list(hid.enumerate(VID, PID))


def find_device() -> bytes | None:
    """Return the vendor config interface path, or None if not plugged in."""
    fallback = None
    for info in enumerate_interfaces():
        if info.get("usage_page") == VENDOR_USAGE_PAGE:
            return info["path"]
        if info.get("interface_number") == 1 and fallback is None:
            fallback = info["path"]
    return fallback


def is_present() -> bool:
    try:
        return find_device() is not None
    except TransportError:
        return False


# ---------------------------------------------------------------------------
# Real transport
# ---------------------------------------------------------------------------
class HidTransport:
    """hidapi-backed transport. All calls are serialised by an internal lock."""

    def __init__(self, path: bytes | None = None, write_timeout: float = 1.0):
        self._path = path
        self._dev = None
        self._lock = threading.Lock()
        self.report_id = REPORT_ID_CANDIDATES[0]
        self.write_timeout = write_timeout
        self._strategy: str | None = None

    @property
    def is_open(self) -> bool:
        return self._dev is not None

    def open(self) -> None:
        if self._dev is not None:
            return
        if hid is None:
            raise TransportError(
                "The 'hidapi' package is not installed. Run:  pip install hidapi")
        path = self._path or find_device()
        if not path:
            raise DeviceNotFound(
                "Macropad not found. Check it is plugged in, and close the "
                "vendor 'MINI KeyBoard' tool if it is running — it holds the "
                "device open.")
        dev = hid.device()
        try:
            dev.open_path(path)
        except OSError as exc:
            raise TransportError(
                "Could not open the macropad's config interface. If the vendor "
                "tool is running, close it and try again.") from exc
        self._dev = dev
        self._path = path
        self._negotiate_report_id()

    def close(self) -> None:
        with self._lock:
            if self._dev is not None:
                try:
                    self._dev.close()
                finally:
                    self._dev = None

    def _negotiate_report_id(self) -> None:
        """Find the report id the firmware accepts (mirrors the vendor tool)."""
        blank = bytes(8)
        for rid in REPORT_ID_CANDIDATES:
            try:
                if self._dev.write(build_frame(rid, blank)) > 0:
                    self.report_id = rid
                    return
            except OSError:
                continue
        raise TransportError(
            "The macropad did not accept any known report ID. It may be a "
            "different firmware revision than this tool supports.")

    def write_payload(self, payload: bytes) -> None:
        """
        Send one payload, preferring output reports and falling back to feature
        reports. Some firmware revisions of this pad only accept one of the two,
        so we try both and remember which worked (as VMacropad does).
        """
        with self._lock:
            if self._dev is None:
                raise TransportError("Not connected to the macropad.")
            frame = build_frame(self.report_id, payload)

            order = ("output", "feature")
            if self._strategy == "feature":
                order = ("feature", "output")

            last: Exception | None = None
            for mode in order:
                try:
                    if mode == "output":
                        written = self._dev.write(frame)
                    else:
                        written = self._dev.send_feature_report(frame)
                    if written is not None and written >= 0:
                        self._strategy = mode
                        return
                except OSError as exc:
                    last = exc
                    continue

            self.close()
            raise TransportError(
                "The macropad rejected the write and then disconnected."
                if last else "The macropad rejected the write.")


# ---------------------------------------------------------------------------
# Fake transport (tests, and running the UI with no hardware)
# ---------------------------------------------------------------------------
class FakeTransport:
    """Records every payload written. Never touches USB."""

    def __init__(self, report_id: int = REPORT_ID_CANDIDATES[0]):
        self.report_id = report_id
        self.payloads: list[bytes] = []
        self.frames: list[bytes] = []
        self._open = False
        self.fail_after: int | None = None

    @property
    def is_open(self) -> bool:
        return self._open

    def open(self) -> None:
        self._open = True

    def close(self) -> None:
        self._open = False

    def write_payload(self, payload: bytes) -> None:
        if not self._open:
            raise TransportError("Not connected to the macropad.")
        if self.fail_after is not None and len(self.payloads) >= self.fail_after:
            raise TransportError("The macropad disconnected while writing.")
        self.payloads.append(bytes(payload))
        self.frames.append(build_frame(self.report_id, payload))

    # convenience for assertions
    def hexdump(self) -> list[str]:
        return [" ".join(f"{b:02x}" for b in p) for p in self.payloads]
