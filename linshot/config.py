"""Tiny JSON-backed settings store (~/.config/linshot/config.json)."""

import json
import os

CONFIG_DIR = os.path.join(
    os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"),
    "linshot",
)
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")


class Config(dict):
    def __init__(self, path=CONFIG_PATH):
        super().__init__()
        self.path = path
        if path:
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    data = json.load(fh)
                if isinstance(data, dict):
                    self.update(data)
            except (OSError, ValueError):
                pass

    def save(self):
        if not self.path:
            return
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self, fh, indent=2)
            os.replace(tmp, self.path)
        except OSError:
            pass
