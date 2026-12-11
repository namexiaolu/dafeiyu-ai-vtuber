import json
from collections import Counter, deque
from threading import Lock
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from fakes import FakeConfig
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
from utils.my_handle import My_handle
from utils.platforms import dy
from webui_app.pages.dydm import Monitor, main_event_payload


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
        ({"kind": "like", "user": "viewer", "count": 3}, 2),
        ({"kind": "chat", "user": "viewer", "content": " "}, None),
        ({"kind": "gift", "user": "viewer"}, None),
    ],
)
def test_dydm_event_maps_supported_records(record, event_type):
    event = dy._dydm_event(record)
    assert (event[0] if event else None) == event_type


def test_listener_dispatches_chat_from_worker(monkeypatch):
    chat = {
        "kind": "chat",
        "user": "viewer",
        "uid": "7262435187654321",
        "content": "hello",
        "msg_id": "9001",
    }
    combo = {"kind": "gift", "user": "viewer", "gift_name": "gift", "repeat_end": 0}
    child = Mock()
    child.stdout = [json.dumps(record) for record in (combo, chat)]
    process = Mock()
    process.__enter__ = Mock(return_value=child)
    process.__exit__ = Mock(return_value=False)
    monkeypatch.setattr(dy.subprocess, "Popen", Mock(return_value=process))
    monkeypatch.setattr(dy.subprocess, "run", Mock(return_value=SimpleNamespace(returncode=0)))
    monkeypatch.setattr(dy.my_global, "idle_time_auto_clear", Mock())
    monkeypatch.setattr(dy, "_configured_room", lambda: "123")
    monkeypatch.setattr(dy.time, "sleep", Mock(side_effect=KeyboardInterrupt))
    config = Mock()
    config.get.return_value = "123"
    handler = Mock()

    with pytest.raises(KeyboardInterrupt):
        dy.start_listen(config, None, handler, "dydm", None)

    handler.process_data.assert_called_once_with(
        {
            "platform": "dydm",
            "username": "viewer",
            "viewer_id": "7262435187654321",
            "content": "hello",
            "msg_id": "9001",
        },
        "comment",
    )
    child.stdin.close.assert_called_once_with()


def test_listener_forwards_like_events(monkeypatch):
    like = {"kind": "like", "user": "viewer", "count": 3, "msg_id": "7001"}
    child = Mock()
    child.stdout = [json.dumps(like)]
    process = Mock()
    process.__enter__ = Mock(return_value=child)
    process.__exit__ = Mock(return_value=False)
    monkeypatch.setattr(dy.subprocess, "Popen", Mock(return_value=process))
    monkeypatch.setattr(dy.subprocess, "run", Mock(return_value=SimpleNamespace(returncode=0)))
    monkeypatch.setattr(dy.my_global, "idle_time_auto_clear", Mock())
    monkeypatch.setattr(dy, "_configured_room", lambda: "123")
    monkeypatch.setattr(dy.time, "sleep", Mock(side_effect=KeyboardInterrupt))
    config = Mock()
    config.get.return_value = "123"
    handler = Mock()

    with pytest.raises(KeyboardInterrupt):
        dy.start_listen(config, None, handler, "dydm", None)

    handler.process_data.assert_called_once_with(
        {
            "platform": "dydm",
            "username": "viewer",
            "content": "点赞",
            "count": 3,
            "msg_id": "7001",
        },
        "like",
    )


def test_listener_forwards_completed_gift_events(monkeypatch):
    gift = {
        "kind": "gift",
        "user": "viewer",
        "gift_name": "棒棒糖",
        "repeat_count": 2,
        "repeat_end": 1,
        "msg_id": "7002",
    }
    child = Mock()
    child.stdout = [json.dumps(gift)]
    process = Mock()
    process.__enter__ = Mock(return_value=child)
    process.__exit__ = Mock(return_value=False)
    monkeypatch.setattr(dy.subprocess, "Popen", Mock(return_value=process))
    monkeypatch.setattr(dy.subprocess, "run", Mock(return_value=SimpleNamespace(returncode=0)))
    monkeypatch.setattr(dy.my_global, "idle_time_auto_clear", Mock())
    monkeypatch.setattr(dy, "_configured_room", lambda: "123")
    monkeypatch.setattr(dy.time, "sleep", Mock(side_effect=KeyboardInterrupt))
    config = Mock()
    config.get.return_value = "123"
    handler = Mock()

    with pytest.raises(KeyboardInterrupt):
        dy.start_listen(config, None, handler, "dydm", None)

    handler.process_data.assert_called_once_with(
        {
            "platform": "dydm",
            "gift_name": "棒棒糖",
            "username": "viewer",
            "num": 2,
            "unit_price": 0.9,
            "total_price": 1.8,
            "msg_id": "7002",
        },
        "gift",
    )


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


def test_live_event_is_forwarded_to_main_handlers():
    member = main_event_payload(
        "member",
        {"user": "进场用户", "content": "进场用户 进入了直播间"},
        "670300000123",
    )
    gift = main_event_payload(
        "gift",
        {"user": "送礼用户", "gift_name": "心疼", "gift_count": 1, "repeat_end": 1},
        "670300000123",
    )
    comment = main_event_payload(
        "chat",
        {"user": "弹幕用户", "content": "你好", "msg_id": "9002"},
        "670300000123",
    )

    assert member["type"] == "entrance"
    assert member["data"]["username"] == "进场用户"
    assert gift["type"] == "gift"
    assert gift["data"]["gift_name"] == "心疼"
    assert comment["type"] == "comment"
    assert comment["data"]["webui_silent"] is True
    assert comment["data"]["msg_id"] == "9002"


def test_duplicate_live_event_is_processed_once(handle, monkeypatch):
    started = []
    monkeypatch.setattr(
        handle, "_start_data_timer", lambda flag, batch: started.append((flag, batch))
    )
    monkeypatch.setattr("utils.my_handle.live_history.record", lambda *args, **kwargs: 1)
    event = {
        "platform": "dydm",
        "msg_id": "9003",
        "username": "弹幕用户",
        "content": "你好",
    }

    handle.process_data(dict(event), "comment")
    handle.process_data(dict(event), "comment")
    handle.process_data({**event, "msg_id": "9004"}, "comment")

    assert [flag for flag, _batch in started] == ["comment", "comment"]


def test_live_chat_is_forwarded_even_when_webui_did_not_start_main(monkeypatch):
    monitor = Monitor.__new__(Monitor)
    monitor.target = "670300000123"
    monitor.config = {"api_ip": "127.0.0.1", "api_port": 8082}
    monitor.state = SimpleNamespace(running_flag=False)
    posted = []
    monkeypatch.setattr(
        "webui_app.pages.dydm.requests.post",
        lambda url, **kwargs: posted.append((url, kwargs)),
    )

    monitor._forward_to_main(
        "chat", {"user": "弹幕用户", "uid": "123", "content": "你好"}
    )

    assert len(posted) == 1
    url, kwargs = posted[0]
    assert url == "http://127.0.0.1:8082/send"
    assert kwargs["json"]["type"] == "comment"
    assert kwargs["json"]["data"]["content"] == "你好"
    assert kwargs["json"]["data"]["viewer_id"] == "123"
    assert kwargs["proxies"] == {"http": None, "https": None}
    assert "trust_env" not in kwargs


def test_live_event_forwarding_error_does_not_kill_reader(monkeypatch):
    monitor = Monitor.__new__(Monitor)
    monitor.target = "670300000123"
    monitor.config = {"api_ip": "127.0.0.1", "api_port": 8082}

    def fail(*args, **kwargs):
        raise TypeError("unexpected keyword argument")

    monkeypatch.setattr("webui_app.pages.dydm.requests.post", fail)
    monitor._forward_to_main(
        "chat", {"user": "弹幕用户", "uid": "123", "content": "你好"}
    )


def test_dydm_monitor_is_preview_only(monkeypatch):
    monkeypatch.setattr("webui_app.pages.dydm.subprocess.Popen", Mock())
    monkeypatch.setattr("webui_app.pages.dydm.Thread", Mock())

    monitor = Monitor(
        "670300000123", Mock(), FakeConfig({"platform": "dydm"}), Mock()
    )

    assert monitor.preview_only is True


def test_preview_monitor_does_not_feed_main_or_chat_log(monkeypatch):
    monitor = Monitor.__new__(Monitor)
    monitor.target = "670300000123"
    monitor.process = Mock()
    monitor.process.stdout = Mock()
    monitor.process.stdout.__iter__ = Mock(
        return_value=iter(
            [json.dumps({"kind": "chat", "user": "弹幕用户", "content": "你好"})]
        )
    )
    monitor.process.wait.return_value = 0
    monitor.lock = Lock()
    monitor.events = deque(maxlen=10)
    monitor.sequence = 0
    monitor.counts = Counter()
    monitor.status = "正在连接"
    monitor.room_id = ""
    monitor.title = ""
    monitor.viewer = None
    monitor.total_user = None
    monitor.total_user_text = ""
    monitor.done = False
    monitor.stopping = False
    monitor.config = FakeConfig({"platform": "dydm", "talk": {"show_chat_log": True}})
    monitor.chat_log = Mock()
    monitor.preview_only = True
    forwarded = []
    monkeypatch.setattr(
        monitor,
        "_forward_to_main",
        lambda kind, record: forwarded.append((kind, record)),
    )

    monitor._read()

    assert monitor.sequence == 1
    monitor.chat_log.add.assert_not_called()
    assert forwarded == []
    assert monitor.done is True
