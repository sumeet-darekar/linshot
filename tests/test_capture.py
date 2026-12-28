"""Tests for the portal identity helpers:  python3 tests/test_capture.py

These mirror xdg-desktop-portal's own rules (src/xdp-utils.c), because the
stored screenshot permission is keyed by the id derived this way.
"""

import os
import sys
import traceback

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from linshot import APP_ID, capture  # noqa: E402

USER = "0::/user.slice/user-1000.slice/user@1000.service/"


def test_app_id_from_unit():
    cases = {
        # launched by the GNOME custom shortcut: named after the command
        "app-gnome-linshot-2504922.scope": "linshot",
        # launched from the app grid: named after the desktop file
        "app-gnome-local.linshot.LinShot-2505289.scope": APP_ID,
        # the scope LinShot gives itself
        "app-linshot-%s-123.scope" % APP_ID: APP_ID,
        "app-flatpak-org.foo.Bar-1234.scope": "org.foo.Bar",
        r"app-gnome-org.gnome.Evolution\x2dalarm\x2dnotify-2437.scope":
            "org.gnome.Evolution-alarm-notify",
        "app-gnome-org.gnome.SettingsDaemon.MediaKeys@autostart.service":
            "org.gnome.SettingsDaemon.MediaKeys",
        "app-org.gnome.Terminal.slice": "",
        "vte-spawn-83a9d534.scope": "",        # a terminal tab: anonymous
        "session-2.scope": "",
        "": "",
    }
    for unit, expected in cases.items():
        assert capture.app_id_from_unit(unit) == expected, unit


def test_unit_from_cgroup():
    f = capture.unit_from_cgroup
    assert f(USER + "app.slice/app-gnome-linshot-25.scope\n") == "app-gnome-linshot-25.scope"
    # slices are skipped, the first real unit wins
    assert f(USER + "app.slice/app-org.gnome.Terminal.slice/vte-spawn-83a9.scope") == \
        "vte-spawn-83a9.scope"
    assert f(USER + "session.slice/org.gnome.Shell@wayland.service") == \
        "org.gnome.Shell@wayland.service"
    # not under a user manager at all (ssh login, system service)
    assert f("0::/user.slice/user-1000.slice/session-3.scope") == ""
    assert f("0::/system.slice/cron.service") == ""
    assert f("") == ""
    # cgroup v1 layout
    v1 = "12:pids:/user.slice\n1:name=systemd:/user.slice/user-1000.slice/user@1000.service/" \
         "app.slice/app-gnome-linshot-9.scope\n"
    assert f(v1) == "app-gnome-linshot-9.scope"


def test_own_scope_name_round_trips():
    # adopt_app_scope() builds this name; the portal must read APP_ID back.
    name = "app-linshot-%s-%d.scope" % (APP_ID.replace("-", "\\x2d"), 4242)
    assert capture.app_id_from_unit(name) == APP_ID


def test_capture_error_carries_a_kind():
    err = capture.CaptureError("nope", "refused")
    assert err == "nope" and err.kind == "refused" and str(err) == "nope"
    assert capture.CaptureError("x").kind == "other"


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
