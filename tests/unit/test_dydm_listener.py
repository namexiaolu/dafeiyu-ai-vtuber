import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from tools import dydm_worker
from tools import dydm_login
from utils.platforms import dy


@pytest.mark.parametrize("value", ["123", " https://live.douyin.com/123?x=1 "])
def test_room_target_accepts_room_id_and_live_url(value):
    assert dy._room_target(value) == "123"


@pytest.mark.parametrize("value", [None, "", "https://example.com/123"])
def test_room_target_rejects_invalid_values(value):
    with pytest.raises(ValueError):
        dy._room_target(value)


@pytest.mark.parametrize(
    ("record", "event_type"),
    [
        ({"kind": "chat", "user": "viewer", "content": "hello"}, 1),
        ({"kind": "member", "user": "viewer"}, 3),
        ({"kind": "social", "user": "viewer", "action": 1}, 4),
        ({"kind": "social", "user": "viewer", "action": 2}, 8),
        ({"kind": "stats", "viewer": 12}, 6),
        ({"kind": "gift", "user": "viewer", "gift_name": "gift", "repeat_end": 1}, 5),
        ({"kind": "chat", "user": "viewer", "content": " "}, None),
        ({"kind": "gift", "user": "viewer"}, None),
    ],
)
def test_dydm_event_maps_supported_records(record, event_type):
    event = dy._dydm_event(record)
    assert (event[0] if event else None) == event_type


def test_listener_dispatches_chat_from_worker(monkeypatch):
    chat = {"kind": "chat", "user": "viewer", "uid": "7262435187654321", "content": "hello"}
    combo = {"kind": "gift", "user": "viewer", "gift_name": "gift", "repeat_end": 0}
    child = Mock()
    child.stdout = [json.dumps(record) for record in (combo, chat)]
    process = Mock()
    process.__enter__ = Mock(return_value=child)
    process.__exit__ = Mock(return_value=False)
    monkeypatch.setattr(dy.subprocess, "Popen", Mock(return_value=process))
    monkeypatch.setattr(dy.subprocess, "run", Mock(return_value=SimpleNamespace(returncode=0)))
    monkeypatch.setattr(dy.my_global, "idle_time_auto_clear", Mock())
    monkeypatch.setattr(dy.time, "sleep", Mock(side_effect=KeyboardInterrupt))
    config = Mock()
    config.get.return_value = "123"
    handler = Mock()

    with pytest.raises(KeyboardInterrupt):
        dy.start_listen(config, None, handler, "dydm", None)

    handler.process_data.assert_called_once_with(
        {"platform": "dydm", "username": "viewer", "viewer_id": "7262435187654321", "content": "hello"},
        "comment",
    )
    child.stdin.close.assert_called_once_with()


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("room/enter 返回非 JSON: HTTP 200 enc=None len=0 head=b''",
         {"kind": "status", "state": "room_empty_response", "http_status": 200}),
        ("room/enter 返回非 JSON: HTTP 502 enc=None len=42 head=b'example'",
         {"kind": "status", "state": "room_invalid_response", "http_status": 502}),
        ("未取到房间信息: {}", {"kind": "status", "state": "unavailable"}),
    ],
)
def test_room_errors_report_status_without_response_body(message, expected):
    assert dydm_worker.room_error_status(RuntimeError(message)) == expected


def test_saved_douyin_session_is_scoped_and_ignores_expired_cookies(tmp_path, monkeypatch):
    from requests import Session

    monkeypatch.setattr(dydm_login, "SESSION_PATH", tmp_path / "session.json")
    cookie = {
        "name": "sessionid", "value": "test", "domain": ".douyin.com",
        "path": "/", "secure": True, "expires": -1,
    }
    with Session() as session:
        assert not dydm_login.apply_saved_session(session)
        dydm_login.save_session([
            cookie, {**cookie, "name": "expired", "expires": 1},
            {**cookie, "name": "other", "domain": "example.com"},
        ])
        assert dydm_login.apply_saved_session(session)
        assert [(item.name, item.domain) for item in session.cookies] == [("sessionid", ".douyin.com")]


def test_poll_retries_then_delivers_chat_and_detects_end(monkeypatch):
    chat = {"kind": "chat", "user": "viewer", "content": "hello"}
    live = Mock(fetch_interval=500)
    live.fetch_once.side_effect = [OSError(), b"chat", b"offline"]
    live.parse.side_effect = [[chat], [{"kind": "control", "status": 3}]]
    sleep = Mock()
    monkeypatch.setattr(dydm_worker.time, "sleep", sleep)
    records = []
    dydm_worker.poll_room(live, records.append)
    assert records == [
        {"kind": "status", "state": "retry", "error": "OSError"},
        chat,
        {"kind": "status", "state": "offline"},
    ]
    assert [call.args[0] for call in sleep.call_args_list] == [2, 0.5]
