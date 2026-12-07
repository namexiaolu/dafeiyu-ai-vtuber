"""Configuration shared by the live model runner and WebUI."""

from urllib.parse import urlsplit


MAX_BACKUPS = 3
MODEL_SLOTS = {0: "主模型", **{i: f"备用 {i}" for i in range(1, MAX_BACKUPS + 1)}}


def model_order(chatgpt):
    order = chatgpt.get("live_model_order")
    if not isinstance(order, list):
        return list(MODEL_SLOTS)
    return list(dict.fromkeys(slot for slot in order if type(slot) is int and slot in MODEL_SLOTS))


def api_keys(value):
    if isinstance(value, str):
        value = value.splitlines()
    return [key.strip() for key in (value or []) if isinstance(key, str) and key.strip()] or ["no-key"]


def backup_slots(chatgpt, openai):
    configured = chatgpt.get("fallback_endpoints")
    if isinstance(configured, list):
        return [item if isinstance(item, dict) else {} for item in configured[:MAX_BACKUPS]]
    names = chatgpt.get("fallback_models") or ""
    if not isinstance(names, str):
        return []
    keys = openai.get("api_key") or []
    return [
        {"api": openai.get("api") or "", "api_key": keys, "model": name}
        for name in dict.fromkeys(line.strip() for line in names.splitlines() if line.strip())
    ][:MAX_BACKUPS]


def valid_api_url(value):
    if not isinstance(value, str):
        return False
    try:
        url = urlsplit(value)
        port = url.port
        return (
            url.scheme in ("http", "https") and bool(url.hostname)
            and url.username is None and url.password is None
            and not url.query and not url.fragment and not any(char.isspace() for char in value)
            and (port is None or port > 0)
        )
    except ValueError:
        return False


def configured_backups(chatgpt, openai):
    return [
        slot for slot in backup_slots(chatgpt, openai)
        if slot.get("model") and valid_api_url(slot.get("api") or "")
    ]


def live_model_profiles(chatgpt, openai):
    slots = backup_slots(chatgpt, openai)
    for index in model_order(chatgpt):
        if index == 0:
            yield index, chatgpt, openai
        elif index <= len(slots):
            slot = slots[index - 1]
            if not slot.get("model") or not valid_api_url(slot.get("api") or ""):
                continue
            settings = {**chatgpt, **{key: value for key, value in slot.items() if key not in ("api", "api_key")}}
            yield index, settings, {"api": slot["api"], "api_key": api_keys(slot.get("api_key"))}


def uses_live_profiles(chatgpt, openai):
    return isinstance(chatgpt.get("live_model_order"), list) or bool(configured_backups(chatgpt, openai))
