"""Recorder tests against a synthetic video source:  python3 tests/test_record.py

The portal / PipeWire half needs a real desktop and a person to approve the
share, so these drive everything after it: cropping, the annotation overlay,
encoding, pause/resume and finalising the file.
"""

import os
import re
import subprocess
import sys
import tempfile
import traceback

import cairo

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from gi.repository import GLib  # noqa: E402

from linshot import record  # noqa: E402

# Small and clock-stamped, like the real PipeWire stream: the timings below
# then hold even when the machine is busy.
SIZE = (640, 360)
SOURCE = ("videotestsrc is-live=true do-timestamp=true pattern=smpte ! "
          "video/x-raw,format=BGRx,width=%d,height=%d,framerate=15/1" % SIZE)
TMP = tempfile.mkdtemp(prefix="linshot-rec-")


def run(plan, region=(0, 0) + SIZE, overlay=None, fmt=None, name="out"):
    """Record following `plan`, a list of (delay_ms, method_name) steps."""
    fmt = record.pick_format(fmt)
    out = os.path.join(TMP, "%s.%s" % (name, fmt["ext"]))
    rec = record.Recorder(region, out, overlay_png=overlay, fmt=fmt, test_source=SOURCE)
    rec._stream_size = SIZE
    loop = GLib.MainLoop()
    result = {}

    def done(path, error):
        result.update(path=path, error=error)
        loop.quit()

    def step(i):
        if i >= len(plan):
            rec.stop(done)
            return False
        delay, action = plan[i]
        getattr(rec, action)()
        GLib.timeout_add(delay, step, i + 1)
        return False

    def ready(error):
        assert error is None, error
        step(0)

    rec.prepare(ready)
    GLib.timeout_add_seconds(30, loop.quit)
    loop.run()
    result["rec"] = rec
    return result


def probe(path):
    """(width, height, seconds) according to gst-discoverer."""
    text = subprocess.run(["gst-discoverer-1.0", "-v", path], capture_output=True,
                          text=True, timeout=60).stdout
    w = int(re.search(r"Width: (\d+)", text).group(1))
    h = int(re.search(r"Height: (\d+)", text).group(1))
    hh, mm, ss = re.search(r"Duration: (\d+):(\d+):([\d.]+)", text).groups()
    return w, h, int(hh) * 3600 + int(mm) * 60 + float(ss)


def grab_frame(path, png):
    subprocess.run(["gst-launch-1.0", "-q", "filesrc", "location=" + path, "!",
                    "decodebin", "!", "videoconvert", "!", "pngenc", "snapshot=true",
                    "!", "filesink", "location=" + png], check=True, timeout=60)
    return cairo.ImageSurface.create_from_png(png)


def pixel(surface, x, y):
    data = surface.get_data()
    o = y * surface.get_stride() + x * 4
    return data[o + 2], data[o + 1], data[o]        # r, g, b


# --- pure maths ---------------------------------------------------------------

def test_crop_box():
    f = record.crop_box
    # plain 1:1 monitor at the origin
    assert f((100, 50, 640, 480), (0, 0), (1920, 1080), (1920, 1080)) == \
        (100, 50, 1180, 550, 640, 480)
    # odd sizes are trimmed to even (4:2:0 video)
    assert f((10, 10, 301, 201), (0, 0), (1920, 1080), (1920, 1080))[4:] == (300, 200)
    # whole screen: nothing to cut
    assert f((0, 0, 1920, 1080), (0, 0), (1920, 1080), (1920, 1080)) == \
        (0, 0, 0, 0, 1920, 1080)
    # second monitor to the right of the first
    assert f((2000, 100, 400, 300), (1920, 0), (1920, 1080), (1920, 1080)) == \
        (80, 100, 1440, 680, 400, 300)
    # 2x display: logical units are doubled into frame pixels
    assert f((100, 50, 640, 480), (0, 0), (1920, 1080), (3840, 2160)) == \
        (200, 100, 2360, 1100, 1280, 960)
    # region partly off the shared monitor is clipped to it
    assert f((1800, 1000, 400, 400), (0, 0), (1920, 1080), (1920, 1080)) == \
        (1800, 1000, 0, 0, 120, 80)
    # region entirely on another monitor: record the whole shared one
    assert f((2500, 100, 400, 300), (0, 0), (1920, 1080), (1920, 1080)) == \
        (0, 0, 0, 0, 1920, 1080)


def test_format_choice():
    fmt = record.pick_format()
    assert fmt is not None and fmt["ext"] in ("mp4", "webm")
    assert record.pick_format("webm")["name"] == "webm"
    assert record.pick_format("nonsense") == fmt
    assert record.missing_parts() == []


# --- real encodes ---------------------------------------------------------------

def test_records_cropped_region():
    res = run([(2000, "start")], region=(80, 40, 400, 226), name="crop")
    assert res.get("error") is None and res["path"], res
    w, h, secs = probe(res["path"])
    assert (w, h) == (400, 226) == res["rec"].frame_size
    assert 1.2 < secs < 2.6, secs
    assert abs(res["rec"].elapsed() - 2.0) < 0.4


def test_pause_leaves_no_gap():
    res = run([(1500, "start"), (3000, "pause"), (1500, "resume")], name="pause")
    assert res.get("error") is None and res["path"], res
    _w, _h, secs = probe(res["path"])
    assert 2.0 < secs < 3.8, secs            # 3 s of video, not 6 s
    assert abs(res["rec"].elapsed() - 3.0) < 0.5


def test_stop_while_paused_still_saves():
    res = run([(1500, "start"), (800, "pause")], name="stop-paused")
    assert res.get("error") is None and res["path"], res
    assert 0.7 < probe(res["path"])[2] < 2.4


def test_overlay_is_burned_in():
    png = os.path.join(TMP, "overlay.png")
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 400, 226)
    cr = cairo.Context(surf)
    cr.set_source_rgb(1, 0, 0)
    cr.rectangle(50, 50, 100, 60)
    cr.fill()
    surf.write_to_png(png)
    res = run([(1500, "start")], region=(80, 40, 400, 226), overlay=png, name="overlay")
    assert res.get("error") is None and res["path"], res
    frame = grab_frame(res["path"], os.path.join(TMP, "frame.png"))
    assert (frame.get_width(), frame.get_height()) == (400, 226)
    r, g, b = pixel(frame, 100, 80)          # inside the red box
    assert r > 200 and g < 70 and b < 70, (r, g, b)
    r, g, b = pixel(frame, 300, 150)         # outside: the test pattern shows
    assert not (r > 200 and g < 70 and b < 70), (r, g, b)
    assert not os.path.exists(png)           # temp overlay is cleaned up


def test_webm_fallback_format():
    res = run([(2000, "start")], region=(0, 0, 320, 180), fmt="webm", name="vp8")
    assert res.get("error") is None and res["path"].endswith(".webm"), res
    w, h, secs = probe(res["path"])
    assert (w, h) == (320, 180) and 1.0 < secs < 2.8, (w, h, secs)


def test_stop_when_source_is_gone_still_saves():
    # e.g. "Stop sharing" in the desktop's top bar: the source can no longer
    # end the stream itself.
    fmt = record.pick_format()
    out = os.path.join(TMP, "gone." + fmt["ext"])
    rec = record.Recorder((0, 0) + SIZE, out, fmt=fmt, test_source=SOURCE)
    rec._stream_size = SIZE
    loop = GLib.MainLoop()
    result = {}

    def done(path, error):
        result.update(path=path, error=error)
        loop.quit()

    rec.prepare(lambda error: rec.start())
    GLib.timeout_add(1500, lambda: rec.stop(done, source_alive=False) and False)
    GLib.timeout_add_seconds(30, loop.quit)
    loop.run()
    assert result.get("path") and result.get("error") is None, result
    assert 0.7 < probe(out)[2] < 2.4


def test_region_on_stream():
    rec = record.Recorder((2000, 100, 400, 300), os.path.join(TMP, "x.mp4"),
                          test_source=SOURCE)
    rec._stream_pos, rec._stream_size = (0, 0), (1920, 1080)
    assert not rec.region_on_stream()
    rec._stream_pos = (1920, 0)
    assert rec.region_on_stream()


def _trim(fmt_name):
    res = run([(4000, "start")], fmt=fmt_name, name="long-" + fmt_name)
    assert res.get("error") is None and res["path"], res
    src = res["path"]
    full = probe(src)[2]
    assert full > 3.0, full
    dst = os.path.join(TMP, "trimmed" + os.path.splitext(src)[1])
    loop = GLib.MainLoop()
    result = {}

    def done(path, error):
        result.update(path=path, error=error)
        loop.quit()

    record.trim(src, dst, 1.0, 2.5, done)
    GLib.timeout_add_seconds(40, loop.quit)
    loop.run()
    assert result.get("path") == dst and result.get("error") is None, result
    w, h, secs = probe(dst)
    # Never longer than asked for.  How much shorter depends on which frames
    # the source has: a busy machine drops some while recording.
    assert (w, h) == SIZE and 0.7 < secs < 1.8, (w, h, secs)
    return src, dst


def test_trim_mp4():
    src, dst = _trim("mp4")
    # a silly range is refused without touching anything
    bad = []
    record.trim(src, dst + ".x", 2.0, 2.0, lambda path, error: bad.append((path, error)))
    assert bad and bad[0][0] is None and bad[0][1]
    assert not os.path.exists(dst + ".x")


def test_trim_webm():
    _trim("webm")


def test_stale_restore_token_falls_back_to_asking():
    rec = record.Recorder((0, 0, 100, 100), os.path.join(TMP, "never.mp4"),
                          restore_token="stale")
    calls = []

    def fake_request(method, _signature, _args, options, on_response):
        calls.append((method, "restore_token" in options))
        if method == "CreateSession":
            on_response(0, {"session_handle": "/org/freedesktop/portal/desktop/session/t/x"})
        elif method == "SelectSources":
            on_response(2 if "restore_token" in options else 0, {})
        elif method == "Start":
            on_response(1, {})              # the user closed the share dialog

    rec._request = fake_request
    errors = []
    rec.prepare(errors.append)
    assert calls == [("CreateSession", False), ("SelectSources", True),
                     ("SelectSources", False), ("Start", False)], calls
    assert len(errors) == 1 and errors[0].cancelled and rec.state == "failed"
    assert not os.path.exists(rec.out_path)


def test_review_helpers():
    from linshot import recui
    assert recui.clock(0) == "0:00" and recui.clock(75.9) == "1:15"
    assert recui.clock(3725) == "1:02:05" and recui.clock(2.57, True) == "0:02.5"
    f = recui.trim_range
    assert f(1.0, 2.5, 4.0) == (1.0, 2.5)
    assert f(0.0, 4.0, 4.0) is None             # nothing cut
    assert f(2.0, 2.1, 4.0) is None             # too short
    assert f(-3, 99, 4.0) is None               # clamped to the whole clip
    assert f(1.0, 99, 4.0) == (1.0, 4.0)
    assert f(3.0, 1.0, 4.0) is None             # end before start


def test_cancel_leaves_no_file():
    out = os.path.join(TMP, "cancelled.mp4")
    rec = record.Recorder((0, 0) + SIZE, out, test_source=SOURCE)
    errors = []
    rec.prepare(errors.append)
    assert errors == [None] and rec.state == "ready"
    rec.start()
    rec.cancel()
    assert not os.path.exists(out) and rec.state == "failed"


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
