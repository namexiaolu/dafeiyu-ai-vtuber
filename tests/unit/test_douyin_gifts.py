from utils.platforms.dy import _gift_repeat_is_in_progress


def test_douyin_gift_repeat_progress_is_skipped():
    assert _gift_repeat_is_in_progress({"RepeatEnd": 0}) is True
    assert _gift_repeat_is_in_progress({"RepeatEnd": "0"}) is True
    assert _gift_repeat_is_in_progress({"RepeatEnd": False}) is True


def test_douyin_gift_repeat_final_event_is_processed():
    assert _gift_repeat_is_in_progress({"RepeatEnd": 1}) is False
    assert _gift_repeat_is_in_progress({"RepeatEnd": "1"}) is False
    assert _gift_repeat_is_in_progress({}) is False
