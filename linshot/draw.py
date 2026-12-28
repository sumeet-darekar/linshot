"""Small cairo/Pango helpers and the hand-drawn icon set used by the chrome."""

import math

import gi

gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Pango, PangoCairo  # noqa: E402

PI = math.pi
FAMILY = "Ubuntu Sans, Ubuntu, Cantarell, Noto Sans, Sans"
_WEIGHTS = {
    400: Pango.Weight.NORMAL,
    500: Pango.Weight.MEDIUM,
    600: Pango.Weight.SEMIBOLD,
    700: Pango.Weight.BOLD,
}
_measure_ctx = None


def _measure_context():
    global _measure_ctx
    if _measure_ctx is None:
        _measure_ctx = PangoCairo.FontMap.get_default().create_context()
    return _measure_ctx


def make_layout(cr, text, size, weight=500):
    """A Pango layout for `text`; pass cr=None to measure without a surface."""
    if cr is not None:
        layout = PangoCairo.create_layout(cr)
    else:
        layout = Pango.Layout.new(_measure_context())
    fd = Pango.FontDescription()
    fd.set_family(FAMILY)
    fd.set_absolute_size(max(1.0, size) * Pango.SCALE)
    fd.set_weight(_WEIGHTS.get(weight, Pango.Weight.NORMAL))
    layout.set_font_description(fd)
    layout.set_text(text, -1)
    return layout


def text_size(text, size, weight=500):
    w, h = make_layout(None, text, size, weight).get_size()
    return w / Pango.SCALE, h / Pango.SCALE


def draw_text(cr, text, x, y, size, color, weight=500, align="left", valign="top"):
    """Draw text; (x, y) is the anchor chosen by align/valign. Returns (w, h)."""
    layout = make_layout(cr, text, size, weight)
    w, h = layout.get_size()
    w /= Pango.SCALE
    h /= Pango.SCALE
    if align == "center":
        x -= w / 2
    elif align == "right":
        x -= w
    if valign == "middle":
        y -= h / 2
    elif valign == "bottom":
        y -= h
    cr.set_source_rgba(*color)
    cr.move_to(x, y)
    PangoCairo.show_layout(cr, layout)
    cr.new_path()          # show_layout leaves a current point behind
    return w, h


def rrect(cr, x, y, w, h, r):
    r = max(0.0, min(r, w / 2, h / 2))
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -PI / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, PI / 2)
    cr.arc(x + r, y + h - r, r, PI / 2, PI)
    cr.arc(x + r, y + r, r, PI, 3 * PI / 2)
    cr.close_path()


def panel(cr, x, y, w, h, r, fill, edge):
    """Floating dark panel with a soft drop shadow and hairline edge."""
    for i in range(6, 0, -1):
        rrect(cr, x - i, y - i + 3, w + 2 * i, h + 2 * i, r + i)
        cr.set_source_rgba(0, 0, 0, 0.045)
        cr.fill()
    rrect(cr, x, y, w, h, r)
    cr.set_source_rgba(*fill)
    cr.fill()
    rrect(cr, x + 0.5, y + 0.5, w - 1, h - 1, r - 0.5)
    cr.set_source_rgba(*edge)
    cr.set_line_width(1)
    cr.stroke()


# --- icons -------------------------------------------------------------------
# Every icon is drawn in a 20x20 box with a round-capped stroke.

def _poly(cr, pts, close=False):
    cr.move_to(*pts[0])
    for p in pts[1:]:
        cr.line_to(*p)
    if close:
        cr.close_path()


def _i_select(cr, c):
    _poly(cr, [(5.5, 3.5), (5.5, 15.6), (8.7, 12.7), (10.9, 17.1),
               (12.9, 16.1), (10.8, 11.8), (15, 11.6)], True)
    cr.fill_preserve()
    cr.stroke()


def _i_rect(cr, c):
    rrect(cr, 3.5, 5, 13, 10, 1.8)
    cr.stroke()


def _i_ellipse(cr, c):
    cr.save()
    cr.translate(10, 10)
    cr.scale(6.8, 5.4)
    cr.arc(0, 0, 1, 0, 2 * PI)
    cr.restore()
    cr.stroke()


def _i_line(cr, c):
    _poly(cr, [(4.5, 15.5), (15.5, 4.5)])
    cr.stroke()


def _i_arrow(cr, c):
    _poly(cr, [(4.5, 15.5), (15, 5)])
    _poly(cr, [(8.8, 4.8), (15.2, 4.8), (15.2, 11.2)])
    cr.stroke()


def _i_pencil(cr, c):
    _poly(cr, [(4, 16), (4.9, 12.4), (13, 4.3), (15.7, 7), (7.6, 15.1)], True)
    _poly(cr, [(11.2, 6.1), (13.9, 8.8)])
    cr.stroke()


def _i_highlight(cr, c):
    cr.save()
    cr.set_source_rgba(c[0], c[1], c[2], c[3] * 0.42)
    rrect(cr, 3, 7.2, 14, 5.6, 1.4)
    cr.fill()
    cr.restore()
    _poly(cr, [(4.5, 4.6), (12.5, 4.6)])
    _poly(cr, [(4.5, 10), (15.5, 10)])
    _poly(cr, [(4.5, 15.4), (10.5, 15.4)])
    cr.stroke()


def _i_underline(cr, c):
    cr.move_to(6, 3.8)
    cr.line_to(6, 9)
    cr.arc_negative(10, 9, 4, PI, 0)
    cr.line_to(14, 3.8)
    _poly(cr, [(4.8, 16.4), (15.2, 16.4)])
    cr.stroke()


def _i_text(cr, c):
    _poly(cr, [(5, 6.8), (5, 4.8), (15, 4.8), (15, 6.8)])
    _poly(cr, [(10, 4.8), (10, 15.4)])
    _poly(cr, [(8, 15.4), (12, 15.4)])
    cr.stroke()


def _i_bubble(cr, c):
    r = 2.5
    cr.move_to(5.5, 3.5)
    cr.line_to(14.5, 3.5)
    cr.arc(14.5, 6, r, -PI / 2, 0)
    cr.line_to(17, 11.2)
    cr.arc(14.5, 11.2, r, 0, PI / 2)
    cr.line_to(10.4, 13.7)
    cr.line_to(6.6, 17.2)
    cr.line_to(6.6, 13.7)
    cr.line_to(5.5, 13.7)
    cr.arc(5.5, 11.2, r, PI / 2, PI)
    cr.line_to(3, 6)
    cr.arc(5.5, 6, r, PI, 3 * PI / 2)
    cr.close_path()
    cr.stroke()


def _i_counter(cr, c):
    cr.arc(10, 10, 6.8, 0, 2 * PI)
    cr.stroke()
    _poly(cr, [(8.6, 8.2), (10.5, 6.8), (10.5, 13.3)])
    cr.stroke()


def _i_blur(cr, c):
    cr.move_to(10, 3.2)
    cr.curve_to(10, 3.2, 4.8, 8.8, 4.8, 12)
    cr.arc_negative(10, 12, 5.2, PI, 0)
    cr.curve_to(15.2, 8.8, 10, 3.2, 10, 3.2)
    cr.close_path()
    cr.stroke()


def _i_pixelate(cr, c):
    alphas = [[1.0, 0.35, 0.75], [0.35, 0.85, 0.25], [0.75, 0.25, 1.0]]
    for j in range(3):
        for i in range(3):
            cr.set_source_rgba(c[0], c[1], c[2], c[3] * alphas[j][i])
            cr.rectangle(3.8 + i * 4.3, 3.8 + j * 4.3, 3.8, 3.8)
            cr.fill()


def _i_undo(cr, c):
    _poly(cr, [(8, 4.8), (4.8, 8), (8, 11.2)])
    cr.move_to(4.8, 8)
    cr.line_to(12, 8)
    cr.arc(12, 11.6, 3.6, -PI / 2, PI / 2)
    cr.line_to(8.5, 15.2)
    cr.stroke()


def _i_redo(cr, c):
    cr.translate(20, 0)
    cr.scale(-1, 1)
    _i_undo(cr, c)


def _i_close(cr, c):
    _poly(cr, [(5.5, 5.5), (14.5, 14.5)])
    _poly(cr, [(14.5, 5.5), (5.5, 14.5)])
    cr.stroke()


def _i_save(cr, c):
    _poly(cr, [(10, 3.5), (10, 12.3)])
    _poly(cr, [(6.4, 8.8), (10, 12.4), (13.6, 8.8)])
    _poly(cr, [(4, 13), (4, 16.2), (16, 16.2), (16, 13)])
    cr.stroke()


def _i_copy(cr, c):
    rrect(cr, 3.5, 7, 9.5, 9.5, 2)
    cr.stroke()
    cr.move_to(7.5, 6.6)
    cr.line_to(7.5, 5.5)
    cr.arc(9.5, 5.5, 2, PI, 3 * PI / 2)
    cr.line_to(14.5, 3.5)
    cr.arc(14.5, 5.5, 2, -PI / 2, 0)
    cr.line_to(16.5, 10.5)
    cr.arc(14.5, 10.5, 2, 0, PI / 2)
    cr.line_to(13.4, 12.5)
    cr.stroke()


def _i_fill(cr, c):
    rrect(cr, 3.5, 3.5, 13, 13, 2.6)
    cr.stroke()
    rrect(cr, 6.6, 6.6, 6.8, 6.8, 1.1)
    cr.fill()


def _i_fullscreen(cr, c):
    _poly(cr, [(4, 8), (4, 4), (8, 4)])
    _poly(cr, [(12, 4), (16, 4), (16, 8)])
    _poly(cr, [(16, 12), (16, 16), (12, 16)])
    _poly(cr, [(8, 16), (4, 16), (4, 12)])
    cr.stroke()


def _i_last(cr, c):
    cr.save()
    cr.set_dash([2.3, 2.5])
    rrect(cr, 3.5, 4.5, 13, 11, 1.6)
    cr.stroke()
    cr.restore()


def _i_clock(cr, c):
    cr.arc(10, 10, 6.8, 0, 2 * PI)
    _poly(cr, [(10, 6.2), (10, 10), (12.6, 11.6)])
    cr.stroke()


def _i_record(cr, c):
    cr.arc(10, 10, 7, 0, 2 * PI)
    cr.stroke()
    cr.arc(10, 10, 3.7, 0, 2 * PI)
    cr.fill()


def _i_grip(cr, c):
    for x in (7.6, 12.4):
        for y in (5, 10, 15):
            cr.arc(x, y, 1.15, 0, 2 * PI)
            cr.fill()


ICONS = {
    "select": _i_select, "rect": _i_rect, "ellipse": _i_ellipse,
    "line": _i_line, "arrow": _i_arrow, "pencil": _i_pencil,
    "highlight": _i_highlight, "underline": _i_underline, "text": _i_text,
    "bubble": _i_bubble, "counter": _i_counter, "blur": _i_blur,
    "pixelate": _i_pixelate, "undo": _i_undo, "redo": _i_redo,
    "close": _i_close, "save": _i_save, "copy": _i_copy, "fill": _i_fill,
    "fullscreen": _i_fullscreen, "last": _i_last, "clock": _i_clock,
    "grip": _i_grip, "record": _i_record,
}


def icon(cr, name, x, y, size, color, lw=1.6):
    """Draw icon `name` with its top-left at (x, y), `size` px square."""
    import cairo
    if len(color) == 3:
        color = tuple(color) + (1.0,)
    cr.save()
    cr.translate(x, y)
    cr.scale(size / 20.0, size / 20.0)
    cr.set_source_rgba(*color)
    cr.set_line_width(lw)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    cr.new_path()
    ICONS[name](cr, color)
    cr.restore()
