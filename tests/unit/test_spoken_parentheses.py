from types import SimpleNamespace

import pytest

from fakes import FakeAudio
from utils.my_handle import My_handle


@pytest.fixture
def reply_handle(configure, monkeypatch):
    handle = configure({
        "audio_synthesis_type": "edge-tts",
        "assistant_anchor": {"type": []},
        "filter": {"before_must_str_for_llm": [], "after_must_str_for_llm": []},
    })
    monkeypatch.setattr(My_handle, "audio", FakeAudio())
    return handle


@pytest.mark.parametrize("source, expected", [
    ("哈哈～（笑）要不要一起分享海底的快乐？（海音）", "哈哈～要不要一起分享海底的快乐？"),
    ("你好 (轻声（比心）)！", "你好 ！"),
    ("正文（未闭合", "正文（未闭合"),
    ("（动作）(音效)", None),
])
def test_reply_only_removes_parenthetical_text_from_speech(reply_handle, source, expected):
    message = {"type": "comment", "content": source}
    reply_handle.audio_synthesis_handle(message)

    assert message["content"] == source
    spoken = [args[0]["content"] for _, args in My_handle.audio.calls]
    assert spoken == ([] if expected is None else [expected])


def test_stream_does_not_split_at_punctuation_inside_parentheses(reply_handle, monkeypatch):
    text_chunks = ["哈哈～（笑。", "轻声！）", "来聊聊？", "今天见到你很高兴。", "（海音）"]

    def stream():
        for text in text_chunks:
            yield SimpleNamespace(choices=[SimpleNamespace(
                delta=SimpleNamespace(content=text), finish_reason=None,
            )])
            assert not My_handle.audio.calls
        yield SimpleNamespace(choices=[SimpleNamespace(
            delta=SimpleNamespace(content=None), finish_reason="stop",
        )])

    reply_handle.chatgpt = SimpleNamespace(
        get_gpt_resp=lambda *args, **kwargs: stream(),
        add_assistant_msg_to_session=lambda *args: None,
    )
    monkeypatch.setattr(reply_handle, "prohibitions_handle", lambda text: text)
    monkeypatch.setattr(reply_handle, "write_to_comment_log", lambda *args: None)
    displayed = []
    monkeypatch.setattr(reply_handle, "webui_show_chat_log_callback", lambda *args: displayed.append(args[-1]))

    reply_handle.llm_stream_handle_and_audio_synthesis(
        "chatgpt", {"username": "观众", "content": "你好"},
    )

    assert displayed == ["".join(text_chunks)]
    messages = [args[0] for _, args in My_handle.audio.calls]
    assert [item["content"] for item in messages] == ["哈哈～来聊聊？今天见到你很高兴。"]
    assert messages[0]["whole_reply"] is True
