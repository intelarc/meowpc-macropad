"""MEOWPC theme tokens.

One place for every colour and font so the UI stays consistent. Dark-first,
with a warm "cat" accent rather than the usual blue.
"""

from __future__ import annotations

# -- palette ---------------------------------------------------------------
BG          = "#12100F"   # window
SURFACE     = "#1B1817"   # cards
SURFACE_2   = "#252120"   # raised / hover
STROKE      = "#332D2B"   # hairlines

TEXT        = "#F3EDE9"
TEXT_DIM    = "#9A8F89"
TEXT_FAINT  = "#6B615C"

ACCENT      = "#FF9E5E"   # meow orange
ACCENT_HI   = "#FFB37E"
ACCENT_DIM  = "#7A4A28"

PINK        = "#FF8BA7"   # nose / knob
GREEN       = "#7BD88F"   # connected
RED         = "#FF6B6B"   # disconnected / error
AMBER       = "#FFC86B"   # unsaved changes

# per-action-family tint, used on the key tiles
FAMILY_TINT = {
    "keyboard": ACCENT,
    "consumer": PINK,
    "mouse":    "#7EC8E3",
    "led":      "#C89BF0",
}

# -- type ------------------------------------------------------------------
FONT_FAMILY = "Segoe UI"
FONT_MONO   = "Cascadia Mono"

TITLE   = (FONT_FAMILY, 21, "bold")
HEADING = (FONT_FAMILY, 14, "bold")
BODY    = (FONT_FAMILY, 12)
SMALL   = (FONT_FAMILY, 11)
TINY    = (FONT_FAMILY, 10)
MONO    = (FONT_MONO, 11)

RADIUS = 12
