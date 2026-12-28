"""Headless helpers: a fake desktop image and a recording host."""

import os
import sys

import cairo

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from linshot.config import Config  # noqa: E402
from linshot.draw import draw_text, rrect  # noqa: E402
from linshot.session import NullHost, Session, View  # noqa: E402


def fake_desktop(w=1920, h=1080):
    """Something screenshot-like: wallpaper, a light window, a dark window."""
    surf = cairo.ImageSurface(cairo.FORMAT_RGB24, w, h)
    cr = cairo.Context(surf)
    grad = cairo.LinearGradient(0, 0, w, h)
    grad.add_color_stop_rgb(0, 0.16, 0.20, 0.38)
    grad.add_color_stop_rgb(1, 0.55, 0.30, 0.42)
    cr.set_source(grad)
    cr.paint()
    # top bar
    cr.set_source_rgb(0.08, 0.08, 0.09)
    cr.rectangle(0, 0, w, 32)
    cr.fill()
    draw_text(cr, "Activities", 16, 16, 13, (0.9, 0.9, 0.9), 600, valign="middle")
    draw_text(cr, "Mon 28 Dec  22:58", w / 2, 16, 13, (0.9, 0.9, 0.9), 600,
              align="center", valign="middle")
    # light window
    rrect(cr, 220, 130, 900, 620, 12)
    cr.set_source_rgb(0.98, 0.98, 0.98)
    cr.fill()
    rrect(cr, 220, 130, 900, 46, 12)
    cr.set_source_rgb(0.90, 0.90, 0.91)
    cr.fill()
    draw_text(cr, "Quarterly report - Document", 670, 153, 14, (0.2, 0.2, 0.2), 600,
              align="center", valign="middle")
    draw_text(cr, "Revenue summary", 270, 215, 30, (0.1, 0.1, 0.12), 700)
    lines = [
        "Total revenue grew 18% compared with the previous quarter,",
        "driven mostly by the new subscription tier launched in March.",
        "Account number: 4821 7730 0094 1176   (do not share)",
        "Churn fell to 2.1%, the lowest figure since tracking began.",
        "Contact: jane.doe@example.com  ·  +1 555 0142",
    ]
    for i, line in enumerate(lines):
        draw_text(cr, line, 270, 285 + i * 38, 18, (0.22, 0.22, 0.25), 400)
    for i, (c, hgt) in enumerate([((0.23, 0.51, 0.96), 120), ((0.18, 0.80, 0.44), 170),
                                  ((1.0, 0.62, 0.10), 90), ((0.90, 0.29, 0.82), 200)]):
        cr.set_source_rgb(*c)
        rrect(cr, 290 + i * 110, 710 - hgt, 70, hgt, 6)
        cr.fill()
    # dark window
    rrect(cr, 1180, 240, 620, 420, 12)
    cr.set_source_rgb(0.11, 0.12, 0.14)
    cr.fill()
    code = ["$ git status", "On branch main", "nothing to commit, working tree clean",
            "$ make test", "42 passed in 3.1s"]
    for i, line in enumerate(code):
        draw_text(cr, line, 1210, 275 + i * 30, 16, (0.75, 0.90, 0.78), 500)
    surf.flush()
    return surf


class RecordingHost(NullHost):
    def __init__(self):
        self.finished = []
        self.cursor = None
        self.text_input = False
        self.clipboard_text = ""

    def set_cursor(self, name):
        self.cursor = name

    def set_text_input(self, on):
        self.text_input = on

    def finish(self, action, **kw):
        self.finished.append((action, kw))

    def pick_color(self, current, callback):
        callback((0.2, 0.9, 0.9))

    def read_clipboard_text(self, callback):
        callback(self.clipboard_text)


def new_session(scale=1.0, w=1920, h=1080, cfg=None):
    base = fake_desktop(int(w * scale), int(h * scale)) if scale == 1.0 else None
    if base is None:
        # Render the 1x desktop scaled up so hi-dpi tests look the same.
        base = cairo.ImageSurface(cairo.FORMAT_RGB24, int(w * scale), int(h * scale))
        cr = cairo.Context(base)
        cr.scale(scale, scale)
        cr.set_source_surface(fake_desktop(w, h), 0, 0)
        cr.paint()
        base.flush()
    host = RecordingHost()
    cfg = cfg if cfg is not None else Config(path=None)
    views = [View(0, 0, w, h)]
    return Session(base, views, scale, cfg, host), host


def drag(sess, x1, y1, x2, y2, mods=0, steps=6):
    sess.on_motion(x1, y1, mods)
    sess.on_press(x1, y1, 1, mods)
    for i in range(1, steps + 1):
        t = i / steps
        sess.on_motion(x1 + (x2 - x1) * t, y1 + (y2 - y1) * t, mods)
    sess.on_release(x2, y2, 1, mods)


def click(sess, x, y, mods=0):
    sess.on_motion(x, y, mods)
    sess.on_press(x, y, 1, mods)
    sess.on_release(x, y, 1, mods)


def click_button(sess, bid, mods=0):
    for b in sess._buttons():
        if b.id == bid:
            click(sess, b.x + b.w / 2, b.y + b.h / 2, mods)
            return
    raise KeyError(bid)


def type_text(sess, text):
    for ch in text:
        if ch == "\n":
            sess.on_key("Return", "\r", 0)
        else:
            sess.on_text(ch)


def frame(sess, path, view=None):
    view = view or sess.views[0]
    surf = cairo.ImageSurface(cairo.FORMAT_RGB24, int(view.w), int(view.h))
    cr = cairo.Context(surf)
    sess.draw(cr, view)
    surf.write_to_png(path)
    return path
