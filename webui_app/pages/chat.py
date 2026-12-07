"""极简独立聊天页：即时消息视窗与复合交互坞（文本与麦克风对话）。"""
import httpx
from nicegui import ui

from utils import live_history
from utils.model_fallbacks import MODEL_SLOTS
from utils.my_log import logger
from webui_app.options import CHAT_TYPE_OPTIONS
from webui_app.pages import PageConfig


def build_live_history():
    before = []
    displayed = None

    def render():
        nonlocal displayed
        rows = live_history.recent(before=before[-1] if before else None)
        ids = [row["id"] for row in rows]
        if ids == displayed:
            return rows
        displayed = ids
        feed.clear()
        with feed:
            if not rows:
                ui.label("暂无直播记录")
            for row in rows:
                ui.label(f'{row["stamp"].replace("T", " ")} · {row["name"]}').classes("text-sm text-slate-600")
                ui.label(row["content"]).classes("whitespace-pre-wrap break-all w-full")
        older.set_enabled(len(rows) == 100)
        newer.set_enabled(bool(before))
        return rows

    def previous():
        rows = render()
        if len(rows) == 100:
            before.append(rows[-1]["id"])
            render()

    def next_page():
        if before:
            before.pop()
        render()

    def open_history():
        before.clear()
        render()
        dialog.open()

    with ui.dialog() as dialog, ui.card().classes("w-full max-w-3xl"):
        with ui.row().classes("w-full items-center"):
            ui.label("直播对话记录").classes("font-semibold")
            ui.space()
            ui.button(icon="close", on_click=dialog.close).props("flat round").tooltip("关闭")
        with ui.scroll_area().classes("w-full").style("height:55vh"):
            feed = ui.column().classes("w-full gap-1")
        with ui.row():
            newer = ui.button("更新的记录", on_click=next_page).props("flat")
            older = ui.button("更早的记录", on_click=previous).props("flat")

    def refresh():
        if dialog.value and not before:
            render()

    ui.button("直播对话记录", icon="history", on_click=open_history).props("flat dense")
    ui.timer(2, refresh)


def build_model_status(config):
    indicator = ui.label("当前模型 · 正在读取").classes("text-xs text-slate-600 break-all").props('role="status"')
    ip = config.get("api_ip")
    url = f'http://{"127.0.0.1" if ip == "0.0.0.0" else ip}:{config.get("api_port")}/live_model_status'

    async def refresh():
        try:
            async with httpx.AsyncClient(timeout=2, trust_env=False) as client:
                response = await client.get(url)
                response.raise_for_status()
                status = response.json()
        except (httpx.HTTPError, ValueError):
            text = "当前模型 · 无法读取主播状态"
        else:
            state = status.get("state") if isinstance(status, dict) else None
            if state in {"active", "ready"}:
                engine = status.get("engine")
                name = status.get("model") or CHAT_TYPE_OPTIONS.get(engine, engine) or "未知"
                label = MODEL_SLOTS.get(status.get("slot"))
                detail = f"{label} · {name}" if label else name
                prefix = "首选模型 · " if state == "ready" and label else "当前模型 · "
                text = prefix + detail
                if state == "ready" and label:
                    text += "（待验证）"
            else:
                text = {
                    "switching": "当前模型 · 正在切换",
                    "unavailable": "当前模型 · 暂无可用模型",
                    "disabled": "当前模型 · 未启用",
                }.get(state, "当前模型 · 状态未知")
        if indicator.text != text:
            indicator.set_text(text)

    ui.timer(2, refresh)


def build_chat_tab(config, common, state, chat_log, card_css, switch_internal_css,
                   button_internal_color, button_internal_css):
    """构建极简独立的聊天与交互页。

    将原先混在 talk.py 大量音频底层配置中的聊天记录与发送框彻底剥离，
    为用户提供一个纯净、现代、即时响应的 AI Vtuber 对话交互工作区。
    """
    with ui.column().classes('w-full').style(
        'max-width:960px;margin:0 auto;height:calc(100vh - 170px);min-height:540px;display:flex;flex-direction:column;gap:12px;padding:4px 0;'
    ):
        # 1. 聊天记录主视窗
        with ui.card().classes('w-full flex-grow').style(
            'display:flex;flex-direction:column;padding:0;overflow:hidden;box-shadow:0 1px 4px rgba(0,0,0,0.06);border-radius:12px;background:#ffffff;'
        ):
            # 顶栏微状态条
            with ui.row().classes('w-full items-center justify-between').style(
                'padding:10px 18px;border-bottom:1px solid #f3f4f6;background:#fafafa;'
            ):
                with ui.row().classes('items-center gap-2'):
                    ui.icon('chat', size='20px', color='#6366f1')
                    ui.label('AI 对话与即时交互').style('font-size:14px;font-weight:600;color:#111827;')
                    build_model_status(config)

                with ui.row().classes('items-center gap-4'):
                    build_live_history()
                    # 运行态状态指示
                    is_running = (state.running_flag == 1)
                    ui.label('● 服务运行中' if is_running else '○ 核心未运行').style(
                        f'font-size:12px;font-weight:500;color:{"#16a34a" if is_running else "#6b7280"};'
                    ).tooltip('核心服务运行状态；未运行时请点击右上角「一键运行」')

                    switch_show_log = ui.switch(
                        '同步弹幕', value=config.get("talk", "show_chat_log")
                    ).props('dense').style('font-size:12px;').tooltip('开启后，直播间弹幕与 AI 回复将实时同步显示到本聊天窗口')

            # 消息滚动区
            scroll_area = ui.scroll_area().classes('w-full flex-grow').style(
                'padding:16px 20px;height:100%;'
            )
            chat_log.mount(scroll_area)

        # 2. 底部极简复合交互坞（Dock）
        with ui.card().classes('w-full').style(
            'padding:12px 16px;box-shadow:0 1px 4px rgba(0,0,0,0.06);border-radius:12px;background:#ffffff;gap:10px;'
        ):
            # 上排：身份、麦克风快速控麦与次级操作
            with ui.row().classes('w-full items-center justify-between'):
                with ui.row().classes('items-center gap-3'):
                    input_username = ui.input(
                        label='说话人昵称',
                        value=config.get("talk", "username") or "主播"
                    ).props('dense outlined').style('width:130px;font-size:13px;').tooltip('在此输入您与 AI 对话时的昵称/身份')

                    # 麦克风直接对话快捷开关
                    switch_direct_talk = ui.switch(
                        '🎤 语音对话 (直接拾音)',
                        value=config.get("talk", "direct_run_talk")
                    ).props('dense').style('font-size:13px;').tooltip('开启后无需按键，麦克风将自动监听语音并与 AI 实时对话')

                    trigger_key = config.get("talk", "trigger_key")
                    if trigger_key:
                        ui.badge(f'录音热键: {trigger_key}', color='grey-6').props('outline').tooltip('若未开启直接拾音，可在后台按此快捷键触发录音')

                with ui.row().classes('items-center gap-2'):
                    btn_reread = ui.button('直接复读', on_click=lambda: do_reread()).props(
                        'outline dense no-caps'
                    ).style('font-size:12px;padding:2px 10px;color:#4b5563;').tooltip('跳过大模型思考，让当前 TTS 语音引擎直接朗读输入框文字（声音调试）')

                    btn_tuning = ui.button('调教', on_click=lambda: do_tuning()).props(
                        'outline dense no-caps'
                    ).style('font-size:12px;padding:2px 10px;color:#4b5563;').tooltip('向 LLM 注入提示词或指导信息，不触发语音播放')

            # 下排：文本输入与发送
            with ui.row().classes('w-full items-center gap-2'):
                input_text = ui.input(
                    placeholder='输入消息与 AI 对话... (按 Enter 发送)'
                ).props('outlined dense').classes('flex-grow').style('font-size:14px;')

                btn_send = ui.button('发送', on_click=lambda: do_send()).props('unelevated').style(
                    'padding:0 22px;height:40px;background:#6366f1;color:#ffffff;font-weight:600;border-radius:6px;'
                ).tooltip('发送消息给 AI，模拟弹幕互动并触发语音回复')

                input_text.on('keydown.enter.prevent', lambda: do_send())

    # 发送消息给核心服务
    async def do_send():
        username = (input_username.value or "主播").strip()
        content = (input_text.value or "").strip()
        if not content:
            return

        data = {
            "type": "comment",
            "data": {
                "type": "comment",
                "platform": "webui",
                "username": username,
                "content": content,
            }
        }

        logger.debug(f"chat send data={data}")
        main_api_ip = "127.0.0.1" if config.get("api_ip") == "0.0.0.0" else config.get("api_ip")
        btn_send.disable()
        try:
            response = await common.send_async_request(
                f'http://{main_api_ip}:{config.get("api_port")}/send', "POST", data, timeout=5,
            )
            if isinstance(response, dict) and response.get("code") == 200:
                if (input_text.value or "").strip() == content:
                    input_text.value = ""
            else:
                ui.notify("消息未送达主播程序，请检查核心服务后重试。", type="negative")
        finally:
            btn_send.enable()

    async def do_reread(insert_index=-1, reread_type="reread"):
        if state.running_flag != 1:
            ui.notify(position="top", type="warning", message="请先点击右上角“一键运行”启动核心服务")
            return

        username = (input_username.value or "主播").strip()
        content = (input_text.value or "").strip()
        if not content:
            return
        input_text.value = ""

        if insert_index == -1:
            data = {
                "type": reread_type,
                "data": {
                    "type": reread_type,
                    "username": username,
                    "content": content,
                }
            }
        else:
            data = {
                "type": reread_type,
                "data": {
                    "type": reread_type,
                    "username": username,
                    "content": content,
                    "insert_index": insert_index,
                }
            }

        if switch_show_log.value:
            show_chat_log_json = {
                "type": "llm",
                "data": {
                    "type": reread_type,
                    "username": username,
                    "content_type": "question",
                    "content": content,
                    "timestamp": common.get_bj_time(0),
                }
            }
            chat_log.add(show_chat_log_json)

        main_api_ip = "127.0.0.1" if config.get("api_ip") == "0.0.0.0" else config.get("api_ip")
        await common.send_async_request(f'http://{main_api_ip}:{config.get("api_port")}/send', "POST", data)

    async def do_tuning():
        if state.running_flag != 1:
            ui.notify(position="top", type="warning", message="请先点击右上角“一键运行”启动核心服务")
            return

        username = (input_username.value or "主播").strip()
        content = (input_text.value or "").strip()
        if not content:
            return
        input_text.value = ""

        data = {
            "type": "tuning",
            "data": {
                "type": "tuning",
                "username": username,
                "content": content,
            }
        }

        main_api_ip = "127.0.0.1" if config.get("api_ip") == "0.0.0.0" else config.get("api_ip")
        await common.send_async_request(f'http://{main_api_ip}:{config.get("api_port")}/send', "POST", data)

    return PageConfig(
        mapping={
            "talk": {
                "username": (input_username, 'str'),
                "show_chat_log": (switch_show_log, 'bool'),
                "direct_run_talk": (switch_direct_talk, 'bool'),
            }
        }
    )
