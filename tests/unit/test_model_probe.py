import json
from types import SimpleNamespace

import httpx

from utils import model_probe
from utils.gpt_model import chatgpt


def test_probe_returns_stream_text_and_success(monkeypatch):
    def send(request):
        body = json.loads(request.content)
        assert body["stream"] is True
        assert body["model"] == "chosen"
        assert request.headers["Authorization"] == "Bearer test-key"
        assert request.url.path == "/v1/chat/completions"
        return httpx.Response(
            200, headers={"content-type": "text/event-stream"},
            text='data: {"choices":[{"delta":{"content":"连接"}}]}\n\n'
                 'data: {"choices":[{"delta":{"content":"成功"}}]}\n\n'
                 'data: [DONE]\n\n',
        )

    real_client = model_probe.OpenAI
    with httpx.Client(transport=httpx.MockTransport(send)) as client:
        monkeypatch.setattr(model_probe, "OpenAI", lambda **kwargs: real_client(http_client=client, **kwargs))
        events = list(model_probe.stream_probe("https://test.invalid/v1", "chosen", "test-key"))
    assert events[:2] == [("text", "连接"), ("text", "成功")]
    assert events[2][0] == "success"


def test_probe_displays_http_status_without_disclosing_the_key(monkeypatch):
    real_client = model_probe.OpenAI
    transport = httpx.MockTransport(lambda _: httpx.Response(401, json={"error": "secret-key"}))
    with httpx.Client(transport=transport) as client:
        monkeypatch.setattr(model_probe, "OpenAI", lambda **kwargs: real_client(http_client=client, **kwargs))
        assert list(model_probe.stream_probe("https://test.invalid/v1", "chosen", "secret-key")) == [
            ("error", "HTTP 401 · 请检查 API 密钥。"),
        ]


def test_streaming_failover_switches_before_first_text(monkeypatch):
    config = {"model": "primary", "preset": "", "fallback_endpoints": [
        {"api": "https://backup.test/v1", "api_key": "backup-key", "model": "backup"},
    ]}
    model = chatgpt.Chatgpt({"api": "https://primary.test/v1", "api_key": ["first"]}, config)
    notices = []

    def response(candidate, _messages):
        yield SimpleNamespace(choices=[])
        if candidate.data_chatgpt["model"] == "backup":
            assert candidate.data_openai["api_key"] == ["backup-key"]
            yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="成功"))])

    monkeypatch.setattr(chatgpt.Chatgpt, "_stream_response", response)
    monkeypatch.setattr(chatgpt.time, "sleep", lambda _: None)
    chunks = list(model.chat_stream("test", "streaming-fallback-test", notify=notices.append))
    assert [chunk.choices[0].delta.content for chunk in chunks] == ["成功"]
    assert notices == ["Token 不足了，正在后台充钱，请稍等。", "Token 已经充上了，请继续提问。"]


def test_selected_order_reuses_each_profiles_settings(monkeypatch):
    model = chatgpt.Chatgpt(
        {"api": "https://main.test/v1", "api_key": ["main-key"]},
        {"model": "main", "preset": "main preset", "stream": False, "temperature": 0.3,
         "live_model_order": [2, 0, 1],
         "fallback_endpoints": [{}, {
             "api": "https://second.test/v1", "model": "second", "api_key": ["second-key"],
             "preset": "second preset", "stream": True, "temperature": 0.8,
         }]},
    )
    calls = []

    def stream(candidate, messages):
        calls.append((candidate.data_openai["api_key"], candidate.get_sampling_params(), messages[0]["content"]))
        yield from ()

    def complete(candidate, messages):
        calls.append((candidate.data_openai["api_key"], candidate.get_sampling_params(), messages[0]["content"]))
        return "主模型恢复回复"

    monkeypatch.setattr(chatgpt.Chatgpt, "_stream_response", stream)
    monkeypatch.setattr(chatgpt.Chatgpt, "chat_with_gpt", complete)
    monkeypatch.setattr(chatgpt.time, "sleep", lambda _: None)
    notices = []
    chunks = list(model.chat_stream("test", "selected-order-test", notify=notices.append))

    assert calls == [
        (["second-key"], {"temperature": 0.8}, "second preset"),
        (["main-key"], {"temperature": 0.3}, "main preset"),
    ]
    assert chunks[0].choices[0].delta.content == "主模型恢复回复"
    assert model.active_model_slot == 0


def test_live_status_reports_preferred_model_then_successful_backup():
    model = chatgpt.Chatgpt(
        {"api": "https://main.test/v1", "api_key": ["main-key"]},
        {"model": "main", "preset": "", "live_model_order": [2, 0], "fallback_endpoints": [
            {}, {"api": "https://backup.test/v1", "model": "backup", "api_key": "secret"},
        ]},
    )
    assert model.live_model_status() == {"state": "ready", "slot": 2, "model": "backup"}
    model.model_attempt_in_progress = True
    model._model_failed("backup", lambda _: None)
    assert model.live_model_status()["state"] == "switching"
    model.model_attempt_in_progress = False
    assert model.live_model_status()["state"] == "unavailable"
    model._model_ready(0, lambda _: None)
    assert model.live_model_status() == {"state": "active", "slot": 0, "model": "main"}
