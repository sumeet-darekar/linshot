"""Render a few frames of a scripted session to PNG files for eyeballing.

    python3 tests/render_demo.py OUT_DIR
"""

import os
import sys

from harness import click, click_button, drag, frame, new_session, type_text

out = sys.argv[1] if len(sys.argv) > 1 else "."
os.makedirs(out, exist_ok=True)

sess, host = new_session()

# 1. shutter just opened, pointer over the document
sess.on_motion(640, 420)
frame(sess, os.path.join(out, "01_shutter.png"))

# 2. mid-drag
sess.on_motion(240, 150)
sess.on_press(240, 150)
sess.on_motion(900, 560)
frame(sess, os.path.join(out, "02_dragging.png"))
sess.on_motion(1140, 770)
sess.on_release(1140, 770)

# 3. annotate
sess.set_tool("rect")
drag(sess, 262, 205, 560, 262)
sess.set_tool("arrow")
drag(sess, 820, 240, 590, 232)
sess.set_tool("highlight")
drag(sess, 268, 322, 800, 350)
sess.set_tool("underline")
drag(sess, 384, 311, 478, 311)
sess.set_tool("blur")
drag(sess, 420, 358, 640, 388)
sess.set_tool("pixelate")
drag(sess, 346, 434, 560, 464)
sess.set_tool("ellipse")
sess.set_color((0.23, 0.51, 0.96))
drag(sess, 500, 490, 600, 720)
sess.set_tool("pencil")
sess.set_color((0.18, 0.80, 0.44))
sess.on_motion(700, 600)
sess.on_press(700, 600)
import math
for i in range(60):
    sess.on_motion(700 + i * 5, 600 + 30 * math.sin(i / 5))
sess.on_release(1000, 600)
sess.set_tool("counter")
sess.set_color((1.0, 0.30, 0.31))
click(sess, 300, 560)
click(sess, 410, 520)
click(sess, 740, 490)
sess.set_tool("bubble")
drag(sess, 655, 500, 900, 440)
type_text(sess, "Biggest quarter\nso far")
sess.on_key("Escape")
sess.set_tool("text")
click(sess, 840, 660)
type_text(sess, "Needs review")
frame(sess, os.path.join(out, "03_editing_text.png"))
sess.on_key("Escape")
sess.set_tool("line")
drag(sess, 840, 700, 1040, 700)
frame(sess, os.path.join(out, "04_annotated.png"))

# 4. hover a tool to show the tooltip, with an item selected
for b in sess._buttons():
    if b.id == "tool:blur":
        sess.on_motion(b.x + 10, b.y + 10)
frame(sess, os.path.join(out, "05_tooltip.png"))

# 5. export
with open(os.path.join(out, "06_export.png"), "wb") as fh:
    fh.write(sess.export_png())

# 6. full-screen selection: toolbar has to sit inside
sess2, _ = new_session()
sess2.on_motion(500, 500)
sess2.on_key("Return")
sess2.set_tool("text")
sess2.toggle_fill()
click(sess2, 1300, 760)
type_text(sess2, "Filled label")
sess2.on_key("Escape")
sess2.set_tool("select")
click(sess2, 1320, 765)
frame(sess2, os.path.join(out, "07_fullscreen.png"))

print("ok", [i.kind for i in sess.items])
