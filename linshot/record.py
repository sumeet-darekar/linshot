"""Screen recording: ScreenCast portal -> PipeWire -> GStreamer -> video file.

On Wayland the only supported way to get live screen frames is the ScreenCast
portal.  It hands out a PipeWire stream of one whole monitor; the chosen
region is cut out of it with `videocrop`, and any annotations drawn in the
editor are composited on top from a transparent PNG.

The portal asks the user which screen to share the first time.  With
persist_mode it returns a restore token, so later recordings start silently.
"""

import os
import random
import time

import gi

gi.require_version("Gst", "1.0")
from gi.repository import Gio, GLib, Gst  # noqa: E402

from .capture import PORTAL_BUS, PORTAL_PATH, REQUEST_IFACE  # noqa: E402

SCREENCAST = "org.freedesktop.portal.ScreenCast"
SESSION_IFACE = "org.freedesktop.portal.Session"

# Preferred first.  {t} = encoder threads.
FORMATS = [
    {
        "name": "mp4", "ext": "mp4", "needs": ("x264enc", "mp4mux"),
        "encode": ("x264enc speed-preset=superfast pass=qual quantizer=22 "
                   "key-int-max=120 threads={t} ! video/x-h264,profile=high ! "
                   "queue ! mp4mux"),
    },
    {
        "name": "webm", "ext": "webm", "needs": ("vp8enc", "webmmux"),
        "encode": ("vp8enc cpu-used=16 max-quantizer=17 deadline=1 "
                   "keyframe-max-dist=120 threads={t} static-threshold=1000 "
                   "buffer-size=20000 ! queue ! webmmux"),
    },
]

_gst_ready = False


def _init_gst():
    global _gst_ready
    if not _gst_ready:
        Gst.init(None)
        _gst_ready = True


def _have(*elements):
    return all(Gst.ElementFactory.find(e) is not None for e in elements)


def pick_format(prefer=None):
    """The best usable output format, or None if GStreamer lacks encoders."""
    _init_gst()
    usable = [f for f in FORMATS if _have(*f["needs"])]
    for fmt in usable:
        if fmt["name"] == prefer:
            return fmt
    return usable[0] if usable else None


def missing_parts():
    """Human-readable list of what is needed but not installed."""
    _init_gst()
    missing = []
    if not _have("pipewiresrc"):
        missing.append("gstreamer1.0-pipewire")
    if not _have("videocrop", "videoconvert"):
        missing.append("gstreamer1.0-plugins-base / -good")
    if pick_format() is None:
        missing.append("a video encoder (gstreamer1.0-plugins-ugly for H.264, "
                       "or gstreamer1.0-plugins-good for WebM)")
    return missing


def crop_box(region, stream_pos, stream_size, frame_size):
    """Pixels to cut from each side of a stream frame to leave `region`.

    region       (x, y, w, h) in compositor (logical, whole-desktop) units
    stream_pos   where the shared monitor sits in that same space
    stream_size  its logical size
    frame_size   the stream's real pixel size (differs on scaled displays)

    Returns (left, top, right, bottom, width, height); width and height are
    even, as 4:2:0 video requires.  A region that misses the monitor (the user
    shared a different screen) falls back to the whole frame.
    """
    fw, fh = frame_size
    kx = fw / float(stream_size[0] or fw)
    ky = fh / float(stream_size[1] or fh)
    rx, ry, rw, rh = region
    x1 = int(round((rx - stream_pos[0]) * kx))
    y1 = int(round((ry - stream_pos[1]) * ky))
    x2 = int(round((rx + rw - stream_pos[0]) * kx))
    y2 = int(round((ry + rh - stream_pos[1]) * ky))
    x1, x2 = max(0, min(fw, x1)), max(0, min(fw, x2))
    y1, y2 = max(0, min(fh, y1)), max(0, min(fh, y2))
    if x2 - x1 < 16 or y2 - y1 < 16:
        x1, y1, x2, y2 = 0, 0, fw, fh
    w, h = (x2 - x1) & ~1, (y2 - y1) & ~1
    return x1, y1, fw - x1 - w, fh - y1 - h, w, h


class RecordError(str):
    """Error text; .cancelled is True when the user backed out themselves."""

    def __new__(cls, message, cancelled=False):
        obj = super().__new__(cls, message)
        obj.cancelled = cancelled
        return obj


class Recorder:
    """One recording.  States: idle -> preparing -> ready -> recording
    (<-> paused) -> stopping -> done | failed."""

    def __init__(self, region, out_path, overlay_png=None, fps=30, cursor=True,
                 restore_token=None, fmt=None, test_source=None):
        _init_gst()
        self.region = region
        self.out_path = out_path
        self.overlay_png = overlay_png
        self.fps = int(fps)
        self.cursor = cursor
        self.restore_token = restore_token
        self.fmt = fmt or pick_format()
        self.test_source = test_source      # gst-launch source text, for tests
        self.state = "idle"
        self.error = None
        self.frame_size = None              # (w, h) of the encoded video
        self.on_interrupted = None          # desktop ended the share, or error

        self._bus = None
        self._session = None
        self._subs = []
        self._fd = -1
        self._stream_pos = (0, 0)
        self._stream_size = None
        self._pipeline = None
        self._started = 0.0
        self._paused_at = 0.0
        self._paused_total = 0.0
        self._ended = 0.0
        self._on_done = None
        self._eos_timer = 0
        self._force_timer = 0
        self._got_eos = False

    # ------------------------------------------------------------ portal --
    def prepare(self, on_ready):
        """Negotiate the screen share and build the pipeline.

        Calls on_ready(None) when recording can start, or on_ready(RecordError).
        """
        self.state = "preparing"
        if self.fmt is None or not _have("videocrop", "videoconvert"):
            self._fail(on_ready, "Missing: " + ", ".join(missing_parts()))
            return
        if self.test_source:
            self._stream_size = self._stream_size or (1920, 1080)
            self._build(on_ready)
            return
        if not _have("pipewiresrc"):
            self._fail(on_ready, "Missing: " + ", ".join(missing_parts()))
            return
        try:
            self._bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        except GLib.Error as exc:
            self._fail(on_ready, "No session bus: %s" % exc.message)
            return

        def created(code, results):
            if code != 0 or "session_handle" not in results:
                self._fail(on_ready, "The desktop refused to start a screen share.")
                return
            self._session = results["session_handle"]
            self._subs.append(self._bus.signal_subscribe(
                PORTAL_BUS, SESSION_IFACE, "Closed", self._session, None,
                Gio.DBusSignalFlags.NONE, self._on_session_closed))
            select(self.restore_token)

        def select(token):
            options = {
                "types": GLib.Variant("u", 1),              # monitors
                "multiple": GLib.Variant("b", False),
                "cursor_mode": GLib.Variant("u", 2 if self.cursor else 1),
                "persist_mode": GLib.Variant("u", 2),       # until revoked
            }
            if token:
                options["restore_token"] = GLib.Variant("s", token)

            def selected(code, _results):
                if code != 0 and token:
                    select(None)            # a stale token must not block recording
                elif code != 0:
                    self._fail(on_ready, "Screen sharing was not allowed.", code == 1)
                else:
                    self._request("Start", "(osa{sv})", (self._session, ""), {}, started)

            self._request("SelectSources", "(oa{sv})", (self._session,), options, selected)

        def started(code, results):
            streams = results.get("streams") or []
            if code != 0 or not streams:
                self._fail(on_ready, "Screen sharing was cancelled.", code == 1)
                return
            if results.get("restore_token"):
                self.restore_token = results["restore_token"]
            node, props = streams[0]
            self._stream_pos = tuple(props.get("position") or (0, 0))
            self._stream_size = tuple(props.get("size") or ()) or None
            try:
                reply, fds = self._bus.call_with_unix_fd_list_sync(
                    PORTAL_BUS, PORTAL_PATH, SCREENCAST, "OpenPipeWireRemote",
                    GLib.Variant("(oa{sv})", (self._session, {})),
                    GLib.VariantType.new("(h)"), Gio.DBusCallFlags.NONE, -1, None, None)
                self._fd = fds.get(reply.unpack()[0])
            except GLib.Error as exc:
                self._fail(on_ready, "Could not open the video stream: %s" % exc.message)
                return
            self._build(on_ready, node)

        self._request("CreateSession", "(a{sv})", (), {
            "session_handle_token": GLib.Variant("s", "linshot_%08x" % random.getrandbits(32)),
        }, created)

    def _request(self, method, signature, args, options, on_response):
        """Call a ScreenCast method and deliver its Request.Response once."""
        bus = self._bus
        token = "linshot_%08x" % random.getrandbits(32)
        sender = bus.get_unique_name()[1:].replace(".", "_")
        path = "%s/request/%s/%s" % (PORTAL_PATH, sender, token)
        options = dict(options)
        options["handle_token"] = GLib.Variant("s", token)
        box = {}

        def response(_c, _s, _p, _i, _sig, params):
            bus.signal_unsubscribe(box["sub"])
            if self.state != "preparing":
                return                      # cancelled while the dialog was up
            code, results = params.unpack()
            on_response(code, results)

        box["sub"] = bus.signal_subscribe(PORTAL_BUS, REQUEST_IFACE, "Response", path,
                                          None, Gio.DBusSignalFlags.NONE, response)

        def called(conn, res):
            try:
                conn.call_finish(res)
            except GLib.Error as exc:
                bus.signal_unsubscribe(box["sub"])
                if self.state == "preparing":
                    on_response(2, {"error": exc.message})

        bus.call(PORTAL_BUS, PORTAL_PATH, SCREENCAST, method,
                 GLib.Variant(signature, tuple(args) + (options,)),
                 GLib.VariantType.new("(o)"), Gio.DBusCallFlags.NONE, -1, None, called)

    def _on_session_closed(self, *_a):
        # e.g. "Stop sharing" in the GNOME top bar
        self._session = None
        if self.state in ("recording", "paused", "ready", "preparing") and self.on_interrupted:
            self.on_interrupted(None)

    # ---------------------------------------------------------- pipeline --
    def _build(self, on_ready, node=None):
        if self.test_source:
            source = self.test_source
        else:
            source = ("pipewiresrc name=src do-timestamp=true keepalive-time=1000 "
                      "resend-last=true ! video/x-raw,max-framerate=%d/1" % self.fps)
        threads = max(1, min(8, os.cpu_count() or 2))
        convert = "videoconvert n-threads=%d" % min(4, threads)
        parts = [source, "videocrop name=crop"]
        if self.overlay_png:
            parts += [convert, "gdkpixbufoverlay name=overlay"]
        # The leaky queue keeps capture real-time: if the encoder falls behind
        # on a busy machine, old frames are dropped instead of stalling.
        parts += [convert, "video/x-raw,format=I420",
                  "queue leaky=downstream max-size-buffers=6 max-size-bytes=0 max-size-time=0",
                  self.fmt["encode"].format(t=threads), "filesink name=out"]
        try:
            pipeline = Gst.parse_launch(" ! ".join(parts))
        except GLib.Error as exc:
            self._fail(on_ready, "Could not build the recorder: %s" % exc.message)
            return
        if node is not None:
            src = pipeline.get_by_name("src")
            src.set_property("fd", self._fd)
            src.set_property("path", str(node))
        os.makedirs(os.path.dirname(self.out_path), exist_ok=True)
        pipeline.get_by_name("out").set_property("location", self.out_path)
        if self.overlay_png:
            pipeline.get_by_name("overlay").set_property("location", self.overlay_png)
        # The frame size is only known once the stream negotiates, so the crop
        # is filled in when the caps event passes by.
        crop = pipeline.get_by_name("crop")
        crop.get_static_pad("sink").add_probe(
            Gst.PadProbeType.EVENT_DOWNSTREAM, self._on_caps, pipeline)

        bus = pipeline.get_bus()
        bus.add_signal_watch()
        bus.connect("message::error", self._on_bus_error)
        bus.connect("message::eos", self._on_bus_eos)
        self._pipeline = pipeline
        self.state = "ready"
        on_ready(None)

    def _on_caps(self, _pad, info, pipeline):
        event = info.get_event()
        if event is None or event.type != Gst.EventType.CAPS:
            return Gst.PadProbeReturn.OK
        st = event.parse_caps().get_structure(0)
        ok_w, fw = st.get_int("width")
        ok_h, fh = st.get_int("height")
        if not (ok_w and ok_h):
            return Gst.PadProbeReturn.OK
        left, top, right, bottom, w, h = crop_box(
            self.region, self._stream_pos, self._stream_size or (fw, fh), (fw, fh))
        crop = pipeline.get_by_name("crop")
        for name, value in (("left", left), ("top", top), ("right", right), ("bottom", bottom)):
            crop.set_property(name, value)
        overlay = pipeline.get_by_name("overlay")
        if overlay is not None:
            overlay.set_property("overlay-width", w)
            overlay.set_property("overlay-height", h)
        self.frame_size = (w, h)
        return Gst.PadProbeReturn.OK

    def _on_bus_error(self, _bus, msg):
        err, _debug = msg.parse_error()
        if self.error is None:
            self.error = RecordError("Recording failed: %s" % err.message)
        if self.state == "stopping":
            self._force_eos()               # the source is gone; close the file
        elif self.on_interrupted:
            self.on_interrupted(self.error)

    def _on_bus_eos(self, _bus, _msg):
        self._got_eos = True
        if self.state == "stopping":
            self._finish()

    def region_on_stream(self):
        """False when the shared monitor is not the one the region is on."""
        if not self._stream_size:
            return True
        cx = self.region[0] + self.region[2] / 2.0 - self._stream_pos[0]
        cy = self.region[1] + self.region[3] / 2.0 - self._stream_pos[1]
        return 0 <= cx <= self._stream_size[0] and 0 <= cy <= self._stream_size[1]

    # ----------------------------------------------------------- control --
    def start(self):
        if self.state != "ready":
            return
        self._pipeline.set_state(Gst.State.PLAYING)
        self._started = time.monotonic()
        self.state = "recording"

    def pause(self):
        if self.state == "recording":
            # A paused live pipeline stops its running time, so timestamps
            # continue seamlessly after resume.
            self._pipeline.set_state(Gst.State.PAUSED)
            self._paused_at = time.monotonic()
            self.state = "paused"

    def resume(self):
        if self.state == "paused":
            self._paused_total += time.monotonic() - self._paused_at
            self._pipeline.set_state(Gst.State.PLAYING)
            self.state = "recording"

    def elapsed(self):
        """Seconds of video recorded so far (pauses excluded)."""
        if not self._started:
            return 0.0
        now = self._paused_at if self.state == "paused" else (
            self._ended if self.state in ("stopping", "done", "failed") else time.monotonic())
        return max(0.0, now - self._started - self._paused_total)

    def stop(self, on_done, source_alive=True):
        """Finish the file; calls on_done(path or None, error or None).

        Both can be set: the recording was cut short but what was captured
        is a playable file.
        """
        if self.state == "stopping":
            return
        self._on_done = on_done
        was_paused = self.state == "paused"
        if was_paused:
            self._paused_total += time.monotonic() - self._paused_at
            self.state = "recording"
        if self.state != "recording":
            self.cancel()
            on_done(None, self.error)
            return
        self._ended = time.monotonic()
        self.state = "stopping"
        if was_paused:
            self._pipeline.set_state(Gst.State.PLAYING)
        # The muxer only writes a valid file once EOS has travelled through.
        if source_alive and self.error is None:
            self._pipeline.send_event(Gst.Event.new_eos())
            self._force_timer = GLib.timeout_add(2500, self._force_eos)
        else:
            self._force_eos()
        self._eos_timer = GLib.timeout_add_seconds(12, self._finish)

    def _force_eos(self):
        """End the stream from just after the source, for when the source
        cannot do it itself (the share was stopped from the desktop)."""
        if self._force_timer:
            GLib.source_remove(self._force_timer)
            self._force_timer = 0
        if self.state == "stopping" and self._pipeline is not None and not self._got_eos:
            crop = self._pipeline.get_by_name("crop")
            crop.get_static_pad("sink").send_event(Gst.Event.new_eos())
        return GLib.SOURCE_REMOVE

    def cancel(self):
        """Abort without keeping a file."""
        self._teardown()
        try:
            os.unlink(self.out_path)
        except OSError:
            pass
        if self.state not in ("done", "failed"):
            self.state = "failed"

    def _finish(self):
        for attr in ("_eos_timer", "_force_timer"):
            if getattr(self, attr):
                GLib.source_remove(getattr(self, attr))
                setattr(self, attr, 0)
        if self.state != "stopping":
            return GLib.SOURCE_REMOVE
        self._teardown()
        # Without EOS the container was never closed and will not play.
        ok = self._got_eos and os.path.exists(self.out_path) \
            and os.path.getsize(self.out_path) > 0
        self.state = "done" if ok else "failed"
        if not ok:
            if self.error is None:
                self.error = RecordError("The recording could not be finished.")
            try:
                os.unlink(self.out_path)
            except OSError:
                pass
        done, self._on_done = self._on_done, None
        if done:
            done(self.out_path if ok else None, self.error)
        return GLib.SOURCE_REMOVE

    def _teardown(self):
        if self._pipeline is not None:
            self._pipeline.get_bus().remove_signal_watch()
            self._pipeline.set_state(Gst.State.NULL)
            self._pipeline = None
        if self._bus is not None:
            for sub in self._subs:
                self._bus.signal_unsubscribe(sub)
            self._subs = []
            if self._session:
                self._bus.call(PORTAL_BUS, self._session, SESSION_IFACE, "Close", None,
                               None, Gio.DBusCallFlags.NONE, -1, None, None)
                self._session = None
        if self._fd >= 0:
            try:
                os.close(self._fd)
            except OSError:
                pass
            self._fd = -1
        if self.overlay_png:
            try:
                os.unlink(self.overlay_png)
            except OSError:
                pass

    def _fail(self, on_ready, message, cancelled=False):
        self.error = RecordError(message, cancelled)
        self._teardown()
        self.state = "failed"
        on_ready(self.error)


def trim(src, dst, start, end, on_done):
    """Re-encode seconds [start, end) of `src` into `dst`.

    Calls on_done(dst or None, error or None).  Returns a function that
    aborts the job.
    """
    _init_gst()
    ext = os.path.splitext(dst)[1].lstrip(".").lower()
    fmt = next((f for f in FORMATS if f["ext"] == ext and _have(*f["needs"])), None)
    if fmt is None or end - start < 0.1:
        on_done(None, RecordError("Nothing to trim."))
        return lambda: None
    threads = max(1, min(8, os.cpu_count() or 2))
    try:
        pipeline = Gst.parse_launch(
            "filesrc name=in ! decodebin ! videoconvert name=conv ! "
            "video/x-raw,format=I420 ! queue ! %s ! filesink name=out"
            % fmt["encode"].format(t=threads))
    except GLib.Error as exc:
        on_done(None, RecordError("Could not trim: %s" % exc.message))
        return lambda: None
    pipeline.get_by_name("in").set_property("location", src)
    pipeline.get_by_name("out").set_property("location", dst)
    gate = pipeline.get_by_name("conv").get_static_pad("sink")
    box = {"seek_sent": False, "asked": False, "over": False}

    def finish(error):
        if box["over"]:
            return GLib.SOURCE_REMOVE
        box["over"] = True
        bus.remove_signal_watch()
        pipeline.set_state(Gst.State.NULL)
        if error is not None:
            try:
                os.unlink(dst)
            except OSError:
                pass
        on_done(dst if error is None else None, error)
        return GLib.SOURCE_REMOVE

    # Decoded frames are held back at the gate until the file has been told
    # which part to play; otherwise the first frames of the original would
    # reach the encoder before the seek does.
    def seek():
        if box["over"]:
            return GLib.SOURCE_REMOVE
        box["seek_sent"] = True
        ok = gate.push_event(Gst.Event.new_seek(
            1.0, Gst.Format.TIME, Gst.SeekFlags.FLUSH | Gst.SeekFlags.ACCURATE,
            Gst.SeekType.SET, int(start * Gst.SECOND),
            Gst.SeekType.SET, int(end * Gst.SECOND)))
        if not ok:
            finish(RecordError("Could not trim: seeking failed."))
        return GLib.SOURCE_REMOVE

    def at_gate(_pad, _info):
        if box["seek_sent"]:
            return Gst.PadProbeReturn.REMOVE
        if not box["asked"]:
            box["asked"] = True
            GLib.idle_add(seek)
        return Gst.PadProbeReturn.OK

    gate.add_probe(Gst.PadProbeType.BLOCK | Gst.PadProbeType.BUFFER, at_gate)

    def on_message(_bus, msg):
        if msg.type == Gst.MessageType.ERROR:
            err, _debug = msg.parse_error()
            finish(RecordError("Could not trim: %s" % err.message))
        elif msg.type == Gst.MessageType.EOS:
            finish(None)

    bus = pipeline.get_bus()
    bus.add_signal_watch()
    bus.connect("message", on_message)
    pipeline.set_state(Gst.State.PLAYING)
    return lambda: finish(RecordError("Trim cancelled.", cancelled=True))
