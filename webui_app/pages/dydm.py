"""WebUI monitor for the built-in Douyin live-event reader."""

from collections import deque
from datetime import datetime
import json
from pathlib import Path
import subprocess
import sys
from threading import Lock, Thread

from nicegui import context, ui

from utils.platforms.dy import _room_target


WORKER = Path(__file__).resolve().parents[2] / "tools" / "dydm_worker.py"
STATUS = {
    "connected": "已连接，等待弹幕",
    "offline": "直播间未开播，正在等待",
    "unavailable": "暂未取得房间信息，正在重试",
    "room_empty_response": "抖音房间接口返回空响应，正在重试",
    "room_invalid_response": "抖音房间接口返回了无法读取的数据，正在重试",
    "retry": "请求失败，正在重试",
}
MAX_MESSAGES = 100


class Monitor:
    def __init__(self, target):
        self.process = subprocess.Popen(
            [sys.executable, "-X", "utf8", str(WORKER), target],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            text=True, encoding="utf-8",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.lock = Lock()
        self.messages = deque(maxlen=MAX_MESSAGES)
        self.count = 0
        self.status = "正在连接"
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
                    if record.get("kind") == "status":
                        label = STATUS.get(record.get("state"))
                        if label:
                            code = record.get("http_status")
                            self.status = f"{label}（HTTP {code}）" if isinstance(code, int) else label
                    elif record.get("kind") == "chat" and record.get("content"):
                        self.count += 1
                        self.messages.append((
                            self.count, record.get("user") or "观众",
                            record["content"], datetime.now().strftime("%H:%M:%S"),
                        ))
        finally:
            self.process.stdout.close()
            code = self.process.wait()
            with self.lock:
                self.done = True
                self.status = "已停止" if self.stopping else f"抖音直连监听已退出（{code}），请检查依赖或后台日志"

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
            return self.status, self.count, list(self.messages), self.done


def build_dydm_tab(config):
    monitor = None
    last_seen = 0

    def start():
        nonlocal monitor, last_seen
        if monitor and not monitor.snapshot()[3]:
            return
        try:
            target = _room_target(room.value)
            next_monitor = Monitor(target)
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
        count.set_text("0 条弹幕")
        placeholder.set_visibility(True)
        room.disable()
        start_button.disable()
        stop_button.enable()
        timer.activate()
        refresh()

    def stop():
        if monitor:
            monitor.stop()
        stop_button.disable()

    def clear():
        nonlocal last_seen
        if monitor:
            last_seen = monitor.snapshot()[1]
        messages.clear()
        placeholder.set_visibility(True)

    def refresh():
        nonlocal last_seen
        state, total, records, done = monitor.snapshot()
        status.set_text(state)
        count.set_text(f"{total} 条弹幕")
        if total > last_seen:
            placeholder.set_visibility(False)
            with messages:
                for number, name, content, stamp in records:
                    if number > last_seen:
                        ui.chat_message(content, name=name, stamp=stamp).classes("break-words")
            for element in list(messages)[:-MAX_MESSAGES]:
                element.delete()
            last_seen = total
            scroll.scroll_to(percent=1, duration=0)
        if done:
            monitor.stop()
            timer.deactivate()
            room.enable()
            start_button.enable()
            stop_button.disable()

    with ui.column().classes("w-full gap-3"):
        with ui.row().classes("w-full items-center gap-2"):
            room = ui.input("直播间号或链接", value=str(config.get("room_display_id") or "")).props(
                "outlined dense"
            ).classes("w-full sm:w-72")
            room.on("keydown.enter", start)
            start_button = ui.button("开始监听", icon="play_arrow", on_click=start)
            stop_button = ui.button("停止监听", icon="stop", on_click=stop).props("outline")
            stop_button.disable()
            ui.button(icon="delete_sweep", on_click=clear).props("flat round").tooltip("清空弹幕")
        with ui.row().classes("w-full items-center justify-between text-sm"):
            status = ui.label("未启动")
            count = ui.label("0 条弹幕")
        with ui.scroll_area().classes("w-full border rounded-lg").style("height:60vh;min-height:260px") as scroll:
            placeholder = ui.label("暂无弹幕").classes("p-4 text-sm")
            messages = ui.column().classes("w-full px-4 py-2 gap-1")
    timer = ui.timer(0.4, refresh, active=False)
    context.client.on_delete(lambda: monitor.stop() if monitor else None)
