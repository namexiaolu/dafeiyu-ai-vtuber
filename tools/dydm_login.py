"""Capture a user-authorized Douyin web session for the local DYDM worker."""

import json
import os
from pathlib import Path
import tempfile
import time


SESSION_PATH = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share") / "Dafeiyu" / "dydm-session.json"
LIVE_URL = "https://live.douyin.com/"
LOGIN_COOKIES = {"sessionid", "sessionid_ss"}


def usable_cookies(cookies):
    now = time.time()
    return [
        cookie for cookie in cookies
        if isinstance(cookie, dict)
        and cookie.keys() >= {"name", "value", "domain", "path", "secure", "expires"}
        and cookie["domain"] in {".douyin.com", "live.douyin.com", ".live.douyin.com"}
        and (cookie["expires"] == -1 or cookie["expires"] > now)
    ]


def apply_saved_session(session):
    try:
        cookies = usable_cookies(json.loads(SESSION_PATH.read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError, KeyError):
        return False
    if not any(cookie.get("name") in LOGIN_COOKIES and cookie.get("value") for cookie in cookies):
        return False
    for cookie in cookies:
        session.cookies.set(
            cookie["name"], cookie["value"], domain=cookie["domain"], path=cookie["path"],
            secure=cookie["secure"], expires=None if cookie["expires"] == -1 else int(cookie["expires"]),
        )
    return True


def save_session(cookies):
    SESSION_PATH.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=SESSION_PATH.parent, delete=False,
    ) as handle:
        path = Path(handle.name)
        try:
            json.dump(cookies, handle)
        except Exception:
            handle.close()
            path.unlink(missing_ok=True)
            raise
    try:
        os.replace(path, SESSION_PATH)
    finally:
        path.unlink(missing_ok=True)


def login():
    try:
        from playwright.sync_api import Error, sync_playwright
    except ImportError:
        return 1

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="chrome", headless=False)
            context = browser.new_context()
            page = context.new_page()
            page.goto(LIVE_URL, wait_until="domcontentloaded", timeout=25000)
            deadline = time.monotonic() + 180
            while time.monotonic() < deadline and browser.is_connected() and not page.is_closed():
                cookies = usable_cookies(context.cookies([LIVE_URL]))
                if any(cookie["name"] in LOGIN_COOKIES and cookie["value"] for cookie in cookies):
                    save_session(cookies)
                    return 0
                page.wait_for_timeout(500)
    except (Error, OSError):
        return 1
    return 1


if __name__ == "__main__":
    raise SystemExit(login())
