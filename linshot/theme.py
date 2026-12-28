"""Colours and sizes shared by the editor chrome and the annotations."""


def rgb(hexstr):
    h = hexstr.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))


# --- chrome ---------------------------------------------------------------
ACCENT = rgb("#3EE6A0")
ACCENT_INK = rgb("#06281B")          # text/icons drawn on top of the accent
PANEL = rgb("#15171C") + (0.97,)
PANEL_EDGE = (1, 1, 1, 0.11)
TEXT = rgb("#ECEEF2")
MUTED = rgb("#969CA8")
HOVER = (1, 1, 1, 0.09)
DANGER = rgb("#FF6B6B")
RECORD = rgb("#FF4D4F")

DIM_IDLE = 0.32       # whole screen, before a region is chosen
DIM_OUTSIDE = 0.55    # everything outside the chosen region

# --- annotation palette -----------------------------------------------------
PALETTE = [
    rgb("#FF4D4F"),   # red
    rgb("#FF9F1A"),   # orange
    rgb("#FFD60A"),   # yellow
    rgb("#2ECC71"),   # green
    rgb("#3B82F6"),   # blue
    rgb("#E64BD0"),   # magenta
    rgb("#FFFFFF"),   # white
    rgb("#111318"),   # black
]
DEFAULT_COLOR = PALETTE[0]
HIGHLIGHT_COLOR = PALETTE[2]

# Five size steps per property group, in logical pixels.
STROKE = [2, 4, 6, 9, 14]
FONT = [14, 18, 24, 34, 48]
BLUR = [4, 7, 11, 16, 24]
PIXEL = [5, 8, 12, 18, 26]
LEVELS = 5
DEFAULT_LEVELS = {"stroke": 1, "font": 2, "blur": 2}
