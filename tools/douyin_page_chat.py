"""Read chat from the official Douyin page's HTTP and WebSocket responses."""

import argparse
from collections import Counter, OrderedDict
import gzip
import json
from pathlib import Path
import re
import sys
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import Error, TimeoutError, sync_playwright

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from protobuf.douyin import ChatMessage, PushFrame, Response


def room_url(target):
    value = target.strip()
    if not re.fullmatch(r"[0-9]+", value):
        url = urlsplit(value)
        if url.scheme != "https" or url.netloc != "live.douyin.com":
            raise ValueError("Enter a public room ID or an https://live.douyin.com/ URL.")
        value = url.path.strip("/") or parse_qs(url.query).get("live_web_rid", [""])[0]
        if not re.fullmatch(r"[0-9]+", value):
            raise ValueError("The URL does not contain a public room ID.")
    return f"https://live.douyin.com/{value}"


def unpack_messages(raw, websocket=False):
    if websocket:
        raw = PushFrame().parse(raw).payload
    if raw.startswith(b"\x1f\x8b"):
        raw = gzip.decompress(raw)
    if not raw:
        return []
    return Response().parse(raw).messages_list


def watch(page, url, seconds, emit):
    counts = Counter()
    seen = OrderedDict()

    def consume(raw, *, websocket=False):
        try:
            messages = unpack_messages(raw, websocket)
        except (OSError, ValueError, EOFError):
            counts["decode_errors"] += 1
            return
        counts["messages"] += len(messages)
        for message in messages:
            if message.method not in ("WebcastChatMessage", "WebcastHotChatMessage"):
                continue
            try:
                chat = ChatMessage().parse(message.payload)
            except (OSError, ValueError, EOFError):
                counts["decode_errors"] += 1
                continue
            if not chat.content.strip():
                continue
            message_id = message.msg_id or chat.common.msg_id
            if message_id:
                if message_id in seen:
                    continue
                seen[message_id] = None
                if len(seen) > 4096:
                    seen.popitem(last=False)
            counts["chat"] += 1
            emit({"msg_id": str(message_id) if message_id else None, "nickname": chat.user.nick_name,
                  "content": chat.content})

    def on_response(response):
        endpoint = urlsplit(response.url)
        if endpoint.hostname != "live.douyin.com":
            return
        if endpoint.path.rstrip("/") == "/webcast/room/web/enter":
            counts["room_http"] += 1
            return
        if endpoint.path.rstrip("/") != "/webcast/im/fetch":
            return
        counts["fetch_http"] += 1
        if response.ok:
            try:
                raw = response.body()
            except Error:
                counts["body_errors"] += 1
            else:
                consume(raw)

    def on_websocket(socket):
        endpoint = urlsplit(socket.url)
        if not (endpoint.hostname or "").endswith(".douyin.com") or "/webcast/im/" not in endpoint.path:
            return
        counts["websockets"] += 1

        def on_frame(frame):
            if isinstance(frame, bytes):
                counts["frames"] += 1
                consume(frame, websocket=True)

        socket.on("framereceived", on_frame)

    page.on("response", on_response)
    page.on("websocket", on_websocket)
    try:
        response = page.goto(url, wait_until="domcontentloaded", timeout=20_000)
    except TimeoutError:
        counts["navigation_timeout"] += 1
    else:
        if response:
            counts["page_http_status"] = response.status
    page.wait_for_timeout(seconds * 1000)
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("room", help="Public room ID or Douyin live URL")
    parser.add_argument("--seconds", type=int, default=30, help="Observation time after navigation")
    parser.add_argument("--counts-only", action="store_true", help="Print counts without chat text")
    args = parser.parse_args()
    if args.seconds < 1:
        parser.error("--seconds must be positive")
    try:
        url = room_url(args.room)
    except ValueError as error:
        parser.error(str(error))

    def emit(record):
        if not args.counts_only:
            print(json.dumps(record, ensure_ascii=False), flush=True)

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="chrome")
            try:
                counts = watch(browser.new_page(), url, args.seconds, emit)
            finally:
                browser.close()
    except Error as error:
        print(f"Browser failed: {str(error).splitlines()[0]}", file=sys.stderr)
        return 1
    print(json.dumps({"room": url, "chat": 0, "frames": 0, "fetch_http": 0, **counts}), file=sys.stderr)
    return 0 if counts["chat"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
