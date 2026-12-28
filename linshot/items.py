"""Annotation objects. All geometry is in image (device) pixels."""

import copy
import math

import cairo
from gi.repository import Pango, PangoCairo

from . import theme as T
from .draw import make_layout, rrect

PI = math.pi

STROKE_KINDS = ("rect", "ellipse", "line", "arrow", "underline", "pencil")
FONT_KINDS = ("text", "bubble", "counter")
BLUR_KINDS = ("blur", "pixelate")
FILL_KINDS = ("rect", "ellipse", "text")
TEXT_KINDS = ("text", "bubble")
NO_COLOR_KINDS = ("blur", "pixelate")


def size_group(kind):
    if kind in STROKE_KINDS:
        return "stroke"
    if kind in FONT_KINDS:
        return "font"
    if kind in BLUR_KINDS:
        return "blur"
    return None


def contrast(c):
    lum = 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
    return (0.07, 0.07, 0.09) if lum > 0.6 else (1.0, 1.0, 1.0)


def _seg_dist(px, py, x1, y1, x2, y2):
    dx, dy = x2 - x1, y2 - y1
    d2 = dx * dx + dy * dy
    if d2 <= 1e-9:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / d2))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


class RenderCtx:
    def __init__(self, base, effects, overlay=False):
        self.base = base
        self.effects = effects
        self.numbers = {}      # id(counter item) -> displayed number
        self.overlay = overlay  # drawing onto transparency (video overlay)


class Item:
    kind = ""
    layer = 2                  # 0 obfuscation, 1 highlight, 2 everything else

    def __init__(self, color=T.DEFAULT_COLOR, lvl=1, k=1.0, fill=False):
        self.color = tuple(color)
        self.lvl = lvl         # index into the size table of this kind's group
        self.k = k             # image pixels per logical pixel
        self.fill = fill

    def clone(self):
        return copy.deepcopy(self)

    @property
    def width(self):
        return T.STROKE[self.lvl] * self.k

    @property
    def size(self):
        return T.FONT[self.lvl] * self.k

    # Overridden by subclasses ------------------------------------------------
    def draw(self, cr, ctx):
        raise NotImplementedError

    def bounds(self):
        raise NotImplementedError

    def hit(self, x, y, tol):
        bx, by, bw, bh = self.bounds()
        return bx - tol <= x <= bx + bw + tol and by - tol <= y <= by + bh + tol

    def handles(self):
        return {}

    def move_handle(self, hid, x, y, shift=False):
        pass

    def prepare_resize(self):
        pass

    def translate(self, dx, dy):
        raise NotImplementedError

    def valid(self):
        return True


# --- box-shaped items --------------------------------------------------------

class RectLike(Item):
    def __init__(self, x, y, **kw):
        super().__init__(**kw)
        self.x1 = self.x2 = x
        self.y1 = self.y2 = y

    def rect(self):
        x, y = min(self.x1, self.x2), min(self.y1, self.y2)
        return x, y, abs(self.x2 - self.x1), abs(self.y2 - self.y1)

    def bounds(self):
        x, y, w, h = self.rect()
        p = self.width / 2 if self.kind in STROKE_KINDS else 0
        return x - p, y - p, w + 2 * p, h + 2 * p

    def drag_to(self, x, y, shift=False):
        if shift:
            side = max(abs(x - self.x1), abs(y - self.y1))
            x = self.x1 + math.copysign(side, x - self.x1)
            y = self.y1 + math.copysign(side, y - self.y1)
        self.x2, self.y2 = x, y

    def prepare_resize(self):
        x, y, w, h = self.rect()
        self.x1, self.y1, self.x2, self.y2 = x, y, x + w, y + h

    def handles(self):
        x, y, w, h = self.rect()
        cx, cy = x + w / 2, y + h / 2
        return {
            "nw": (x, y), "n": (cx, y), "ne": (x + w, y), "e": (x + w, cy),
            "se": (x + w, y + h), "s": (cx, y + h), "sw": (x, y + h), "w": (x, cy),
        }

    def move_handle(self, hid, x, y, shift=False):
        if "n" in hid:
            self.y1 = y
        if "s" in hid:
            self.y2 = y
        if "w" in hid:
            self.x1 = x
        if "e" in hid:
            self.x2 = x

    def translate(self, dx, dy):
        self.x1 += dx
        self.x2 += dx
        self.y1 += dy
        self.y2 += dy

    def valid(self):
        _, _, w, h = self.rect()
        return w >= 3 and h >= 3

    def hit(self, x, y, tol):
        rx, ry, w, h = self.rect()
        return rx - tol <= x <= rx + w + tol and ry - tol <= y <= ry + h + tol


class Rect(RectLike):
    kind = "rect"

    def draw(self, cr, ctx):
        x, y, w, h = self.rect()
        cr.set_source_rgb(*self.color)
        cr.set_line_width(self.width)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        cr.rectangle(x, y, w, h)
        if self.fill:
            cr.fill_preserve()
        cr.stroke()

    def hit(self, x, y, tol):
        rx, ry, w, h = self.rect()
        t = tol + self.width / 2
        outer = rx - t <= x <= rx + w + t and ry - t <= y <= ry + h + t
        if not outer or self.fill:
            return outer
        inner = rx + t < x < rx + w - t and ry + t < y < ry + h - t
        return not inner


class Ellipse(RectLike):
    kind = "ellipse"

    def draw(self, cr, ctx):
        x, y, w, h = self.rect()
        if w < 0.5 or h < 0.5:
            return
        cr.save()
        cr.translate(x + w / 2, y + h / 2)
        cr.scale(w / 2, h / 2)
        cr.new_sub_path()
        cr.arc(0, 0, 1, 0, 2 * PI)
        cr.restore()
        cr.set_source_rgb(*self.color)
        cr.set_line_width(self.width)
        if self.fill:
            cr.fill_preserve()
        cr.stroke()

    def hit(self, x, y, tol):
        rx, ry, w, h = self.rect()
        if w < 1 or h < 1:
            return False
        a, b = w / 2, h / 2
        d = math.hypot((x - rx - a) / a, (y - ry - b) / b)
        t = (tol + self.width / 2) / max(1.0, min(a, b))
        if self.fill:
            return d <= 1 + t
        return abs(d - 1) <= t


class Highlight(RectLike):
    kind = "highlight"
    layer = 1

    def draw(self, cr, ctx):
        x, y, w, h = self.rect()
        cr.save()
        if ctx.overlay:
            # Nothing underneath to multiply with: use a translucent wash.
            cr.set_source_rgba(self.color[0], self.color[1], self.color[2], 0.38)
        else:
            cr.set_operator(cairo.OPERATOR_MULTIPLY)
            cr.set_source_rgb(*self.color)
        cr.rectangle(x, y, w, h)
        cr.fill()
        cr.restore()


class Obfuscate(RectLike):
    layer = 0
    table = T.BLUR

    @property
    def amount(self):
        return self.table[self.lvl] * self.k

    def draw(self, cr, ctx):
        x, y, w, h = self.rect()
        sw, sh = ctx.base.get_width(), ctx.base.get_height()
        ix1, iy1 = max(0, int(math.floor(x))), max(0, int(math.floor(y)))
        ix2, iy2 = min(sw, int(math.ceil(x + w))), min(sh, int(math.ceil(y + h)))
        if ix2 - ix1 < 1 or iy2 - iy1 < 1:
            return
        patch = ctx.effects.get(self.kind, ix1, iy1, ix2 - ix1, iy2 - iy1, self.amount)
        cr.save()
        cr.set_source_surface(patch, ix1, iy1)
        cr.rectangle(ix1, iy1, ix2 - ix1, iy2 - iy1)
        cr.fill()
        cr.restore()


class Blur(Obfuscate):
    kind = "blur"
    table = T.BLUR


class Pixelate(Obfuscate):
    kind = "pixelate"
    table = T.PIXEL


# --- line-shaped items -------------------------------------------------------

class LineLike(Item):
    def __init__(self, x, y, **kw):
        super().__init__(**kw)
        self.x1 = self.x2 = x
        self.y1 = self.y2 = y

    def bounds(self):
        p = self.width * 2
        x, y = min(self.x1, self.x2), min(self.y1, self.y2)
        return x - p, y - p, abs(self.x2 - self.x1) + 2 * p, abs(self.y2 - self.y1) + 2 * p

    @staticmethod
    def _snap(ax, ay, x, y):
        """Snap (x, y) so the segment from (ax, ay) sits on a 45 degree step."""
        dx, dy = x - ax, y - ay
        length = math.hypot(dx, dy)
        ang = round(math.atan2(dy, dx) / (PI / 4)) * (PI / 4)
        return ax + length * math.cos(ang), ay + length * math.sin(ang)

    def drag_to(self, x, y, shift=False):
        if shift:
            x, y = self._snap(self.x1, self.y1, x, y)
        self.x2, self.y2 = x, y

    def handles(self):
        return {"a": (self.x1, self.y1), "b": (self.x2, self.y2)}

    def move_handle(self, hid, x, y, shift=False):
        if hid == "a":
            if shift:
                x, y = self._snap(self.x2, self.y2, x, y)
            self.x1, self.y1 = x, y
        else:
            if shift:
                x, y = self._snap(self.x1, self.y1, x, y)
            self.x2, self.y2 = x, y

    def translate(self, dx, dy):
        self.x1 += dx
        self.x2 += dx
        self.y1 += dy
        self.y2 += dy

    def length(self):
        return math.hypot(self.x2 - self.x1, self.y2 - self.y1)

    def valid(self):
        return self.length() >= 4

    def hit(self, x, y, tol):
        return _seg_dist(x, y, self.x1, self.y1, self.x2, self.y2) <= tol + self.width / 2


class Line(LineLike):
    kind = "line"

    def draw(self, cr, ctx):
        cr.set_source_rgb(*self.color)
        cr.set_line_width(self.width)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.move_to(self.x1, self.y1)
        cr.line_to(self.x2, self.y2)
        cr.stroke()


class Underline(Line):
    """A straight horizontal rule - drag it under the words to emphasise."""
    kind = "underline"

    def drag_to(self, x, y, shift=False):
        self.x2, self.y2 = x, self.y1

    def move_handle(self, hid, x, y, shift=False):
        if hid == "a":
            self.x1 = x
        else:
            self.x2 = x
        self.y1 = self.y2 = y


class Arrow(LineLike):
    kind = "arrow"

    def draw(self, cr, ctx):
        length = self.length()
        if length < 0.5:
            return
        w = self.width
        ux, uy = (self.x2 - self.x1) / length, (self.y2 - self.y1) / length
        head_l = min(max(10 * self.k, w * 3.6), length)
        head_w = head_l * 0.78
        bx, by = self.x2 - ux * head_l, self.y2 - uy * head_l
        cr.set_source_rgb(*self.color)
        cr.set_line_width(w)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        if length > head_l:
            cr.move_to(self.x1, self.y1)
            cr.line_to(bx + ux * w * 0.5, by + uy * w * 0.5)
            cr.stroke()
        nx, ny = -uy, ux
        cr.move_to(self.x2, self.y2)
        cr.line_to(bx + nx * head_w / 2, by + ny * head_w / 2)
        cr.line_to(bx - nx * head_w / 2, by - ny * head_w / 2)
        cr.close_path()
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        cr.set_line_width(max(1.0, w * 0.35))
        cr.fill_preserve()
        cr.stroke()


class Pencil(Item):
    kind = "pencil"

    def __init__(self, x, y, **kw):
        super().__init__(**kw)
        self.pts = [(x, y)]

    def drag_to(self, x, y, shift=False):
        lx, ly = self.pts[-1]
        if math.hypot(x - lx, y - ly) >= 1.5 * self.k:
            self.pts.append((x, y))

    def bounds(self):
        xs = [p[0] for p in self.pts]
        ys = [p[1] for p in self.pts]
        p = self.width / 2
        return min(xs) - p, min(ys) - p, max(xs) - min(xs) + 2 * p, max(ys) - min(ys) + 2 * p

    def translate(self, dx, dy):
        self.pts = [(x + dx, y + dy) for x, y in self.pts]

    def valid(self):
        return len(self.pts) >= 1

    def hit(self, x, y, tol):
        t = tol + self.width / 2
        if len(self.pts) == 1:
            return math.hypot(x - self.pts[0][0], y - self.pts[0][1]) <= t
        return any(
            _seg_dist(x, y, *self.pts[i], *self.pts[i + 1]) <= t
            for i in range(len(self.pts) - 1)
        )

    def draw(self, cr, ctx):
        pts = self.pts
        cr.set_source_rgb(*self.color)
        cr.set_line_width(self.width)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        if len(pts) == 1:
            cr.arc(pts[0][0], pts[0][1], self.width / 2, 0, 2 * PI)
            cr.fill()
            return
        cr.move_to(*pts[0])
        if len(pts) == 2:
            cr.line_to(*pts[1])
        else:
            # Quadratic smoothing through the midpoints of the samples.
            cx, cy = pts[0]
            for i in range(1, len(pts) - 1):
                qx, qy = pts[i]
                ex, ey = (qx + pts[i + 1][0]) / 2, (qy + pts[i + 1][1]) / 2
                cr.curve_to(cx + 2 / 3 * (qx - cx), cy + 2 / 3 * (qy - cy),
                            ex + 2 / 3 * (qx - ex), ey + 2 / 3 * (qy - ey), ex, ey)
                cx, cy = ex, ey
            cr.line_to(*pts[-1])
        cr.stroke()


# --- text items --------------------------------------------------------------

class TextBase(Item):
    """Shared layout / caret maths for items that carry editable text."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.text = ""

    def layout(self, cr=None):
        return make_layout(cr, self.text, self.size, 600)

    def line_height(self):
        return make_layout(None, "Ag", self.size, 600).get_size()[1] / Pango.SCALE

    def text_extents(self):
        w, h = self.layout().get_size()
        return w / Pango.SCALE, max(h / Pango.SCALE, self.line_height())

    def text_origin(self):
        raise NotImplementedError

    def caret_rect(self, index):
        """(x, y, height) of the caret before character `index`."""
        byte = len(self.text[:index].encode("utf-8"))
        strong, _weak = self.layout().get_cursor_pos(byte)
        ox, oy = self.text_origin()
        return (ox + strong.x / Pango.SCALE, oy + strong.y / Pango.SCALE,
                max(strong.height / Pango.SCALE, self.size))

    def index_at(self, x, y):
        ox, oy = self.text_origin()
        _inside, byte, trailing = self.layout().xy_to_index(
            int((x - ox) * Pango.SCALE), int((y - oy) * Pango.SCALE))
        raw = self.text.encode("utf-8")
        return min(len(self.text), len(raw[:byte].decode("utf-8", "ignore")) + trailing)

    def _show_text(self, cr, color):
        ox, oy = self.text_origin()
        cr.set_source_rgb(*color)
        cr.move_to(ox, oy)
        PangoCairo.show_layout(cr, self.layout(cr))
        cr.new_path()


class Text(TextBase):
    kind = "text"

    def __init__(self, x, y, **kw):
        super().__init__(**kw)
        self.x, self.y = x, y

    def text_origin(self):
        return self.x, self.y

    def _pad(self):
        return (self.size * 0.42, self.size * 0.2) if self.fill else (3 * self.k, 2 * self.k)

    def bounds(self):
        w, h = self.text_extents()
        px, py = self._pad()
        return self.x - px, self.y - py, max(w, self.size * 0.5) + 2 * px, h + 2 * py

    def translate(self, dx, dy):
        self.x += dx
        self.y += dy

    def draw(self, cr, ctx):
        if self.fill:
            bx, by, bw, bh = self.bounds()
            rrect(cr, bx, by, bw, bh, self.size * 0.28)
            cr.set_source_rgb(*self.color)
            cr.fill()
            self._show_text(cr, contrast(self.color))
        else:
            self._show_text(cr, self.color)


class Bubble(TextBase):
    """A comment: filled speech bubble whose tail points at (tx, ty)."""
    kind = "bubble"

    def __init__(self, x, y, **kw):
        super().__init__(**kw)
        self.tx, self.ty = x, y        # tail tip
        self.x, self.y = x, y          # top-left of the bubble body

    def _pad(self):
        return self.size * 0.62, self.size * 0.4

    def box(self):
        w, h = self.text_extents()
        px, py = self._pad()
        return self.x, self.y, max(w, self.size * 1.4) + 2 * px, h + 2 * py

    def text_origin(self):
        px, py = self._pad()
        return self.x + px, self.y + py

    def set_center(self, cx, cy):
        _, _, w, h = self.box()
        self.x, self.y = cx - w / 2, cy - h / 2

    def place_default(self):
        _, _, w, h = self.box()
        self.x = self.tx + 18 * self.k
        self.y = self.ty - h - 26 * self.k

    def bounds(self):
        x, y, w, h = self.box()
        x1, y1 = min(x, self.tx), min(y, self.ty)
        x2, y2 = max(x + w, self.tx), max(y + h, self.ty)
        return x1, y1, x2 - x1, y2 - y1

    def hit(self, x, y, tol):
        bx, by, bw, bh = self.box()
        if bx - tol <= x <= bx + bw + tol and by - tol <= y <= by + bh + tol:
            return True
        return math.hypot(x - self.tx, y - self.ty) <= tol * 1.5

    def handles(self):
        return {"tip": (self.tx, self.ty)}

    def move_handle(self, hid, x, y, shift=False):
        self.tx, self.ty = x, y

    def translate(self, dx, dy):
        self.x += dx
        self.y += dy
        self.tx += dx
        self.ty += dy

    def draw(self, cr, ctx):
        bx, by, bw, bh = self.box()
        r = min(self.size * 0.55, bh / 2)
        cr.set_source_rgb(*self.color)
        rrect(cr, bx, by, bw, bh, r)
        cr.fill()
        # Tail: a wedge from the body point nearest the tip.
        hw = min(self.size * 0.42, bw * 0.3, bh * 0.36)
        inx, iny = min(bw / 2, hw + r * 0.5), min(bh / 2, hw + 2 * self.k)
        ax = min(max(self.tx, bx + inx), bx + bw - inx)
        ay = min(max(self.ty, by + iny), by + bh - iny)
        dx, dy = self.tx - ax, self.ty - ay
        dist = math.hypot(dx, dy)
        if dist > 1 and not (bx <= self.tx <= bx + bw and by <= self.ty <= by + bh):
            nx, ny = -dy / dist, dx / dist
            cr.move_to(ax + nx * hw, ay + ny * hw)
            cr.line_to(self.tx, self.ty)
            cr.line_to(ax - nx * hw, ay - ny * hw)
            cr.close_path()
            cr.fill()
        self._show_text(cr, contrast(self.color))


class Counter(Item):
    """Numbered step marker; numbers follow creation order automatically."""
    kind = "counter"

    def __init__(self, x, y, **kw):
        super().__init__(**kw)
        self.x, self.y = x, y

    @property
    def radius(self):
        return self.size * 0.72

    def bounds(self):
        r = self.radius
        return self.x - r, self.y - r, 2 * r, 2 * r

    def hit(self, x, y, tol):
        return math.hypot(x - self.x, y - self.y) <= self.radius + tol

    def translate(self, dx, dy):
        self.x += dx
        self.y += dy

    def draw(self, cr, ctx):
        r = self.radius
        ink = contrast(self.color)
        cr.new_sub_path()
        cr.arc(self.x, self.y, r, 0, 2 * PI)
        cr.set_source_rgb(*self.color)
        cr.fill_preserve()
        cr.set_source_rgba(ink[0], ink[1], ink[2], 0.9)
        cr.set_line_width(max(1.5 * self.k, r * 0.11))
        cr.stroke()
        label = str(ctx.numbers.get(id(self), 1))
        layout = make_layout(cr, label, r * (1.12 if len(label) < 2 else 0.92), 700)
        w, h = layout.get_size()
        cr.set_source_rgb(*ink)
        cr.move_to(self.x - w / Pango.SCALE / 2, self.y - h / Pango.SCALE / 2)
        PangoCairo.show_layout(cr, layout)
        cr.new_path()


CLASSES = {
    "rect": Rect, "ellipse": Ellipse, "line": Line, "arrow": Arrow,
    "underline": Underline, "pencil": Pencil, "highlight": Highlight,
    "text": Text, "bubble": Bubble, "counter": Counter,
    "blur": Blur, "pixelate": Pixelate,
}
