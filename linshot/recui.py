"""Screen-recording windows: the controls shown while recording and the
review window (preview, trim, save a copy, delete) shown afterwards."""

import os
import shutil

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GLib, Gtk, Pango  # noqa: E402

from . import APP_NAME  # noqa: E402


def clock(seconds, tenths=False):
    seconds = max(0.0, float(seconds))
    whole = int(seconds)
    text = "%d:%02d" % (whole // 60, whole % 60)
    if whole >= 3600:
        text = "%d:%02d:%02d" % (whole // 3600, whole // 60 % 60, whole % 60)
    if tenths:
        text += ".%d" % int((seconds - whole) * 10)
    return text


def trim_range(start, end, duration):
    """Clamp a requested (start, end) to the clip; None when nothing is cut."""
    duration = max(0.0, float(duration))
    start = min(max(0.0, float(start)), duration)
    end = min(max(0.0, float(end)), duration)
    if end - start < 0.2:
        return None                     # too short to be a clip
    if start < 0.05 and duration - end < 0.05:
        return None                     # the whole thing: nothing to do
    return start, end


def _margins(widget, px):
    for side in ("top", "bottom", "start", "end"):
        getattr(widget, "set_margin_" + side)(px)


class RecordWindow(Gtk.ApplicationWindow):
    """Countdown, timer and pause / stop / discard buttons."""

    def __init__(self, app, recorder, countdown=3, hide=True):
        super().__init__(application=app, title="%s recording" % APP_NAME, resizable=False)
        self.app = app
        self.recorder = recorder
        self.count = max(0, int(countdown))
        self._tick = 0
        self._closing = False

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        _margins(box, 20)
        self.set_child(box)

        self.time = Gtk.Label(label="\u2026")
        self.time.add_css_class("title-1")
        self.time.add_css_class("numeric")
        box.append(self.time)

        self.status = Gtk.Label(label="Choose the screen to share in the system dialog.",
                                wrap=True, justify=Gtk.Justification.CENTER,
                                max_width_chars=38)
        self.status.add_css_class("dim-label")
        box.append(self.status)

        row = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER)
        box.append(row)
        self.pause_btn = Gtk.Button(label="Pause", sensitive=False)
        self.pause_btn.connect("clicked", self._on_pause)
        row.append(self.pause_btn)
        self.stop_btn = Gtk.Button(label="Stop & save", sensitive=False)
        self.stop_btn.add_css_class("suggested-action")
        self.stop_btn.connect("clicked", lambda _b: self.app.record_stop())
        row.append(self.stop_btn)
        self.discard_btn = Gtk.Button(label="Discard")
        self.discard_btn.add_css_class("destructive-action")
        self.discard_btn.connect("clicked", lambda _b: self.app.record_discard())
        row.append(self.discard_btn)

        self.hide_check = Gtk.CheckButton(
            label="Minimise this window while recording", active=bool(hide),
            halign=Gtk.Align.CENTER)
        box.append(self.hide_check)

        self.connect("close-request", self._on_close)

    # The app drives these -------------------------------------------------
    def begin_countdown(self):
        if self.count <= 0:
            self._go()
            return
        self._show_count()
        self._tick = GLib.timeout_add(1000, self._count_tick)

    def _show_count(self):
        self.time.set_label(str(self.count))
        self.status.set_label("Recording starts in a moment.\n"
                              "Press Print Screen at any time to stop.")

    def _count_tick(self):
        self.count -= 1
        if self.count > 0:
            self._show_count()
            return GLib.SOURCE_CONTINUE
        self._tick = 0
        self._go()
        return GLib.SOURCE_REMOVE

    def _go(self):
        hide = self.hide_check.get_active()
        self.hide_check.set_visible(False)
        self.pause_btn.set_sensitive(True)
        self.stop_btn.set_sensitive(True)
        self.app.record_begin(hide)
        self._tick = GLib.timeout_add(250, self._time_tick)
        self._time_tick()
        if hide:
            self.minimize()

    def _time_tick(self):
        rec = self.recorder
        text = clock(rec.elapsed())
        self.time.set_label(text)
        paused = rec.state == "paused"
        self.status.set_label("Paused" if paused else
                              "Recording \u2014 press Print Screen to stop.")
        self.set_title("%s %s \u2013 %s" % ("\u23F8" if paused else "\u23FA", text, APP_NAME))
        return GLib.SOURCE_CONTINUE

    def show_saving(self):
        self._stop_tick()
        for btn in (self.pause_btn, self.stop_btn, self.discard_btn):
            btn.set_sensitive(False)
        self.status.set_label("Saving\u2026")

    def _on_pause(self, _btn):
        rec = self.recorder
        if rec.state == "recording":
            rec.pause()
            self.pause_btn.set_label("Resume")
        elif rec.state == "paused":
            rec.resume()
            self.pause_btn.set_label("Pause")
        self._time_tick()

    def _stop_tick(self):
        if self._tick:
            GLib.source_remove(self._tick)
            self._tick = 0

    def _on_close(self, *_a):
        if self._closing:
            return False
        # Closing the window means "I am done": keep what was recorded.
        if self.recorder.state in ("recording", "paused"):
            self.app.record_stop()
        elif self.recorder.state != "stopping":
            self.app.record_discard()
        return True

    def close_for_good(self):
        self._closing = True
        self._stop_tick()
        self.destroy()


class ReviewWindow(Gtk.ApplicationWindow):
    """Play the finished recording; trim it, save a copy or delete it."""

    def __init__(self, app, path, trim, notify):
        super().__init__(application=app, title=os.path.basename(path))
        self.path = path
        self._trim = trim               # record.trim
        self._notify = notify
        self._cancel_trim = None
        self.start = None               # None = from the beginning
        self.end = None                 # None = to the end
        self.set_default_size(880, 640)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        _margins(box, 12)
        self.set_child(box)

        self.video = Gtk.Video(vexpand=True, hexpand=True, autoplay=False, loop=False)
        self.video.set_file(Gio.File.new_for_path(path))
        box.append(self.video)

        trim_row = Gtk.Box(spacing=8)
        box.append(trim_row)
        trim_row.append(Gtk.Label(label="Trim:"))
        self.start_btn = Gtk.Button(
            label="Start here", tooltip_text="Cut everything before the current position")
        self.start_btn.connect("clicked", self._on_mark, "start")
        trim_row.append(self.start_btn)
        self.end_btn = Gtk.Button(
            label="End here", tooltip_text="Cut everything after the current position")
        self.end_btn.connect("clicked", self._on_mark, "end")
        trim_row.append(self.end_btn)
        self.range_label = Gtk.Label(xalign=0, hexpand=True)
        self.range_label.add_css_class("dim-label")
        self.range_label.add_css_class("numeric")
        trim_row.append(self.range_label)
        self.reset_btn = Gtk.Button(label="Reset")
        self.reset_btn.connect("clicked", self._on_reset)
        trim_row.append(self.reset_btn)
        self.apply_btn = Gtk.Button(label="Apply trim")
        self.apply_btn.add_css_class("suggested-action")
        self.apply_btn.connect("clicked", self._on_apply)
        trim_row.append(self.apply_btn)

        row = Gtk.Box(spacing=8)
        box.append(row)
        self.delete_btn = Gtk.Button(label="Delete")
        self.delete_btn.add_css_class("destructive-action")
        self.delete_btn.connect("clicked", self._on_delete)
        row.append(self.delete_btn)
        self.where = Gtk.Label(label=path, xalign=0, hexpand=True, selectable=True,
                               ellipsize=Pango.EllipsizeMode.START)
        self.where.add_css_class("dim-label")
        row.append(self.where)
        folder_btn = Gtk.Button(label="Show in folder")
        folder_btn.connect("clicked", self._on_show)
        row.append(folder_btn)
        self.copy_btn = Gtk.Button(label="Save a copy\u2026")
        self.copy_btn.connect("clicked", self._on_save_copy)
        row.append(self.copy_btn)
        done_btn = Gtk.Button(label="Done")
        done_btn.connect("clicked", lambda _b: self.close())
        row.append(done_btn)

        self.connect("close-request", self._on_close)
        self._refresh()

    # --------------------------------------------------------------- state --
    def _stream(self):
        return self.video.get_media_stream()

    def duration(self):
        stream = self._stream()
        return stream.get_duration() / 1e6 if stream else 0.0

    def position(self):
        stream = self._stream()
        return stream.get_timestamp() / 1e6 if stream else 0.0

    def _range(self):
        dur = self.duration()
        return trim_range(self.start or 0.0, dur if self.end is None else self.end, dur)

    def _refresh(self, message=None):
        rng = self._range()
        if message:
            text = message
        elif rng:
            text = "Keep %s \u2013 %s  (%s)" % (clock(rng[0], True), clock(rng[1], True),
                                               clock(rng[1] - rng[0], True))
        elif self.start is not None or self.end is not None:
            text = "That range is too short."
        else:
            text = "Play or seek to a point, then mark where the clip starts and ends."
        self.range_label.set_label(text)
        busy = self._cancel_trim is not None
        self.apply_btn.set_sensitive(bool(rng) and not busy)
        self.reset_btn.set_sensitive((self.start is not None or self.end is not None)
                                     and not busy)
        for btn in (self.start_btn, self.end_btn, self.delete_btn, self.copy_btn):
            btn.set_sensitive(not busy)

    # ------------------------------------------------------------- actions --
    def _on_mark(self, _btn, which):
        pos = self.position()
        if which == "start":
            self.start = pos
            if self.end is not None and self.end <= pos:
                self.end = None
        else:
            self.end = pos
            if self.start is not None and self.start >= pos:
                self.start = None
        self._refresh()

    def _on_reset(self, _btn):
        self.start = self.end = None
        self._refresh()

    def _on_apply(self, _btn):
        rng = self._range()
        if not rng or self._cancel_trim:
            return
        stem, ext = os.path.splitext(self.path)
        tmp = "%s.trim-%d%s" % (stem, os.getpid(), ext)
        self.video.set_file(None)           # let go of the file being replaced

        def done(path, error):
            self._cancel_trim = None
            if path:
                try:
                    os.replace(path, self.path)
                except OSError as exc:
                    path, error = None, "Could not trim: %s" % exc
            if getattr(error, "cancelled", False):
                return                      # the window is closing
            self.start = self.end = None
            self.video.set_file(Gio.File.new_for_path(self.path))
            self._refresh("Trimmed." if path else str(error))

        self._cancel_trim = self._trim(self.path, tmp, rng[0], rng[1], done)
        if self._cancel_trim is not None:
            self._refresh("Trimming\u2026")

    def _on_delete(self, _btn):
        self.video.set_file(None)
        try:
            os.unlink(self.path)
        except OSError as exc:
            self._refresh("Could not delete: %s" % exc)
            return
        self._notify("Recording deleted", self.path, "user-trash")
        self.close()

    def _on_show(self, _btn):
        uri = Gio.File.new_for_path(self.path).get_uri()
        try:
            bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            bus.call("org.freedesktop.FileManager1", "/org/freedesktop/FileManager1",
                     "org.freedesktop.FileManager1", "ShowItems",
                     GLib.Variant("(ass)", ([uri], "")), None,
                     Gio.DBusCallFlags.NONE, -1, None, None)
        except GLib.Error:
            Gio.AppInfo.launch_default_for_uri(
                Gio.File.new_for_path(os.path.dirname(self.path)).get_uri(), None)

    def _on_save_copy(self, _btn):
        dialog = Gtk.FileDialog(title="Save a copy", modal=True)
        dialog.set_initial_name(os.path.basename(self.path))
        dialog.set_initial_folder(Gio.File.new_for_path(os.path.dirname(self.path)))
        ext = os.path.splitext(self.path)[1]

        def done(dlg, res):
            try:
                target = dlg.save_finish(res).get_path()
            except GLib.Error:
                return
            if not target:
                return
            if not target.lower().endswith(ext.lower()):
                target += ext
            if os.path.abspath(target) == os.path.abspath(self.path):
                return
            try:
                shutil.copy2(self.path, target)
            except OSError as exc:
                self._refresh("Could not save the copy: %s" % exc)
                return
            self._refresh("Copy saved to %s" % target)

        dialog.save(self, None, done)

    def _on_close(self, *_a):
        if self._cancel_trim:
            cancel, self._cancel_trim = self._cancel_trim, None
            cancel()
        self.video.set_file(None)
        return False
