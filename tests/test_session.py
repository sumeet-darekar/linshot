"""Behaviour tests for the editor, run headlessly:  python3 tests/test_session.py"""

import io
import os
import sys
import tempfile
import traceback

import cairo
import numpy as np

from harness import click, click_button, drag, new_session, type_text

from linshot import theme as T
from linshot.config import Config
from linshot.session import CTRL, SHIFT

RED = T.PALETTE[0]


def pixels(surface):
    surface.flush()
    h, stride = surface.get_height(), surface.get_stride()
    arr = np.frombuffer(surface.get_data(), dtype=np.uint8).reshape(h, stride // 4, 4)
    return arr[:, : surface.get_width(), 2::-1]        # RGB


def editing(scale=1.0, region=(240, 150, 1140, 770), tool="rect", cfg=None):
    sess, host = new_session(scale, cfg=cfg)
    drag(sess, region[0], region[1], region[2], region[3])
    sess.set_tool(tool)
    return sess, host


# --- choosing the region -----------------------------------------------------

def test_drag_selects_region():
    sess, _ = new_session()
    assert sess.phase == "select" and sess.sel is None
    drag(sess, 300, 200, 700, 500)
    assert sess.phase == "edit"
    assert sess.sel == (300, 200, 700, 500)


def test_reverse_drag_is_normalised():
    sess, _ = new_session()
    drag(sess, 700, 500, 300, 200)
    assert sess.sel == (300, 200, 700, 500)


def test_tiny_drag_is_ignored():
    sess, _ = new_session()
    drag(sess, 300, 200, 302, 201)
    assert sess.phase == "select" and sess.sel is None


def test_enter_takes_whole_screen():
    sess, _ = new_session()
    sess.on_motion(10, 10)
    sess.on_key("Return")
    assert sess.phase == "edit" and sess.sel == (0, 0, 1920, 1080)


def test_selection_is_clamped_to_screen():
    sess, _ = new_session()
    drag(sess, 1800, 1000, 2400, 1500)
    assert sess.sel == (1800, 1000, 1920, 1080)


def test_right_click_and_escape_cancel():
    sess, host = new_session()
    sess.on_press(500, 500, 3)
    assert host.finished == [("cancel", {})]
    sess, host = new_session()
    sess.on_key("Escape")
    assert host.finished == [("cancel", {})]


def test_capture_bar_buttons():
    sess, host = new_session()
    sess.on_motion(500, 500)
    ids = [b.id for b in sess._buttons()]
    assert {"full", "last", "delay:3", "delay:5", "delay:10", "cancel"} <= set(ids)
    click_button(sess, "delay:5")
    assert host.finished == [("delay", {"seconds": 5})]
    sess, host = new_session()
    sess.on_motion(500, 500)
    click_button(sess, "full")
    assert sess.phase == "edit" and sess.sel == (0, 0, 1920, 1080)


def test_last_region_is_remembered():
    cfg = Config(path=None)
    sess, _ = new_session(cfg=cfg)
    sess.on_motion(500, 500)
    assert not next(b for b in sess._buttons() if b.id == "last").enabled
    drag(sess, 100, 100, 400, 300)
    sess2, _ = new_session(cfg=cfg)
    sess2.on_motion(500, 500)
    click_button(sess2, "last")
    assert sess2.phase == "edit" and sess2.sel == (100, 100, 400, 300)


def test_reselect_only_while_nothing_is_drawn():
    sess, _ = editing()
    drag(sess, 1300, 100, 1700, 400)             # outside, nothing drawn yet
    assert sess.sel == (1300, 100, 1700, 400) and sess.phase == "edit"
    drag(sess, 1350, 150, 1500, 300)             # a box
    assert len(sess.items) == 1
    drag(sess, 100, 100, 600, 500)               # outside again: must be ignored
    assert sess.sel == (1300, 100, 1700, 400) and len(sess.items) == 1


def test_crop_handles_resize_selection():
    sess, _ = editing()
    drag(sess, 1140, 770, 1000, 700)             # south-east corner
    assert sess.sel == (240, 150, 1000, 700)
    drag(sess, 240, 425, 300, 425)               # west edge
    assert sess.sel == (300, 150, 1000, 700)


# --- drawing -----------------------------------------------------------------

def test_every_tool_creates_its_item():
    for tool in ("rect", "ellipse", "line", "arrow", "underline", "highlight",
                 "blur", "pixelate", "pencil"):
        sess, _ = editing(tool=tool)
        drag(sess, 400, 300, 600, 420)
        assert [i.kind for i in sess.items] == [tool], tool
        assert sess.can_undo()


def test_click_without_drag_draws_nothing():
    for tool in ("rect", "ellipse", "line", "arrow", "blur", "highlight"):
        sess, _ = editing(tool=tool)
        click(sess, 400, 300)
        assert sess.items == [] and not sess.can_undo(), tool


def test_underline_stays_horizontal():
    sess, _ = editing(tool="underline")
    drag(sess, 400, 300, 600, 340)
    it = sess.items[0]
    assert it.y1 == it.y2 == 300 and (it.x1, it.x2) == (400, 600)


def test_shift_constrains_shapes():
    sess, _ = editing(tool="rect")
    drag(sess, 400, 300, 600, 350, mods=SHIFT)
    _, _, w, h = sess.items[0].rect()
    assert w == h == 200
    sess, _ = editing(tool="line")
    drag(sess, 400, 300, 600, 310, mods=SHIFT)
    it = sess.items[0]
    assert abs(it.y2 - it.y1) < 1e-6


def test_undo_redo():
    sess, _ = editing()
    drag(sess, 400, 300, 500, 400)
    drag(sess, 600, 300, 700, 400)
    assert len(sess.items) == 2
    sess.on_key("z", "z", CTRL)
    assert len(sess.items) == 1
    sess.on_key("z", "z", CTRL)
    assert len(sess.items) == 0 and not sess.can_undo()
    sess.on_key("Z", "Z", CTRL | SHIFT)
    sess.on_key("y", "y", CTRL)
    assert len(sess.items) == 2 and not sess.can_redo()
    sess.undo()
    drag(sess, 800, 300, 900, 400)               # new work discards the redo tail
    assert len(sess.items) == 2 and not sess.can_redo()


def test_select_move_delete():
    sess, _ = editing()
    drag(sess, 400, 300, 500, 400)
    sess.on_key("v", "v")
    assert sess.tool == "select"
    click(sess, 400, 325)                        # on the left edge of the box
    assert sess.selected is sess.items[0]
    drag(sess, 400, 325, 450, 355)               # between handles: moves it
    assert sess.items[0].rect() == (450, 330, 100, 100)
    sess.on_key("Delete")
    assert sess.items == []
    sess.undo()
    assert len(sess.items) == 1 and sess.items[0].rect() == (450, 330, 100, 100)
    sess.undo()
    assert sess.items[0].rect() == (400, 300, 100, 100)


def test_hollow_box_is_only_hit_on_its_outline():
    sess, _ = editing()
    drag(sess, 400, 300, 600, 500)
    sess.set_tool("select")
    click(sess, 500, 400)                        # middle of a hollow box
    assert sess.selected is None
    click(sess, 600, 400)
    assert sess.selected is sess.items[0]


def test_resize_with_handle_while_drawing_tool_is_active():
    sess, _ = editing()
    drag(sess, 400, 300, 500, 400)
    assert sess.selected is sess.items[0]        # fresh shapes stay selected
    drag(sess, 500, 400, 560, 470)               # its south-east handle
    assert len(sess.items) == 1
    assert sess.items[0].rect() == (400, 300, 160, 170)


def test_arrow_keys_nudge():
    sess, _ = editing()
    drag(sess, 400, 300, 500, 400)
    sess.on_key("Right")
    sess.on_key("Down", "", SHIFT)
    assert sess.items[0].rect() == (401, 310, 100, 100)


def test_properties_apply_to_selection():
    sess, _ = editing()
    drag(sess, 400, 300, 500, 400)
    it = sess.items[0]
    assert it.color == RED and not it.fill
    click_button(sess, "color:4")
    click_button(sess, "size:4")
    click_button(sess, "fill")
    assert it.color == T.PALETTE[4] and it.lvl == 4 and it.fill
    assert it.width == T.STROKE[4]
    sess.on_key("bracketleft")
    assert it.lvl == 3
    sess.on_scroll(1)
    assert it.lvl == 4
    sess.on_key("3", "3")
    assert it.color == T.PALETTE[2]
    drag(sess, 600, 300, 700, 400)               # the next box inherits them
    nxt = sess.items[1]
    assert nxt.color == T.PALETTE[2] and nxt.lvl == 4 and nxt.fill


def test_custom_colour():
    sess, _ = editing()
    click_button(sess, "color:custom")
    drag(sess, 400, 300, 500, 400)
    assert sess.items[0].color == (0.2, 0.9, 0.9)
    assert next(b for b in sess._buttons() if b.id == "color:custom").active


def test_highlighter_keeps_its_own_colour():
    sess, _ = editing(tool="highlight")
    drag(sess, 400, 300, 600, 330)
    assert sess.items[0].color == T.HIGHLIGHT_COLOR
    sess.set_tool("rect")
    drag(sess, 400, 400, 600, 450)
    assert sess.items[1].color == RED


def test_toolbar_clicks_never_draw():
    sess, _ = editing(region=(0, 0, 1920, 1080))    # toolbar sits inside the shot
    (px, py, pw, ph), _btns, _seps = sess._toolbar()
    drag(sess, px + pw - 120, py + 4, px + pw - 110, py + 6)   # empty panel area
    assert sess.items == []
    click_button(sess, "tool:arrow")
    assert sess.tool == "arrow" and sess.items == []


def test_toolbar_stays_on_screen():
    for region in [(240, 150, 1140, 770), (0, 0, 1920, 1080), (10, 10, 60, 40),
                   (1800, 1000, 1915, 1075), (0, 900, 300, 1078), (900, 0, 1000, 40)]:
        sess, _ = editing(region=region)
        (px, py, pw, ph), btns, _ = sess._toolbar()
        assert 0 <= px and px + pw <= 1920 and 0 <= py and py + ph <= 1080, region
        for b in btns:
            assert px <= b.x and b.x + b.w <= px + pw, (region, b.id)


def test_toolbar_can_be_dragged():
    sess, _ = editing()
    (px, py, _pw, _ph), _b, _s = sess._toolbar()
    grip = next(b for b in sess._buttons() if b.id == "grip")
    drag(sess, grip.x + 5, grip.y + 10, grip.x + 105, grip.y - 190)
    (nx, ny, _w, _h), _b, _s = sess._toolbar()
    assert (nx - px, ny - py) == (100, -200)


# --- text --------------------------------------------------------------------

def test_text_typing_and_commit():
    sess, host = editing(tool="text")
    click(sess, 500, 400)
    assert sess.edit and host.text_input
    type_text(sess, "Helo")
    sess.on_key("BackSpace")
    type_text(sess, "lo\nworld")
    assert sess.edit["item"].text == "Hello\nworld"
    sess.on_key("Escape")
    assert sess.edit is None and not host.text_input
    assert [i.text for i in sess.items] == ["Hello\nworld"]
    assert host.finished == []                   # Escape only left the text box
    sess.undo()
    assert sess.items == []


def test_tool_shortcuts_are_typed_while_editing_text():
    sess, _ = editing(tool="text")
    click(sess, 500, 400)
    for ch in "rab":
        assert sess.on_key(ch, ch)               # no input method in the harness
    assert sess.tool == "text" and sess.edit["item"].text == "rab"


def test_caret_navigation_and_paste():
    sess, host = editing(tool="text")
    click(sess, 500, 400)
    type_text(sess, "abc")
    sess.on_key("Home")
    type_text(sess, ">")
    sess.on_key("End")
    host.clipboard_text = "!!"
    sess.on_key("v", "v", CTRL)
    sess.on_key("Left")
    sess.on_key("Left")
    sess.on_key("Delete")
    assert sess.edit["item"].text == ">abc!"


def test_empty_text_is_dropped():
    sess, _ = editing(tool="text")
    click(sess, 500, 400)
    click(sess, 700, 500)                        # click away commits
    assert sess.items == [] and sess.edit is None and not sess.can_undo()


def test_existing_text_can_be_edited():
    sess, _ = editing(tool="text")
    click(sess, 500, 400)
    type_text(sess, "draft")
    sess.on_key("Escape")
    bx, by, bw, bh = sess.items[0].bounds()
    click(sess, bx + bw - 1, by + bh / 2)
    assert sess.edit and sess.edit["item"] is sess.items[0]
    type_text(sess, " 2")
    sess.on_key("Return", "\r", CTRL)
    assert [i.text for i in sess.items] == ["draft 2"]
    sess.undo()
    assert [i.text for i in sess.items] == ["draft"]


def test_comment_bubble():
    sess, host = editing(tool="bubble")
    drag(sess, 500, 500, 700, 400)
    assert sess.edit and sess.items[0].kind == "bubble"
    type_text(sess, "Look here")
    sess.on_key("Escape")
    b = sess.items[0]
    assert (b.tx, b.ty) == (500, 500) and b.text == "Look here"
    bx, by, bw, bh = b.box()
    assert bx < 700 < bx + bw + 60 and by < 400 + bh
    sess, _ = editing(tool="bubble")
    click(sess, 500, 500)                        # plain click: default placement
    bx, by, bw, bh = sess.items[0].box()
    assert by + bh < 500 and bx > 500


def test_step_numbers_follow_order():
    sess, _ = editing(tool="counter")
    for x in (400, 500, 600):
        click(sess, x, 400)
    assert len(sess.items) == 3
    sess.set_tool("select")
    click(sess, 400, 400)
    sess.on_key("Delete")
    assert [i.x for i in sess.items] == [500, 600]
    seen = {}
    real_draw = type(sess.items[0]).draw

    def spy(self, cr, ctx):
        seen[self.x] = ctx.numbers[id(self)]
        real_draw(self, cr, ctx)

    type(sess.items[0]).draw = spy
    try:
        surf = cairo.ImageSurface(cairo.FORMAT_RGB24, 1920, 1080)
        sess.render_doc(cairo.Context(surf))
    finally:
        type(sess.items[0]).draw = real_draw
    assert seen == {500: 1, 600: 2}              # renumbered after the delete


# --- finishing ---------------------------------------------------------------

def test_finish_actions():
    for keys, expected in [(("Return", "\r", 0), "copy"), (("c", "c", CTRL), "copy"),
                           (("s", "s", CTRL), "save"), (("S", "S", CTRL | SHIFT), "save_as")]:
        sess, host = editing()
        sess.on_key(*keys)
        assert host.finished == [(expected, {})], keys
    sess, host = editing()
    click_button(sess, "copy")
    click_button(sess, "save")
    click_button(sess, "save", SHIFT)
    click_button(sess, "cancel")
    assert [a for a, _ in host.finished] == ["copy", "save", "save_as", "cancel"]


def test_escape_backs_out_one_step_at_a_time():
    sess, host = editing()
    drag(sess, 400, 300, 500, 400)
    assert sess.selected is not None
    sess.on_key("Escape")
    assert sess.selected is None and host.finished == []
    sess.on_key("Escape")
    assert host.finished == [("cancel", {})]


def test_escape_aborts_a_drag():
    sess, _ = editing()
    sess.on_press(400, 300)
    sess.on_motion(500, 400)
    assert len(sess.items) == 1
    sess.on_key("Escape")
    assert sess.items == [] and sess.drag is None
    sess.on_release(500, 400)
    assert sess.items == [] and not sess.can_undo()


def test_finishing_commits_open_text():
    sess, host = editing(tool="text")
    click(sess, 500, 400)
    type_text(sess, "note")
    click_button(sess, "copy")
    assert host.finished == [("copy", {})] and [i.text for i in sess.items] == ["note"]


def test_export_is_cropped_and_contains_annotations():
    sess, _ = editing()
    sess.toggle_fill()
    drag(sess, 400, 300, 500, 400)
    out = sess.export_surface()
    assert (out.get_width(), out.get_height()) == (900, 620)
    px = pixels(out)
    r, g, b = (int(round(c * 255)) for c in RED)
    assert tuple(px[300 - 150 + 50, 400 - 240 + 50]) == (r, g, b)       # inside the box
    base = pixels(sess.base)
    assert tuple(px[10, 10]) == tuple(base[160, 250])                    # untouched
    png = sess.export_png()
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    again = cairo.ImageSurface.create_from_png(io.BytesIO(png))
    assert (again.get_width(), again.get_height()) == (900, 620)


def test_blur_and_pixelate_hide_detail_only_inside_their_box():
    for tool in ("blur", "pixelate"):
        sess, _ = editing(tool=tool)
        drag(sess, 400, 355, 660, 392)           # over the "account number" line
        out = pixels(sess.export_surface()).astype(int)
        base = pixels(sess.base).astype(int)[150:770, 240:1140]
        box = (slice(355 - 150, 392 - 150), slice(400 - 240, 660 - 240))
        assert base[box].std() > 25, tool        # there was text here
        assert out[box].std() < base[box].std() * 0.6, tool
        outside = np.ones(out.shape[:2], bool)
        outside[box] = False
        assert (out[outside] == base[outside]).all(), tool


def test_hidpi_scale():
    sess, _ = editing(scale=2.0, region=(240, 150, 1140, 770))
    assert sess.sel == (480, 300, 2280, 1540)    # image px = 2 x logical
    drag(sess, 400, 300, 500, 400)
    it = sess.items[0]
    assert it.rect() == (800, 600, 200, 200) and it.width == T.STROKE[1] * 2
    out = sess.export_surface()
    assert (out.get_width(), out.get_height()) == (1800, 1240)
    (px, py, pw, ph), _b, _s = sess._toolbar()   # chrome stays in logical px
    assert 0 <= px and px + pw <= 1920 and py >= 770


def test_two_monitors_share_one_coordinate_space():
    from harness import fake_desktop, RecordingHost
    from linshot.session import Session, View
    base = cairo.ImageSurface(cairo.FORMAT_RGB24, 3840, 1080)
    cr = cairo.Context(base)
    for ox in (0, 1920):
        cr.set_source_surface(fake_desktop(), ox, 0)
        cr.paint()
    views = [View(0, 0, 1920, 1080), View(1920, 0, 1920, 1080)]
    sess = Session(base, views, 1.0, Config(path=None), RecordingHost())
    drag(sess, 2200, 200, 2900, 700)             # on the right-hand monitor
    assert sess.sel == (2200, 200, 2900, 700)
    (px, py, pw, ph), _b, _s = sess._toolbar()
    assert 1920 <= px and px + pw <= 3840
    for v in views:                              # both views must draw
        surf = cairo.ImageSurface(cairo.FORMAT_RGB24, 1920, 1080)
        sess.draw(cairo.Context(surf), v)
    sess.on_motion(100, 100)
    sess2 = Session(base, views, 1.0, Config(path=None), RecordingHost())
    sess2.on_motion(2500, 500)
    sess2.on_key("Return")
    assert sess2.sel == (1920, 0, 3840, 1080)    # "full screen" = pointer's monitor


def test_preferences_persist():
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "config.json")
        sess, _ = editing(tool="arrow", cfg=Config(path))
        click_button(sess, "color:4")
        click_button(sess, "size:3")
        sess.finish("copy")
        sess2, _ = new_session(cfg=Config(path))
        assert sess2.tool == "arrow" and sess2.colors["default"] == T.PALETTE[4]
        assert sess2.levels["stroke"] == 3
        assert sess2.last_region() == (240, 150, 1140, 770)


def test_record_button_and_shortcut():
    sess, host = new_session()
    drag(sess, 300, 200, 900, 700)
    assert any(b.id == "record" for b in sess._buttons())
    click_button(sess, "record")
    assert host.finished == [("record", {})]
    sess.on_key("r", "r", CTRL)
    assert host.finished[-1] == ("record", {}) and len(host.finished) == 2
    # no selection yet: nothing to record, the key does nothing
    sess2, host2 = new_session()
    sess2.on_key("r", "r", CTRL)
    assert host2.finished == []


def test_recording_overlay_holds_only_the_annotations():
    sess, _ = new_session()
    drag(sess, 300, 200, 900, 700)
    assert sess.export_overlay_surface() is None        # nothing drawn: no overlay
    sess.set_tool("rect")
    sess.set_color((1.0, 0.0, 0.0))
    drag(sess, 400, 300, 600, 450)
    sess.set_tool("highlight")
    drag(sess, 650, 500, 800, 560)
    surf = sess.export_overlay_surface()
    assert (surf.get_width(), surf.get_height()) == (600, 500)
    data, stride = surf.get_data(), surf.get_stride()

    def rgba(x, y):
        o = y * stride + x * 4
        return data[o + 2], data[o + 1], data[o], data[o + 3]

    assert rgba(300, 5)[3] == 0                         # empty area is transparent
    r, g, b, a = rgba(100, 175)                         # left edge of the red box
    assert a == 255 and r > 200 and g < 60 and b < 60, (r, g, b, a)
    assert rgba(200, 175)[3] == 0                       # unfilled box: see-through inside
    assert 40 < rgba(425, 330)[3] < 200                 # highlighter is a translucent wash
    # the screenshot export still multiplies the highlighter into the picture
    assert sess.export_surface().get_width() == 600


def test_every_frame_state_draws():
    sess, _ = new_session()
    surf = cairo.ImageSurface(cairo.FORMAT_RGB24, 1920, 1080)

    def paint():
        sess.draw(cairo.Context(surf), sess.views[0])

    paint()
    sess.on_motion(1900, 1070)
    paint()                                      # loupe flipped into the corner
    sess.on_press(300, 200)
    sess.on_motion(500, 400)
    paint()
    sess.on_release(900, 700)
    for tool in ("rect", "ellipse", "line", "arrow", "underline", "highlight", "blur",
                 "pixelate", "pencil", "counter", "bubble", "text"):
        sess.set_tool(tool)
        sess.on_press(400, 300)
        sess.on_motion(520, 380)
        paint()
        sess.on_release(520, 380)
        if sess.edit:
            type_text(sess, "hi")
            paint()
            sess.on_key("Escape")
        paint()
    sess.set_tool("select")
    for it in list(sess.items):
        sess.selected = it
        paint()
    for b in sess._buttons():
        sess.on_motion(b.x + 2, b.y + 2)
        paint()


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items())
             if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print("ok    " + name)
        except Exception:  # noqa: BLE001
            failed += 1
            print("FAIL  " + name)
            traceback.print_exc()
    print("\n%d passed, %d failed" % (len(tests) - failed, failed))
    sys.exit(1 if failed else 0)
