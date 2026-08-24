# Wire protocol — `1189:8890` macropad

Status: **Phase 0 complete.** Decompilation done; transport hardware-verified.
USB capture (spec §4b) waived by the owner — payload values are being confirmed
by live write test instead. See [Open questions](#open-questions).

Derived from the vendor `MINI KeyBoard.exe` (unobfuscated .NET 4.0, ships a
PDB) and checked against the physical device, which was connected throughout.

---

## 0. Is it QMK / VIA? (spec §4d)

**No.** Checked first, as instructed. The device exposes a vendor collection on
**usage page `0xFF00`, usage `0x01`**. VIA requires usage page **`0xFF60`**,
usage `0x61`; QMK's console is `0xFF31`. Neither is present on any interface.
There is no VIA `raw_hid` endpoint, so the VIA/Vial ecosystem cannot drive this
pad and reverse engineering was necessary.

## 1. Device identity

| | |
|---|---|
| VID | `0x1189` |
| PID | `0x8890` |
| Config interface | **MI_01**, usage page `0xFF00`, usage `0x01` |

The vendor tool identifies the device **two different ways** depending on an
internal `WriteMode` flag:

- **Legacy path** — `Hid.OpenDevice(0x1189, 0x8890)`: enumerates all HID
  devices via SetupAPI and matches `HIDD_ATTRIBUTES` on both VID *and* PID.
- **HidLibrary path** — `HidLib.Connect_Device()`: `HidDevices.Enumerate(0x1189)`
  (VID only, **PID not checked**) then keeps the first device whose
  `DevicePath` contains the substring **`mi_01`**.

We match on **VID + PID + usage page `0xFF00`**, which is stricter than either
and does not depend on Windows-specific device-path spelling.

As enumerated on the real device:

| Interface | Usage page | Role |
|---|---|---|
| MI_00 | `0x0001` / usage 6 | boot keyboard (sends the actual keystrokes) |
| **MI_01** | **`0xFF00`** / usage 1 | **vendor config channel** |
| MI_02 col01 | `0x0001` / usage 6 | second keyboard collection |
| MI_02 col02 | `0x000C` / usage 1 | **consumer control** (media keys) |
| MI_03 | `0x0001` / usage 2 | mouse |

That MI_02 exposes a real Consumer Control collection is strong evidence that
multimedia actions are emitted as **standard HID Consumer Page usages**, not a
vendor encoding — to be confirmed by capture.

## 2. Transport

All configuration is written as **HID output reports** to MI_01. Despite
`HidLibrary` P/Invoking `HidD_SetFeature`, the vendor app's actual write paths
are:

- `Hid.Write()` → `ReadFile`/`WriteFile`-backed `Stream.Write(buf, 0, 65)`
- `HidLib.WriteDevice()` → `HidDevice.WriteReport(report, 500)`

**No feature reports are used for configuration.**

### Frame format

```
byte  0      : report ID
bytes 1..64  : payload (64 bytes)
------------------------------------
total 65 bytes
```

`HidLib.WriteDevice` copies only **the first 8 payload bytes**; everything
after is zero. So the meaningful unit is an 8-byte command.

### Report ID negotiation

`KeyBoardVersion_Check()` is **misleadingly named — it does not read a firmware
version.** It writes an all-zero payload under report ID `0`, then `2`, then
`3`, and keeps whichever the device accepts.

> **Hardware-verified:** on this device, writes under report ID `0x00` and
> `0x02` are rejected (`hid_write` returns −1) and **report ID `0x03` is
> accepted** (65 bytes written). Our implementation probes in the order
> `0x03, 0x02, 0x00` and caches the winner.

## 3. Commands

Payload byte 0 is the opcode.

| Payload | Meaning |
|---|---|
| `A1 LL 00 …` | switch active layer to `LL` (1–3) |
| `AA AA 00 …` | commit key mappings to flash |
| `AA A1 00 …` | commit LED/RGB config to flash |

### Key assignment payload

```
byte 0 : key id
byte 1 : (layer << 4) | type      layer 1..3
byte 2 : step count N             number of keystrokes, max 5
byte 3 : step index               0 = priming row, then 1..N
byte 4 : modifier bitmask
byte 5 : HID keycode
```

`type` (low nibble of byte 1). Taken from the `*General_Char_Set` helpers,
each of which ORs its own constant into byte 1:

| Value | Meaning | Source |
|---|---|---|
| `1` | keyboard | `Download_Click` loop branch |
| `2` | **consumer / multimedia** | `MULGeneral_Char_Set` ORs `2` |
| `3` | **mouse** | `MouseGeneral_Char_Set` ORs `3` |
| `8` | LED | `LEDGeneral_Char_Set` ORs `8` |

Modifier bitmask is the standard HID one:
`0x01` LCtrl, `0x02` LShift, `0x04` LAlt, `0x08` LGui, and `<<4` for the right
side. Keycodes are standard **HID Keyboard usage page `0x07`** IDs — confirmed
against the vendor's own tables (`a`=`0x04`, `f4`=`0x3D`, `enter`=`0x28`).

### Key IDs

The firmware's id space covers the whole product family:

| Control | ID |
|---|---|
| `KEY1` … `KEY12` | `1` … `12` |
| Knob 1 — left / press / right | `13` / `14` / `15` |
| Knob 2 — left / press / right | `16` / `17` / `18` |

**This pad populates only `1`, `2`, `3` (the three keys) and `13`, `14`, `15`
(the single knob's turn-left / press / turn-right).** Everything else belongs
to larger models. See [§6](#6-hardware-scope).

### Assignment sequence

Exactly as the vendor `Download_Click` does it:

```
A1 LL 00 00 00 00 00 00          switch to target layer
ID HH NN 00 M0 00 00 00          priming row: step 0, modifier only, keycode 0
ID HH NN 01 M1 K1 00 00          step 1
ID HH NN .. .. .. 00 00          … up to 5 steps
AA AA 00 00 00 00 00 00          commit to flash
```

where `HH = (layer<<4)|type`, `NN` = step count.

Non-keyboard types reuse the header and repack the payload tail:

#### Type 2 — consumer / multimedia

```
byte 2 : HID Consumer Page usage, low byte
byte 3 : usage high byte (always 0 for the supported set)
```

The vendor tool branches on the negotiated report ID; **the report-ID-3 path
this device uses emits standard HID Consumer Page usages**, exactly as spec §4
anticipated:

| Action | Usage |
|---|---|
| Play / Pause | `0xCD` |
| Next track | `0xB5` |
| Previous track | `0xB6` |
| Mute | `0xE2` |
| Volume up | `0xE9` |
| Volume down | `0xEA` |

#### Type 3 — mouse

```
byte 2 : button mask   1 = left, 2 = right, 4 = middle
byte 3 : X delta
byte 4 : Y delta
byte 5 : wheel delta   signed; 0x01 = up, 0xFF = down
byte 6 : modifier bitmask (for Ctrl/Shift/Alt + wheel)
```

#### Type 8 — LED

```
byte 0 : 0xB0        pseudo key id, not a physical key
byte 2 : mode index  0, 1 or 2
```

Committed with `AA A1` rather than `AA AA`. Only a mode index exists in the
protocol — no colour, brightness or speed field was found anywhere in the
vendor binary, so those controls are deliberately not offered in our UI.

## 4. Reading back from the device

`Hid.BeginAsyncRead` registers a `DataReceived` event and the device does send
input reports on MI_01, but the vendor handler
(`FormMain.myhid_DataReceived`) stores the buffer, builds an ASCII string from
it and **immediately discards it** (`pop`). Nothing is ever parsed.

**Consequences for the spec:**

- **There is no firmware-version query.** Spec §7.7 / §9's "firmware version in
  the status bar" cannot be implemented as written — the vendor tool never
  reads one. Recommend showing connection state only, unless a capture reveals
  an undocumented query.
- **Config read-back (spec §7.5) is unproven.** The vendor tool never reads
  config, so if the firmware supports it, it is undocumented. This is a prime
  target for the USB capture.

## 5. How the old app burns CPU (for the README write-up)

Confirmed from IL, matching the process dump in the spec:

- `Timer1_Elapsed` → `AutoCheckUsb()` on every 30 ms tick.
- `AutoCheckUsb` calls either `Hid.OpenDevice` (full SetupAPI enumeration:
  `SetupDiGetClassDevs` + interface walk + `CreateFile` per device) or
  `HidLib.Connect_Device` (`HidDevices.Enumerate()` **twice**, plus a
  `DevicePath` scan over every HID device on the system).
- The same handler writes `stateLabel.Text` and `.BackColor` **directly from
  the timer thread** — no `Invoke`, no `SynchronizingObject`.
- `HidLib.Check_Disconnect` calls `HidDevice.IsConnected`, which re-opens the
  device path on every call.

## 6. Hardware scope

**Resolved with the owner: the pad has 3 keys and 1 knob.**

Spec §2 originally read the vendor UI's `K1`/`K2`/`K3` rows as three knobs. They
are three *knob slots* for the product family; a single knob's three **actions**
(turn left, press, turn right) are the `_Left` / `_Centre` / `_Right` entries
within one row. This pad populates row 1 only.

So the real control set is 6 assignable actions per layer, 18 across all three
layers:

| Control | Key id |
|---|---|
| Key 1 / 2 / 3 | `1` / `2` / `3` |
| Knob turn left / press / turn right | `13` / `14` / `15` |

Supporting evidence from `FormMain.InitializeComponent` — the vendor tool is
also incomplete for the larger models it claims to cover:

| Control | Designer field exists | Click handler wired |
|---|---|---|
| `KEY1`–`KEY12` | yes | **yes** |
| `KEY13`–`KEY16` | yes | **no — dead control** |
| `K1_*`, `K2_*` | yes | **yes** |
| **`K3_Left/Centre/Right`** | yes | **no — dead control** |

`K3_*` and `KEY13`–`KEY16` are drawn but wired to nothing, and no code path
anywhere in the assembly assigns a key id above **18**. Anyone who owns a pad
with a third knob simply cannot configure it with the vendor tool.

## Open questions

1. **USB capture (spec §4b)** — waived by the owner. The IL is unambiguous and
   the transport is hardware-verified, so the residual risk is confined to the
   payload *values* for mouse/consumer/LED, which we verify empirically instead
   by writing a mapping and observing what the pad sends.
2. **Config read-back** — unproven, see §4. The vendor tool never reads config,
   so if the firmware supports it, it is undocumented. Profiles are therefore
   the source of truth on the PC side.
3. **No firmware version** — see §4. Spec §7.7/§9's "firmware version in the
   status bar" is dropped; connection state is shown instead.

## Verification status

| Fact | Source | Hardware-verified |
|---|---|---|
| VID/PID `1189:8890` | IL + live enumeration | ✅ |
| Config on MI_01 / `0xFF00` | IL + live enumeration | ✅ |
| Not VIA/QMK | live enumeration | ✅ |
| 65-byte frame, report ID `0x03` | IL + live write probe | ✅ |
| Layer / commit opcodes | IL only | ⏳ pending live write test |
| Key-assignment layout | IL only | ⏳ pending live write test |
| Consumer usages are standard HID | IL (report-ID-3 path) | ⏳ pending live write test |
| Mouse / LED payloads | IL only | ⏳ pending live write test |
