from utils.gift_actions import GiftBlessings


def test_small_heart_blessing_mentions_viewer_and_gift_count():
    blessings = GiftBlessings()
    data = {"username": "小明", "gift_name": "小心心 x3", "num": 3}

    handled, message = blessings.resolve(
        data, {"small_heart_blessing": {"enable": True, "cooldown_seconds": 30}}, now=60
    )

    assert handled is True
    assert message.startswith("谢谢小明送来的3个小心心。")


def test_small_heart_blessing_suppresses_repeated_combo_during_cooldown():
    blessings = GiftBlessings()
    settings = {"small_heart_blessing": {"enable": True, "cooldown_seconds": 30}}
    data = {"username": "小明", "gift_name": "小心心", "num": 1}

    assert blessings.resolve(data, settings, now=60)[0] is True
    assert blessings.resolve(data, settings, now=61) == (True, None)


def test_small_heart_blessing_can_run_again_after_cooldown():
    blessings = GiftBlessings()
    settings = {"small_heart_blessing": {"enable": True, "cooldown_seconds": 30}}
    data = {"username": "小明", "gift_name": "小心心", "num": 1}

    blessings.resolve(data, settings, now=60)
    handled, message = blessings.resolve(data, settings, now=91)

    assert handled is True
    assert message.startswith("谢谢小明送来的1个小心心。")
