#!/usr/bin/env python3
"""Phase 0 proof of concept (spec §4c).

Connects to the macropad, reports what it found, and can write exactly one key
mapping.

    python poc.py info                        # read-only, safe
    python poc.py assign key1 "ctrl+c"        # dry run, prints frames
    python poc.py assign key1 "ctrl+c" --write   # actually writes to flash

Writing is opt-in: without --write nothing is sent (spec §6.9).
"""

from __future__ import annotations

import argparse
import sys

from macropad import protocol
from macropad.actions import parse_keyboard, parse_text
from macropad.controller import Controller
from macropad.model import CONTROLS, Control, control_by_name
from macropad.profiles import Profile
from macropad.transport import (
    FakeTransport, HidTransport, TransportError, enumerate_interfaces, find_device,
)


def cmd_info(args) -> int:
    print(f"Looking for {protocol.VID:04x}:{protocol.PID:04x} ...\n")
    try:
        interfaces = enumerate_interfaces()
    except TransportError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    if not interfaces:
        print("Not found. Is the macropad plugged in?")
        return 1

    for d in interfaces:
        path = d["path"].decode("ascii", "replace") if isinstance(d["path"], bytes) else d["path"]
        tag = "  <-- config interface" if d.get("usage_page") == protocol.VENDOR_USAGE_PAGE else ""
        print(f"  iface {d.get('interface_number')}  "
              f"usage_page=0x{d.get('usage_page'):04x}  usage={d.get('usage')}{tag}")
        print(f"      {path}")

    print()
    transport = HidTransport()
    try:
        transport.open()
    except TransportError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(f"Connected. Negotiated report ID: 0x{transport.report_id:02x}")
    transport.close()

    print("\nControls on this device (3 keys + 1 knob):")
    for c in CONTROLS:
        print(f"  {c.name:<12} id={int(c):<3} {c.label}")
    print("\nNote: the firmware exposes no version query - the vendor tool's")
    print("KeyBoardVersion_Check only negotiates a report ID.")
    return 0


def cmd_assign(args) -> int:
    control = control_by_name(args.control)
    action = parse_text(args.text) if args.text else parse_keyboard(args.keys)

    profile = Profile()
    profile.set(args.layer, control, action)

    if args.write:
        transport = HidTransport()
        try:
            transport.open()
        except TransportError as e:
            print(f"error: {e}", file=sys.stderr)
            return 1
    else:
        transport = FakeTransport()
        transport.open()

    controller = Controller(transport)
    try:
        result = controller.write_assignments(
            profile, layers=[args.layer], progress=lambda m: print(f"  {m}"))
    except TransportError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    finally:
        transport.close()

    if not args.write:
        print("Frames that WOULD be sent (dry run):")
        for payload in transport.payloads:
            print("   " + protocol.hexdump(payload))

    verb = "Wrote" if args.write else "Simulated"
    print(f"\n{verb}: {control.label} on layer {args.layer} -> "
          f"{action.describe()}   ({result.frames} frames)")
    if not args.write:
        print("Nothing was sent. Re-run with --write to apply.")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="MacroPad Studio proof of concept")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("info", help="connect and describe the device").set_defaults(
        func=cmd_info)

    a = sub.add_parser("assign", help="assign one control")
    a.add_argument("control", help="key1 | key2 | key3 | knob_left | knob_press | knob_right")
    a.add_argument("keys", nargs="?", default=None, help="e.g. 'ctrl+c' or 'g g'")
    a.add_argument("--text", help="type a literal string instead (max 5 chars)")
    a.add_argument("--layer", type=int, default=1, choices=(1, 2, 3))
    a.add_argument("--write", action="store_true",
                   help="actually write to the device's flash")
    a.set_defaults(func=cmd_assign)

    args = p.parse_args(argv)
    if args.cmd == "assign" and not args.keys and not args.text:
        print("error: give a key spec or --text", file=sys.stderr)
        return 2
    try:
        return args.func(args)
    except (ValueError, TransportError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
