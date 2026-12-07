"""Configuration shared by the live model runner and WebUI."""

from urllib.parse import urlsplit


MAX_BACKUPS = 3


def backup_slots(chatgpt, openai):
    configured = chatgpt.get("fallback_endpoints")
    if isinstance(configured, list):
        return [item if isinstance(item, dict) else {} for item in configured[:MAX_BACKUPS]]
    names = chatgpt.get("fallback_models") or ""
    if not isinstance(names, str):
        return []
    keys = openai.get("api_key") or []
    return [
        {"api": openai.get("api") or "", "api_key": keys[0] if keys else "", "model": name}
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
