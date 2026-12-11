"""生僻昵称走占位符，避免小模型把昵称改写成 markdown: 等无关文本。"""

from types import SimpleNamespace

from fakes import FakeAudio
from utils.my_handle import My_handle


RARE_NAME = "小阿梨๑ᵒᯅᵒ๑"


def test_safe_username_is_kept_as_is(handle):
    assert handle.llm_prompt_username("小阿梨") == "小阿梨"
    assert handle.llm_prompt_username("Alice_123") == "Alice_123"


def test_rare_username_uses_placeholder(handle):
    assert handle.llm_prompt_username(RARE_NAME) == handle.LLM_USERNAME_PLACEHOLDER


def test_restore_placeholder_returns_exact_username(handle):
    text = "哈喽{{USER}}，很高兴再次与你相遇。"

    assert handle.restore_llm_username(text, RARE_NAME) == f"哈喽{RARE_NAME}，很高兴再次与你相遇。"


def test_restore_placeholder_accepts_spacing_and_single_braces(handle):
    assert handle.restore_llm_username("你好{{ USER }}", RARE_NAME) == f"你好{RARE_NAME}"
    assert handle.restore_llm_username("你好{USER}", RARE_NAME) == f"你好{RARE_NAME}"
    assert handle.restore_llm_username("你好｛｛USER｝｝", RARE_NAME) == f"你好{RARE_NAME}"


def test_restore_leaves_plain_text_alone(handle):
    assert handle.restore_llm_username("没有占位符", RARE_NAME) == "没有占位符"
    assert handle.restore_llm_username(None, RARE_NAME) is None


def test_stream_restores_username_for_speech_and_webui(configure, monkeypatch):
    handle = configure({
        "audio_synthesis_type": "edge-tts",
        "assistant_anchor": {"type": []},
        "filter": {"before_must_str_for_llm": [], "after_must_str_for_llm": []},
    })
    monkeypatch.setattr(My_handle, "audio", FakeAudio())

    text_chunks = ["哈喽{{USER}}", "，欢迎。"]

    def stream():
        for text in text_chunks:
            yield SimpleNamespace(choices=[SimpleNamespace(
                delta=SimpleNamespace(content=text), finish_reason=None,
            )])
        yield SimpleNamespace(choices=[SimpleNamespace(
            delta=SimpleNamespace(content=None), finish_reason="stop",
        )])

    sessions = []
    handle.chatgpt = SimpleNamespace(
        get_gpt_resp=lambda *args, **kwargs: stream(),
        add_assistant_msg_to_session=lambda username, content: sessions.append((username, content)),
    )
    monkeypatch.setattr(handle, "prohibitions_handle", lambda text: text)
    monkeypatch.setattr(handle, "write_to_comment_log", lambda *args: None)
    displayed = []
    monkeypatch.setattr(handle, "webui_show_chat_log_callback", lambda *args: displayed.append(args[-1]))

    handle.llm_stream_handle_and_audio_synthesis(
        "chatgpt", {"username": RARE_NAME, "content": "你好"},
    )

    expected = f"哈喽{RARE_NAME}，欢迎。"
    assert displayed == [expected]
    assert [args[0]["content"] for _, args in My_handle.audio.calls] == [expected]
    # 会话记忆保留占位符，避免下一轮模型又去复写生僻字符
    assert sessions == [(RARE_NAME, "哈喽{{USER}}，欢迎。")]
