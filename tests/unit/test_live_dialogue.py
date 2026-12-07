import json
import sqlite3
from threading import Thread
from urllib.request import urlopen

import httpx

from utils import live_history
from utils.model_fallbacks import configured_backups
from utils.gpt_model.chatgpt import Chatgpt
from utils.gpt_model import chatgpt
from utils.live2d_server import create_live2d_server


def test_viewer_id_is_added_to_existing_history(tmp_path, monkeypatch):
    path = tmp_path / "legacy.db"
    monkeypatch.setattr(live_history, "PATH", path)
    db = sqlite3.connect(path)
    with db:
        db.execute(
            "CREATE TABLE dialogue (id INTEGER PRIMARY KEY, kind TEXT, name TEXT, "
            "content TEXT, stamp TEXT, public INTEGER)"
        )
        db.execute("INSERT INTO dialogue VALUES (1, 'comment', '旧昵称', '你好', '', 1)")
    db.close()

    assert live_history.recent(public=True)[0]["name"] == "旧昵称"
    live_history.record("comment", "新昵称", "弹幕", public=True, viewer_id="7262435187654321")

    newest, previous = live_history.recent(public=True)
    assert newest["viewer_id"] == "7262435187654321"
    assert newest["name"] == "新昵称"
    assert previous["viewer_id"] is None


def test_history_keeps_full_text_and_paginates(tmp_path, monkeypatch):
    monkeypatch.setattr(live_history, "PATH", tmp_path / "dialogue.db")
    full_text = "一条完整弹幕\n" * 100
    message_id = live_history.record("comment", "观众", full_text)
    answer = live_history.record("answer", "大肥鱼", "你好", public=True)
    assert [row["id"] for row in live_history.recent(public=True)] == [answer]
    assert live_history.recent(before=answer)[0]["content"] == full_text
    live_history.publish_comment(message_id)
    assert [row["id"] for row in live_history.recent(public=True)] == [answer, message_id]


def test_failover_tries_models_in_order_and_announces_recovery(monkeypatch):
    model = Chatgpt(
        {"api": "https://primary.test/v1", "api_key": ["primary-key"]},
        {"model": "shared-model", "preset": "", "fallback_endpoints": [
            {"api": "https://backup1.test/v1", "model": "shared-model", "api_key": "first-key"},
            {"api": "https://backup2.test/v1", "model": "model2", "api_key": "second-key"},
            {"api": "https://backup3.test/v1", "model": "model3", "api_key": "third-key"},
        ]},
    )
    timeline = []

    def complete(request):
        timeline.append((str(request.url), request.headers["Authorization"], json.loads(request.content)["model"]))
        if request.url.host != "backup3.test":
            return httpx.Response(503, json={"error": {"message": "unavailable"}})
        return httpx.Response(200, json={"choices": [{"message": {"content": "回复"}}]})

    real_client = chatgpt.openai.OpenAI
    with httpx.Client(transport=httpx.MockTransport(complete)) as http_client:
        monkeypatch.setattr(chatgpt.openai, "OpenAI", lambda **kwargs: real_client(http_client=http_client, **kwargs))
        monkeypatch.setattr(chatgpt.time, "sleep", lambda seconds: timeline.append(seconds))
        assert model._reply_with_failover([], timeline.append) == "回复"
        third = ("https://backup3.test/v1/chat/completions", "Bearer third-key", "model3")
        assert timeline == [
            ("https://primary.test/v1/chat/completions", "Bearer primary-key", "shared-model"),
            "Token 不足了，正在后台充钱，请稍等。", 3,
            ("https://backup1.test/v1/chat/completions", "Bearer first-key", "shared-model"), 3,
            ("https://backup2.test/v1/chat/completions", "Bearer second-key", "model2"), 3,
            third, "Token 已经充上了，请继续提问。",
        ]
        timeline.clear()
        assert model._reply_with_failover([], timeline.append) == "回复"
        assert timeline == [third]


def test_legacy_names_keep_their_endpoint_and_structured_slots_take_precedence():
    primary = {"api": "https://primary.test/v1", "api_key": ["key"]}
    legacy = {"fallback_models": "first\nsecond\nthird\nfourth"}
    assert configured_backups(legacy, primary) == [
        {"api": primary["api"], "api_key": ["key"], "model": model}
        for model in ("first", "second", "third")
    ]
    assert configured_backups({**legacy, "fallback_endpoints": []}, primary) == []


def test_stage_endpoint_returns_only_latest_four_public_entries(tmp_path, monkeypatch):
    monkeypatch.setattr(live_history, "PATH", tmp_path / "dialogue.db")
    for index in range(6):
        live_history.record("answer", "大肥鱼", str(index), public=True)
    live_history.record("comment", "观众", "private")
    with create_live2d_server(0) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with urlopen(f"http://127.0.0.1:{server.server_address[1]}/live-dialogue", timeout=5) as response:
                assert [row["content"] for row in json.load(response)] == ["5", "4", "3", "2"]
        finally:
            server.shutdown()
            thread.join()
