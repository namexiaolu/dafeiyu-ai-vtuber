import json
from threading import Thread
from urllib.request import urlopen

from utils import live_history
from utils.gpt_model.chatgpt import Chatgpt
from utils.gpt_model import chatgpt
from utils.live2d_server import create_live2d_server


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
    model = Chatgpt({}, {"model": "primary", "preset": "", "fallback_models": "broken\nready\nready"})
    timeline = []

    def complete(candidate, _messages):
        name = candidate.data_chatgpt["model"]
        timeline.append(name)
        return "回复" if name == "ready" else None

    monkeypatch.setattr(Chatgpt, "chat_with_gpt", complete)
    monkeypatch.setattr(chatgpt.time, "sleep", lambda seconds: timeline.append(seconds))

    assert model._reply_with_failover([], timeline.append) == "回复"
    assert timeline == [
        "primary", "Token 不足了，正在后台充钱，请稍等。", 3,
        "broken", 3, "ready", "Token 已经充上了，请继续提问。",
    ]
    timeline.clear()
    assert model._reply_with_failover([], timeline.append) == "回复"
    assert timeline == ["ready"]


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
