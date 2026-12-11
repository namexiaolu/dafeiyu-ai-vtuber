"""内置抖音直播弹幕监听器，输出主程序使用的 JSON Lines 事件。"""

from collections import OrderedDict
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
from urllib.parse import urlencode

import requests
import websocket

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from protobuf.douyin import (
    ChatMessage,
    CommonTextMessage,
    ControlMessage,
    EmojiChatMessage,
    EpisodeChatMessage,
    FansclubMessage,
    GiftMessage,
    LikeMessage,
    LiveShoppingMessage,
    MatchAgainstScoreMessage,
    MemberMessage,
    ProductChangeMessage,
    PushFrame,
    Response,
    RoomMessage,
    RoomRankMessage,
    RoomStatsMessage,
    RoomUserSeqMessage,
    SocialMessage,
    UpdateFanTicketMessage,
)


ROOM_RESPONSE_ERROR = re.compile(
    r"^room/enter 返回非 JSON: HTTP (\d{3}) enc=\S+ len=(\d+)"
)
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/153.0.0.0 Safari/537.36"
)
SIGN_SCRIPT = Path(__file__).with_name("douyin_sign_cli.js")
SIGN_SOURCE = Path(__file__).with_name("douyin_sign.js")
SIGN_KEYS = (
    "live_id",
    "aid",
    "version_code",
    "webcast_sdk_version",
    "room_id",
    "sub_room_id",
    "sub_channel_id",
    "did_rule",
    "user_unique_id",
    "device_platform",
    "device_type",
    "ac",
    "identity",
)
MESSAGE_TYPES = {
    "WebcastChatMessage": ChatMessage,
    "WebcastHotChatMessage": ChatMessage,
    "WebcastEmojiChatMessage": EmojiChatMessage,
    "WebcastEpisodeChatMessage": EpisodeChatMessage,
    "WebcastGiftMessage": GiftMessage,
    "WebcastLikeMessage": LikeMessage,
    "WebcastChatLikeMessage": LikeMessage,
    "WebcastMemberMessage": MemberMessage,
    "WebcastSocialMessage": SocialMessage,
    "WebcastRoomUserSeqMessage": RoomUserSeqMessage,
    "WebcastRoomStatsMessage": RoomStatsMessage,
    "WebcastRoomRankMessage": RoomRankMessage,
    "WebcastRoomMessage": RoomMessage,
    "WebcastFansclubMessage": FansclubMessage,
    "WebcastControlMessage": ControlMessage,
    "WebcastMatchAgainstScoreMessage": MatchAgainstScoreMessage,
    "WebcastLiveShoppingMessage": LiveShoppingMessage,
    "WebcastProductChangeMessage": ProductChangeMessage,
    "WebcastCommonTextMessage": CommonTextMessage,
    "WebcastUpdateFanTicketMessage": UpdateFanTicketMessage,
}


def room_error_status(error):
    """Convert legacy room response errors into WebUI status records."""
    match = ROOM_RESPONSE_ERROR.match(str(error))
    if not match:
        return {"kind": "status", "state": "unavailable"}
    status, length = map(int, match.groups())
    return {
        "kind": "status",
        "state": "room_empty_response" if length == 0 else "room_invalid_response",
        "http_status": status,
    }


def _text(value):
    if value is None:
        return None
    text = str(value)
    return text if text not in ("", "0") else None


def _number(value):
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    if number.is_integer():
        return int(number)
    return number


def _image_url(image):
    urls = getattr(image, "url_list", None) if image else None
    return urls[0] if urls else None


def _user_fields(user):
    if user is None:
        return {}
    pay_grade = getattr(user, "pay_grade", None)
    fans_club = getattr(getattr(user, "fans_club", None), "data", None)
    return {
        "user": user.nick_name or None,
        "uid": _text(user.id_str) or _text(user.id),
        "avatar_url": _image_url(getattr(user, "avatar_thumb", None)),
        "user_level": _number(getattr(pay_grade, "level", None)),
        "fans_club_level": _number(getattr(fans_club, "level", None)),
    }


def _message_id(message, payload):
    common = getattr(payload, "common", None) or getattr(payload, "common_info", None)
    return _text(message.msg_id) or _text(getattr(common, "msg_id", None))


def _base_event(kind, method, message, payload):
    record = {
        "kind": kind,
        "type": kind,
        "method": method,
        "msg_id": _message_id(message, payload),
    }
    user = getattr(payload, "user", None)
    if user is None:
        common = getattr(payload, "common", None) or getattr(payload, "common_info", None)
        user = getattr(common, "user", None)
    record.update({key: value for key, value in _user_fields(user).items() if value is not None})
    return record


def _first_positive(*values):
    for value in values:
        try:
            if float(value or 0) > 0:
                return value
        except (TypeError, ValueError):
            continue
    return 1


def decode_event(message):
    """Decode one Webcast message into a normalized event record."""
    method = message.method
    payload_type = MESSAGE_TYPES.get(method)
    if payload_type is None:
        return {
            "kind": "unknown_event",
            "type": "unknown_event",
            "method": method,
            "msg_id": _text(message.msg_id),
            "payload_size": len(message.payload or b""),
        }

    try:
        payload = payload_type().parse(message.payload)
    except Exception:
        return None

    if method in {
        "WebcastChatMessage",
        "WebcastHotChatMessage",
        "WebcastEpisodeChatMessage",
    }:
        content = (getattr(payload, "content", "") or "").strip()
        if not content:
            return None
        return {**_base_event("chat", method, message, payload), "content": content}

    if method == "WebcastEmojiChatMessage":
        emoji = getattr(payload, "emoji_content", None)
        content = (
            getattr(payload, "default_content", None)
            or getattr(emoji, "default_pattern", None)
            or "[表情]"
        )
        return {**_base_event("chat", method, message, payload), "content": content}

    if method == "WebcastGiftMessage":
        gift_message = payload
        gift = getattr(gift_message, "gift", None)
        gift_name = (
            getattr(gift, "name", None)
            or getattr(getattr(gift_message, "tray_display_text", None), "default_pattern", None)
            or getattr(gift, "describe", None)
            or "[礼物]"
        )
        count = _first_positive(
            getattr(gift_message, "count", None),
            getattr(gift_message, "repeat_count", None),
            getattr(gift_message, "group_count", None),
        )
        record = _base_event(
            "gift",
            method,
            message,
            gift_message,
        )
        record.update(
            {
                "content": f"送出了{gift_name} × {_number(count)}",
                "gift_name": gift_name,
                "gift_id": _text(getattr(gift_message, "gift_id", None) or getattr(gift, "id", None)),
                "gift_count": _number(count),
                "repeat_count": _number(getattr(gift_message, "repeat_count", None)),
                "combo_count": _number(getattr(gift_message, "combo_count", None)),
                "total_count": _number(getattr(gift_message, "total_count", None)),
                "repeat_end": _number(getattr(gift_message, "repeat_end", None)),
                "gift_image": _image_url(getattr(gift, "image", None))
                or _image_url(getattr(gift, "icon", None)),
            }
        )
        return record

    if method in {"WebcastLikeMessage", "WebcastChatLikeMessage"}:
        count = _number(payload.count)
        return {
            **_base_event("like", method, message, payload),
            "content": f"{payload.user.nick_name or '用户'} 点了 {count} 个赞",
            "count": count,
            "total_likes": _number(payload.total),
        }

    if method == "WebcastMemberMessage":
        nickname = payload.user.nick_name or "用户"
        content = (
            f"{nickname} {payload.action_description}"
            if payload.action_description
            else f"{nickname} 进入了直播间"
        )
        return {
            **_base_event("member", method, message, payload),
            "content": content,
            "member_count": _number(payload.member_count),
            "enter_type": _number(payload.enter_type),
            "action": _number(payload.action),
        }

    if method == "WebcastSocialMessage":
        nickname = payload.user.nick_name or "用户"
        if payload.action == 1:
            content = f"{nickname} 关注了主播"
        elif payload.share_type:
            content = f"{nickname} 分享了直播间"
        else:
            content = f"{nickname} 与直播间互动"
        return {
            **_base_event("social", method, message, payload),
            "content": content,
            "action": _number(payload.action),
            "share_type": _number(payload.share_type),
            "follow_count": _number(payload.follow_count),
        }

    if method == "WebcastRoomUserSeqMessage":
        return {
            **_base_event("stats", method, message, payload),
            "viewer": _number(payload.total),
            "total_user": _number(payload.total_user),
            "total_user_text": payload.total_user_str,
            "total_text": payload.total_str,
            "popularity": _number(payload.popularity),
            "total_pv_for_anchor": payload.total_pv_for_anchor,
            "content": f"当前直播间人数 {_number(payload.total)}",
        }

    if method == "WebcastRoomStatsMessage":
        viewer = _number(payload.total)
        return {
            **_base_event("stats", method, message, payload),
            "viewer": viewer,
            "display_text": payload.display_long or payload.display_middle or payload.display_short,
            "content": payload.display_long or payload.display_middle or payload.display_short or "直播间统计数据更新",
        }

    if method == "WebcastRoomRankMessage":
        ranks = []
        for index, item in enumerate(payload.ranks_list, 1):
            ranks.append(
                {
                    "rank": index,
                    "username": item.user.nick_name if item.user else None,
                    "uid": _text(item.user.id_str) or _text(item.user.id) if item.user else None,
                    "score": item.score_str,
                    "hidden": item.profile_hidden,
                }
            )
        return {**_base_event("rank", method, message, payload), "content": "直播间排行榜更新", "ranks": ranks}

    if method == "WebcastRoomMessage":
        return {**_base_event("room_message", method, message, payload), "content": payload.content}

    if method == "WebcastFansclubMessage":
        action = "upgrade" if payload.type == 1 else "join"
        nickname = payload.user.nick_name if payload.user else "用户"
        return {
            **_base_event("fansclub", method, message, payload),
            "content": payload.content or f"{nickname} {'升级了' if action == 'upgrade' else '加入了'}粉丝团",
            "action": action,
            "fanclub_type": _number(payload.type),
        }

    if method == "WebcastControlMessage":
        return {
            **_base_event("control", method, message, payload),
            "status": payload.status,
            "content": "直播已结束" if payload.status == 3 else f"直播状态: {payload.status}",
        }

    if method == "WebcastMatchAgainstScoreMessage":
        against = payload.against
        return {
            **_base_event("match_score", method, message, payload),
            "left_name": against.left_name,
            "left_goal": against.left_goal,
            "right_name": against.right_name,
            "right_goal": against.right_goal,
            "content": f"{against.left_name or '左队'} {against.left_goal or '0'} : "
            f"{against.right_goal or '0'} {against.right_name or '右队'}",
        }

    if method == "WebcastLiveShoppingMessage":
        return {
            **_base_event("shopping", method, message, payload),
            "content": "直播购物事件",
            "message_type": _number(payload.msg_type),
            "promotion_id": _text(payload.promotion_id),
        }

    if method == "WebcastProductChangeMessage":
        return {
            **_base_event("shopping", method, message, payload),
            "content": payload.update_toast or "商品列表更新",
            "total": _number(payload.total),
        }

    if method == "WebcastCommonTextMessage":
        return {
            **_base_event("common_text", method, message, payload),
            "content": payload.scene or "直播间文本事件",
            "scene": payload.scene,
        }

    if method == "WebcastUpdateFanTicketMessage":
        return {
            **_base_event("fan_ticket", method, message, payload),
            "content": payload.room_fan_ticket_count_text or "粉丝灯牌更新",
            "fan_ticket_count": _number(payload.room_fan_ticket_count),
        }

    return None


def _gzip_payload(package):
    payload = package.payload or b""
    if len(payload) >= 2 and payload[:2] == b"\x1f\x8b":
        return gzip.decompress(payload)
    return payload


def _signature_input(params):
    return ",".join(f"{key}={params.get(key, '')}" for key in SIGN_KEYS)


def generate_signature(params):
    md5_value = hashlib.md5(_signature_input(params).encode("utf-8")).hexdigest()
    if not shutil.which("node"):
        raise RuntimeError("缺少 Node.js，无法生成抖音 WebSocket 签名")
    result = subprocess.run(
        ["node", str(SIGN_SCRIPT), md5_value],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode or not result.stdout.strip():
        detail = (result.stderr or "").strip()
        raise RuntimeError(f"抖音签名生成失败{': ' + detail if detail else ''}")
    return result.stdout.strip()


def _bootstrap_session(session):
    response = session.get(
        "https://live.douyin.com/",
        headers={"User-Agent": USER_AGENT},
        timeout=(10, 30),
    )
    response.raise_for_status()
    ttwid = session.cookies.get("ttwid")
    if not ttwid:
        raise RuntimeError("抖音首页没有返回 ttwid Cookie")
    return ttwid


def _resolve_room(session, web_rid):
    ms_token = secrets.token_urlsafe(96)
    params = {
        "aid": "6383",
        "app_name": "douyin_web",
        "live_id": "1",
        "device_platform": "web",
        "language": "zh-CN",
        "enter_from": "page_refresh",
        "cookie_enabled": "true",
        "screen_width": "1536",
        "screen_height": "864",
        "browser_language": "zh-CN",
        "browser_platform": "Win32",
        "browser_name": "Mozilla",
        "browser_version": (
            "5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
        ),
        "web_rid": str(web_rid),
        "msToken": ms_token,
    }
    response = session.get(
        "https://live.douyin.com/webcast/room/web/enter/",
        params=params,
        headers={
            "User-Agent": USER_AGENT,
            "Referer": f"https://live.douyin.com/{web_rid}",
            "Cookie": f"ttwid={session.cookies.get('ttwid')}; msToken={ms_token}",
        },
        timeout=(10, 30),
    )
    response.raise_for_status()
    body = response.json()
    rooms = body.get("data", {}).get("data") or []
    room = rooms[0] if rooms else {}
    room_id = str(room.get("id_str") or room.get("id") or "")
    if not room_id:
        raise RuntimeError(f"未取到房间信息: {body.get('data', {})}")
    return {
        "room_id": room_id,
        "status": str(room.get("status", "")),
        "title": room.get("title") or "",
    }


def _build_ws_url(room_id):
    user_unique_id = "".join(
        [str(secrets.randbelow(9) + 1)]
        + [str(secrets.randbelow(10)) for _ in range(18)]
    )
    params = {
        "app_name": "douyin_web",
        "version_code": "180800",
        "webcast_sdk_version": "1.0.14-beta.0",
        "update_version_code": "1.0.14-beta.0",
        "compress": "gzip",
        "device_platform": "web",
        "cookie_enabled": "true",
        "screen_width": "1536",
        "screen_height": "864",
        "browser_language": "zh-CN",
        "browser_platform": "Win32",
        "browser_name": "Mozilla",
        "browser_version": USER_AGENT,
        "browser_online": "true",
        "tz_name": "Asia/Shanghai",
        "cursor": "d-1_u-1",
        "host": "https://live.douyin.com",
        "aid": "6383",
        "live_id": "1",
        "did_rule": "3",
        "endpoint": "live_pc",
        "support_wrds": "1",
        "user_unique_id": user_unique_id,
        "im_path": "/webcast/im/fetch/",
        "identity": "audience",
        "need_persist_msg_count": "15",
        "insert_task_id": "",
        "live_reason": "",
        "room_id": room_id,
        "heartbeatDuration": "0",
    }
    params["signature"] = generate_signature(params)
    return "wss://webcast100-ws-web-lq.douyin.com/webcast/im/push/v2/?" + urlencode(params)


def _read_socket(web_rid, emit, stop):
    session = requests.Session()
    heartbeat = PushFrame(payload_type="hb").SerializeToString()
    seen = OrderedDict()
    try:
        ttwid = _bootstrap_session(session)
        info = _resolve_room(session, web_rid)
        emit({"kind": "status", "state": "connected", "room_id": info["room_id"], "title": info["title"]})
        if info["status"] != "2":
            emit({"kind": "status", "state": "offline"})
            return

        ws = websocket.create_connection(
            _build_ws_url(info["room_id"]),
            header=[
                f"User-Agent: {USER_AGENT}",
                f"Cookie: ttwid={ttwid}; msToken={secrets.token_urlsafe(96)}",
                "Origin: https://live.douyin.com",
            ],
            timeout=15,
        )
        ws.settimeout(5)
        last_ping = 0.0
        try:
            while not stop.is_set():
                now = time.monotonic()
                if now - last_ping >= 5:
                    ws.send(heartbeat, websocket.ABNF.OPCODE_PING)
                    last_ping = now
                try:
                    raw = ws.recv()
                except websocket.WebSocketTimeoutException:
                    continue
                if not raw or isinstance(raw, str):
                    continue
                package = PushFrame().parse(raw)
                response = Response().parse(_gzip_payload(package))
                if response.need_ack:
                    ack = PushFrame(
                        log_id=package.log_id,
                        payload_type="ack",
                        payload=response.internal_ext.encode("utf-8"),
                    ).SerializeToString()
                    ws.send(ack, websocket.ABNF.OPCODE_BINARY)
                for message in response.messages_list:
                    event = decode_event(message)
                    if event is None:
                        continue
                    key = (
                        f"{event.get('method')}:{event.get('msg_id')}"
                        if event.get("msg_id")
                        else None
                    )
                    if key and key in seen:
                        continue
                    if key:
                        seen[key] = None
                        if len(seen) > 10_000:
                            seen.popitem(last=False)
                    emit(event)
                    if event.get("kind") == "control" and event.get("status") == 3:
                        emit({"kind": "status", "state": "offline"})
                        return
        finally:
            ws.close()
    finally:
        session.close()


def run(target, emit, stop=None):
    stop = stop or threading.Event()
    previous = None
    while not stop.is_set():
        try:
            _read_socket(target, emit, stop)
            state = "offline"
        except requests.HTTPError as error:
            state = "retry"
            emit({"kind": "status", "state": state, "http_status": error.response.status_code if error.response else None})
        except (OSError, RuntimeError, ValueError, requests.RequestException) as error:
            state = "retry"
            emit({"kind": "status", "state": state, "error": type(error).__name__})
        if state != previous:
            previous = state
        stop.wait(3 if state == "retry" else 10)


def main():
    if sys.argv[1:] == ["--check"]:
        missing = []
        if not shutil.which("node"):
            missing.append("Node.js")
        if not SIGN_SCRIPT.is_file() or not SIGN_SOURCE.is_file():
            missing.append("签名脚本")
        if missing:
            print("缺少内置抖音弹幕依赖: " + "、".join(missing), file=sys.stderr)
            return 1
        print("抖音内置直连弹幕监听已就绪")
        return 0
    duration = None
    if len(sys.argv) == 4 and sys.argv[1].isdigit() and sys.argv[2] == "--seconds":
        try:
            duration = float(sys.argv[3])
        except ValueError:
            duration = None
    if duration is None and len(sys.argv) != 2 or not sys.argv[1].isdigit():
        print("用法: dydm_worker.py <抖音直播间号> [--seconds N]", file=sys.stderr)
        return 2

    stop = threading.Event()

    def exit_when_parent_stops():
        sys.stdin.read()
        os._exit(0)

    if duration is None:
        threading.Thread(target=exit_when_parent_stops, daemon=True).start()
    else:
        threading.Timer(max(0.1, duration), stop.set).start()

    def emit(record):
        try:
            print(json.dumps(record, ensure_ascii=False), flush=True)
        except OSError:
            stop.set()

    run(sys.argv[1], emit, stop)
    return 0


if __name__ == "__main__":
    sys.exit(main())
