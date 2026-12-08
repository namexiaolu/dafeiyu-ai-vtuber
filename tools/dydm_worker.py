"""Run the external DYDM checkout and emit JSON lines for the broadcaster."""

import contextlib
import json
import os
from pathlib import Path
import re
import sys
import threading
import time

if __package__:
    from .dydm_login import apply_saved_session
else:
    from dydm_login import apply_saved_session


CHECKOUT = Path(__file__).resolve().parents[1] / ".venv" / "DYDM"
ROOM_RESPONSE_ERROR = re.compile(r"^room/enter 返回非 JSON: HTTP (\d{3}) enc=\S+ len=(\d+)")


def room_error_status(error):
    match = ROOM_RESPONSE_ERROR.match(str(error))
    if not match:
        return {"kind": "status", "state": "unavailable"}
    status, length = map(int, match.groups())
    return {
        "kind": "status",
        "state": "room_empty_response" if length == 0 else "room_invalid_response",
        "http_status": status,
    }


def load_dydm():
    if not all((CHECKOUT / name).is_file() for name in ("client.py", "proto.py")):
        raise RuntimeError("Missing DYDM checkout at .venv/DYDM")
    sys.path.insert(0, str(CHECKOUT))
    import client
    import proto
    import brotli  # noqa: F401 - DYDM needs Brotli to decode room responses.

    parse_message = proto.parse_message

    def parse_with_interaction_fields(message):
        record = parse_message(message)
        if record and record["kind"] in ("gift", "social"):
            payload = proto.pb_get(message, 2, 2)
            # These fields are defined in the project's protobuf/douyin.proto.
            if record["kind"] == "gift":
                record["repeat_end"] = proto.pb_get(payload, 9, 0)
                record["combo_count"] = proto.pb_int(payload, 6)
            else:
                record["action"] = proto.pb_int(payload, 4)
        return record

    proto.parse_message = parse_with_interaction_fields
    return client


def run(client, target, emit):
    while True:
        live = client.DouyinLive(target, verbose=False)
        with contextlib.closing(live.session):
            emit({"kind": "auth", "saved_session": apply_saved_session(live.session)})
            try:
                info = live.connect()
            except RuntimeError as error:
                emit(room_error_status(error))
            except (OSError, ValueError) as error:
                emit({"kind": "status", "state": "retry", "error": type(error).__name__})
            else:
                if str(info.get("status")) == "2":
                    emit({"kind": "status", "state": "connected"})
                    poll_room(live, emit)
                else:
                    emit({"kind": "status", "state": "offline"})
        time.sleep(10)


def poll_room(live, emit):
    failures = 0
    kinds = {"chat", "member", "like", "social", "gift", "stats"}
    while failures < 3:
        try:
            records = live.parse(live.fetch_once())
        except (OSError, RuntimeError, ValueError) as error:
            failures += 1
            emit({"kind": "status", "state": "retry", "error": type(error).__name__})
            time.sleep(2 ** failures)
            continue
        failures = 0
        for record in records:
            if record["kind"] == "control" and record.get("status") == 3:
                emit({"kind": "status", "state": "offline"})
                return
            if record["kind"] in kinds:
                emit(record)
        time.sleep(max(live.fetch_interval, 300) / 1000)


def main():
    try:
        client = load_dydm()
    except (ImportError, RuntimeError) as error:
        print(error, file=sys.stderr)
        return 1
    if sys.argv[1:] == ["--check"]:
        return 0

    # The pipe closes on both orderly shutdown and abrupt broadcaster exit.
    def exit_when_parent_stops():
        sys.stdin.read()
        os._exit(0)

    threading.Thread(target=exit_when_parent_stops, daemon=True).start()
    run(client, sys.argv[1], lambda record: print(json.dumps(record), flush=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
