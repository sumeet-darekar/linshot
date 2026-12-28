"""GTK 4 front end: overlay windows, input plumbing, clipboard and saving."""

import argparse
import os
import shutil
import subprocess
import sys
import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402

from . import APP_ID, APP_NAME, __version__, capture  # noqa: E402
from .config import Config  # noqa: E402
from .session import ALT, CTRL, SHIFT, Session, View  # noqa: E402

CSS = "window.linshot-overlay { background: #000; }"


def _mods(state):
    m = 0
    if state & Gdk.ModifierType.SHIFT_MASK:
        m |= SHIFT
    if state & Gdk.ModifierType.CONTROL_MASK:
        m |= CTRL
    if state & Gdk.ModifierType.ALT_MASK:
        m |= ALT
    return m


def pictures_dir():
    base = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_PICTURES)
    return os.path.join(base or os.path.expanduser("~/Pictures"), "Screenshots")


def default_filename():
    return time.strftime("Screenshot from %Y-%m-%d %H-%M-%S.png")


def videos_dir():
    base = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_VIDEOS)
    return os.path.join(base or os.path.expanduser("~/Videos"), "Screencasts")


def unique_path(folder, name):
    stem, ext = os.path.splitext(name)
    path, n = os.path.join(folder, name), 1
    while os.path.exists(path):
        n += 1
        path = os.path.join(folder, "%s (%d)%s" % (stem, n, ext))
    return path


def notify(summary, body="", icon="applets-screenshooter"):
    if shutil.which("notify-send"):
        try:
            subprocess.Popen(["notify-send", "-a", APP_NAME, "-i", icon, summary, body],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
        except OSError:
            pass
    print("%s: %s %s" % (APP_NAME, summary, body), file=sys.stderr)


class OverlayWindow(Gtk.Window):
    """Borderless fullscreen window covering one monitor."""

    def __init__(self, app, session, view, monitor):
        super().__init__(application=app, title=APP_NAME, decorated=False)
        self.app, self.session, self.view = app, session, view
        self.add_css_class("linshot-overlay")
        self._cursor_name = None
        self._scroll_acc = 0.0

        self.area = Gtk.DrawingArea()
        self.area.set_hexpand(True)
        self.area.set_vexpand(True)
        self.area.set_focusable(True)
        self.area.set_draw_func(self._draw)
        self.set_child(self.area)

        # Press / drag / release for every mouse button.
        self._button = 0
        self._press = None
        drag = Gtk.GestureDrag()
        drag.set_button(0)
        drag.connect("drag-begin", self._on_drag_begin)
        drag.connect("drag-update", self._on_drag_update)
        drag.connect("drag-end", self._on_drag_end)
        drag.connect("cancel", self._on_drag_cancel)
        self.area.add_controller(drag)

        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._on_motion)
        self.area.add_controller(motion)

        scroll = Gtk.EventControllerScroll.new(Gtk.EventControllerScrollFlags.VERTICAL)
        scroll.connect("scroll", self._on_scroll)
        self.area.add_controller(scroll)

        self.keys = Gtk.EventControllerKey()
        self.keys.connect("key-pressed", self._on_key)
        self.add_controller(self.keys)
        self.im = Gtk.IMMulticontext()
        self.im.connect("commit", lambda _im, text: self.session.on_text(text))
        self.im.set_client_widget(self.area)

        self.connect("close-request", self._on_close)
        if monitor is not None:
            self.fullscreen_on_monitor(monitor)
        else:
            self.fullscreen()

    def _draw(self, _area, cr, _w, _h):
        self.session.draw(cr, self.view)

    def _on_close(self, *_a):
        self.app.finish("cancel")
        return True

    def set_text_input(self, on):
        # While typing, keys go through the input method (compose, IME...).
        if on:
            self.keys.set_im_context(self.im)
            self.im.focus_in()
        else:
            self.im.focus_out()
            self.im.reset()
            self.keys.set_im_context(None)

    def set_cursor_name(self, name):
        if name != self._cursor_name:
            self._cursor_name = name
            self.area.set_cursor(Gdk.Cursor.new_from_name(name, None))

    def _ui(self, x, y):
        return x + self.view.x, y + self.view.y

    def _on_drag_begin(self, gesture, x, y):
        self._button = gesture.get_current_button() or 1
        self._press = (x, y)
        self.area.grab_focus()
        ux, uy = self._ui(x, y)
        self.session.on_press(ux, uy, self._button,
                              _mods(gesture.get_current_event_state()))

    def _on_drag_update(self, gesture, dx, dy):
        if self._press is None:
            return
        ux, uy = self._ui(self._press[0] + dx, self._press[1] + dy)
        self.session.on_motion(ux, uy, _mods(gesture.get_current_event_state()))

    def _on_drag_end(self, gesture, dx, dy):
        if self._press is None:
            return
        ux, uy = self._ui(self._press[0] + dx, self._press[1] + dy)
        self._press = None
        self.session.on_release(ux, uy, self._button,
                                _mods(gesture.get_current_event_state()))

    def _on_drag_cancel(self, _gesture, _sequence):
        # e.g. the compositor took the pointer away mid-drag
        if self._press is not None and self.session.pointer:
            self._press = None
            px, py = self.session.pointer
            self.session.on_release(px, py, self._button, 0)

    def _on_motion(self, ctl, x, y):
        if self._press is not None:
            return                      # drags are reported by the gesture
        ux, uy = self._ui(x, y)
        self.session.on_motion(ux, uy, _mods(ctl.get_current_event_state()))

    def _on_scroll(self, _ctl, _dx, dy):
        self._scroll_acc += dy
        if abs(self._scroll_acc) >= 1:
            self.session.on_scroll(-1 if self._scroll_acc > 0 else 1)
            self._scroll_acc = 0.0
        return True

    def _on_key(self, _ctl, keyval, _keycode, state):
        name = Gdk.keyval_name(keyval) or ""
        code = Gdk.keyval_to_unicode(keyval)
        uni = chr(code) if code else ""
        return self.session.on_key(name, uni, _mods(state))


class SetupWindow(Gtk.ApplicationWindow):
    """First-run window that asks the desktop for screenshot permission.

    GNOME only shows its consent dialog to the app that owns the focused
    window, so the very first capture has to be requested from here.
    """

    def __init__(self, app, state, message=None):
        super().__init__(application=app, title=APP_NAME, resizable=False)
        self.app = app
        self.state = state
        self.set_default_size(460, -1)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        for side in ("top", "bottom", "start", "end"):
            getattr(box, "set_margin_" + side)(30)
        self.set_child(box)

        icon = Gtk.Image.new_from_icon_name(APP_ID)
        icon.set_pixel_size(72)
        box.append(icon)

        title = Gtk.Label(label="Allow %s to take screenshots" % APP_NAME)
        title.add_css_class("title-2")
        box.append(title)

        body = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER, max_width_chars=46)
        body.set_label(
            "Your desktop asks once before an app may capture the screen.\n\n"
            "Click Continue, then choose \u201cAllow\u201d in the system prompt. "
            "After that, Print Screen opens the shutter straight away.")
        box.append(body)

        self.status = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER,
                                max_width_chars=46, visible=False)
        self.status.add_css_class("dim-label")
        box.append(self.status)

        self.button = Gtk.Button(label="Continue", halign=Gtk.Align.CENTER)
        self.button.add_css_class("suggested-action")
        self.button.add_css_class("pill")
        self.button.connect("clicked", self._on_continue)
        box.append(self.button)
        self.set_default_widget(self.button)

        self.connect("close-request", self._on_close)
        if message:
            self._say(message)

    def _say(self, text):
        self.status.set_label(text)
        self.status.set_visible(bool(text))

    def _on_close(self, *_a):
        self.app.setup_closed(self)
        return False

    def _on_continue(self, _btn):
        self.button.set_sensitive(False)
        self._say("Waiting for the system prompt\u2026")
        if self.state == "no":
            capture.forget_permission()     # a stored "deny" would refuse instantly
        capture.grab(self._on_result)

    def _on_result(self, surface, error):
        if surface is not None:
            self.app.setup_granted(self)
            return
        self.state = capture.permission_state()
        if self.state == "no":
            text = ("The request was denied. Click Try again and choose "
                    "\u201cAllow\u201d in the prompt.")
        elif getattr(error, "kind", "") == "refused":
            text = ("The desktop did not show its permission prompt. Keep this "
                    "window focused and try again; if it keeps failing, run "
                    "./install.sh so the desktop knows the app.")
        else:
            text = str(error or "Capture failed.")
        self._say(text)
        self.button.set_label("Try again")
        self.button.set_sensitive(True)


class App(Gtk.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID,
                         flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.session = None
        self.windows = []
        self.busy = False
        self.cfg = None
        self.setup = None
        self._clip_hold = False
        self._clip_timer = 0
        self._blink = 0
        self._origin = (0, 0)       # top-left of the desktop in compositor units
        self.recorder = None
        self.rec_win = None
        self._debug_snapshot = os.environ.get("LINSHOT_DEBUG_SNAPSHOT")

    # ---------------------------------------------------------- lifecycle --
    def do_startup(self):
        # One identity for the portal no matter how we were launched; has to
        # happen before the first portal call on this D-Bus connection.
        capture.adopt_app_scope()
        Gtk.Application.do_startup(self)
        display = Gdk.Display.get_default()
        provider = Gtk.CssProvider()
        try:
            provider.load_from_string(CSS)
        except (AttributeError, TypeError):
            provider.load_from_data(CSS.encode())
        Gtk.StyleContext.add_provider_for_display(
            display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        display.get_clipboard().connect("changed", self._on_clipboard_changed)

    def do_command_line(self, cl):
        parser = argparse.ArgumentParser(prog="linshot", add_help=False)
        parser.add_argument("--file")
        parser.add_argument("--delay", type=float, default=0)
        try:
            opts, _rest = parser.parse_known_args(cl.get_arguments()[1:])
        except SystemExit:
            return 2
        self.begin(opts.file, opts.delay)
        return 0

    def begin(self, file=None, delay=0):
        if self.recorder is not None:
            # Print Screen during a recording ends it.
            if self.recorder.state in ("recording", "paused"):
                self.record_stop()
            elif self.rec_win:
                self.rec_win.present()
            return
        if self.busy:
            for win in self.windows + ([self.setup] if self.setup else []):
                win.present()
            return
        self.busy = True
        self.hold()
        self.cfg = Config()
        if not file and self._needs_setup():
            self._show_setup()
        elif delay > 0:
            GLib.timeout_add(int(delay * 1000), self._capture, file)
        else:
            self._capture(file)

    # -------------------------------------------------- first-run consent --
    def _needs_setup(self):
        """True when the desktop would have to ask the user first."""
        state = capture.permission_state()
        if state in ("yes", "unknown"):
            return False
        if state == "unset" and self.cfg.get("portal_needs_no_consent"):
            return False            # this desktop never stores an answer
        return True

    def _show_setup(self, message=None):
        self.setup = SetupWindow(self, capture.permission_state(), message)
        self.setup.present()

    def setup_granted(self, win):
        """The portal produced a capture from the setup window."""
        if capture.permission_state() == "unset":
            self.cfg["portal_needs_no_consent"] = True
            self.cfg.save()
        self.setup = None
        win.destroy()
        # That capture shows the setup window; take the real one once it is gone.
        GLib.timeout_add(450, self._capture, None)

    def setup_closed(self, win):
        if self.setup is win:
            self.setup = None
            self._end()

    def _capture(self, file=None):
        if file:
            try:
                surface = capture.load_png(file)
            except Exception as exc:  # noqa: BLE001
                self._on_captured(None, "Could not open %s: %s" % (file, exc))
            else:
                self._on_captured(surface, None)
        else:
            capture.grab(self._on_captured)
        return GLib.SOURCE_REMOVE

    def _on_captured(self, surface, error):
        if surface is None:
            if getattr(error, "kind", "") == "refused" and capture.permission_state() != "unknown":
                self._show_setup(str(error))
                return
            notify("Screenshot failed", str(error or ""), "dialog-error")
            self._end()
            return
        self._open(surface)

    def _open(self, surface):
        display = Gdk.Display.get_default()
        monitors = [m for m in display.get_monitors()]
        geoms = [m.get_geometry() for m in monitors]
        if geoms:
            ox = min(g.x for g in geoms)
            oy = min(g.y for g in geoms)
            total_w = max(g.x + g.width for g in geoms) - ox
            total_h = max(g.y + g.height for g in geoms) - oy
            views = [View(g.x - ox, g.y - oy, g.width, g.height) for g in geoms]
            self._origin = (ox, oy)
        else:
            total_w, total_h = surface.get_width(), surface.get_height()
            views, monitors = [View(0, 0, total_w, total_h)], [None]
        # The capture covers the whole desktop in device pixels.
        scale = surface.get_width() / float(total_w)
        if abs(surface.get_height() - total_h * scale) > 2 * scale + 2:
            scale = max(surface.get_width() / float(total_w),
                        surface.get_height() / float(total_h))

        self.session = Session(surface, views, scale, self.cfg, self)
        self.windows = [OverlayWindow(self, self.session, v, m)
                        for v, m in zip(views, monitors)]
        for win in self.windows:
            win.present()
        if self.windows:
            self.windows[0].area.grab_focus()
        if self._debug_snapshot:
            GLib.timeout_add(900, self._snapshot_and_quit)

    def _close_windows(self):
        self._stop_blink()
        for win in self.windows:
            win.destroy()
        self.windows = []
        self.session = None

    def _end(self):
        self._close_windows()
        if self.setup:
            setup, self.setup = self.setup, None
            setup.destroy()
        if self.busy:
            self.busy = False
            self.release()

    # ------------------------------------------------------ host interface --
    def redraw(self):
        for win in self.windows:
            win.area.queue_draw()

    def set_cursor(self, name):
        for win in self.windows:
            win.set_cursor_name(name)

    def set_text_input(self, on):
        for win in self.windows:
            win.set_text_input(on)
        if on:
            self._start_blink()
        else:
            self._stop_blink()

    def _start_blink(self):
        if not self._blink:
            self._blink = GLib.timeout_add(530, self._blink_tick)

    def _stop_blink(self):
        if self._blink:
            GLib.source_remove(self._blink)
            self._blink = 0

    def _blink_tick(self):
        if not self.session or not self.session.edit:
            self._blink = 0
            return GLib.SOURCE_REMOVE
        self.session.caret_on = not self.session.caret_on
        self.redraw()
        return GLib.SOURCE_CONTINUE

    def pick_color(self, current, callback):
        rgba = Gdk.RGBA()
        rgba.red, rgba.green, rgba.blue = current[:3]
        rgba.alpha = 1.0
        dialog = Gtk.ColorDialog(title="Annotation colour", with_alpha=False)

        def done(dlg, res):
            try:
                c = dlg.choose_rgba_finish(res)
            except GLib.Error:
                return
            callback((c.red, c.green, c.blue))

        dialog.choose_rgba(self.windows[0] if self.windows else None, rgba, None, done)

    def read_clipboard_text(self, callback):
        clip = Gdk.Display.get_default().get_clipboard()

        def done(c, res):
            try:
                text = c.read_text_finish(res)
            except GLib.Error:
                return
            if text:
                callback(text)

        clip.read_text_async(None, done)

    def finish(self, action, **kw):
        sess = self.session
        if sess is None:
            return
        if action == "cancel":
            self._end()
        elif action == "copy":
            self._copy(sess.export_png())
            self._end()
        elif action == "save":
            folder = self.cfg.get("save_dir") or pictures_dir()
            path = self._write(sess.export_png(), unique_path(folder, default_filename()))
            if path:
                self._end()
        elif action == "save_as":
            self._save_as(sess)
        elif action == "delay":
            # Drop the overlay, give the user time to set the scene, re-capture.
            self._close_windows()
            GLib.timeout_add(int(kw.get("seconds", 3) * 1000), self._capture, None)
        elif action == "record":
            self._record(sess)

    # ---------------------------------------------------------- recording --
    def _record(self, sess):
        """Record the selected area as video, annotations burned in."""
        try:
            from . import record, recui
        except (ImportError, ValueError) as exc:
            notify("Screen recording is not available",
                   "GStreamer for Python is missing (gir1.2-gstreamer-1.0): %s" % exc,
                   "dialog-error")
            return
        missing = record.missing_parts()
        if missing:
            notify("Screen recording is not available",
                   "Please install: " + ", ".join(missing), "dialog-error")
            return

        x1, y1, x2, y2 = sess.sel
        s = float(sess.s)
        region = (self._origin[0] + x1 / s, self._origin[1] + y1 / s,
                  (x2 - x1) / s, (y2 - y1) / s)
        overlay_png = None
        overlay = sess.export_overlay_surface()
        if overlay is not None:
            overlay_png = os.path.join(GLib.get_user_runtime_dir() or GLib.get_tmp_dir(),
                                       "linshot-overlay-%d.png" % os.getpid())
            overlay.write_to_png(overlay_png)
        fmt = record.pick_format(self.cfg.get("video_format"))
        folder = self.cfg.get("video_dir") or videos_dir()
        path = unique_path(folder, time.strftime("Screencast from %Y-%m-%d %H-%M-%S.")
                           + fmt["ext"])

        self._close_windows()
        rec = record.Recorder(region, path, overlay_png=overlay_png,
                              fps=self.cfg.get("video_fps", 30),
                              cursor=self.cfg.get("video_cursor", True),
                              restore_token=self.cfg.get("screencast_token"), fmt=fmt)
        rec.on_interrupted = self._record_interrupted
        self.recorder = rec
        self.rec_win = recui.RecordWindow(self, rec, self.cfg.get("video_countdown", 3),
                                          self.cfg.get("video_hide_controls", True))
        self.rec_win.present()
        rec.prepare(self._record_ready)

    def _record_ready(self, error):
        rec = self.recorder
        if rec is None:
            return
        if error is not None:
            if not getattr(error, "cancelled", False):
                notify("Recording failed", str(error), "dialog-error")
            self._record_over()
            return
        # The token lets the next recording start without the share dialog.
        # Forget it if the wrong screen was shared, so the dialog comes back.
        token = rec.restore_token if rec.region_on_stream() else None
        if token != self.cfg.get("screencast_token"):
            self.cfg["screencast_token"] = token
            self.cfg.save()
        self.rec_win.begin_countdown()

    def record_begin(self, hide):
        """Countdown finished (called by the control window)."""
        if self.recorder is None:
            return
        if bool(hide) != bool(self.cfg.get("video_hide_controls", True)):
            self.cfg["video_hide_controls"] = bool(hide)
            self.cfg.save()
        self.recorder.start()

    def record_stop(self, source_alive=True):
        rec = self.recorder
        if rec is None or rec.state == "stopping":
            return
        if self.rec_win:
            self.rec_win.show_saving()
        rec.stop(self._record_done, source_alive)

    def record_discard(self):
        if self.recorder is not None:
            self.recorder.cancel()
            self._record_over()

    def _record_interrupted(self, error):
        """The desktop ended the share, or the pipeline broke."""
        rec = self.recorder
        if rec is None:
            return
        if rec.state in ("recording", "paused"):
            self.record_stop(source_alive=False)     # keep what was captured
        elif rec.state != "stopping":
            if error:
                notify("Recording failed", str(error), "dialog-error")
            rec.cancel()
            self._record_over()

    def _record_done(self, path, error):
        from . import record, recui
        if not path:
            self._record_over()
            notify("Recording failed", str(error or ""), "dialog-error")
            return
        # The review window keeps the app alive by itself, so Print Screen
        # works again straight away.
        review = recui.ReviewWindow(self, path, record.trim, notify)
        self._record_over()
        review.present()
        if error:
            notify("Recording was interrupted", "Saved what was captured: " + path,
                   "dialog-warning")
        else:
            notify("Recording saved", path, "video-x-generic")

    def _record_over(self):
        if self.rec_win:
            win, self.rec_win = self.rec_win, None
            win.close_for_good()
        self.recorder = None
        self._end()

    # ------------------------------------------------------------- output --
    def _write(self, png, path):
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as fh:
                fh.write(png)
        except OSError as exc:
            notify("Could not save screenshot", str(exc), "dialog-error")
            return None
        notify("Screenshot saved", path, path)
        return path

    def _save_as(self, sess):
        folder = self.cfg.get("save_dir") or pictures_dir()
        dialog = Gtk.FileDialog(title="Save screenshot", modal=True)
        dialog.set_initial_name(default_filename())
        if os.path.isdir(folder):
            dialog.set_initial_folder(Gio.File.new_for_path(folder))
        png_filter = Gtk.FileFilter()
        png_filter.set_name("PNG image")
        png_filter.add_mime_type("image/png")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(png_filter)
        dialog.set_filters(filters)

        def done(dlg, res):
            try:
                gfile = dlg.save_finish(res)
            except GLib.Error:
                return                      # cancelled: stay in the editor
            path = gfile.get_path()
            if not path or self.session is not sess:
                return
            if not path.lower().endswith(".png"):
                path += ".png"
            if self._write(sess.export_png(), path):
                self._end()

        dialog.save(self.windows[0] if self.windows else None, None, done)

    def _copy(self, png):
        clip = Gdk.Display.get_default().get_clipboard()
        provider = Gdk.ContentProvider.new_for_bytes("image/png", GLib.Bytes.new(png))
        clip.set_content(provider)
        # A Wayland clipboard lives in the owning process, so stay alive (with
        # no windows) until someone else has the data.  GNOME's compositor
        # copies images as soon as they are offered and keeps serving them
        # after we exit, so a few seconds are enough there; elsewhere wait
        # until another app takes the clipboard over.
        if not self._clip_hold:
            self._clip_hold = True
            self.hold()
        if self._clip_timer:
            GLib.source_remove(self._clip_timer)
        if "GNOME" in os.environ.get("XDG_CURRENT_DESKTOP", "").upper():
            linger = 4 + len(png) // (4 * 1024 * 1024)
        else:
            linger = 4 * 3600
        self._clip_timer = GLib.timeout_add_seconds(linger, self._release_clipboard)

    def _on_clipboard_changed(self, clip):
        if self._clip_hold and not clip.is_local():
            self._release_clipboard()

    def _release_clipboard(self):
        if self._clip_timer:
            GLib.source_remove(self._clip_timer)
            self._clip_timer = 0
        if self._clip_hold:
            self._clip_hold = False
            self.release()
        return GLib.SOURCE_REMOVE

    # -------------------------------------------------------------- debug --
    def _snapshot_and_quit(self):
        """Dump what the first window really rendered (development aid)."""
        win = self.windows[0]
        area = win.area
        w, h = area.get_width(), area.get_height()
        paintable = Gtk.WidgetPaintable.new(area)
        snap = Gtk.Snapshot()
        paintable.snapshot(snap, w, h)
        node = snap.to_node()
        if node is not None:
            texture = win.get_renderer().render_texture(node, None)
            texture.save_to_png(self._debug_snapshot)
        print("snapshot %dx%d fullscreen=%s active=%s scale=%s" % (
            w, h, win.is_fullscreen(), win.is_active(), self.session.s))
        self._end()
        return GLib.SOURCE_REMOVE


HELP = """\
LinShot %s - screenshots with in-place annotation, and screen recording.

Usage: linshot [--delay SECONDS] [--file IMAGE.png]

Select an area, then annotate it and copy / save the picture, or press the
red record button (Ctrl+R) to record that area as a video.  While recording,
Print Screen stops and saves.

  --delay N            wait N seconds before capturing
  --file IMAGE.png     annotate an existing PNG instead of capturing
  --reset-permission   forget a denied screenshot permission
  --bind-key           make the Print Screen key open LinShot (GNOME)
  --unbind-key         give Print Screen back to the desktop
  --version            print the version
""" % __version__


def main(argv=None):
    argv = list(sys.argv if argv is None else argv)
    if "--help" in argv or "-h" in argv:
        print(HELP)
        return 0
    if "--version" in argv:
        print("linshot", __version__)
        return 0
    if "--reset-permission" in argv:
        ok = capture.forget_permission()
        print("Stored screenshot permission cleared; you will be asked again."
              if ok else "No permission store found - nothing to reset.")
        return 0
    if "--bind-key" in argv or "--unbind-key" in argv:
        from . import hotkey
        if "--bind-key" in argv:
            command = shutil.which("linshot")
            ok = bool(command) and hotkey.install(command)
            text = ("Print Screen now opens LinShot." if ok else
                    "Could not bind the key here: " + (hotkey.status() if command else
                                                       "no `linshot` command on PATH."))
        else:
            ok = hotkey.remove()
            text = ("Print Screen was given back to the desktop." if ok
                    else hotkey.status())
        print(text)
        if not sys.stdout.isatty():         # started from the app menu
            notify(APP_NAME, text, APP_ID)
        return 0 if ok else 3
    for i, arg in enumerate(argv):          # the primary instance has another cwd
        if arg == "--file" and i + 1 < len(argv):
            argv[i + 1] = os.path.abspath(argv[i + 1])
    return App().run(argv)
