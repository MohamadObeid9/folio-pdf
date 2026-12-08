"""Tiny JSON settings store (~/.config/folio/settings.json)."""
import json
import os

from gi.repository import GLib


def _path():
    return os.path.join(GLib.get_user_config_dir(), "folio", "settings.json")


def load():
    try:
        with open(_path(), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save(data):
    try:
        os.makedirs(os.path.dirname(_path()), exist_ok=True)
        with open(_path(), "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
    except OSError:
        pass


# ---- recent files ---------------------------------------------------------
import time as _time

MAX_RECENT = 24


def recent_files():
    """[{'path': ..., 'opened': epoch}] newest first, skipping entries that vanished from disk."""
    out = []
    for e in load().get("recent", []):
        if isinstance(e, dict) and e.get("path"):
            out.append(e)
    return out


def recent_add(path):
    data = load()
    items = [e for e in data.get("recent", []) if isinstance(e, dict) and e.get("path") != path]
    items.insert(0, {"path": path, "opened": int(_time.time())})
    data["recent"] = items[:MAX_RECENT]
    save(data)


def recent_remove(path):
    data = load()
    data["recent"] = [e for e in data.get("recent", []) if isinstance(e, dict) and e.get("path") != path]
    save(data)


def recent_clear():
    data = load()
    data["recent"] = []
    save(data)
