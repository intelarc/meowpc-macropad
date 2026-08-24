#!/usr/bin/env python3
"""Read-only diagnostics for the macropad's vendor interface.

Asks Windows what the firmware *declares* — report lengths, usage page — via
HidP_GetCaps, and dumps the raw report descriptor. Writes nothing.

    python tools/diagnose.py
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))

from macropad.protocol import PID, VENDOR_USAGE_PAGE, VID  # noqa: E402
from macropad.transport import enumerate_interfaces  # noqa: E402

hid_dll = ctypes.WinDLL("hid")
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
FILE_SHARE_READ = 1
FILE_SHARE_WRITE = 2
OPEN_EXISTING = 3
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value


class HIDP_CAPS(ctypes.Structure):
    _fields_ = [
        ("Usage", ctypes.c_ushort),
        ("UsagePage", ctypes.c_ushort),
        ("InputReportByteLength", ctypes.c_ushort),
        ("OutputReportByteLength", ctypes.c_ushort),
        ("FeatureReportByteLength", ctypes.c_ushort),
        ("Reserved", ctypes.c_ushort * 17),
        ("NumberLinkCollectionNodes", ctypes.c_ushort),
        ("NumberInputButtonCaps", ctypes.c_ushort),
        ("NumberInputValueCaps", ctypes.c_ushort),
        ("NumberInputDataIndices", ctypes.c_ushort),
        ("NumberOutputButtonCaps", ctypes.c_ushort),
        ("NumberOutputValueCaps", ctypes.c_ushort),
        ("NumberOutputDataIndices", ctypes.c_ushort),
        ("NumberFeatureButtonCaps", ctypes.c_ushort),
        ("NumberFeatureValueCaps", ctypes.c_ushort),
        ("NumberFeatureDataIndices", ctypes.c_ushort),
    ]


def caps_for(path: str) -> HIDP_CAPS | None:
    kernel32.CreateFileW.restype = ctypes.c_void_p
    handle = kernel32.CreateFileW(
        path, 0,  # query only: no read/write access needed for caps
        FILE_SHARE_READ | FILE_SHARE_WRITE, None, OPEN_EXISTING, 0, None)
    if handle == INVALID_HANDLE_VALUE or handle is None:
        return None
    try:
        preparsed = ctypes.c_void_p()
        if not hid_dll.HidD_GetPreparsedData(ctypes.c_void_p(handle),
                                             ctypes.byref(preparsed)):
            return None
        try:
            caps = HIDP_CAPS()
            hid_dll.HidP_GetCaps(preparsed, ctypes.byref(caps))
            return caps
        finally:
            hid_dll.HidD_FreePreparsedData(preparsed)
    finally:
        kernel32.CloseHandle(ctypes.c_void_p(handle))


def main() -> int:
    print(f"Declared HID capabilities for {VID:04x}:{PID:04x}\n")
    for info in enumerate_interfaces():
        path = info["path"]
        spath = path.decode("ascii", "replace") if isinstance(path, bytes) else path
        caps = caps_for(spath)
        mark = "  <-- config interface" if info.get("usage_page") == VENDOR_USAGE_PAGE else ""
        print(f"iface {info.get('interface_number')}  "
              f"usage_page=0x{info.get('usage_page'):04x} usage={info.get('usage')}{mark}")
        if caps is None:
            print("    (could not query - device busy?)\n")
            continue
        print(f"    InputReportByteLength   = {caps.InputReportByteLength}")
        print(f"    OutputReportByteLength  = {caps.OutputReportByteLength}")
        print(f"    FeatureReportByteLength = {caps.FeatureReportByteLength}")
        print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
