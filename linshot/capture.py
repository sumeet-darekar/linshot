"""Grab the whole desktop as a cairo surface.

Primary path is the XDG desktop portal (works on Wayland and X11, GNOME, KDE,
wlroots...).  If no portal answers, a few well-known command line grabbers are
tried instead.

How the portal decides whether we may capture
---------------------------------------------
* It names the calling app after the systemd user unit of the process:
  ``app[-<launcher>]-<app id>-<random>.scope``.  The same program started from
  a keyboard shortcut, the app grid or a terminal therefore gets *different*
  identities unless it puts itself in a well-named scope (`adopt_app_scope`).
* A non-interactive screenshot needs a stored "yes" for that identity.  If it
  is missing the portal asks the desktop to show a consent dialog - and GNOME
  Shell only shows that dialog when the asking app owns the focused window.
  A screenshot tool normally has no window, so the first capture has to be
  requested from a visible, focused window (see `SetupWindow` in app.py).
"""

import os
import random
import re
import shutil
import subprocess
import tempfile
import time

import cairo
from gi.repository import Gio, GLib

from . import APP_ID

PORTAL_BUS = "org.freedesktop.portal.Desktop"
PORTAL_PATH = "/org/freedesktop/portal/desktop"
REQUEST_IFACE = "org.freedesktop.portal.Request"
STORE_BUS = "org.freedesktop.impl.portal.PermissionStore"
STORE_PATH = "/org/freedesktop/impl/portal/PermissionStore"
STORE_TABLE = STORE_ID = "screenshot"

# (binary, argv template) - {out} is replaced with the target PNG path.
FALLBACKS = [
    ("grim", ["grim", "{out}"]),
    ("gnome-screenshot", ["gnome-screenshot", "-f", "{out}"]),
    ("spectacle", ["spectacle", "-b", "-n", "-f", "-o", "{out}"]),
    ("scrot", ["scrot", "-o", "{out}"]),
    ("maim", ["maim", "{out}"]),
    ("import", ["import", "-window", "root", "{out}"]),
]


class CaptureError(str):
    """Error text plus a coarse reason: 'refused', 'portal' or 'other'."""

    def __new__(cls, message, kind="other"):
        obj = super().__new__(cls, message)
        obj.kind = kind
        return obj


def load_png(path):
    """Load a PNG as an opaque cairo surface."""
    src = cairo.ImageSurface.create_from_png(path)
    if src.get_format() == cairo.FORMAT_RGB24:
        return src
    out = cairo.ImageSurface(cairo.FORMAT_RGB24, src.get_width(), src.get_height())
    cr = cairo.Context(out)
    cr.set_source_rgb(0, 0, 0)
    cr.paint()
    cr.set_source_surface(src, 0, 0)
    cr.paint()
    out.flush()
    return out


# --- identity ----------------------------------------------------------------

_SCOPE_RE = re.compile(r"^app-(?:[A-Za-z0-9]+-)?(.+?)(?:-[A-Za-z0-9]*)(?:\.scope|\.slice)$")
_SERVICE_RE = re.compile(r"^app-(?:[A-Za-z0-9]+-)?(.+?)(?:@[A-Za-z0-9]*|-autostart)?\.service$")


def app_id_from_unit(unit):
    """The app id xdg-desktop-portal derives from a systemd unit name."""
    if not unit or not unit.startswith("app-"):
        return ""
    match = _SCOPE_RE.match(unit) or _SERVICE_RE.match(unit)
    if not match:
        return ""
    return re.sub(r"\\x([0-9a-fA-F]{2})", lambda m: chr(int(m.group(1), 16)),
                  match.group(1))


def unit_from_cgroup(text):
    """The systemd *user* unit for a /proc/<pid>/cgroup listing, or ''."""
    for line in text.splitlines():
        parts = line.split(":", 2)
        if len(parts) != 3 or parts[1] not in ("", "name=systemd"):
            continue
        comps = [c for c in parts[2].split("/") if c]
        for i, comp in enumerate(comps):
            if re.match(r"^user@\d+\.service$", comp):
                for unit in comps[i + 1:]:
                    if not unit.endswith(".slice"):
                        return unit
                return ""
    return ""


def portal_app_id():
    """The identity the portal will use for this process ('' = anonymous)."""
    try:
        with open("/proc/self/cgroup", "r", encoding="utf-8") as fh:
            return app_id_from_unit(unit_from_cgroup(fh.read()))
    except OSError:
        return ""


def desktop_file_installed(app_id=APP_ID):
    dirs = [os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")]
    dirs += (os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":")
    return any(os.path.exists(os.path.join(d, "applications", app_id + ".desktop"))
               for d in dirs if d)


def adopt_app_scope(app_id=APP_ID):
    """Move this process into ``app-linshot-<app id>-<pid>.scope``.

    Gives the portal one stable identity for us however we were launched.
    Must run before the first portal call.  Returns the resulting portal id.
    """
    current = portal_app_id()
    if current == app_id or not desktop_file_installed(app_id):
        return current
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        name = "app-linshot-%s-%d.scope" % (app_id.replace("-", "\\x2d"), os.getpid())
        props = [
            ("Description", GLib.Variant("s", "LinShot")),
            ("PIDs", GLib.Variant("au", [os.getpid()])),
            ("Slice", GLib.Variant("s", "app.slice")),
            ("CollectMode", GLib.Variant("s", "inactive-or-failed")),
        ]
        bus.call_sync("org.freedesktop.systemd1", "/org/freedesktop/systemd1",
                      "org.freedesktop.systemd1.Manager", "StartTransientUnit",
                      GLib.Variant("(ssa(sv)a(sa(sv)))", (name, "fail", props, [])),
                      GLib.VariantType.new("(o)"), Gio.DBusCallFlags.NONE, 2000, None)
    except GLib.Error:
        return current
    deadline = time.monotonic() + 1.0       # the move itself is asynchronous
    while time.monotonic() < deadline:
        current = portal_app_id()
        if current == app_id:
            break
        time.sleep(0.005)
    return current


# --- stored permission -------------------------------------------------------

def permission_state(app_id=None):
    """'yes', 'no', 'unset', or 'unknown' when there is no permission store."""
    app_id = portal_app_id() if app_id is None else app_id
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        reply = bus.call_sync(STORE_BUS, STORE_PATH, STORE_BUS, "Lookup",
                              GLib.Variant("(ss)", (STORE_TABLE, STORE_ID)),
                              GLib.VariantType.new("(a{sas}v)"),
                              Gio.DBusCallFlags.NONE, 2000, None)
    except GLib.Error as exc:
        remote = Gio.DBusError.get_remote_error(exc) or ""
        return "unset" if remote.endswith("NotFound") else "unknown"
    perms = reply.unpack()[0].get(app_id) or []
    if "yes" in perms:
        return "yes"
    if "no" in perms:
        return "no"
    return "unset"


def forget_permission(app_ids=None):
    """Drop stored answers so the desktop asks again. True if anything went."""
    if app_ids is None:
        app_ids = {APP_ID, portal_app_id()}
    done = False
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    except GLib.Error:
        return False
    for app_id in app_ids:
        try:
            bus.call_sync(STORE_BUS, STORE_PATH, STORE_BUS, "DeletePermission",
                          GLib.Variant("(sss)", (STORE_TABLE, STORE_ID, app_id)),
                          None, Gio.DBusCallFlags.NONE, 2000, None)
            done = True
        except GLib.Error:
            pass
    return done


# --- capture -----------------------------------------------------------------

def _fallback(on_done, reason):
    session = os.environ.get("XDG_SESSION_TYPE", "")
    for binary, argv in FALLBACKS:
        if not shutil.which(binary):
            continue
        if binary == "import" and session == "wayland":
            continue        # would only see XWayland windows
        fd, out = tempfile.mkstemp(prefix="linshot-", suffix=".png")
        os.close(fd)
        try:
            subprocess.run([a.replace("{out}", out) for a in argv],
                           check=True, timeout=15,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            surface = load_png(out)
        except Exception:  # noqa: BLE001 - try the next tool
            continue
        finally:
            try:
                os.unlink(out)
            except OSError:
                pass
        on_done(surface, None)
        return
    on_done(None, reason)


def grab(on_done, timeout=120):
    """Capture the desktop asynchronously; calls on_done(surface, error).

    `error` is None or a CaptureError whose .kind says whether the portal
    refused us ('refused'), is missing/broken ('portal') or something else.
    """
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    except GLib.Error as exc:
        _fallback(on_done, CaptureError("No session bus: %s" % exc.message, "portal"))
        return

    token = "linshot_%08x" % random.getrandbits(32)
    sender = bus.get_unique_name()[1:].replace(".", "_")
    state = {"done": False, "subs": [], "timer": 0}

    def finish(surface, error, try_fallback=False):
        if state["done"]:
            return
        state["done"] = True
        for sub in state["subs"]:
            bus.signal_unsubscribe(sub)
        if state["timer"]:
            GLib.source_remove(state["timer"])
        if surface is None and try_fallback:
            _fallback(on_done, error)
        else:
            on_done(surface, error)

    def on_response(_conn, _sender, _path, _iface, _signal, params):
        code, results = params.unpack()
        if code != 0 or "uri" not in results:
            # 1 = cancelled, 2 = denied / the consent dialog could not be shown
            finish(None, CaptureError(
                "The desktop did not allow the screenshot.", "refused"))
            return
        path = Gio.File.new_for_uri(results["uri"]).get_path()
        try:
            surface = load_png(path)
        except Exception as exc:  # noqa: BLE001
            finish(None, CaptureError("Could not read the capture: %s" % exc), True)
            return
        try:
            os.unlink(path)     # the portal leaves a copy behind; we own it
        except OSError:
            pass
        finish(surface, None)

    def subscribe(path):
        state["subs"].append(bus.signal_subscribe(
            PORTAL_BUS, REQUEST_IFACE, "Response", path, None,
            Gio.DBusSignalFlags.NONE, on_response))

    expected = "%s/request/%s/%s" % (PORTAL_PATH, sender, token)
    subscribe(expected)

    def on_called(conn, res):
        try:
            (handle,) = conn.call_finish(res).unpack()
        except GLib.Error as exc:
            finish(None, CaptureError(
                "Desktop portal unavailable: %s" % exc.message, "portal"), True)
            return
        if handle != expected:      # very old portals pick their own path
            subscribe(handle)

    def on_timeout():
        state["timer"] = 0
        finish(None, CaptureError(
            "Timed out waiting for the desktop to answer.", "refused"))
        return GLib.SOURCE_REMOVE

    state["timer"] = GLib.timeout_add_seconds(timeout, on_timeout)
    options = {
        "handle_token": GLib.Variant("s", token),
        "interactive": GLib.Variant("b", False),
        "modal": GLib.Variant("b", False),
    }
    bus.call(PORTAL_BUS, PORTAL_PATH, "org.freedesktop.portal.Screenshot",
             "Screenshot", GLib.Variant("(sa{sv})", ("", options)),
             GLib.VariantType.new("(o)"), Gio.DBusCallFlags.NONE, -1, None,
             on_called)


if __name__ == "__main__":
    # Manual check:  python3 -m linshot.capture [out.png]
    import sys

    args = sys.argv[1:]
    if any(a.startswith("-") for a in args) or len(args) > 1:
        sys.exit("usage: python3 -m linshot.capture [out.png]")
    print("portal app id: %r   permission: %s" % (portal_app_id(), permission_state()))
    loop = GLib.MainLoop()

    def _done(surface, error):
        if surface is None:
            print("capture failed:", error)
        else:
            print("captured %dx%d" % (surface.get_width(), surface.get_height()))
            if args:
                surface.write_to_png(args[0])
        loop.quit()

    grab(_done)
    loop.run()
