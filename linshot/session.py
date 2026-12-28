"""One capture session: region selection, annotation tools and all drawing.

The session is toolkit-agnostic. A host (the GTK app, or a test harness)
feeds it pointer/keyboard events and asks it to draw into cairo contexts.

Two coordinate spaces are used:
  * image space - device pixels of the captured screenshot; the selection and
    every annotation live here so the output is always full resolution.
  * ui space    - logical pixels across the whole desktop; pointer events and
    the chrome (toolbar, handles, labels) live here.  image = ui * scale.
"""

import math

import cairo

from . import theme as T
from .draw import PI, draw_text, icon, panel, rrect, text_size
from .effects import EffectCache
from .items import (CLASSES, FILL_KINDS, NO_COLOR_KINDS, TEXT_KINDS, Bubble,
                    Counter, RenderCtx, Text, size_group)

SHIFT, CTRL, ALT = 1, 2, 4

# (id, label, shortcut) - None is a separator.
TOOLS = [
    ("select", "Select / move", "V"),
    None,
    ("rect", "Box", "R"),
    ("ellipse", "Ellipse", "E"),
    ("line", "Line", "L"),
    ("arrow", "Arrow", "A"),
    None,
    ("pencil", "Pencil", "P"),
    ("highlight", "Highlighter", "H"),
    ("underline", "Underline", "U"),
    None,
    ("text", "Text", "T"),
    ("bubble", "Comment", "C"),
    ("counter", "Step number", "N"),
    None,
    ("blur", "Blur", "B"),
    ("pixelate", "Pixelate", "X"),
]
TOOL_IDS = [t[0] for t in TOOLS if t]
TOOL_KEYS = {t[2].lower(): t[0] for t in TOOLS if t}
TOOL_TIPS = {t[0]: (t[1], t[2]) for t in TOOLS if t}

TIPS = {
    "undo": ("Undo", "Ctrl+Z"),
    "redo": ("Redo", "Ctrl+Shift+Z"),
    "cancel": ("Close without saving", "Esc"),
    "save": ("Save to Pictures  ·  Shift-click: Save as…", "Ctrl+S"),
    "copy": ("Copy to clipboard and close", "Enter"),
    "record": ("Record this area as video", "Ctrl+R"),
    "fill": ("Solid fill", "G"),
    "color:custom": ("Custom colour…", ""),
    "grip": ("Drag to move the toolbar", ""),
    "full": ("Capture the whole screen", "Enter"),
    "last": ("Reuse the previous region", "L"),
    "delay:3": ("Re-capture after 3 seconds", ""),
    "delay:5": ("Re-capture after 5 seconds", ""),
    "delay:10": ("Re-capture after 10 seconds", ""),
}
SIZE_TIPS = {"stroke": "Line thickness", "font": "Text size", "blur": "Strength"}

BTN = 34          # tool button edge
SWATCH = 26
SIZEBTN = 28
SEP = 11
PAD = 7
ROWGAP = 5
HANDLE_HIT = 9    # ui px
CROP_IDS = ("nw", "n", "ne", "e", "se", "s", "sw", "w")
RESIZE_CURSORS = {
    "nw": "nwse-resize", "se": "nwse-resize", "ne": "nesw-resize",
    "sw": "nesw-resize", "n": "ns-resize", "s": "ns-resize",
    "e": "ew-resize", "w": "ew-resize",
}


class View:
    """One monitor, in ui coordinates."""

    def __init__(self, x, y, w, h):
        self.x, self.y, self.w, self.h = x, y, w, h

    def contains(self, x, y):
        return self.x <= x < self.x + self.w and self.y <= y < self.y + self.h


class Btn:
    __slots__ = ("id", "x", "y", "w", "h", "enabled", "active")

    def __init__(self, id, x, y, w, h, enabled=True, active=False):
        self.id, self.x, self.y, self.w, self.h = id, x, y, w, h
        self.enabled, self.active = enabled, active

    def contains(self, x, y):
        return self.x <= x < self.x + self.w and self.y <= y < self.y + self.h


class NullHost:
    """Host interface; the GTK app overrides every method."""

    def redraw(self):
        pass

    def set_cursor(self, name):
        pass

    def set_text_input(self, on):
        pass

    def finish(self, action, **kw):
        pass

    def pick_color(self, current, callback):
        pass

    def read_clipboard_text(self, callback):
        pass


class Session:
    def __init__(self, base, views, scale, cfg, host=None):
        self.base = base
        self.W, self.H = base.get_width(), base.get_height()
        self.views = views
        self.s = float(scale)
        self.cfg = cfg
        self.host = host or NullHost()
        self.effects = EffectCache(base)

        self.phase = "select"
        self.sel = None                 # (x1, y1, x2, y2) in image px
        self.items = []
        self.history = [[]]
        self.hpos = 0
        self.selected = None
        self.drag = None
        self.edit = None                # {'item', 'new', 'orig'} while typing
        self.caret = 0
        self.caret_on = True

        tool = cfg.get("tool", "arrow")
        self.tool = tool if tool in TOOL_IDS else "arrow"
        self.colors = {
            "default": self._cfg_color("color", T.DEFAULT_COLOR),
            "highlight": self._cfg_color("highlight_color", T.HIGHLIGHT_COLOR),
        }
        self.custom_color = self._cfg_color("custom_color", None)
        self.levels = dict(T.DEFAULT_LEVELS)
        for key, val in (cfg.get("levels") or {}).items():
            if key in self.levels and isinstance(val, int) and 0 <= val < T.LEVELS:
                self.levels[key] = val
        self.fill = bool(cfg.get("fill", False))

        self.pointer = None             # ui coords, None until first motion
        self.pointer_view = views[0]
        self.hover = None               # id of the button under the pointer
        self.tb_off = (0.0, 0.0)        # user drag offset of the toolbar

    # ------------------------------------------------------------ helpers --
    def _cfg_color(self, key, default):
        val = self.cfg.get(key)
        if isinstance(val, (list, tuple)) and len(val) == 3:
            try:
                return tuple(min(1.0, max(0.0, float(c))) for c in val)
            except (TypeError, ValueError):
                pass
        return default

    def save_prefs(self):
        self.cfg.update({
            "tool": self.tool,
            "color": list(self.colors["default"]),
            "highlight_color": list(self.colors["highlight"]),
            "levels": dict(self.levels),
            "fill": self.fill,
        })
        if self.custom_color:
            self.cfg["custom_color"] = list(self.custom_color)
        self.cfg.save()

    def _img(self, ux, uy):
        return ux * self.s, uy * self.s

    def _view_at(self, ux, uy):
        for v in self.views:
            if v.contains(ux, uy):
                return v
        return self.pointer_view

    def _sel_ui(self):
        x1, y1, x2, y2 = self.sel
        return x1 / self.s, y1 / self.s, x2 / self.s, y2 / self.s

    def _in_sel(self, x, y):
        if not self.sel:
            return False
        x1, y1, x2, y2 = self.sel
        return x1 <= x <= x2 and y1 <= y <= y2

    def _clamp_img(self, x, y):
        return min(max(x, 0), self.W), min(max(y, 0), self.H)

    def _target_kind(self):
        return self.selected.kind if self.selected else self.tool

    @staticmethod
    def _color_key(kind):
        return "highlight" if kind == "highlight" else "default"

    def _current_color(self):
        if self.selected and self.selected.kind not in NO_COLOR_KINDS:
            return self.selected.color
        return self.colors[self._color_key(self._target_kind())]

    def _current_level(self):
        grp = size_group(self._target_kind())
        if grp is None:
            return None
        return self.selected.lvl if self.selected else self.levels[grp]

    def _current_fill(self):
        if self.selected and self.selected.kind in FILL_KINDS:
            return self.selected.fill
        return self.fill

    def _item_at(self, x, y, kinds=None):
        tol = 5 * self.s
        for it in reversed(self.items):
            if kinds and it.kind not in kinds:
                continue
            if it.hit(x, y, tol):
                return it
        return None

    # ------------------------------------------------------------ history --
    def _push(self):
        self.history = self.history[: self.hpos + 1]
        self.history.append([i.clone() for i in self.items])
        self.hpos += 1

    def can_undo(self):
        return self.hpos > 0

    def can_redo(self):
        return self.hpos < len(self.history) - 1

    def _restore(self):
        self.items = [i.clone() for i in self.history[self.hpos]]
        self.selected = None

    def undo(self):
        self._commit_edit()
        if self.can_undo():
            self.hpos -= 1
            self._restore()

    def redo(self):
        self._commit_edit()
        if self.can_redo():
            self.hpos += 1
            self._restore()

    # ---------------------------------------------------------- selection --
    def _set_sel(self, x1, y1, x2, y2):
        x1, y1 = self._clamp_img(x1, y1)
        x2, y2 = self._clamp_img(x2, y2)
        self.sel = (int(round(min(x1, x2))), int(round(min(y1, y2))),
                    int(round(max(x1, x2))), int(round(max(y1, y2))))

    def _enter_edit(self):
        self.phase = "edit"
        self.tb_off = (0.0, 0.0)
        self.cfg["last_region"] = list(self.sel)
        self.cfg.save()

    def select_view(self, view=None):
        v = view or self.pointer_view
        self._set_sel(v.x * self.s, v.y * self.s,
                      (v.x + v.w) * self.s, (v.y + v.h) * self.s)
        self._enter_edit()

    def last_region(self):
        reg = self.cfg.get("last_region")
        if not (isinstance(reg, (list, tuple)) and len(reg) == 4):
            return None
        try:
            x1, y1, x2, y2 = (int(v) for v in reg)
        except (TypeError, ValueError):
            return None
        x1, y1 = self._clamp_img(x1, y1)
        x2, y2 = self._clamp_img(x2, y2)
        if x2 - x1 < 5 or y2 - y1 < 5:
            return None
        return x1, y1, x2, y2

    def select_last(self):
        reg = self.last_region()
        if reg:
            self.sel = reg
            self._enter_edit()

    def _crop_handles(self):
        x1, y1, x2, y2 = self.sel
        cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
        return {"nw": (x1, y1), "n": (cx, y1), "ne": (x2, y1), "e": (x2, cy),
                "se": (x2, y2), "s": (cx, y2), "sw": (x1, y2), "w": (x1, cy)}

    def _crop_handle_at(self, x, y):
        tol = HANDLE_HIT * self.s
        best, best_d = None, tol
        for hid, (hx, hy) in self._crop_handles().items():
            d = math.hypot(x - hx, y - hy)
            if d <= best_d:
                best, best_d = hid, d
        return best

    def _item_handle_at(self, x, y):
        if not self.selected:
            return None
        tol = HANDLE_HIT * self.s
        for hid, (hx, hy) in self.selected.handles().items():
            if math.hypot(x - hx, y - hy) <= tol:
                return hid
        return None

    # ------------------------------------------------------- text editing --
    def _begin_edit(self, item, new, caret=None):
        self.edit = {"item": item, "new": new, "orig": item.text}
        self.caret = len(item.text) if caret is None else caret
        self.caret_on = True
        self.selected = None
        self.host.set_text_input(True)

    def _commit_edit(self):
        if not self.edit:
            return
        ed, self.edit = self.edit, None
        item = ed["item"]
        self.host.set_text_input(False)
        if not item.text.strip():
            if item in self.items:
                self.items.remove(item)
            if not ed["new"]:
                self._push()
        elif ed["new"] or item.text != ed["orig"]:
            self._push()

    def _insert(self, s):
        item = self.edit["item"]
        s = s.replace("\r\n", "\n").replace("\r", "\n")
        item.text = item.text[: self.caret] + s + item.text[self.caret:]
        self.caret += len(s)
        self.caret_on = True

    def on_text(self, s):
        """Committed text from the input method."""
        if self.edit and s:
            self._insert(s)
            self.host.redraw()

    def _edit_key(self, name, uni, ctrl, shift):
        item = self.edit["item"]
        text = item.text
        if name == "Escape" or (ctrl and name in ("Return", "KP_Enter")):
            self._commit_edit()
        elif name in ("Return", "KP_Enter"):
            self._insert("\n")
        elif name == "BackSpace":
            if self.caret > 0:
                item.text = text[: self.caret - 1] + text[self.caret:]
                self.caret -= 1
        elif name == "Delete":
            item.text = text[: self.caret] + text[self.caret + 1:]
        elif name == "Left":
            self.caret = max(0, self.caret - 1)
        elif name == "Right":
            self.caret = min(len(text), self.caret + 1)
        elif name == "Home":
            self.caret = text.rfind("\n", 0, self.caret) + 1
        elif name == "End":
            end = text.find("\n", self.caret)
            self.caret = len(text) if end < 0 else end
        elif name in ("Up", "Down"):
            cx, cy, ch = item.caret_rect(self.caret)
            self.caret = item.index_at(cx, cy + ch / 2 + (ch if name == "Down" else -ch))
        elif ctrl and name in ("v", "V"):
            self.host.read_clipboard_text(self.on_text)
        elif ctrl and name in ("s", "S"):
            self.finish("save_as" if shift else "save")
            return True
        elif uni and not ctrl and uni.isprintable():
            self._insert(uni)
        else:
            return False
        self.caret_on = True
        self.host.redraw()
        return True

    # -------------------------------------------------------------- props --
    def set_tool(self, tool):
        self._commit_edit()
        self.tool = tool
        if tool != "select":
            self.selected = None

    def set_color(self, color):
        color = tuple(color)
        if self.selected and self.selected.kind not in NO_COLOR_KINDS:
            self.selected.color = color
            self.colors[self._color_key(self.selected.kind)] = color
            self._push()
        elif self.edit:
            self.edit["item"].color = color
            self.colors["default"] = color
        else:
            self.colors[self._color_key(self.tool)] = color

    def set_level(self, lvl):
        grp = size_group(self._target_kind())
        if grp is None:
            return
        lvl = min(T.LEVELS - 1, max(0, lvl))
        self.levels[grp] = lvl
        if self.selected:
            if self.selected.lvl != lvl:
                self.selected.lvl = lvl
                self._push()
        elif self.edit:
            self.edit["item"].lvl = lvl

    def step_level(self, delta):
        cur = self._current_level()
        if cur is not None:
            self.set_level(cur + delta)

    def toggle_fill(self):
        if self.selected and self.selected.kind in FILL_KINDS:
            self.selected.fill = not self.selected.fill
            self.fill = self.selected.fill
            self._push()
        elif self.edit and self.edit["item"].kind in FILL_KINDS:
            self.edit["item"].fill = self.fill = not self.edit["item"].fill
        else:
            self.fill = not self.fill

    def delete_selected(self):
        if self.selected in self.items:
            self.items.remove(self.selected)
            self.selected = None
            self._push()

    def finish(self, action, **kw):
        self._commit_edit()
        self.drag = None
        if action in ("copy", "save", "save_as", "record"):
            self.save_prefs()
        self.host.finish(action, **kw)

    # ------------------------------------------------------------ pointer --
    def on_press(self, ux, uy, button=1, mods=0):
        self.pointer = (ux, uy)
        self.pointer_view = self._view_at(ux, uy)
        if button == 3:
            if self.phase == "select":
                self.finish("cancel")
            else:
                self._commit_edit()
                self.selected = None
                self.host.redraw()
            return
        if button != 1 or self.drag:
            return
        btn = self._button_at(ux, uy)
        x, y = self._img(ux, uy)

        if self.phase == "select":
            if btn:
                if btn.enabled:
                    self._activate(btn, mods)
            else:
                self._start_newsel(x, y)
            self.host.redraw()
            return

        if self.edit:
            item = self.edit["item"]
            if btn is None and not self._in_toolbar(ux, uy) and item.hit(x, y, 2 * self.s):
                self.caret = item.index_at(x, y)
                self.caret_on = True
                self.host.redraw()
                return
            if btn is None or not (btn.id.startswith(("color", "size")) or btn.id == "fill"):
                self._commit_edit()
                if btn is None:
                    self.host.redraw()
                    return

        if btn:
            if btn.id == "grip":
                self._start_toolbar_drag(ux, uy)
            elif btn.enabled:
                self._activate(btn, mods)
            self.host.redraw()
            return
        if self._in_toolbar(ux, uy):
            self._start_toolbar_drag(ux, uy)
            return

        hid = self._item_handle_at(x, y)
        if hid:
            self.selected.prepare_resize()
            self.drag = {"kind": "handle", "item": self.selected, "hid": hid,
                         "changed": False}
            return
        hid = self._crop_handle_at(x, y)
        if hid:
            self.selected = None
            self.drag = {"kind": "crop", "hid": hid, "orig": self.sel}
            self.host.redraw()
            return

        inside = self._in_sel(x, y)
        if self.tool == "select":
            it = self._item_at(x, y)
            if it:
                self.selected = it
                self.drag = {"kind": "move", "item": it, "lx": x, "ly": y,
                             "changed": False}
            else:
                self.selected = None
                if not inside and not self.items:
                    self._start_newsel(x, y)
            self.host.redraw()
            return
        if not inside:
            self.selected = None
            if not self.items:
                self._start_newsel(x, y)
            self.host.redraw()
            return
        self._start_tool(x, y)
        self.host.redraw()

    def _start_newsel(self, x, y):
        x, y = self._clamp_img(x, y)
        self.phase = "select"
        self.sel = None
        self.selected = None
        self.drag = {"kind": "newsel", "x0": x, "y0": y}

    def _start_toolbar_drag(self, ux, uy):
        self.drag = {"kind": "toolbar", "px": ux, "py": uy, "off": self.tb_off}

    def _start_tool(self, x, y):
        kind = self.tool
        self.selected = None
        kw = dict(color=self.colors[self._color_key(kind)], k=self.s)
        if kind == "text":
            hit = self._item_at(x, y, TEXT_KINDS)
            if hit:
                self._begin_edit(hit, new=False, caret=hit.index_at(x, y))
                return
            it = Text(x, y, lvl=self.levels["font"], fill=self.fill, **kw)
            it.y = y - it.line_height() / 2
            self.items.append(it)
            self._begin_edit(it, new=True)
        elif kind == "counter":
            it = Counter(x, y, lvl=self.levels["font"], **kw)
            self.items.append(it)
            self.drag = {"kind": "place", "item": it}
        elif kind == "bubble":
            it = Bubble(x, y, lvl=self.levels["font"], **kw)
            it.place_default()
            self.items.append(it)
            self.drag = {"kind": "bubble", "item": it, "moved": False,
                         "x0": x, "y0": y}
        else:
            grp = size_group(kind)
            lvl = self.levels[grp] if grp else 0
            it = CLASSES[kind](x, y, lvl=lvl, fill=self.fill and kind in FILL_KINDS, **kw)
            self.items.append(it)
            self.drag = {"kind": "create", "item": it}

    def on_motion(self, ux, uy, mods=0):
        self.pointer = (ux, uy)
        d = self.drag
        if not d:
            self.pointer_view = self._view_at(ux, uy)
            self._update_hover(ux, uy)
            self.host.redraw()
            return
        x, y = self._img(ux, uy)
        shift = bool(mods & SHIFT)
        kind = d["kind"]
        if kind == "newsel":
            self._set_sel(d["x0"], d["y0"], x, y)
        elif kind == "crop":
            self._drag_crop(d["hid"], x, y)
        elif kind == "create":
            d["item"].drag_to(x, y, shift)
        elif kind == "place":
            d["item"].x, d["item"].y = x, y
        elif kind == "bubble":
            if d["moved"] or math.hypot(x - d["x0"], y - d["y0"]) > 6 * self.s:
                d["moved"] = True
                d["item"].set_center(x, y)
        elif kind == "move":
            d["item"].translate(x - d["lx"], y - d["ly"])
            d["lx"], d["ly"] = x, y
            d["changed"] = True
        elif kind == "handle":
            d["item"].move_handle(d["hid"], x, y, shift)
            d["changed"] = True
        elif kind == "toolbar":
            self.tb_off = (d["off"][0] + ux - d["px"], d["off"][1] + uy - d["py"])
        self.host.redraw()

    def _drag_crop(self, hid, x, y):
        x, y = self._clamp_img(x, y)
        x1, y1, x2, y2 = self.sel
        m = 8
        if "n" in hid:
            y1 = min(y, y2 - m)
        if "s" in hid:
            y2 = max(y, y1 + m)
        if "w" in hid:
            x1 = min(x, x2 - m)
        if "e" in hid:
            x2 = max(x, x1 + m)
        self.sel = (int(round(x1)), int(round(y1)), int(round(x2)), int(round(y2)))

    def on_release(self, ux, uy, button=1, mods=0):
        self.pointer = (ux, uy)
        d, self.drag = self.drag, None
        if button != 1 or not d:
            self.drag = d if button != 1 else None
            return
        kind = d["kind"]
        if kind == "newsel":
            if self.sel and self.sel[2] - self.sel[0] >= 5 and self.sel[3] - self.sel[1] >= 5:
                self._enter_edit()
            else:
                self.sel = None
        elif kind == "crop":
            self.cfg["last_region"] = list(self.sel)
            self.cfg.save()
        elif kind == "create":
            it = d["item"]
            if not it.valid():
                self.items.remove(it)
            else:
                self._push()
                if it.handles():
                    self.selected = it
        elif kind == "place":
            self._push()
        elif kind == "bubble":
            self._begin_edit(d["item"], new=True)
        elif kind in ("move", "handle"):
            if d["changed"]:
                if not d["item"].valid() and d["item"] in self.items:
                    self.items.remove(d["item"])
                    self.selected = None
                self._push()
        self._update_hover(ux, uy)
        self.host.redraw()

    def on_scroll(self, steps):
        """Wheel: positive `steps` = scroll up = thicker / larger."""
        if self.phase == "edit" and steps:
            self.step_level(1 if steps > 0 else -1)
            self.host.redraw()

    # ----------------------------------------------------------- keyboard --
    def on_key(self, name, uni="", mods=0):
        ctrl, shift = bool(mods & CTRL), bool(mods & SHIFT)
        if self.edit:
            return self._edit_key(name, uni, ctrl, shift)
        key = name.lower() if len(name) == 1 else name
        handled = True
        if name == "Escape":
            if self.drag:
                self._cancel_drag()
            elif self.phase == "edit" and self.selected:
                self.selected = None
            else:
                self.finish("cancel")
                return True
        elif self.phase == "select":
            if name in ("Return", "KP_Enter", "space") or key == "f":
                self.select_view()
            elif key == "l":
                self.select_last()
            else:
                handled = False
        elif ctrl:
            if key == "z":
                self.redo() if shift else self.undo()
            elif key == "y":
                self.redo()
            elif key == "c":
                self.finish("copy")
                return True
            elif key == "s":
                self.finish("save_as" if shift else "save")
                return True
            elif key == "r":
                self.finish("record")
                return True
            else:
                handled = False
        elif name in ("Return", "KP_Enter"):
            self.finish("copy")
            return True
        elif name in ("Delete", "BackSpace"):
            self.delete_selected()
        elif name == "bracketleft":
            self.step_level(-1)
        elif name == "bracketright":
            self.step_level(1)
        elif name in ("Left", "Right", "Up", "Down"):
            if self.selected:
                step = (10 if shift else 1) * self.s
                dx = {"Left": -step, "Right": step}.get(name, 0)
                dy = {"Up": -step, "Down": step}.get(name, 0)
                self.selected.translate(dx, dy)
                self._push()
        elif key in "12345678" and len(key) == 1:
            self.set_color(T.PALETTE[int(key) - 1])
        elif key == "g":
            self.toggle_fill()
        elif key in TOOL_KEYS:
            self.set_tool(TOOL_KEYS[key])
        else:
            handled = False
        if handled:
            if self.pointer:
                self._update_hover(*self.pointer)
            self.host.redraw()
        return handled

    def _cancel_drag(self):
        d, self.drag = self.drag, None
        kind = d["kind"]
        if kind in ("create", "place", "bubble"):
            if d["item"] in self.items:
                self.items.remove(d["item"])
        elif kind == "newsel":
            self.sel = None
        elif kind == "crop":
            self.sel = d["orig"]
        elif kind in ("move", "handle"):
            self._restore()
        elif kind == "toolbar":
            self.tb_off = d["off"]

    # ------------------------------------------------------------ buttons --
    def _activate(self, btn, mods=0):
        bid = btn.id
        if bid.startswith("tool:"):
            self.set_tool(bid[5:])
        elif bid == "color:custom":
            self.host.pick_color(self.custom_color or self._current_color(),
                                 self._custom_color_chosen)
        elif bid.startswith("color:"):
            self.set_color(T.PALETTE[int(bid[6:])])
        elif bid.startswith("size:"):
            self.set_level(int(bid[5:]))
        elif bid == "fill":
            self.toggle_fill()
        elif bid == "undo":
            self.undo()
        elif bid == "redo":
            self.redo()
        elif bid == "cancel":
            self.finish("cancel")
        elif bid == "save":
            self.finish("save_as" if mods & SHIFT else "save")
        elif bid == "copy":
            self.finish("copy")
        elif bid == "record":
            self.finish("record")
        elif bid == "full":
            self.select_view()
        elif bid == "last":
            self.select_last()
        elif bid.startswith("delay:"):
            self.finish("delay", seconds=int(bid[6:]))

    def _custom_color_chosen(self, color):
        if color:
            self.custom_color = tuple(color)
            self.set_color(self.custom_color)
            self.host.redraw()

    def _buttons(self):
        if self.phase == "edit" and self.sel:
            return self._toolbar()[1]
        if self.phase == "select" and not self.drag:
            return self._capture_bar()[1]
        return []

    def _button_at(self, ux, uy):
        for b in self._buttons():
            if b.contains(ux, uy):
                return b
        return None

    def _in_toolbar(self, ux, uy):
        if self.phase != "edit" or not self.sel:
            return False
        (px, py, pw, ph), _btns, _seps = self._toolbar()
        return px <= ux <= px + pw and py <= uy <= py + ph

    def _update_hover(self, ux, uy):
        btn = self._button_at(ux, uy)
        self.hover = btn.id if btn else None
        if btn:
            cursor = "grab" if btn.id == "grip" else "default"
        elif self.phase == "select":
            cursor = "crosshair"
        elif self._in_toolbar(ux, uy):
            cursor = "default"
        else:
            x, y = self._img(ux, uy)
            hid = self._item_handle_at(x, y)
            crop = None if hid else self._crop_handle_at(x, y)
            if hid:
                cursor = RESIZE_CURSORS.get(hid, "move")
            elif crop:
                cursor = RESIZE_CURSORS[crop]
            elif self.tool == "select":
                cursor = "move" if self._item_at(x, y) else "default"
            elif not self._in_sel(x, y):
                cursor = "crosshair" if not self.items else "default"
            elif self.tool == "text":
                cursor = "text"
            else:
                cursor = "crosshair"
        self.host.set_cursor(cursor)

    # ------------------------------------------------------------- layout --
    def _toolbar(self):
        """Editor toolbar -> ((x, y, w, h), [Btn], [(sep_x, row_y)])."""
        target = self._target_kind()
        grp = size_group(target)
        row1 = [("grip", 18)]
        for t in TOOLS:
            row1.append(("sep", SEP) if t is None else ("tool:" + t[0], BTN))
        row1 += [("flex", 8), ("undo", BTN), ("redo", BTN)]
        row2 = [("pad", 5)]
        row2 += [("color:%d" % i, SWATCH) for i in range(len(T.PALETTE))]
        row2 += [("color:custom", SWATCH), ("sep", SEP)]
        row2 += [("size:%d" % i, SIZEBTN) for i in range(T.LEVELS)]
        row2 += [("sep", SEP), ("fill", BTN), ("flex", 8),
                 ("cancel", BTN), ("save", BTN), ("record", BTN), ("pad", 5),
                 ("copy", 82)]
        inner = max(sum(w for _, w in row1), sum(w for _, w in row2))
        pw, ph = inner + 2 * PAD, 2 * BTN + ROWGAP + 2 * PAD

        sx1, sy1, sx2, sy2 = self._sel_ui()
        cx, cy = (sx1 + sx2) / 2, (sy1 + sy2) / 2
        v = next((v for v in self.views if v.contains(cx, cy)), self.views[0])
        gap, edge = 12, 8
        if sy2 + gap + ph <= v.y + v.h - edge:
            py = sy2 + gap
        elif sy1 - gap - ph >= v.y + edge:
            py = sy1 - gap - ph
        else:
            py = sy2 - ph - 14
        px = cx - pw / 2 + self.tb_off[0]
        py += self.tb_off[1]
        px = min(max(px, v.x + edge), v.x + v.w - pw - edge)
        py = min(max(py, v.y + edge), v.y + v.h - ph - edge)
        px, py = round(px), round(py)

        cur_color = self._current_color()
        cur_lvl = self._current_level()
        btns, seps = [], []
        for r, row in enumerate((row1, row2)):
            extra = inner - sum(w for _, w in row)
            x = px + PAD
            y = py + PAD + r * (BTN + ROWGAP)
            for bid, w in row:
                if bid == "flex":
                    w += extra
                elif bid == "sep":
                    seps.append((x + w / 2, y))
                elif bid != "pad":
                    b = Btn(bid, x, y, w, BTN)
                    if bid.startswith("tool:"):
                        b.active = bid[5:] == self.tool
                    elif bid == "color:custom":
                        b.enabled = target not in NO_COLOR_KINDS
                        b.active = (b.enabled and self.custom_color is not None
                                    and cur_color == self.custom_color
                                    and cur_color not in T.PALETTE)
                    elif bid.startswith("color:"):
                        b.enabled = target not in NO_COLOR_KINDS
                        b.active = b.enabled and T.PALETTE[int(bid[6:])] == cur_color
                    elif bid.startswith("size:"):
                        b.enabled = grp is not None
                        b.active = b.enabled and int(bid[5:]) == cur_lvl
                    elif bid == "fill":
                        b.enabled = target in FILL_KINDS
                        b.active = b.enabled and self._current_fill()
                    elif bid == "undo":
                        b.enabled = self.can_undo()
                    elif bid == "redo":
                        b.enabled = self.can_redo()
                    btns.append(b)
                x += w
        return (px, py, pw, ph), btns, seps

    def _capture_bar(self):
        """Mode bar shown before a region is picked."""
        v = self.pointer_view
        specs = [("full", "fullscreen", "Full screen"),
                 ("last", "last", "Last region"),
                 None,
                 ("clock", None, None),
                 ("delay:3", None, "3s"), ("delay:5", None, "5s"),
                 ("delay:10", None, "10s"),
                 None,
                 ("cancel", "close", None)]
        widths = []
        for sp in specs:
            if sp is None:
                widths.append(SEP)
            elif sp[0] == "clock":
                widths.append(26)
            elif sp[1] and sp[2]:
                widths.append(text_size(sp[2], 13, 500)[0] + 46)
            elif sp[2]:
                widths.append(text_size(sp[2], 13, 500)[0] + 20)
            else:
                widths.append(BTN)
        pw = sum(widths) + 2 * PAD
        ph = BTN + 2 * PAD
        px = round(v.x + (v.w - pw) / 2)
        py = round(v.y + v.h - ph - 44)
        btns, seps, x = [], [], px + PAD
        for sp, w in zip(specs, widths):
            if sp is None:
                seps.append((x + w / 2, py + PAD))
            else:
                b = Btn(sp[0], x, py + PAD, w, BTN)
                if sp[0] == "last":
                    b.enabled = self.last_region() is not None
                btns.append(b)
            x += w
        return (px, py, pw, ph), btns, seps, specs

    # ------------------------------------------------------------ drawing --
    def render_doc(self, cr):
        """Paint the capture plus all annotations, in image space."""
        cr.save()
        cr.set_source_surface(self.base, 0, 0)
        cr.paint()
        cr.restore()
        self._render_items(cr)

    def _render_items(self, cr, overlay=False):
        ctx = RenderCtx(self.base, self.effects, overlay)
        n = 0
        for it in self.items:
            if it.kind == "counter":
                n += 1
                ctx.numbers[id(it)] = n
        for layer in (0, 1, 2):
            for it in self.items:
                if it.layer == layer:
                    cr.save()
                    cr.new_path()
                    it.draw(cr, ctx)
                    cr.restore()

    def export_surface(self):
        x1, y1, x2, y2 = self.sel
        out = cairo.ImageSurface(cairo.FORMAT_RGB24, max(1, x2 - x1), max(1, y2 - y1))
        cr = cairo.Context(out)
        cr.translate(-x1, -y1)
        self.render_doc(cr)
        out.flush()
        return out

    def export_overlay_surface(self):
        """The annotations alone on transparency, cropped to the selection.

        Used to burn them into a screen recording.  Blur / pixelate patches
        are taken from the capture, so in a video they act as fixed redactions.
        Returns None when nothing has been drawn.
        """
        if not self.items:
            return None
        x1, y1, x2, y2 = self.sel
        out = cairo.ImageSurface(cairo.FORMAT_ARGB32, max(1, x2 - x1), max(1, y2 - y1))
        cr = cairo.Context(out)
        cr.translate(-x1, -y1)
        self._render_items(cr, overlay=True)
        out.flush()
        return out

    def export_png(self):
        import io
        buf = io.BytesIO()
        self.export_surface().write_to_png(buf)
        return buf.getvalue()

    def draw(self, cr, view):
        s = self.s
        cr.save()
        cr.translate(-view.x, -view.y)
        cr.rectangle(view.x, view.y, view.w, view.h)
        cr.clip()

        cr.save()
        cr.scale(1 / s, 1 / s)
        self.render_doc(cr)
        cr.restore()

        # Dim everything that is not part of the shot.
        if self.sel:
            sx1, sy1, sx2, sy2 = self._sel_ui()
            cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
            cr.rectangle(view.x, view.y, view.w, view.h)
            cr.rectangle(sx1, sy1, sx2 - sx1, sy2 - sy1)
            cr.set_source_rgba(0, 0, 0, T.DIM_OUTSIDE)
            cr.fill()
            cr.set_fill_rule(cairo.FILL_RULE_WINDING)
            self._draw_selection_frame(cr, view, sx1, sy1, sx2, sy2)
        else:
            cr.set_source_rgba(0, 0, 0, T.DIM_IDLE)
            cr.paint()

        if self.phase == "edit" and self.sel:
            self._draw_item_handles(cr)
            self._draw_caret(cr)
            self._draw_toolbar(cr, view)
        else:
            if not self.drag and view is self.pointer_view:
                self._draw_capture_bar(cr, view)
            if self.pointer and view.contains(*self.pointer) and not self.hover:
                self._draw_crosshair(cr, view)
                self._draw_loupe(cr, view)
        cr.restore()

    def _draw_selection_frame(self, cr, view, x1, y1, x2, y2):
        w, h = x2 - x1, y2 - y1
        cr.set_line_width(1)
        cr.rectangle(x1 - 1.5, y1 - 1.5, w + 3, h + 3)
        cr.set_source_rgba(0, 0, 0, 0.45)
        cr.stroke()
        cr.rectangle(x1 - 0.5, y1 - 0.5, w + 1, h + 1)
        cr.set_source_rgb(*T.ACCENT)
        cr.stroke()

        if self.phase == "edit":
            for hid, (hx, hy) in self._crop_handles().items():
                hx, hy = hx / self.s, hy / self.s
                cr.rectangle(round(hx) - 4.5, round(hy) - 4.5, 9, 9)
                cr.set_source_rgba(0, 0, 0, 0.55)
                cr.fill()
                cr.rectangle(round(hx) - 3.5, round(hy) - 3.5, 7, 7)
                cr.set_source_rgb(*T.ACCENT)
                cr.fill()

        # Size readout, tucked above the top-left corner when there is room.
        ix1, iy1, ix2, iy2 = self.sel
        label = "%d × %d" % (ix2 - ix1, iy2 - iy1)
        tw, th = text_size(label, 12, 600)
        bw, bh = tw + 14, th + 6
        bx, by = x1, y1 - bh - 8
        tb = self._toolbar()[0] if self.phase == "edit" else None
        blocked = tb and by < tb[1] + tb[3] and by + bh > tb[1] and bx < tb[0] + tb[2] and bx + bw > tb[0]
        if by < view.y + 4 or blocked:
            bx, by = x1 + 8, y1 + 8
        bx = min(max(bx, view.x + 4), view.x + view.w - bw - 4)
        rrect(cr, bx, by, bw, bh, 5)
        cr.set_source_rgba(0.06, 0.07, 0.09, 0.9)
        cr.fill()
        draw_text(cr, label, bx + 7, by + bh / 2, 12, T.TEXT, 600, valign="middle")

    def _draw_item_handles(self, cr):
        it = self.selected
        if not it:
            return
        s = self.s
        handles = it.handles()
        if not handles or it.kind in TEXT_KINDS or it.kind in ("blur", "pixelate", "highlight"):
            # Outline things whose extent is not obvious from their handles.
            bx, by, bw, bh = it.bounds()
            cr.save()
            cr.set_line_width(1)
            cr.set_dash([4, 3])
            cr.rectangle(round(bx / s) - 2.5, round(by / s) - 2.5,
                         round(bw / s) + 5, round(bh / s) + 5)
            cr.set_source_rgba(0, 0, 0, 0.5)
            cr.stroke_preserve()
            cr.set_dash([4, 3], 3.5)
            cr.set_source_rgb(*T.ACCENT)
            cr.stroke()
            cr.restore()
        for _hid, (hx, hy) in handles.items():
            cr.new_sub_path()
            cr.arc(hx / s, hy / s, 5, 0, 2 * PI)
            cr.set_source_rgb(1, 1, 1)
            cr.fill_preserve()
            cr.set_source_rgba(0.05, 0.3, 0.2, 1)
            cr.set_line_width(1.5)
            cr.stroke()

    def _draw_caret(self, cr):
        if not self.edit:
            return
        it = self.edit["item"]
        s = self.s
        bx, by, bw, bh = it.bounds() if it.kind == "text" else it.box()
        cr.save()
        cr.set_line_width(1)
        cr.set_dash([3, 3])
        cr.rectangle(round(bx / s) - 3.5, round(by / s) - 3.5,
                     round(bw / s) + 7, round(bh / s) + 7)
        cr.set_source_rgba(1, 1, 1, 0.75)
        cr.stroke_preserve()
        cr.set_dash([3, 3], 3)
        cr.set_source_rgba(0, 0, 0, 0.6)
        cr.stroke()
        cr.restore()
        if self.caret_on:
            cx, cy, ch = it.caret_rect(self.caret)
            from .items import contrast
            ink = contrast(it.color) if (it.kind == "bubble" or it.fill) else it.color
            cr.set_source_rgb(*ink)
            cr.rectangle(cx / s - 0.75, cy / s, 1.5, ch / s)
            cr.fill()

    def _draw_btn_bg(self, cr, b, radius=7):
        if not b.enabled:
            return
        if b.active:
            rrect(cr, b.x + 1, b.y + 1, b.w - 2, b.h - 2, radius)
            cr.set_source_rgba(T.ACCENT[0], T.ACCENT[1], T.ACCENT[2], 0.17)
            cr.fill()
        elif self.hover == b.id:
            rrect(cr, b.x + 1, b.y + 1, b.w - 2, b.h - 2, radius)
            cr.set_source_rgba(*T.HOVER)
            cr.fill()

    def _draw_seps(self, cr, seps):
        cr.set_source_rgba(1, 1, 1, 0.12)
        for sx, sy in seps:
            cr.rectangle(round(sx) - 0.5, sy + 8, 1, BTN - 16)
            cr.fill()

    def _draw_toolbar(self, cr, view):
        (px, py, pw, ph), btns, seps = self._toolbar()
        if not (px < view.x + view.w and px + pw > view.x and py < view.y + view.h and py + ph > view.y):
            return
        panel(cr, px, py, pw, ph, 12, T.PANEL, T.PANEL_EDGE)
        # Hairline between the tool row and the property row.
        cr.rectangle(px + PAD + 2, py + PAD + BTN + ROWGAP / 2 - 0.5, pw - 2 * PAD - 4, 1)
        cr.set_source_rgba(1, 1, 1, 0.07)
        cr.fill()
        self._draw_seps(cr, seps)
        hover_btn = None
        for b in btns:
            if self.hover == b.id:
                hover_btn = b
            alpha = 1.0 if b.enabled else 0.28
            cxm, cym = b.x + b.w / 2, b.y + b.h / 2
            bid = b.id
            if bid == "grip":
                icon(cr, "grip", cxm - 9, cym - 9, 18, T.MUTED + (0.7,))
            elif bid.startswith("tool:"):
                self._draw_btn_bg(cr, b)
                col = T.ACCENT if b.active else T.TEXT
                icon(cr, bid[5:], cxm - 10, cym - 10, 20, col + (alpha,))
            elif bid == "color:custom":
                self._draw_custom_swatch(cr, b, cxm, cym, alpha)
            elif bid.startswith("color:"):
                c = T.PALETTE[int(bid[6:])]
                if b.active:
                    cr.arc(cxm, cym, 11.5, 0, 2 * PI)
                    cr.set_source_rgb(*T.ACCENT)
                    cr.set_line_width(2)
                    cr.stroke()
                cr.arc(cxm, cym, 8 if not (self.hover == bid and b.enabled) else 9, 0, 2 * PI)
                cr.set_source_rgba(c[0], c[1], c[2], alpha)
                cr.fill_preserve()
                cr.set_source_rgba(1, 1, 1, 0.28 * alpha)
                cr.set_line_width(1)
                cr.stroke()
            elif bid.startswith("size:"):
                self._draw_btn_bg(cr, b, 7)
                radius = (2.0, 3.2, 4.6, 6.2, 8.0)[int(bid[5:])]
                col = T.ACCENT if b.active else T.TEXT
                cr.arc(cxm, cym, radius, 0, 2 * PI)
                cr.set_source_rgba(col[0], col[1], col[2], alpha)
                cr.fill()
            elif bid == "copy":
                hov = self.hover == bid
                rrect(cr, b.x, b.y + 2, b.w, b.h - 4, 8)
                cr.set_source_rgb(*(tuple(min(1, c + 0.08) for c in T.ACCENT) if hov else T.ACCENT))
                cr.fill()
                icon(cr, "copy", b.x + 10, cym - 9, 18, T.ACCENT_INK, 1.8)
                draw_text(cr, "Copy", b.x + 34, cym, 13.5, T.ACCENT_INK, 700, valign="middle")
            else:
                self._draw_btn_bg(cr, b)
                name = {"cancel": "close"}.get(bid, bid)
                col = T.ACCENT if b.active else T.TEXT
                if bid == "cancel" and self.hover == bid:
                    col = T.DANGER
                elif bid == "record":
                    col = T.RECORD
                icon(cr, name, cxm - 10, cym - 10, 20, col + (alpha,))
        if hover_btn and not self.drag:
            self._draw_tooltip(cr, view, hover_btn, py, ph)

    def _draw_custom_swatch(self, cr, b, cxm, cym, alpha):
        if b.active:
            cr.arc(cxm, cym, 11.5, 0, 2 * PI)
            cr.set_source_rgb(*T.ACCENT)
            cr.set_line_width(2)
            cr.stroke()
        hues = [T.PALETTE[i] for i in (0, 1, 2, 3, 4, 5)]
        cr.set_line_width(3.2)
        n = len(hues)
        for i, c in enumerate(hues):
            cr.new_sub_path()
            cr.arc(cxm, cym, 6.9, -PI / 2 + i * 2 * PI / n, -PI / 2 + (i + 1) * 2 * PI / n + 0.03)
            cr.set_source_rgba(c[0], c[1], c[2], alpha)
            cr.stroke()
        if self.custom_color:
            cr.arc(cxm, cym, 4.2, 0, 2 * PI)
            cr.set_source_rgba(*self.custom_color, alpha)
            cr.fill()
        elif self.hover == b.id and b.enabled:
            cr.arc(cxm, cym, 2, 0, 2 * PI)
            cr.set_source_rgba(1, 1, 1, 0.9)
            cr.fill()

    def _tip_for(self, bid):
        if bid.startswith("tool:"):
            return TOOL_TIPS[bid[5:]]
        if bid.startswith("size:"):
            grp = size_group(self._target_kind())
            return (SIZE_TIPS.get(grp, "Size"), "[  ]  or scroll")
        if bid.startswith("color:") and bid != "color:custom":
            return ("", str(int(bid[6:]) + 1))
        return TIPS.get(bid)

    def _draw_tooltip(self, cr, view, b, panel_y, panel_h):
        tip = self._tip_for(b.id)
        if not tip or not (tip[0] or tip[1]):
            return
        label, key = tip
        if not label:
            return
        lw, lh = text_size(label, 12, 500)
        kw = text_size(key, 11.5, 600)[0] if key else 0
        w = lw + (kw + 22 if key else 0) + 18
        h = lh + 10
        x = b.x + b.w / 2 - w / 2
        y = panel_y + panel_h + 7
        if y + h > view.y + view.h - 4:
            y = panel_y - h - 7
        x = min(max(x, view.x + 4), view.x + view.w - w - 4)
        x, y = round(x), round(y)
        rrect(cr, x, y, w, h, 7)
        cr.set_source_rgba(0.04, 0.045, 0.06, 0.96)
        cr.fill()
        draw_text(cr, label, x + 9, y + h / 2, 12, T.TEXT, 500, valign="middle")
        if key:
            kx = x + 9 + lw + 8
            rrect(cr, kx, y + 4, kw + 12, h - 8, 4)
            cr.set_source_rgba(1, 1, 1, 0.11)
            cr.fill()
            draw_text(cr, key, kx + 6, y + h / 2, 11.5, T.MUTED, 600, valign="middle")

    def _draw_capture_bar(self, cr, view):
        (px, py, pw, ph), btns, seps, specs = self._capture_bar()
        hint = "Drag to select an area to capture or record"
        tw, th = text_size(hint, 13, 500)
        hx, hy = view.x + view.w / 2, py - 14
        rrect(cr, hx - tw / 2 - 12, hy - th - 6, tw + 24, th + 10, (th + 10) / 2)
        cr.set_source_rgba(0.04, 0.045, 0.06, 0.72)
        cr.fill()
        draw_text(cr, hint, hx, hy - th - 1, 13, T.TEXT, 500, align="center")

        panel(cr, px, py, pw, ph, 12, T.PANEL, T.PANEL_EDGE)
        self._draw_seps(cr, seps)
        by_id = {sp[0]: sp for sp in specs if sp}
        hover_btn = None
        for b in btns:
            _id, ico, label = by_id[b.id]
            alpha = 1.0 if b.enabled else 0.3
            cym = b.y + b.h / 2
            if b.id == "clock":
                icon(cr, "clock", b.x + b.w / 2 - 9, cym - 9, 18, T.MUTED)
                continue
            if self.hover == b.id:
                hover_btn = b
            self._draw_btn_bg(cr, b)
            col = T.TEXT
            if b.id == "cancel" and self.hover == b.id:
                col = T.DANGER
            if ico and label:
                icon(cr, ico, b.x + 10, cym - 10, 20, col + (alpha,))
                draw_text(cr, label, b.x + 36, cym, 13, col + (alpha,), 500, valign="middle")
            elif label:
                draw_text(cr, label, b.x + b.w / 2, cym, 13, col + (alpha,), 600,
                          align="center", valign="middle")
            else:
                icon(cr, ico, b.x + b.w / 2 - 10, cym - 10, 20, col + (alpha,))
        if hover_btn and hover_btn.enabled:
            self._draw_tooltip(cr, view, hover_btn, py, ph)

    def _draw_crosshair(self, cr, view):
        if self.drag:
            return
        ux, uy = self.pointer
        cr.set_source_rgba(1, 1, 1, 0.28)
        cr.rectangle(view.x, math.floor(uy), view.w, 1)
        cr.rectangle(math.floor(ux), view.y, 1, view.h)
        cr.fill()

    def _draw_loupe(self, cr, view):
        """Magnifier that follows the pointer while choosing a region."""
        ux, uy = self.pointer
        s = self.s
        ix = min(self.W - 1, max(0, int(ux * s)))
        iy = min(self.H - 1, max(0, int(uy * s)))
        radius, zoom, off = 56, 8, 26
        if self.drag and self.sel:
            label = "%d × %d" % (self.sel[2] - self.sel[0], self.sel[3] - self.sel[1])
        else:
            label = "%d, %d" % (ix, iy)
        tw, th = text_size(label, 12, 600)
        cx, cy = ux + off + radius, uy + off + radius
        if cx + radius + 6 > view.x + view.w:
            cx = ux - off - radius
        if cy + radius + th + 20 > view.y + view.h:
            cy = uy - off - radius - th - 12

        cr.save()
        cr.arc(cx, cy, radius, 0, 2 * PI)
        cr.clip()
        cr.set_source_rgb(0.05, 0.05, 0.06)
        cr.paint()
        cr.translate(cx, cy)
        cr.scale(zoom, zoom)
        cr.translate(-(ix + 0.5), -(iy + 0.5))
        cr.set_source_surface(self.base, 0, 0)
        cr.get_source().set_filter(cairo.FILTER_NEAREST)
        cr.paint()
        cr.restore()

        half = zoom / 2
        cr.set_line_width(1)
        cr.set_source_rgba(T.ACCENT[0], T.ACCENT[1], T.ACCENT[2], 0.55)
        cr.rectangle(cx - radius, cy - 0.5, radius - half, 1)
        cr.rectangle(cx + half, cy - 0.5, radius - half, 1)
        cr.rectangle(cx - 0.5, cy - radius, 1, radius - half)
        cr.rectangle(cx - 0.5, cy + half, 1, radius - half)
        cr.fill()
        cr.rectangle(cx - half + 0.5, cy - half + 0.5, zoom - 1, zoom - 1)
        cr.set_source_rgb(*T.ACCENT)
        cr.stroke()
        cr.arc(cx, cy, radius, 0, 2 * PI)
        cr.set_source_rgba(1, 1, 1, 0.92)
        cr.set_line_width(2)
        cr.stroke()
        cr.arc(cx, cy, radius + 1.5, 0, 2 * PI)
        cr.set_source_rgba(0, 0, 0, 0.4)
        cr.set_line_width(1)
        cr.stroke()

        bw, bh = tw + 14, th + 6
        bx, by = cx - bw / 2, cy + radius + 7
        rrect(cr, bx, by, bw, bh, 5)
        cr.set_source_rgba(0.06, 0.07, 0.09, 0.9)
        cr.fill()
        draw_text(cr, label, cx, by + bh / 2, 12, T.TEXT, 600, align="center", valign="middle")
