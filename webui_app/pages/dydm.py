"""Real-time WebUI monitor for the built-in Douyin live-event reader."""

from collections import Counter, deque
from datetime import datetime
import json
from pathlib import Path
import subprocess
import sys
from threading import Lock, Thread

from nicegui import context, ui
import requests

from utils.my_log import logger
from utils.platforms.dy import _room_target
from webui_app.room_sync import read_room, write_room


WORKER = Path(__file__).resolve().parents[2] / "tools" / "dydm_worker.py"
STATUS = {
    "connected": "已连接直播间，正在获取真实事件",
    "offline": "直播间未开播或已结束，正在等待",
    "unavailable": "暂未取得房间信息，正在重试",
    "room_empty_response": "抖音房间接口返回空响应，正在重试",
    "room_invalid_response": "抖音房间接口返回了无法读取的数据，正在重试",
    "retry": "请求失败，正在重试",
}
KIND_LABELS = {
    "chat": "弹幕",
    "gift": "礼物",
    "gift_binding": "礼物特效",
    "member": "进场",
    "social": "关注/分享",
    "fansclub": "粉丝团",
    "room_message": "直播间消息",
}
FEED_KINDS = set(KIND_LABELS)
MAX_EVENTS = 200


class Monitor:
    def __init__(self, target, chat_log, config, state):
        self.target = str(target)
        self.chat_log = chat_log
        self.config = config
        self.state = state
        # 主程序自己监听 dydm 时，本页只做预览，避免第二路事件进入业务链路。
        self.preview_only = config.get("platform") == "dydm"
        if self.preview_only:
            logger.info("主程序已接管抖音监听，WebUI 抖音页仅预览，不转发事件")
        self.process = subprocess.Popen(
            [sys.executable, "-X", "utf8", str(WORKER), self.target],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.lock = Lock()
        self.events = deque(maxlen=MAX_EVENTS)
        self.sequence = 0
        self.counts = Counter()
        self.status = "正在连接"
        self.room_id = ""
        self.title = ""
        self.viewer = None
        self.total_user = None
        self.total_user_text = ""
        self.done = False
        self.stopping = False
        Thread(target=self._read, daemon=True).start()

    def _read(self):
        try:
            for line in self.process.stdout:
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                with self.lock:
                    kind = record.get("kind")
                    if kind == "status":
                        state = record.get("state")
                        label = STATUS.get(state)
                        if label:
                            code = record.get("http_status")
                            self.status = (
                                f"{label}（HTTP {code}）"
                                if isinstance(code, int)
                                else label
                            )
                        self.room_id = str(record.get("room_id") or self.room_id)
                        self.title = record.get("title") or self.title
                    elif kind == "stats":
                        if isinstance(record.get("viewer"), int):
                            self.viewer = record["viewer"]
                        if isinstance(record.get("total_user"), int):
                            self.total_user = record["total_user"]
                        self.total_user_text = (
                            record.get("total_user_text")
                            or self.total_user_text
                        )
                    elif kind in FEED_KINDS and record.get("content"):
                        self.sequence += 1
                        self.counts[kind] += 1
                        self.events.append(
                            (
                                self.sequence,
                                kind,
                                record.get("user") or "直播间",
                                record["content"],
                                datetime.now().strftime("%H:%M:%S"),
                            )
                        )
                        if (
                            not self.preview_only
                            and self.config.get("talk", "show_chat_log")
                        ):
                            self.chat_log.add(
                                {
                                    "type": "live",
                                    "data": {
                                        "event_type": KIND_LABELS[kind],
                                        "username": record.get("user") or "直播间",
                                        "content": record["content"],
                                        "timestamp": datetime.now().strftime(
                                            "%Y-%m-%d %H:%M:%S"
                                        ),
                                    },
                                }
                            )
                        if not self.preview_only:
                            try:
                                self._forward_to_main(kind, record)
                            except Exception:
                                logger.exception("直播事件转发主程序失败")
                    elif kind in {"like", "rank", "stream_adaptation", "control"}:
                        self.counts[kind] += 1
        finally:
            self.process.stdout.close()
            code = self.process.wait()
            with self.lock:
                self.done = True
                self.status = (
                    "已停止"
                    if self.stopping
                    else f"抖音直连监听已退出（{code}），请检查依赖或后台日志"
                )

    def _forward_to_main(self, kind, record):
        """把真实直播事件送入 main.py 的统一处理入口。"""
        payload = main_event_payload(kind, record, self.target)
        if payload is None:
            return
        host = self.config.get("api_ip")
        host = "127.0.0.1" if host in (None, "", "0.0.0.0") else host
        try:
            requests.post(
                f'http://{host}:{self.config.get("api_port")}/send',
                json=payload,
                timeout=1,
                proxies={"http": None, "https": None},
            )
        except requests.RequestException:
            pass
        except Exception:
            logger.exception("直播事件转发主程序失败")

    def stop(self):
        with self.lock:
            if self.stopping:
                return
            self.stopping = True
            if not self.done:
                self.status = "正在停止"
        self.process.stdin.close()

    def snapshot(self):
        with self.lock:
            return {
                "status": self.status,
                "sequence": self.sequence,
                "events": list(self.events),
                "counts": dict(self.counts),
                "done": self.done,
                "target": self.target,
                "room_id": self.room_id,
                "title": self.title,
                "viewer": self.viewer,
                "total_user": self.total_user,
                "total_user_text": self.total_user_text,
            }


def _room_text(snapshot):
    title = snapshot["title"] or "正在获取直播间信息"
    details = [f"房间 {snapshot['target']}"]
    if snapshot["room_id"]:
        details.append(f"内部 ID {snapshot['room_id']}")
    if snapshot["viewer"] is not None:
        details.append(f"当前在线 {snapshot['viewer']}")
    if snapshot["total_user_text"]:
        details.append(f"累计观看 {snapshot['total_user_text']}")
    elif snapshot["total_user"] is not None:
        details.append(f"累计观看 {snapshot['total_user']}")
    return f"{title} · " + " · ".join(details)


def _counter_text(counts):
    return (
        f"弹幕 {counts.get('chat', 0)}"
        f" · 礼物 {counts.get('gift', 0)}"
        f" · 进场 {counts.get('member', 0)}"
        f" · 点赞 {counts.get('like', 0)}"
        f" · 关注/分享 {counts.get('social', 0)}"
        f" · 其他 {counts.get('room_message', 0) + counts.get('fansclub', 0) + counts.get('rank', 0)}"
    )


def main_event_payload(kind, record, room_id):
    """Convert a live event into the payload accepted by main.py /send."""
    username = record.get("user") or "观众"
    common = {"platform": "dydm", "username": username, "room_id": str(room_id)}
    if record.get("msg_id"):
        common["msg_id"] = record["msg_id"]
    if kind == "chat":
        return {
            "type": "comment",
            "data": {
                **common,
                "type": "comment",
                "content": record.get("content") or "",
                "viewer_id": record.get("uid"),
                # 聊天页已经通过统一事件总线即时显示，避免主程序重复追加问题。
                "webui_silent": True,
            },
        }
    if kind == "member":
        return {
            "type": "entrance",
            "data": {
                **common,
                "type": "entrance",
                "content": "进入直播间",
            },
        }
    if kind == "gift":
        return {
            "type": "gift",
            "data": {
                **common,
                "type": "gift",
                "gift_name": record.get("gift_name") or "礼物",
                "num": max(1, int(record.get("gift_count") or 1)),
                "repeat_end": record.get("repeat_end"),
            },
        }
    if kind == "social" and record.get("action") == 1:
        return {
            "type": "follow",
            "data": {**common, "type": "follow"},
        }
    return None


def build_dydm_tab(config, chat_log, state):
    monitor = None
    last_seen = 0
    last_room = read_room() or str(config.get("room_display_id") or "")

    def sync_room_value(value):
        """把输入框里的房间号写回系统配置；返回是否可以继续使用。"""
        nonlocal last_room
        value = str(value or "").strip()
        try:
            _room_target(value)
        except ValueError as error:
            ui.notify(str(error), type="warning")
            return False
        if value == last_room:
            return True
        if not write_room(value) and read_room() != value:
            ui.notify("直播间号写入配置失败，请检查 config.json 权限", type="negative")
            return False
        last_room = value
        config.config["room_display_id"] = value
        return True

    def start():
        nonlocal monitor, last_seen
        if monitor and not monitor.snapshot()["done"]:
            return
        if not sync_room_value(room.value):
            return
        try:
            target = _room_target(room.value)
            next_monitor = Monitor(target, chat_log, config, state)
        except ValueError as error:
            ui.notify(str(error), type="warning")
            return
        except OSError:
            status.set_text("无法启动抖音直连进程")
            return
        if monitor:
            monitor.stop()
        monitor = next_monitor
        messages.clear()
        last_seen = 0
        status.set_text("正在连接")
        room_info.set_text(f"房间 {target} · 正在获取真实直播间信息")
        count.set_text("还没有收到事件")
        placeholder.set_visibility(True)
        start_button.disable()
        stop_button.enable()
        timer.activate()

    def restart():
        nonlocal monitor
        if monitor:
            monitor.stop()
        monitor = None
        start()

    def commit_room():
        previous = last_room
        if not sync_room_value(room.value):
            return
        if last_room == previous:
            return
        running = bool(monitor and not monitor.snapshot()["done"])
        if running:
            restart()
        ui.notify(
            "直播间号已更新，正在重新获取弹幕" if running else "直播间号已保存",
            type="positive",
        )

    def sync_room_from_config():
        nonlocal last_room
        current = read_room()
        if not current or current == last_room:
            return
        last_room = current
        config.config["room_display_id"] = current
        if (room.value or "").strip() != current:
            room.value = current
        if monitor and not monitor.snapshot()["done"]:
            restart()
        ui.notify("系统直播间号已更新，正在重新获取弹幕", type="info")

    def stop():
        if monitor:
            monitor.stop()
        stop_button.disable()

    def clear():
        nonlocal last_seen
        if monitor:
            last_seen = monitor.snapshot()["sequence"]
        messages.clear()
        placeholder.set_visibility(True)

    def refresh():
        nonlocal last_seen
        if monitor is None:
            return
        snapshot = monitor.snapshot()
        status.set_text(snapshot["status"])
        room_info.set_text(_room_text(snapshot))
        count.set_text(_counter_text(snapshot["counts"]))
        if snapshot["sequence"] > last_seen:
            placeholder.set_visibility(False)
            with messages:
                for number, kind, name, content, stamp in snapshot["events"]:
                    if number <= last_seen:
                        continue
                    label = KIND_LABELS[kind]
                    ui.chat_message(
                        f"[{label}] {content}",
                        name=name,
                        stamp=stamp,
                    ).classes("break-words")
            for element in list(messages)[:-MAX_EVENTS]:
                element.delete()
            last_seen = snapshot["sequence"]
            scroll.scroll_to(percent=1, duration=0)
        if snapshot["done"]:
            monitor.stop()
            timer.deactivate()
            start_button.enable()
            stop_button.disable()

    with ui.column().classes("w-full gap-3"):
        with ui.row().classes("w-full items-center gap-2"):
            room = ui.input(
                "直播间号或链接",
                value=last_room,
            ).props("outlined dense").classes("w-full sm:w-72")
            # 这个输入框会单独写回房间号，不走整页的“保存配置”脏状态。
            room.is_config_field = False
            room.on("keydown.enter", commit_room)
            room.on("blur", commit_room)
            start_button = ui.button(
                "开始监听", icon="play_arrow", on_click=start
            )
            stop_button = ui.button(
                "停止监听", icon="stop", on_click=stop
            ).props("outline")
            stop_button.disable()
            ui.button(
                icon="delete_sweep", on_click=clear
            ).props("flat round").tooltip("清空实时事件")
        with ui.card().classes("w-full gap-1"):
            room_info = ui.label("尚未连接直播间").classes("font-medium")
            status = ui.label("未启动").classes("text-sm text-gray-600")
            count = ui.label("还没有收到事件").classes("text-sm text-gray-600")
            if config.get("platform") == "dydm":
                ui.label(
                    "当前平台为抖音内置（dydm）：监听由主程序负责，本页只做预览；"
                    "这里的房间号会与系统设置双向同步。"
                ).classes("text-sm text-gray-600")
        with ui.scroll_area().classes(
            "w-full border rounded-lg"
        ).style("height:60vh;min-height:260px") as scroll:
            placeholder = ui.label(
                "连接后显示真实弹幕、礼物、进场和关注信息"
            ).classes("p-4 text-sm")
            messages = ui.column().classes("w-full px-4 py-2 gap-1")
    timer = ui.timer(0.4, refresh, active=False)
    ui.timer(1.0, sync_room_from_config)
    # 抖音内置平台由主程序负责业务监听，本页只做实时预览。
    # 启动后自动连一次，避免还要手动点「开始监听」才看到弹幕。
    if config.get("platform") == "dydm" and last_room:
        try:
            _room_target(last_room)
        except ValueError:
            pass
        else:
            ui.timer(0.8, start, once=True)
    context.client.on_delete(lambda: monitor.stop() if monitor else None)
