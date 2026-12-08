import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from protobuf.douyin import (
    ChatMessage,
    Common,
    GiftMessage,
    GiftStruct,
    MemberMessage,
    Message,
    User,
)
from tools import dydm_worker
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


def test_direct_worker_decodes_chat_member_and_gift_events():
    chat = ChatMessage(
        common=Common(msg_id=1),
        user=User(id=10, nick_name="弹幕用户"),
        content="你好",
    )
    member = MemberMessage(
        common=Common(msg_id=2),
        user=User(id=20, nick_name="进场用户"),
        member_count=30,
    )
    gift = GiftMessage(
        common=Common(msg_id=3),
        user=User(id=30, nick_name="南市的狻猊"),
        gift=GiftStruct(id=40, name="心疼"),
        repeat_count=1,
        repeat_end=1,
    )

    records = [
        dydm_worker.decode_event(
            Message(method="WebcastChatMessage", payload=chat.SerializeToString())
        ),
        dydm_worker.decode_event(
            Message(method="WebcastMemberMessage", payload=member.SerializeToString())
        ),
        dydm_worker.decode_event(
            Message(method="WebcastGiftMessage", payload=gift.SerializeToString())
        ),
    ]

    assert records[0]["kind"] == "chat"
    assert records[0]["content"] == "你好"
    assert records[1]["kind"] == "member"
    assert records[1]["content"] == "进场用户 进入了直播间"
    assert records[2]["kind"] == "gift"
    assert records[2]["gift_name"] == "心疼"
    assert records[2]["gift_count"] == 1
    assert records[2]["repeat_end"] == 1


def test_generate_signature_requires_node(monkeypatch):
    monkeypatch.setattr(dydm_worker.shutil, "which", lambda _name: None)
    with pytest.raises(RuntimeError, match="Node.js"):
        dydm_worker.generate_signature({"live_id": "1"})
