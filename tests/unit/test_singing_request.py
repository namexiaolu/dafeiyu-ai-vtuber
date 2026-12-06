import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from utils.audio import Audio
from utils.my_handle import My_handle
from utils import my_handle, singing


ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def singing_handle(configure, monkeypatch):
    config = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    config["choose_song"]["enable"] = True
    config["talk"]["show_chat_log"] = False
    config["database"]["comment_enable"] = False
    handle = configure(config)
    for name in ("is_data_repeat_in_limited_time", "blacklist_handle", "integral_handle",
                 "key_mapping_handle", "custom_cmd_handle"):
        monkeypatch.setattr(handle, name, Mock(return_value=False))
    monkeypatch.setattr(handle, "prohibitions_handle", lambda text: text)
    monkeypatch.setattr(handle, "local_qa_handle", Mock())
    return handle


@pytest.mark.parametrize(("comment", "title"), [
    ("唱一首孤勇者", "孤勇者"),
    ("唱一首 + 《孤勇者》", "孤勇者"),
    ("唱一首 小酒窝", "小酒窝"),
])
def test_comment_queues_singing(singing_handle, monkeypatch, tmp_path, comment, title):
    monkeypatch.setattr(singing, "LIBRARY", tmp_path)
    cached_audio = tmp_path / f"{title}.wav"
    cached_audio.touch()
    audio = Audio.__new__(Audio)
    audio.config = My_handle.config
    audio.common = My_handle.common
    audio._song_overlap_wanted = Mock(return_value=True)
    audio._enqueue_song = Mock()
    monkeypatch.setattr(My_handle, "audio", audio)

    singing_handle.comment_handle({"username": "观众", "content": comment})

    audio._enqueue_song.assert_called_once()
    item = audio._enqueue_song.call_args.args[0]
    assert item["type"] == "song"
    assert item["requested_by"] == "观众"
    assert item["skip_online_lyrics"]
    path = Path(item["voice_path"])
    assert path == cached_audio
    singing_handle.local_qa_handle.assert_not_called()


@pytest.mark.parametrize(("comment", "reply"), [
    ("唱一首", "请发送「唱一首 歌名」。"),
    ("唱一首../孤勇者", "请发送有效的歌曲名。"),
])
def test_singing_request_without_matching_audio(singing_handle, monkeypatch, comment, reply):
    synthesize = Mock()
    monkeypatch.setattr(singing_handle, "audio_synthesis_handle", synthesize)

    singing_handle.comment_handle({"username": "观众", "content": comment})

    synthesize.assert_called_once()
    message = synthesize.call_args.args[0]
    assert message["type"] == "comment"
    assert message["content"] == reply


@pytest.mark.parametrize("available", [True, False])
def test_cache_miss_generates_before_playback(singing_handle, monkeypatch, tmp_path, available):
    output = tmp_path / "新歌.wav"
    monkeypatch.setattr(singing, "LIBRARY", tmp_path)
    synthesize = Mock()
    monkeypatch.setattr(singing_handle, "audio_synthesis_handle", synthesize)
    pool = Mock()
    monkeypatch.setattr(My_handle, "singing_pool", pool)

    writer = Mock()
    monkeypatch.setattr(singing_handle, "_write_singing_lyrics", writer)

    def render(destination, write_lyrics, check_lyrics):
        assert destination == output
        assert write_lyrics is writer
        assert check_lyrics("清唱") == "清唱"
        if not available:
            raise singing.SingingError("歌词创作暂时没有返回结果，稍后再试吧。")
        destination.touch()
        return destination

    monkeypatch.setattr(my_handle, "generate_cover", render)
    singing_handle.comment_handle({"username": "观众", "content": "唱一首新歌"})
    assert [call.args[0]["type"] for call in synthesize.call_args_list] == ["comment"]
    job, *args = pool.submit.call_args.args
    job(*args)
    result = synthesize.call_args.args[0]
    if available:
        assert result["type"] == "song"
        assert result["content"] == str(output)
    else:
        assert result["type"] == "comment"
        assert "歌词创作" in result["content"]
    assert not My_handle.singing_slot.locked()


PHRASES = ["晚风吹过旧村庄", "金色稻浪翻成光", "一路笑声随船荡", "月亮照我回故乡", "星星落在小河上"]


@pytest.mark.parametrize("count", [4, 5])
def test_compose_score_aligns_each_syllable_and_rest(count):
    response = json.dumps({"lyrics": PHRASES[:count]}, ensure_ascii=False)
    result = singing.compose_score("稻香", f"```json\n{response}\n```", lambda text: text)
    assert result["lyrics"].split("SP") == PHRASES[:count]
    notes = result["notes"].split(" | ")
    lengths = result["durations"].split(" | ")
    assert len(notes) == len(lengths) == count * 8 - 1
    assert notes.count("rest") == count - 1
    assert all(float(length) > 0 for length in lengths)


@pytest.mark.parametrize("response", [None, "不是 JSON", '{"lyrics":["太短"]}'])
def test_compose_score_rejects_invalid_lyrics(response):
    with pytest.raises(singing.SingingError):
        singing.compose_score("稻香", response, lambda text: text)


def test_compose_score_applies_live_content_filter():
    response = json.dumps({"lyrics": PHRASES})
    with pytest.raises(singing.SingingError, match="直播过滤"):
        singing.compose_score("稻香", response, lambda text: None)


@pytest.mark.parametrize(("enabled", "comment"), [(True, "点歌孤勇者"), (False, "唱一首孤勇者")])
def test_singing_request_ignores_other_commands_and_respects_toggle(
    singing_handle, monkeypatch, enabled, comment,
):
    My_handle.config.config["choose_song"]["enable"] = enabled
    synthesize = Mock()
    monkeypatch.setattr(singing_handle, "audio_synthesis_handle", synthesize)
    assert not singing_handle.singing_request_handle({}, comment, "观众")
    synthesize.assert_not_called()
