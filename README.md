# 🐱 MEOWPC

An open configurator for the cheap **3-key + 1-knob** macropads that ship as
USB `1189:8890`, replacing the vendor's "MINI KeyBoard" tool.

![MEOWPC](docs/screenshot.png)

```bash
pip install -r requirements.txt
python meowpc.py
```

## Why

The vendor tool works, but it burns **43% of a 16-thread CPU sitting idle**. It
runs a 30 ms timer that performs two full SetupAPI HID enumerations per tick,
piles up threadpool workers when the handler overruns, and mutates WinForms
controls from those threads with no marshalling at all.

MEOWPC idles at **0.0195%** — measured, see below.

| | Vendor tool | MEOWPC |
|---|---|---|
| Idle CPU (Task Manager, 16 cores) | ~43 % | **0.0195 %** |
| Device detection | enumerate every 30 ms | `WM_DEVICECHANGE` event |
| Enumerations while idle | ~66 / second | **0** |
| UI updated from worker threads | yes, unsynchronised | never |
| Flash writes | one per key change | one batched commit |

## Features

- **Record a shortcut** — click a key, hit <kbd>Record</kbd>, press the combo.
- **Search everything** — type `vol` and the volume actions surface instantly.
- **Browse by category** — basic keys, hotkeys, multimedia, mouse, system.
- **Knob presets** — Volume / Media / Scroll / Zoom in one click.
- **3 layers**, with copy-layer.
- **Backlight modes** (mode only — this firmware genuinely has no colour control,
  so no dead sliders are shown).
- **Profiles** as human-readable JSON, plus autosave.
- **Undo / redo** (<kbd>Ctrl</kbd>+<kbd>Z</kbd> / <kbd>Y</kbd>).
- **Auto-switch by app** using `SetWinEventHook`, off by default.
- **Dirty indicator** — flash is only written when you press *Write to pad*.

## Layers count from zero

The single most important thing to know about this hardware:

> **Layers are 0, 1, 2 on the wire.** The vendor UI labels them 1–3, so writing
> to "layer 1" actually stores into the *second* layer. That one off-by-one
> makes a write look like it silently did nothing.

MEOWPC shows *Layer 1/2/3* but sends 0/1/2.

## Protocol

Full write-up in [`docs/PROTOCOL.md`](docs/PROTOCOL.md). Summary:

- Config goes to the vendor interface **MI_01**, usage page `0xFF00`.
- Every message is a 65-byte output report: report ID `0x03` + 64 bytes, of
  which only the first 8 matter.
- `A1 LL` select layer · `AA AA` commit to flash.
- Assignment: `[key_id, (layer<<4)|type, count, index, modifier, keycode]`
- Types: `1` keyboard · `2` consumer · `3` mouse · `8` LED.
- Key ids: keys `1,2,3`; knob left/press/right `13,14,15`.
- Multimedia uses **standard HID Consumer Page** usages (`0xE9` vol+, `0xEA`
  vol−, `0xE2` mute, `0xCD` play/pause, `0xB5`/`0xB6` next/prev).

There is **no firmware version query** — the vendor's `KeyBoardVersion_Check`
only negotiates a report ID and discards everything the device sends back, so
no version is displayed here.

### How it was derived

1. The vendor `.exe` is unobfuscated .NET 4.0 with a PDB. Its IL was
   disassembled and the protocol read directly out of `Download_Click`,
   `Send_SwLayer`, `Send_WriteFlash_Cmd` and the per-page `*General_Char_Set`
   helpers. Dumps are in `reference/decompiled/`.
2. Report sizes were confirmed against the live device with `HidP_GetCaps`
   (`tools/diagnose.py`).
3. Byte-level behaviour was cross-checked against
   [VMacropad](https://github.com/visiuun/VMacropad), an independent MIT-licensed
   driver for the same hardware. Where the two disagreed, VMacropad won — that
   is how the zero-based layer bug was found.

## Project layout

```
meowpc.py              launcher
macropad/
  model.py             the 6 real controls, 3 layers   (no I/O)
  actions.py           HID tables, action types, catalogue, presets
  protocol.py          pure byte encoders               (no I/O)
  transport.py         hidapi transport + a fake
  controller.py        batching, commits, cancellation
  profiles.py          JSON profiles
  winhooks.py          WM_DEVICECHANGE + SetWinEventHook
  perf.py              tames CustomTkinter's DPI polling
  theme.py             colours and type
  gui.py               the UI
tools/diagnose.py      read-only HID capability dump
poc.py                 CLI: info / assign
tests/                 36 tests, no hardware needed
```

`model`, `actions`, `protocol` and `profiles` have no device or UI imports, so
the whole encoding layer is testable with nothing plugged in:

```bash
python -m unittest discover -s tests -t .
```

## CLI

```bash
python poc.py info                          # what's connected
python poc.py assign key1 "ctrl+c"          # dry run, prints the frames
python poc.py assign key1 "ctrl+c" --write  # actually write
```

Nothing is ever sent without `--write`.

## Measuring idle CPU yourself

```powershell
$p = Get-Process python | Where-Object MainWindowTitle -like "*MEOWPC*"
$t1 = $p.TotalProcessorTime; Start-Sleep 60; $p.Refresh()
($p.TotalProcessorTime - $t1).TotalMilliseconds / 60000 / [Environment]::ProcessorCount * 100
```

## Licence

MIT — see [`LICENSE`](LICENSE).

The vendor's own tool is **not** redistributed here; only our analysis of it
(`reference/decompiled/`). Reverse engineering was done for interoperability,
to make hardware we own work without the vendor's software.

## Credits

Protocol cross-checked against **[VMacropad](https://github.com/visiuun/VMacropad)**
by Visiuun, MIT licensed — see [`THIRD_PARTY.md`](THIRD_PARTY.md). That project
independently reverse-engineered this pad and its `select_layer(0)` is what
identified the layer indexing.

## Known gaps

- **Config read-back is not possible.** The firmware never answers, so MEOWPC
  cannot import what is already flashed; your JSON profile is the source of truth.
- **No tray icon / start-with-Windows yet.**
- Auto-switch changes the active *layer*; per-app rules are stored in the
  profile but currently have no editor UI.
