"""Event-driven Windows hooks. No polling anywhere in this file.

Two watchers, each running its own hidden-window message pump on a daemon
thread:

* :class:`DeviceWatcher` — ``WM_DEVICECHANGE`` via ``RegisterDeviceNotification``,
  so device arrival/removal is pushed to us (spec §6.2). The vendor tool
  re-enumerated every 30 ms instead; that is the bug this replaces.
* :class:`ForegroundWatcher` — ``SetWinEventHook(EVENT_SYSTEM_FOREGROUND)`` for
  per-application profiles (spec §7.6), explicitly *not* a
  ``GetForegroundWindow`` timer.

Callbacks fire on the watcher thread. Callers must marshal to the UI thread
themselves; the GUI does this with a queue drained by ``Tk.after``.

Every entry point degrades gracefully: if a hook cannot be registered the
watcher simply never fires, and the UI keeps its manual Refresh.
"""

from __future__ import annotations

import ctypes
import threading
from ctypes import wintypes
from typing import Callable

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

WM_DEVICECHANGE = 0x0219
WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
DBT_DEVICEARRIVAL = 0x8000
DBT_DEVICEREMOVECOMPLETE = 0x8004
DBT_DEVTYP_DEVICEINTERFACE = 0x00000005
DEVICE_NOTIFY_WINDOW_HANDLE = 0x00000000

EVENT_SYSTEM_FOREGROUND = 0x0003
WINEVENT_OUTOFCONTEXT = 0x0000
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

# On 64-bit Windows WPARAM/LPARAM/LRESULT are pointer-sized. ctypes.wintypes
# does not always get this right, so pin them explicitly or DefWindowProcW
# raises OverflowError on real messages.
WPARAM = ctypes.c_size_t
LPARAM = ctypes.c_ssize_t
LRESULT = ctypes.c_ssize_t

WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT,
                             WPARAM, LPARAM)
WINEVENTPROC = ctypes.WINFUNCTYPE(
    None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND,
    wintypes.LONG, wintypes.LONG, wintypes.DWORD, wintypes.DWORD)

user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, WPARAM, LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, WPARAM, LPARAM]
user32.PostMessageW.restype = wintypes.BOOL


class GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]


class DEV_BROADCAST_DEVICEINTERFACE(ctypes.Structure):
    _fields_ = [("dbcc_size", wintypes.DWORD),
                ("dbcc_devicetype", wintypes.DWORD),
                ("dbcc_reserved", wintypes.DWORD),
                ("dbcc_classguid", GUID),
                ("dbcc_name", ctypes.c_wchar * 256)]


class WNDCLASS(ctypes.Structure):
    _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR)]


#: GUID_DEVINTERFACE_HID
HID_GUID = GUID(0x4D1E55B2, 0xF16F, 0x11CF,
                (ctypes.c_ubyte * 8)(0x88, 0xCB, 0x00, 0x11, 0x11, 0x00, 0x00, 0x30))


class _MessagePumpThread:
    """Shared plumbing: a daemon thread owning a hidden window + message loop."""

    def __init__(self, class_name: str):
        self._class_name = f"{class_name}_{id(self):x}"
        self._thread: threading.Thread | None = None
        self._hwnd = None
        self._ready = threading.Event()
        self._wndproc_ref = None
        self.error: str | None = None

    # -- subclass hooks --------------------------------------------------
    def _on_message(self, hwnd, msg, wparam, lparam) -> None:
        """Called for every window message."""

    def _after_window_created(self, hwnd) -> None:
        """Register whatever hook needs the hwnd."""

    def _before_window_destroyed(self, hwnd) -> None:
        """Unregister."""

    # -- lifecycle -------------------------------------------------------
    def start(self) -> bool:
        if self._thread is not None:
            return True
        self._thread = threading.Thread(target=self._run, daemon=True,
                                        name=self._class_name)
        self._thread.start()
        self._ready.wait(timeout=3.0)
        return self.error is None

    def _run(self) -> None:
        try:
            def wndproc(hwnd, msg, wparam, lparam):
                try:
                    self._on_message(hwnd, msg, wparam, lparam)
                except Exception:
                    pass
                if msg == WM_DESTROY:
                    user32.PostQuitMessage(0)
                    return 0
                return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

            self._wndproc_ref = WNDPROC(wndproc)  # must outlive the window

            wc = WNDCLASS()
            wc.lpfnWndProc = self._wndproc_ref
            wc.hInstance = kernel32.GetModuleHandleW(None)
            wc.lpszClassName = self._class_name
            if not user32.RegisterClassW(ctypes.byref(wc)):
                raise ctypes.WinError(ctypes.get_last_error())

            user32.CreateWindowExW.restype = wintypes.HWND
            hwnd = user32.CreateWindowExW(
                0, self._class_name, self._class_name, 0, 0, 0, 0, 0,
                None, None, wc.hInstance, None)
            if not hwnd:
                raise ctypes.WinError(ctypes.get_last_error())
            self._hwnd = hwnd
            self._after_window_created(hwnd)
        except Exception as exc:                      # pragma: no cover
            self.error = str(exc)
            self._ready.set()
            return

        self._ready.set()

        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

        try:
            self._before_window_destroyed(self._hwnd)
        except Exception:
            pass

    def stop(self) -> None:
        if self._hwnd:
            user32.PostMessageW(self._hwnd, WM_CLOSE, 0, 0)
            user32.PostMessageW(self._hwnd, WM_DESTROY, 0, 0)
            self._hwnd = None


class DeviceWatcher(_MessagePumpThread):
    """Calls ``on_change(arrived: bool)`` when any HID device comes or goes."""

    def __init__(self, on_change: Callable[[bool], None]):
        super().__init__("MacroPadDeviceWatcher")
        self._on_change = on_change
        self._notify = None

    def _after_window_created(self, hwnd) -> None:
        filt = DEV_BROADCAST_DEVICEINTERFACE()
        filt.dbcc_size = ctypes.sizeof(DEV_BROADCAST_DEVICEINTERFACE)
        filt.dbcc_devicetype = DBT_DEVTYP_DEVICEINTERFACE
        filt.dbcc_classguid = HID_GUID
        user32.RegisterDeviceNotificationW.restype = wintypes.HANDLE
        self._notify = user32.RegisterDeviceNotificationW(
            hwnd, ctypes.byref(filt), DEVICE_NOTIFY_WINDOW_HANDLE)
        if not self._notify:
            raise ctypes.WinError(ctypes.get_last_error())

    def _before_window_destroyed(self, hwnd) -> None:
        if self._notify:
            user32.UnregisterDeviceNotification(self._notify)
            self._notify = None

    def _on_message(self, hwnd, msg, wparam, lparam) -> None:
        if msg != WM_DEVICECHANGE:
            return
        if wparam == DBT_DEVICEARRIVAL:
            self._on_change(True)
        elif wparam == DBT_DEVICEREMOVECOMPLETE:
            self._on_change(False)


def foreground_process_name() -> str | None:
    """Executable name of the current foreground window's process."""
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return None
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return None
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
    if not handle:
        return None
    try:
        size = wintypes.DWORD(260)
        buf = ctypes.create_unicode_buffer(size.value)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return buf.value.rsplit("\\", 1)[-1]
    finally:
        kernel32.CloseHandle(handle)
    return None


def foreground_window_title() -> str:
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return ""
    length = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value


class ForegroundWatcher(_MessagePumpThread):
    """
    Calls ``on_switch(process_name, window_title)`` when the foreground app
    changes. Uses SetWinEventHook, never a timer (spec §7.6).
    """

    def __init__(self, on_switch: Callable[[str | None, str], None]):
        super().__init__("MacroPadForegroundWatcher")
        self._on_switch = on_switch
        self._hook = None
        self._proc_ref = None

    def _after_window_created(self, hwnd) -> None:
        def handler(hook, event, hwnd_, id_obj, id_child, thread, time_):
            try:
                self._on_switch(foreground_process_name(), foreground_window_title())
            except Exception:
                pass

        self._proc_ref = WINEVENTPROC(handler)   # must outlive the hook
        user32.SetWinEventHook.restype = wintypes.HANDLE
        self._hook = user32.SetWinEventHook(
            EVENT_SYSTEM_FOREGROUND, EVENT_SYSTEM_FOREGROUND, None,
            self._proc_ref, 0, 0, WINEVENT_OUTOFCONTEXT)
        if not self._hook:
            raise ctypes.WinError(ctypes.get_last_error())

    def _before_window_destroyed(self, hwnd) -> None:
        if self._hook:
            user32.UnhookWinEvent(self._hook)
            self._hook = None
