import json
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
import traceback

from utils.my_log import logger
import utils.my_global as my_global
from utils.config import Config

# 配置文件路径
config_path = "config.json"
config = None
ROOM_CONFIG = Path(__file__).resolve().parents[2] / "config.json"


def _gift_repeat_is_in_progress(data_json):
    repeat_end = data_json.get("RepeatEnd")
    return repeat_end in (0, False, "0", "false", "False")


def _dydm_event(record):
    """Translate built-in Douyin events to the existing interaction handler."""
    kind = record["kind"]
    name = record.get("user")
    message_id = record.get("msg_id")
    data = {"User": {"Nickname": name}, "MsgId": message_id}
    if kind == "stats" and isinstance(record.get("viewer"), int):
        online = record["viewer"]
        return 6, {"OnlineUserCount": online, "Content": f"当前直播间人数 {online}"}
    if kind == "chat" and record.get("content", "").strip():
        uid = str(record.get("uid") or "").strip()
        uid = uid if uid.isascii() and uid.isdigit() and uid not in {"0", "111111"} else ""
        if name or uid:
            return 1, {
                "User": {"Nickname": name or uid, "ViewerId": uid},
                "Content": record["content"],
                "MsgId": message_id,
            }
    if not name:
        return None
    if kind == "like":
        return 2, {**data, "Count": record.get("count", 0)}
    if kind == "member":
        return 3, data
    if kind == "social" and record.get("action") in (1, 2):
        return (4 if record["action"] == 1 else 8), data
    if kind == "gift" and record.get("gift_name"):
        return 5, {
            **data,
            "GiftName": record["gift_name"],
            "RepeatEnd": record.get("repeat_end"),
            "RepeatCount": record.get("repeat_count") or record.get("combo_count") or 1,
        }
    return None


def _room_target(value):
    text = str(value or "").strip()
    match = re.fullmatch(r"(?:https://live\.douyin\.com/)?([0-9]+)(?:[/?#][^\s]*)?", text)
    if match is None:
        raise ValueError("请在抖音平台配置中填写直播间号或 live.douyin.com 直播间链接")
    return match[1]


def _configured_room():
    """Read the latest room ID from disk so WebUI changes take effect live."""
    try:
        with open(ROOM_CONFIG, "r", encoding="utf-8") as config_file:
            return _room_target(json.load(config_file).get("room_display_id"))
    except (OSError, ValueError, TypeError):
        return None


def _watch_room_change(target, child, stop_watch, switching):
    """Close the worker's stdin when config.json points at another room."""
    while not stop_watch.wait(2):
        latest_room = _configured_room()
        if latest_room and latest_room != target:
            switching.set()
            try:
                child.stdin.close()
            except OSError:
                pass
            return


def start_listen(new_config, common, my_handle, platform: str, schedule_thread):
    global config
    config = new_config

    def on_message(event):
        global config, config_path

        if event is not None:
            type, data_json = event

            def make_data(**fields):
                data = {"platform": platform, **fields}
                message_id = data_json.get("MsgId")
                if message_id:
                    data["msg_id"] = message_id
                return data

            if type == 1:
                # 闲时计数清零
                my_global.idle_time_auto_clear(config, "comment")

                username = data_json["User"]["Nickname"]
                content = data_json["Content"]

                logger.info(f"[📧直播间弹幕消息] [{username}]：{content}")

                data = make_data(username=username, content=content)

                if viewer_id := data_json["User"].get("ViewerId"):
                    data["viewer_id"] = viewer_id
                my_handle.process_data(data, "comment")

                pass

            elif type == 2:
                my_global.idle_time_auto_clear(config, "like")

                username = data_json["User"]["Nickname"]
                count = data_json["Count"]

                logger.info(f"[👍直播间点赞消息] {username} 点了{count}赞")

                if username:
                    data = make_data(username=username, content="点赞", count=count)
                    my_handle.process_data(data, "like")

            elif type == 3:
                my_global.idle_time_auto_clear(config, "entrance")

                username = data_json["User"]["Nickname"]

                logger.info(f"[🚹🚺直播间成员加入消息] 欢迎 {username} 进入直播间")

                data = make_data(username=username, content="进入直播间")

                # 添加用户名到最新的用户名列表
                my_global.add_username_to_last_username_list(username)

                my_handle.process_data(data, "entrance")

            elif type == 4:
                my_global.idle_time_auto_clear(config, "follow")

                username = data_json["User"]["Nickname"]

                logger.info(
                    f'[➕直播间关注消息] 感谢 {data_json["User"]["Nickname"]} 的关注'
                )

                data = make_data(username=username)

                my_handle.process_data(data, "follow")

                pass

            elif type == 5:
                my_global.idle_time_auto_clear(config, "gift")

                gift_name = data_json["GiftName"]
                username = data_json["User"]["Nickname"]
                # 连送过程中只在结束事件处理一次，避免每次计数更新都重复致谢。
                if _gift_repeat_is_in_progress(data_json):
                    return
                repeat_count = max(1, int(data_json.get("RepeatCount") or data_json.get("GiftCount") or 1))
                num = repeat_count

                try:
                    # 暂时是写死的
                    data_path = "data/抖音礼物价格表.json"

                    # 读取JSON文件
                    with open(data_path, "r", encoding="utf-8") as file:
                        # 解析JSON数据
                        price_table = json.load(file)

                    if gift_name in price_table:
                        # 单个礼物金额 需要自己维护礼物价值表
                        discount_price = price_table[gift_name]
                    else:
                        logger.warning(
                            f"数据文件：{data_path} 中，没有 {gift_name} 对应的价值，请手动补充数据"
                        )
                        discount_price = 1
                except Exception as e:
                    logger.error(traceback.format_exc())
                    discount_price = 1

                # 总金额
                combo_total_coin = repeat_count * discount_price

                logger.info(
                    f"[🎁直播间礼物消息] 用户：{username} 赠送 {num} 个 {gift_name}，单价 {discount_price}抖币，总计 {combo_total_coin}抖币"
                )

                data = make_data(
                    gift_name=gift_name,
                    username=username,
                    num=num,
                    unit_price=discount_price / 10,
                    total_price=combo_total_coin / 10,
                )

                my_handle.process_data(data, "gift")

            elif type == 6:
                logger.info(f'[直播间数据] {data_json["Content"]}')
                # {'OnlineUserCount': 50, 'TotalUserCount': 22003, 'TotalUserCountStr': '2.2万', 'OnlineUserCountStr': '50',
                # 'MsgId': 7260517442466662207, 'User': None, 'Content': '当前直播间人数 50，累计直播间人数 2.2万', 'RoomId': 7260415920948906807}
                # logger.info(f"data_json={data_json}")

                my_global.last_liveroom_data = data_json

                # 当前在线人数
                OnlineUserCount = data_json["OnlineUserCount"]

                try:
                    # 是否开启了动态配置功能
                    if config.get("trends_config", "enable"):
                        for path_config in config.get("trends_config", "path"):
                            online_num_min = int(
                                path_config["online_num"].split("-")[0]
                            )
                            online_num_max = int(
                                path_config["online_num"].split("-")[1]
                            )

                            # 判断在线人数是否在此范围内
                            if (
                                OnlineUserCount >= online_num_min
                                and OnlineUserCount <= online_num_max
                            ):
                                logger.debug(f"当前配置文件：{path_config['path']}")
                                # 如果配置文件相同，则跳过
                                if config_path == path_config["path"]:
                                    break

                                config_path = path_config["path"]
                                config = Config(config_path)

                                my_handle.reload_config(config_path)

                                logger.info(f"切换配置文件：{config_path}")

                                break
                except Exception as e:
                    logger.error(traceback.format_exc())

                pass

            elif type == 8:
                logger.info(
                    f'[分享直播间] 感谢 {data_json["User"]["Nickname"]} 分享了直播间'
                )

                pass

    if platform == "dy":
        import websocket

        def on_relay_message(_socket, message):
            try:
                envelope = json.loads(message)
                if "Type" in envelope:
                    on_message((envelope["Type"], json.loads(envelope["Data"])))
            except (KeyError, TypeError, ValueError, AttributeError):
                logger.warning("跳过格式无效的抖音转发事件")

        relay_url = "ws://127.0.0.1:8888"
        logger.info(f"抖音弹幕转发地址：{relay_url}")
        websocket.WebSocketApp(
            relay_url, on_message=on_relay_message,
            on_error=lambda _socket, error: logger.error(f"抖音弹幕转发连接异常：{error}"),
        ).run_forever()
        if schedule_thread is not None:
            schedule_thread.join()
        return

    try:
        target = _room_target(config.get("room_display_id"))
    except ValueError as error:
        logger.error(str(error))
        return
    worker = Path(__file__).resolve().parents[2] / "tools" / "dydm_worker.py"
    command = [sys.executable, "-X", "utf8", str(worker)]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    if subprocess.run([*command, "--check"], creationflags=flags).returncode:
        logger.error("抖音内置弹幕监听不可用，请检查 Node.js、签名脚本和平台依赖")
        return
    logger.info(f"抖音内置直连正在监听房间 {target}")
    previous_status = None
    labels = {
        "connected": "已连接直播间，正在接收事件",
        "offline": "直播间未开播或已结束，等待重连",
        "unavailable": "暂未取得房间信息，等待重试",
        "room_empty_response": "抖音房间接口返回空响应，等待重试",
        "room_invalid_response": "抖音房间接口返回了无法读取的数据，等待重试",
        "retry": "请求失败，等待重试",
    }
    while True:
        latest = _configured_room()
        if latest and latest != target:
            logger.info(f"检测到直播间号变更：{target} → {latest}，重新连接抖音弹幕")
            target = latest
            previous_status = None
        switching = threading.Event()
        stop_watch = threading.Event()

        with subprocess.Popen(
            [*command, target], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            text=True, encoding="utf-8", creationflags=flags,
        ) as child:
            watcher = threading.Thread(
                target=_watch_room_change,
                args=(target, child, stop_watch, switching),
                daemon=True,
            )
            watcher.start()
            try:
                for line in child.stdout:
                    try:
                        record = json.loads(line)
                        if record["kind"] == "status":
                            state = record["state"]
                            code = record.get("http_status")
                            status = (state, code)
                            if status != previous_status:
                                detail = f"（HTTP {code}）" if isinstance(code, int) else ""
                                logger.info(f"抖音房间 {target}：{labels.get(state, state)}{detail}")
                                previous_status = status
                        else:
                            on_message(_dydm_event(record))
                    except (KeyError, TypeError, ValueError, AttributeError) as error:
                        logger.warning(f"跳过无法处理的抖音事件（{type(error).__name__}）")
            finally:
                stop_watch.set()
                try:
                    child.stdin.close()
                except OSError:
                    pass
        if switching.is_set():
            continue
        logger.warning("抖音内置监听进程已退出，5 秒后重新启动")
        previous_status = None
        time.sleep(5)
