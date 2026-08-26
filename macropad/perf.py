"""Tame third-party polling so the app can actually idle.

The spec's first acceptance criterion is effectively-zero idle CPU. Our own
code has no polling at all, but CustomTkinter ships a DPI-scaling watchdog
that calls ``check_dpi_scaling`` every 100 ms, which walks every open window
and issues a Win32 call each tick. On an otherwise idle app that loop *is*
the CPU usage.

DPI changes when you drag a window to a different monitor - a rare, and
self-correcting, event. Ten times a second is far more often than that
deserves. We slow the interval down; the behaviour is unchanged, it just
notices a scaling change a beat later.

Call :func:`tune` once before creating any CustomTkinter widget.
"""

from __future__ import annotations

#: how often CustomTkinter may poll for DPI changes, in milliseconds
DPI_POLL_INTERVAL_MS = 3000

_applied = False


def tune() -> dict[str, object]:
    """Apply the tuning. Returns what changed, for logging/tests."""
    global _applied
    changed: dict[str, object] = {}
    if _applied:
        return changed
    try:
        from customtkinter.windows.widgets.scaling.scaling_tracker import ScalingTracker
    except Exception:
        return changed

    before = getattr(ScalingTracker, "update_loop_interval", None)
    if isinstance(before, int) and before < DPI_POLL_INTERVAL_MS:
        ScalingTracker.update_loop_interval = DPI_POLL_INTERVAL_MS
        changed["dpi_poll_ms"] = (before, DPI_POLL_INTERVAL_MS)

    # after a scaling change it pauses, then resumes; keep that generous too
    pause = getattr(ScalingTracker, "loop_pause_after_new_scaling", None)
    if isinstance(pause, int) and pause < 1000:
        ScalingTracker.loop_pause_after_new_scaling = 1000
        changed["pause_ms"] = (pause, 1000)

    _applied = True
    return changed
