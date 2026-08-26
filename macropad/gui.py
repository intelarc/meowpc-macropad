"""MEOWPC — the configurator UI.

Engineering rules from the spec, all enforced here:

* idle CPU is effectively zero: no timers, no polling loops. The only periodic
  callback is a 100 ms drain of a thread-safe queue, which does nothing when the
  queue is empty;
* device presence is event-driven (``WM_DEVICECHANGE``), never enumerated on a
  timer;
* all device I/O runs on a worker thread and marshals back through
  ``Tk.after``; no widget is touched from a background thread;
* flash is written only on an explicit button press, batched into one commit,
  with a visible dirty indicator.
"""

from __future__ import annotations

import queue
import threading
import tkinter as tk
from copy import deepcopy
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk

from . import perf, theme as T
from .actions import (
    CATALOG, CONSUMER, ConsumerAction, KeyboardAction, KNOB_PRESETS, LedAction,
    MODIFIERS, MouseAction, Step, parse_keyboard, search,
)
from .controller import Controller
from .model import KEYS, KNOB, LAYERS, LED_MODES, Control, layer_label
from .profiles import Profile
from .transport import HidTransport, TransportError, is_present
from .winhooks import DeviceWatcher, ForegroundWatcher

APP_NAME = "MEOWPC"

#: how often we look at the cross-thread event queue
DRAIN_INTERVAL_MS = 250
CONFIG_DIR = Path.home() / ".meowpc"


# ---------------------------------------------------------------------------
# Tk keysym -> HID usage, for the "record a shortcut" flow
# ---------------------------------------------------------------------------
KEYSYM_TO_HID = {
    "Return": 0x28, "Escape": 0x29, "BackSpace": 0x2A, "Tab": 0x2B,
    "space": 0x2C, "minus": 0x2D, "equal": 0x2E, "bracketleft": 0x2F,
    "bracketright": 0x30, "backslash": 0x31, "semicolon": 0x33,
    "apostrophe": 0x34, "grave": 0x35, "comma": 0x36, "period": 0x37,
    "slash": 0x38, "Caps_Lock": 0x39, "Print": 0x46, "Scroll_Lock": 0x47,
    "Pause": 0x48, "Insert": 0x49, "Home": 0x4A, "Prior": 0x4B,
    "Delete": 0x4C, "End": 0x4D, "Next": 0x4E, "Right": 0x4F, "Left": 0x50,
    "Down": 0x51, "Up": 0x52, "Num_Lock": 0x53, "Menu": 0x65,
}
for _i in range(1, 13):
    KEYSYM_TO_HID[f"F{_i}"] = 0x39 + _i
for _c in "abcdefghijklmnopqrstuvwxyz":
    KEYSYM_TO_HID[_c] = 0x04 + ord(_c) - ord("a")
for _i, _c in enumerate("1234567890"):
    KEYSYM_TO_HID[_c] = 0x1E + _i

MODIFIER_KEYSYMS = {
    "Control_L", "Control_R", "Shift_L", "Shift_R", "Alt_L", "Alt_R",
    "Super_L", "Super_R", "Win_L", "Win_R",
}


def state_to_modifiers(state: int) -> int:
    """Translate a Tk event.state bitmask into HID modifier bits."""
    mod = 0
    if state & 0x0001:
        mod |= MODIFIERS["shift"]
    if state & 0x0004:
        mod |= MODIFIERS["ctrl"]
    if state & 0x20000 or state & 0x0008:
        mod |= MODIFIERS["alt"]
    return mod


def family_of(action) -> str:
    if isinstance(action, KeyboardAction):
        return "keyboard"
    if isinstance(action, ConsumerAction):
        return "consumer"
    if isinstance(action, MouseAction):
        return "mouse"
    return "led"


# ---------------------------------------------------------------------------
# Control tile
# ---------------------------------------------------------------------------
class ControlTile(ctk.CTkFrame):
    """One assignable control: a key or one of the knob's three actions."""

    def __init__(self, master, control: Control, on_click, **kw):
        super().__init__(master, corner_radius=T.RADIUS, fg_color=T.SURFACE,
                         border_width=2, border_color=T.STROKE, **kw)
        self.control = control
        self._on_click = on_click
        self._selected = False

        self.glyph = ctk.CTkLabel(self, text=self._glyph(), font=(T.FONT_FAMILY, 22),
                                  text_color=T.TEXT_FAINT)
        self.glyph.pack(pady=(14, 0))
        self.name = ctk.CTkLabel(self, text=control.label, font=T.SMALL,
                                 text_color=T.TEXT_DIM)
        self.name.pack(pady=(2, 0))
        self.value = ctk.CTkLabel(self, text="unassigned", font=T.HEADING,
                                  text_color=T.TEXT_FAINT, wraplength=150)
        self.value.pack(pady=(6, 16), padx=10)

        for w in (self, self.glyph, self.name, self.value):
            w.bind("<Button-1>", lambda _e: self._on_click(self.control))
            w.bind("<Enter>", self._hover_on)
            w.bind("<Leave>", self._hover_off)
            try:
                w.configure(cursor="hand2")
            except Exception:
                pass

    def _glyph(self) -> str:
        return {
            Control.KNOB_LEFT: "↺",
            Control.KNOB_RIGHT: "↻",
            Control.KNOB_PRESS: "◉",
        }.get(self.control, "⬜")

    def _hover_on(self, _e=None):
        if not self._selected:
            self.configure(fg_color=T.SURFACE_2)

    def _hover_off(self, _e=None):
        if not self._selected:
            self.configure(fg_color=T.SURFACE)

    def set_selected(self, on: bool):
        self._selected = on
        self.configure(border_color=T.ACCENT if on else T.STROKE,
                       fg_color=T.SURFACE_2 if on else T.SURFACE)

    def set_action(self, action):
        if action is None:
            self.value.configure(text="unassigned", text_color=T.TEXT_FAINT)
            self.glyph.configure(text_color=T.TEXT_FAINT)
        else:
            tint = T.FAMILY_TINT[family_of(action)]
            self.value.configure(text=action.describe(), text_color=T.TEXT)
            self.glyph.configure(text_color=tint)


# ---------------------------------------------------------------------------
# Main window
# ---------------------------------------------------------------------------
class MeowPC(ctk.CTk):
    def __init__(self):
        perf.tune()          # must run before any CTk widget exists
        super().__init__()
        ctk.set_appearance_mode("dark")

        self.title(f"{APP_NAME} — macropad configurator")
        self.geometry("1060x720")
        self.minsize(960, 660)
        self.configure(fg_color=T.BG)

        # state
        self.profile = Profile(name="Default")
        self.profile_path: Path | None = None
        self.layer = 0
        self.selected: Control | None = Control.KEY1
        self.led_mode = 0
        self.dirty = False
        self.recording = False
        self._undo: list[dict] = []
        self._redo: list[dict] = []

        self._events: queue.Queue = queue.Queue()
        self._io_lock = threading.Lock()
        self._connected = False

        self._build()
        self._load_autosave()
        self.refresh_all()

        # event-driven device presence (spec 6.2) -- no polling
        self.watcher = DeviceWatcher(lambda arrived: self._events.put(("device", arrived)))
        if not self.watcher.start():
            self._events.put(("status", "Device notifications unavailable - use Refresh"))
        self._events.put(("device", None))

        self.fg_watcher: ForegroundWatcher | None = None
        self.autoswitch = False

        # the ONLY periodic callback we own: drains a queue, no-ops when empty
        self.after(DRAIN_INTERVAL_MS, self._drain)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.bind("<Control-z>", lambda _e: self.undo())
        self.bind("<Control-y>", lambda _e: self.redo())
        self.bind("<Control-s>", lambda _e: self.save_profile())

    # -- layout ----------------------------------------------------------
    def _build(self):
        self._build_header()

        body = ctk.CTkFrame(self, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=16, pady=(0, 8))
        body.grid_columnconfigure(0, weight=3, uniform="b")
        body.grid_columnconfigure(1, weight=2, uniform="b")
        body.grid_rowconfigure(0, weight=1)

        self._build_pad(body)
        self._build_inspector(body)
        self._build_footer()

    def _build_header(self):
        head = ctk.CTkFrame(self, fg_color="transparent", height=64)
        head.pack(fill="x", padx=16, pady=(12, 8))

        left = ctk.CTkFrame(head, fg_color="transparent")
        left.pack(side="left")
        ctk.CTkLabel(left, text="\U0001F431", font=(T.FONT_FAMILY, 26)).pack(side="left", padx=(0, 8))
        title = ctk.CTkFrame(left, fg_color="transparent")
        title.pack(side="left")
        ctk.CTkLabel(title, text=APP_NAME, font=T.TITLE, text_color=T.ACCENT).pack(anchor="w")
        ctk.CTkLabel(title, text="3 keys + 1 knob · 3 layers", font=T.TINY,
                     text_color=T.TEXT_FAINT).pack(anchor="w")

        right = ctk.CTkFrame(head, fg_color="transparent")
        right.pack(side="right")
        self.status_dot = ctk.CTkLabel(right, text="●", font=(T.FONT_FAMILY, 16),
                                       text_color=T.RED)
        self.status_dot.pack(side="left", padx=(0, 6))
        self.status_text = ctk.CTkLabel(right, text="Looking for pad…", font=T.BODY,
                                        text_color=T.TEXT_DIM)
        self.status_text.pack(side="left", padx=(0, 12))
        ctk.CTkButton(right, text="Refresh", width=76, height=30, font=T.SMALL,
                      fg_color=T.SURFACE_2, hover_color=T.STROKE, text_color=T.TEXT_DIM,
                      corner_radius=8, command=lambda: self._events.put(("device", None))
                      ).pack(side="left")

    def _build_pad(self, parent):
        wrap = ctk.CTkFrame(parent, fg_color=T.SURFACE, corner_radius=T.RADIUS,
                            border_width=1, border_color=T.STROKE)
        wrap.grid(row=0, column=0, sticky="nsew", padx=(0, 8))

        bar = ctk.CTkFrame(wrap, fg_color="transparent")
        bar.pack(fill="x", padx=16, pady=(14, 4))
        ctk.CTkLabel(bar, text="Layer", font=T.SMALL, text_color=T.TEXT_DIM).pack(side="left", padx=(0, 8))
        self.layer_tabs = ctk.CTkSegmentedButton(
            bar, values=[layer_label(n) for n in LAYERS], font=T.SMALL,
            selected_color=T.ACCENT, selected_hover_color=T.ACCENT_HI,
            unselected_color=T.SURFACE_2, unselected_hover_color=T.STROKE,
            text_color=T.BG, command=self._on_layer_tab)
        self.layer_tabs.set(layer_label(0))
        self.layer_tabs.pack(side="left")
        ctk.CTkButton(bar, text="Copy layer…", width=90, height=28, font=T.TINY,
                      fg_color="transparent", hover_color=T.SURFACE_2,
                      text_color=T.TEXT_FAINT, command=self.copy_layer).pack(side="right")

        ctk.CTkLabel(wrap, text="KEYS", font=T.TINY, text_color=T.TEXT_FAINT
                     ).pack(anchor="w", padx=18, pady=(10, 4))
        keys = ctk.CTkFrame(wrap, fg_color="transparent")
        keys.pack(fill="x", padx=14)
        self.tiles: dict[Control, ControlTile] = {}
        for i, c in enumerate(KEYS):
            keys.grid_columnconfigure(i, weight=1, uniform="k")
            t = ControlTile(keys, c, self.select_control)
            t.grid(row=0, column=i, sticky="nsew", padx=4, pady=4)
            self.tiles[c] = t

        ctk.CTkLabel(wrap, text="KNOB", font=T.TINY, text_color=T.TEXT_FAINT
                     ).pack(anchor="w", padx=18, pady=(14, 4))
        knob = ctk.CTkFrame(wrap, fg_color="transparent")
        knob.pack(fill="x", padx=14)
        for i, c in enumerate(KNOB):
            knob.grid_columnconfigure(i, weight=1, uniform="n")
            t = ControlTile(knob, c, self.select_control)
            t.grid(row=0, column=i, sticky="nsew", padx=4, pady=4)
            self.tiles[c] = t

        presets = ctk.CTkFrame(wrap, fg_color="transparent")
        presets.pack(fill="x", padx=18, pady=(12, 6))
        ctk.CTkLabel(presets, text="Knob preset", font=T.TINY,
                     text_color=T.TEXT_FAINT).pack(side="left", padx=(0, 8))
        for name in KNOB_PRESETS:
            ctk.CTkButton(presets, text=name, width=64, height=26, font=T.TINY,
                          fg_color=T.SURFACE_2, hover_color=T.ACCENT_DIM,
                          text_color=T.TEXT_DIM, corner_radius=8,
                          command=lambda n=name: self.apply_knob_preset(n)
                          ).pack(side="left", padx=3)

        led = ctk.CTkFrame(wrap, fg_color="transparent")
        led.pack(fill="x", padx=18, pady=(4, 16))
        ctk.CTkLabel(led, text="Backlight", font=T.TINY,
                     text_color=T.TEXT_FAINT).pack(side="left", padx=(0, 8))
        self.led_tabs = ctk.CTkSegmentedButton(
            led, values=[m.name for m in LED_MODES], font=T.TINY,
            selected_color=T.PINK, selected_hover_color=T.ACCENT_HI,
            unselected_color=T.SURFACE_2, unselected_hover_color=T.STROKE,
            text_color=T.BG, command=self._on_led_mode)
        self.led_tabs.set(LED_MODES[0].name)
        self.led_tabs.pack(side="left")
        ctk.CTkLabel(led, text="mode only — this firmware has no colour control",
                     font=T.TINY, text_color=T.TEXT_FAINT).pack(side="left", padx=10)

    def _build_inspector(self, parent):
        wrap = ctk.CTkFrame(parent, fg_color=T.SURFACE, corner_radius=T.RADIUS,
                            border_width=1, border_color=T.STROKE)
        wrap.grid(row=0, column=1, sticky="nsew")

        self.insp_title = ctk.CTkLabel(wrap, text="Key 1", font=T.TITLE,
                                       text_color=T.TEXT)
        self.insp_title.pack(anchor="w", padx=18, pady=(16, 0))
        self.insp_sub = ctk.CTkLabel(wrap, text="unassigned", font=T.SMALL,
                                     text_color=T.TEXT_DIM)
        self.insp_sub.pack(anchor="w", padx=18, pady=(2, 10))

        row = ctk.CTkFrame(wrap, fg_color="transparent")
        row.pack(fill="x", padx=14, pady=(0, 8))
        self.record_btn = ctk.CTkButton(
            row, text="⏺  Record shortcut", height=38, font=T.HEADING,
            fg_color=T.ACCENT, hover_color=T.ACCENT_HI, text_color=T.BG,
            corner_radius=10, command=self.toggle_record)
        self.record_btn.pack(side="left", fill="x", expand=True, padx=4)
        ctk.CTkButton(row, text="Clear", width=64, height=38, font=T.SMALL,
                      fg_color=T.SURFACE_2, hover_color=T.RED, text_color=T.TEXT_DIM,
                      corner_radius=10, command=self.clear_control).pack(side="left", padx=4)

        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", lambda *_: self.refresh_catalog())
        entry = ctk.CTkEntry(wrap, textvariable=self.search_var,
                             placeholder_text="Search actions…  (try 'vol')",
                             height=34, font=T.BODY, corner_radius=10,
                             fg_color=T.BG, border_color=T.STROKE, text_color=T.TEXT,
                             placeholder_text_color=T.TEXT_FAINT)
        entry.pack(fill="x", padx=18, pady=(4, 8))

        self.catalog = ctk.CTkScrollableFrame(wrap, fg_color=T.BG, corner_radius=10)
        self.catalog.pack(fill="both", expand=True, padx=14, pady=(0, 14))

    def _build_footer(self):
        foot = ctk.CTkFrame(self, fg_color="transparent", height=56)
        foot.pack(fill="x", padx=16, pady=(0, 12))

        for text, cmd in (("Open…", self.open_profile), ("Save", self.save_profile),
                          ("Save as…", self.save_profile_as)):
            ctk.CTkButton(foot, text=text, width=74, height=34, font=T.SMALL,
                          fg_color=T.SURFACE, hover_color=T.SURFACE_2,
                          text_color=T.TEXT_DIM, corner_radius=9,
                          command=cmd).pack(side="left", padx=(0, 6))

        self.autoswitch_sw = ctk.CTkSwitch(
            foot, text="Auto-switch by app", font=T.SMALL, text_color=T.TEXT_DIM,
            progress_color=T.ACCENT, button_color=T.TEXT, width=44,
            command=self.toggle_autoswitch)
        self.autoswitch_sw.pack(side="left", padx=14)

        self.write_btn = ctk.CTkButton(
            foot, text="Write to pad", width=150, height=38, font=T.HEADING,
            fg_color=T.ACCENT, hover_color=T.ACCENT_HI, text_color=T.BG,
            corner_radius=10, command=self.write_to_device)
        self.write_btn.pack(side="right")

        self.dirty_label = ctk.CTkLabel(foot, text="", font=T.SMALL,
                                        text_color=T.AMBER)
        self.dirty_label.pack(side="right", padx=12)

    # -- selection / refresh ---------------------------------------------
    def select_control(self, control: Control):
        self.selected = control
        if self.recording:
            self.toggle_record()
        self.refresh_tiles()
        self.refresh_inspector()

    def _on_layer_tab(self, value: str):
        for n in LAYERS:
            if layer_label(n) == value:
                self.layer = n
                break
        self.refresh_all()

    def _on_led_mode(self, value: str):
        for m in LED_MODES:
            if m.name == value:
                if self.led_mode != m.index:
                    self.push_undo()
                    self.led_mode = m.index
                    self.mark_dirty()
                break

    def refresh_all(self):
        self.refresh_tiles()
        self.refresh_inspector()
        self.refresh_catalog()

    def refresh_tiles(self):
        for control, tile in self.tiles.items():
            tile.set_action(self.profile.get(self.layer, control))
            tile.set_selected(control is self.selected)

    def refresh_inspector(self):
        if self.selected is None:
            return
        self.insp_title.configure(text=self.selected.label)
        action = self.profile.get(self.layer, self.selected)
        self.insp_sub.configure(
            text=action.describe() if action else "unassigned",
            text_color=T.TEXT if action else T.TEXT_DIM)

    def refresh_catalog(self):
        for child in self.catalog.winfo_children():
            child.destroy()
        entries = search(self.search_var.get())
        current = None
        for e in entries:
            if e.category != current:
                current = e.category
                ctk.CTkLabel(self.catalog, text=e.category.upper(), font=T.TINY,
                             text_color=T.TEXT_FAINT).pack(anchor="w", padx=8, pady=(8, 2))
            ctk.CTkButton(
                self.catalog, text=e.name, anchor="w", height=28, font=T.SMALL,
                fg_color="transparent", hover_color=T.SURFACE_2,
                text_color=T.TEXT_DIM, corner_radius=7,
                command=lambda a=e.action: self.assign(a)).pack(fill="x", padx=6, pady=1)
        if not entries:
            ctk.CTkLabel(self.catalog, text="no matches", font=T.SMALL,
                         text_color=T.TEXT_FAINT).pack(pady=20)

    # -- editing ---------------------------------------------------------
    def snapshot(self) -> dict:
        return {"assignments": deepcopy(self.profile.assignments),
                "led": self.led_mode}

    def push_undo(self):
        self._undo.append(self.snapshot())
        del self._undo[:-50]
        self._redo.clear()

    def _restore(self, snap: dict):
        self.profile.assignments = deepcopy(snap["assignments"])
        self.led_mode = snap["led"]
        self.led_tabs.set(LED_MODES[self.led_mode].name)
        self.refresh_all()
        self.mark_dirty()

    def undo(self):
        if self._undo:
            self._redo.append(self.snapshot())
            self._restore(self._undo.pop())

    def redo(self):
        if self._redo:
            self._undo.append(self.snapshot())
            self._restore(self._redo.pop())

    def assign(self, action):
        if self.selected is None:
            return
        self.push_undo()
        self.profile.set(self.layer, self.selected, action)
        self.mark_dirty()
        self.refresh_tiles()
        self.refresh_inspector()

    def clear_control(self):
        if self.selected is None:
            return
        self.push_undo()
        self.profile.set(self.layer, self.selected, None)
        self.mark_dirty()
        self.refresh_tiles()
        self.refresh_inspector()

    def apply_knob_preset(self, name: str):
        left, press, right = KNOB_PRESETS[name]
        self.push_undo()
        self.profile.set(self.layer, Control.KNOB_LEFT, left)
        self.profile.set(self.layer, Control.KNOB_PRESS, press)
        self.profile.set(self.layer, Control.KNOB_RIGHT, right)
        self.mark_dirty()
        self.refresh_tiles()
        self.refresh_inspector()

    def copy_layer(self):
        others = [layer_label(n) for n in LAYERS if n != self.layer]
        dlg = ctk.CTkInputDialog(
            text=f"Copy {layer_label(self.layer)} onto which layer?\n"
                 f"Type one of: {', '.join(others)}",
            title="Copy layer")
        answer = (dlg.get_input() or "").strip()
        for n in LAYERS:
            if n != self.layer and layer_label(n).lower() == answer.lower():
                self.push_undo()
                self.profile.copy_layer(self.layer, n)
                self.mark_dirty()
                self.set_status(f"Copied onto {layer_label(n)}", T.GREEN)
                return
        if answer:
            self.set_status("No layer by that name", T.RED)

    # -- recording -------------------------------------------------------
    def toggle_record(self):
        self.recording = not self.recording
        if self.recording:
            self.record_btn.configure(text="⏹  Press keys…  (Esc cancels)",
                                      fg_color=T.RED)
            self.bind_all("<KeyPress>", self._on_record_key)
            self.focus_force()
        else:
            self.record_btn.configure(text="⏺  Record shortcut", fg_color=T.ACCENT)
            self.unbind_all("<KeyPress>")

    def _on_record_key(self, event):
        if not self.recording:
            return
        if event.keysym == "Escape":
            self.toggle_record()
            self.set_status("Recording cancelled", T.TEXT_DIM)
            return "break"
        if event.keysym in MODIFIER_KEYSYMS:
            return "break"   # wait for a real key
        code = KEYSYM_TO_HID.get(event.keysym) or KEYSYM_TO_HID.get(event.keysym.lower())
        if code is None:
            ch = (event.char or "").lower()
            code = KEYSYM_TO_HID.get(ch)
        if code is None:
            self.set_status(f"Can't map {event.keysym}", T.RED)
            return "break"
        mod = state_to_modifiers(event.state)
        self.assign(KeyboardAction((Step(mod, code),)))
        self.toggle_record()
        self.set_status("Recorded", T.GREEN)
        return "break"

    # -- profiles --------------------------------------------------------
    def mark_dirty(self, on: bool = True):
        self.dirty = on
        self.dirty_label.configure(text="● unsaved changes" if on else "")
        self.write_btn.configure(text="Write to pad" + (" •" if on else ""))

    def open_profile(self):
        path = filedialog.askopenfilename(filetypes=[("MEOWPC profile", "*.json")])
        if not path:
            return
        try:
            self.profile = Profile.load(path)
        except Exception as exc:
            messagebox.showerror(APP_NAME, f"Could not open that profile.\n\n{exc}")
            return
        self.profile_path = Path(path)
        self._undo.clear()
        self._redo.clear()
        self.mark_dirty(False)
        self.refresh_all()
        self.set_status(f"Opened {Path(path).name}", T.GREEN)

    def save_profile(self):
        if self.profile_path is None:
            return self.save_profile_as()
        self.profile.save(self.profile_path)
        self.mark_dirty(False)
        self.set_status(f"Saved {self.profile_path.name}", T.GREEN)

    def save_profile_as(self):
        path = filedialog.asksaveasfilename(defaultextension=".json",
                                            filetypes=[("MEOWPC profile", "*.json")])
        if not path:
            return
        self.profile_path = Path(path)
        self.save_profile()

    def _autosave_path(self) -> Path:
        return CONFIG_DIR / "autosave.json"

    def _load_autosave(self):
        p = self._autosave_path()
        if p.exists():
            try:
                self.profile = Profile.load(p)
            except Exception:
                pass

    def _save_autosave(self):
        try:
            CONFIG_DIR.mkdir(parents=True, exist_ok=True)
            self.profile.save(self._autosave_path())
        except Exception:
            pass

    # -- device ----------------------------------------------------------
    def set_status(self, text: str, colour: str = T.TEXT_DIM):
        self.status_text.configure(text=text, text_color=colour)

    def _drain(self):
        """The only periodic callback. Does nothing when the queue is empty."""
        try:
            while True:
                kind, payload = self._events.get_nowait()
                if kind == "device":
                    self._update_presence()
                elif kind == "status":
                    self.set_status(str(payload), T.TEXT_DIM)
                elif kind == "written":
                    self._on_write_done(payload)
                elif kind == "app":
                    self._on_app_switch(payload)
        except queue.Empty:
            pass
        self.after(DRAIN_INTERVAL_MS, self._drain)

    def _update_presence(self):
        present = is_present()
        self._connected = present
        if present:
            self.status_dot.configure(text_color=T.GREEN)
            self.set_status("Pad connected", T.GREEN)
            self.write_btn.configure(state="normal")
        else:
            self.status_dot.configure(text_color=T.RED)
            self.set_status("Pad not found", T.RED)
            self.write_btn.configure(state="disabled")

    def write_to_device(self):
        """Explicit, user-initiated flash write (spec 6.9)."""
        if not self._io_lock.acquire(blocking=False):
            return                       # no reentrancy (spec 6.5)
        self.write_btn.configure(state="disabled", text="Writing…")
        profile = deepcopy(self.profile)
        led_mode = self.led_mode
        layer = self.layer

        def work():
            transport = HidTransport()
            try:
                transport.open()
                ctrl = Controller(transport)
                result = ctrl.write_assignments(profile, led_mode=led_mode)
                ctrl.switch_layer(layer)      # leave the pad on the layer shown
                self._events.put(("written", (True, result.assignments)))
            except TransportError as exc:
                self._events.put(("written", (False, str(exc))))
            except Exception as exc:                       # never crash the UI
                self._events.put(("written", (False, f"Unexpected error: {exc}")))
            finally:
                try:
                    transport.close()
                finally:
                    self._io_lock.release()

        threading.Thread(target=work, daemon=True, name="meowpc-write").start()

    def _on_write_done(self, payload):
        ok, info = payload
        self.write_btn.configure(state="normal")
        self.mark_dirty(not ok)
        if ok:
            self.set_status(f"Wrote {info} assignment(s) to the pad", T.GREEN)
            self._save_autosave()
        else:
            self.set_status("Write failed", T.RED)
            messagebox.showerror(APP_NAME, str(info))

    # -- per-app switching -----------------------------------------------
    def toggle_autoswitch(self):
        self.autoswitch = bool(self.autoswitch_sw.get())
        if self.autoswitch and self.fg_watcher is None:
            self.fg_watcher = ForegroundWatcher(
                lambda proc, title: self._events.put(("app", (proc, title))))
            if not self.fg_watcher.start():
                self.set_status("Could not hook foreground changes", T.RED)
                self.fg_watcher = None
                self.autoswitch_sw.deselect()
                self.autoswitch = False
                return
        self.set_status("Auto-switch " + ("on" if self.autoswitch else "off"),
                        T.TEXT_DIM)

    def _on_app_switch(self, payload):
        if not self.autoswitch:
            return
        proc, _title = payload
        rules = getattr(self.profile, "app_rules", {}) or {}
        target = rules.get((proc or "").lower())
        if target is None or target == self.layer:
            return
        self.layer = target
        self.layer_tabs.set(layer_label(target))
        self.refresh_all()

    # -- shutdown --------------------------------------------------------
    def _on_close(self):
        self._save_autosave()
        try:
            self.watcher.stop()
            if self.fg_watcher:
                self.fg_watcher.stop()
        except Exception:
            pass
        self.destroy()


def main() -> int:
    MeowPC().mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
