"""Bind / unbind the Print Screen key on GNOME.

    python3 -m linshot.hotkey install /abs/path/to/linshot
    python3 -m linshot.hotkey remove
    python3 -m linshot.hotkey status

Wayland does not let ordinary apps grab global keys, so the binding is
registered with the desktop itself as a "custom shortcut".  GNOME's own
screenshot UI also sits on Print, so that key is taken off it first; the
previous value is remembered and put back by `remove`.
"""

import json
import os
import sys

from gi.repository import Gio

from .config import CONFIG_DIR

MEDIA_KEYS = "org.gnome.settings-daemon.plugins.media-keys"
CUSTOM = MEDIA_KEYS + ".custom-keybinding"
SHELL_KEYS = "org.gnome.shell.keybindings"
SHELL_KEY = "show-screenshot-ui"
PATH = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/linshot/"
BINDING = "Print"
BACKUP = os.path.join(CONFIG_DIR, "gnome-keybinding-backup.json")


def _has_schema(schema_id):
    source = Gio.SettingsSchemaSource.get_default()
    return source is not None and source.lookup(schema_id, True) is not None


def supported():
    return _has_schema(MEDIA_KEYS) and _has_schema(CUSTOM)


def install(command):
    if not supported():
        return False
    # 1. free the key from GNOME's built-in screenshot UI
    if _has_schema(SHELL_KEYS):
        shell = Gio.Settings.new(SHELL_KEYS)
        current = list(shell.get_strv(SHELL_KEY))
        if BINDING in current:
            if not os.path.exists(BACKUP):
                os.makedirs(CONFIG_DIR, exist_ok=True)
                with open(BACKUP, "w", encoding="utf-8") as fh:
                    json.dump({SHELL_KEY: current}, fh)
            shell.set_strv(SHELL_KEY, [b for b in current if b != BINDING])
    # 2. register the custom shortcut
    media = Gio.Settings.new(MEDIA_KEYS)
    paths = list(media.get_strv("custom-keybindings"))
    if PATH not in paths:
        media.set_strv("custom-keybindings", paths + [PATH])
    entry = Gio.Settings.new_with_path(CUSTOM, PATH)
    entry.set_string("name", "LinShot")
    entry.set_string("command", command)
    entry.set_string("binding", BINDING)
    Gio.Settings.sync()
    return True


def remove():
    if not supported():
        return False
    media = Gio.Settings.new(MEDIA_KEYS)
    paths = list(media.get_strv("custom-keybindings"))
    if PATH in paths:
        entry = Gio.Settings.new_with_path(CUSTOM, PATH)
        for key in ("name", "command", "binding"):
            entry.reset(key)
        media.set_strv("custom-keybindings", [p for p in paths if p != PATH])
    if _has_schema(SHELL_KEYS) and os.path.exists(BACKUP):
        try:
            with open(BACKUP, "r", encoding="utf-8") as fh:
                previous = json.load(fh).get(SHELL_KEY)
            if isinstance(previous, list):
                Gio.Settings.new(SHELL_KEYS).set_strv(SHELL_KEY, previous)
            os.unlink(BACKUP)
        except (OSError, ValueError):
            pass
    Gio.Settings.sync()
    return True


def status():
    if not supported():
        return "unsupported desktop (bind the Print key to `linshot` manually)"
    media = Gio.Settings.new(MEDIA_KEYS)
    if PATH not in media.get_strv("custom-keybindings"):
        return "not installed"
    entry = Gio.Settings.new_with_path(CUSTOM, PATH)
    return "%s -> %s" % (entry.get_string("binding"), entry.get_string("command"))


if __name__ == "__main__":
    action = sys.argv[1] if len(sys.argv) > 1 else "status"
    if action == "install" and len(sys.argv) > 2:
        ok = install(sys.argv[2])
        print("Print Screen now opens LinShot." if ok else status())
        sys.exit(0 if ok else 3)
    elif action == "remove":
        ok = remove()
        print("Print Screen binding removed; GNOME default restored." if ok else status())
    else:
        print(status())
