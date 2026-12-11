import json
from unittest.mock import Mock

from utils.platforms import dy
from webui_app import room_sync


def test_room_sync_writes_only_room_and_reads_back(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps(
            {"platform": "dydm", "room_display_id": "111", "keep": {"value": 1}},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(room_sync, "CONFIG_PATH", path)

    assert room_sync.read_room() == "111"
    assert room_sync.write_room("222") is True
    assert room_sync.write_room("222") is False

    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved == {
        "platform": "dydm",
        "room_display_id": "222",
        "keep": {"value": 1},
    }
    assert room_sync.read_room() == "222"


def test_room_sync_handles_missing_or_broken_config(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    monkeypatch.setattr(room_sync, "CONFIG_PATH", path)
    assert room_sync.read_room() is None
    assert room_sync.write_room("123") is False

    path.write_text("{broken", encoding="utf-8")
    assert room_sync.read_room() is None
    assert room_sync.write_room("123") is False


def test_configured_room_extracts_id_from_live_url(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps({"room_display_id": "https://live.douyin.com/148552142263?x=1"}),
        encoding="utf-8",
    )
    monkeypatch.setattr(dy, "ROOM_CONFIG", path)

    assert dy._configured_room() == "148552142263"


def test_watch_room_change_closes_worker_for_new_room(monkeypatch):
    monkeypatch.setattr(dy, "_configured_room", lambda: "456")
    child = Mock()
    stop_watch = Mock()
    stop_watch.wait.return_value = False
    switching = Mock()

    dy._watch_room_change("123", child, stop_watch, switching)

    switching.set.assert_called_once_with()
    child.stdin.close.assert_called_once_with()


def test_watch_room_change_keeps_worker_for_same_room(monkeypatch):
    monkeypatch.setattr(dy, "_configured_room", lambda: "123")
    child = Mock()
    stop_watch = Mock()
    stop_watch.wait.side_effect = [False, True]
    switching = Mock()

    dy._watch_room_change("123", child, stop_watch, switching)

    switching.set.assert_not_called()
    child.stdin.close.assert_not_called()
