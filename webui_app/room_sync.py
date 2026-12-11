"""Read and update the live room ID in config.json.

The WebUI and main.py are separate processes, so the room ID has to travel
through the config file.  Writes use a temporary file plus os.replace so the
main process never reads a half-written config.
"""
import json
import os
from pathlib import Path
from threading import Lock


CONFIG_PATH = Path(__file__).resolve().parents[1] / "config.json"
config_lock = Lock()


def read_room():
    try:
        with config_lock:
            with open(CONFIG_PATH, "r", encoding="utf-8") as config_file:
                data = json.load(config_file)
    except (OSError, ValueError):
        return None
    value = data.get("room_display_id")
    return None if value is None else str(value).strip()


def write_room(room):
    """Persist room_display_id; return True only when the file changed."""
    room = str(room).strip()
    if not room:
        return False
    with config_lock:
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as config_file:
                data = json.load(config_file)
        except (OSError, ValueError):
            return False
        if str(data.get("room_display_id") or "").strip() == room:
            return False
        data["room_display_id"] = room
        temporary = CONFIG_PATH.with_name(CONFIG_PATH.name + ".tmp")
        try:
            with open(temporary, "w", encoding="utf-8") as config_file:
                json.dump(data, config_file, indent=2, ensure_ascii=False)
                config_file.flush()
                os.fsync(config_file.fileno())
            os.replace(temporary, CONFIG_PATH)
        except OSError:
            try:
                temporary.unlink()
            except OSError:
                pass
            return False
    return True
