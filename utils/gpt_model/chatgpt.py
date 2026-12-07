import threading
import time
from types import SimpleNamespace
import traceback
from collections import OrderedDict
from copy import copy, deepcopy
import openai
from packaging import version

from utils.common import Common
from utils.model_fallbacks import live_model_profiles, uses_live_profiles
from utils.my_log import logger


class Chatgpt:
    # 设置会话初始值
    # session_config = {'msg': [{"role": "system", "content": config_data['chatgpt']['preset']}]}
    session_config = {}
    # sessionid 用的是观众名，一场直播下来会有几万个不同的 key，每个 key 还挂着
    # 一条只会变长的 msg 历史。装不下时按「最久没开口」丢一条，不掉线的观众不受影响。
    MAX_SESSIONS = 10000
    sessions = OrderedDict()
    sessions_lock = threading.Lock()
    current_key_index = 0
    data_openai = {}
    data_chatgpt = {}
    # 这几个采样参数以前只写进 config.json、UI 上也能改，但请求里从来没带过，
    # 调温度、调 max_tokens 都等于没动。现在统一从这里取。
    SAMPLING_KEYS = ("temperature", "max_tokens", "top_p", "presence_penalty", "frequency_penalty")
    # 上游明确不接受的参数。mercury 这类转接模型常常只支持一部分参数，
    # 拒一次就记下来，本进程后续不再发送，避免每条弹幕都先失败一次。
    unsupported_sampling = set()

    def __init__(self, data_openai, data_chatgpt):
        self.common = Common()
        # 设置会话初始值
        self.session_config = {'msg': [{"role": "system", "content": data_chatgpt["preset"]}]}
        self.data_openai = data_openai
        self.data_chatgpt = data_chatgpt

    def live_model_status(self):
        profiles = list(live_model_profiles(self.data_chatgpt, self.data_openai))
        if not profiles:
            return {"state": "unavailable"}
        slot = getattr(self, "active_model_slot", None)
        active = next((profile for profile in profiles if profile[0] == slot), None)
        selected = active or profiles[0]
        if getattr(self, "waiting_for_model", False):
            state = "switching" if getattr(self, "model_attempt_in_progress", False) else "unavailable"
        else:
            state = "active" if active else "ready"
        return {"state": state, "slot": selected[0], "model": selected[1].get("model")}


    # chatgpt相关
    def chat(self, msg, sessionid, notify=None):
        """
        ChatGPT 对话函数
        :param msg: 用户输入的消息
        :param sessionid: 当前会话 ID
        :return: ChatGPT 返回的回复内容
        """
        try:
            # 获取当前会话
            session = self.get_chat_session(sessionid)

            # 将用户输入的消息添加到会话中
            session['msg'].append({"role": "user", "content": msg})

            # 添加当前时间到会话中
            session['msg'][1] = {"role": "system", "content": "current time is:" + self.common.get_bj_time()}

            # 调用 ChatGPT 接口生成回复消息
            message = self._reply_with_failover(session['msg'], notify) if notify else self.chat_with_gpt(session['msg'])

            if not message:
                if notify:
                    session['msg'].pop()
                return None

            # 如果返回的消息包含最大上下文长度限制，则删除超长上下文并重试
            if message.__contains__("This model's maximum context length is 409"):
                # 只丢对话轮次，留着开头两条 system（预设人设 + 当前时间）。
                # 原来删的是 [0:3]，把两条 system 和刚加的 user 全删了，重试那次
                # 给只有 1 个元素的列表做 msg[1] = ... 直接 IndexError，
                # 撞上上下文超长就永远只会返回 None
                del session['msg'][2:]
                # 重试那一次自己会把 assistant 回复写回会话，所以这里必须直接返回，
                # 再往下走会又 append 一遍，历史里留下两条一模一样的回复
                return self.chat(msg, sessionid, notify=notify)

            # 将 ChatGPT 返回的回复消息添加到会话中
            session['msg'].append({"role": "assistant", "content": message})
            if not notify and not uses_live_profiles(self.data_chatgpt, self.data_openai):
                self.active_model_slot = 0

            # 输出会话 ID 和 ChatGPT 返回的回复消息
            logger.info("会话ID: " + str(sessionid))
            logger.debug("ChatGPT返回内容: ")
            logger.debug(message)

            # 返回 ChatGPT 返回的回复消息
            return message

        # 捕获异常并打印堆栈跟踪信息
        except Exception as error:
            logger.error(traceback.format_exc())
            return None


    def get_chat_session(self, sessionid):
        """
        获取指定 ID 的会话，如果不存在则创建一个新的会话
        :param sessionid: 会话 ID
        :return: 指定 ID 的会话
        """
        sessionid = str(sessionid)
        # sessions 是类属性、跨实例共享，聊天页和弹幕处理会同时碰它
        with Chatgpt.sessions_lock:
            session = Chatgpt.sessions.get(sessionid)
            if session is not None:
                # 用过就挪到末尾，淘汰时丢的是最久没开口的观众，不是最早进直播间的那个
                Chatgpt.sessions.move_to_end(sessionid)
                return session

            config = deepcopy(self.session_config)
            config['id'] = sessionid
            config['msg'].append({"role": "system", "content": "current time is:" + self.common.get_bj_time()})
            Chatgpt.sessions[sessionid] = config

            while len(Chatgpt.sessions) > self.MAX_SESSIONS:
                Chatgpt.sessions.popitem(last=False)

            return Chatgpt.sessions[sessionid]


    def get_sampling_params(self):
        """取当前会话要发的采样参数；配置里没填或已被上游拒绝的项直接跳过。"""
        params = {}
        for key in self.SAMPLING_KEYS:
            if (self.data_openai.get("api"), self.data_chatgpt.get("model"), key) in Chatgpt.unsupported_sampling:
                continue
            value = self.data_chatgpt.get(key)
            if value is None or value == "":
                continue
            params[key] = value
        return params

    def create_completion(self, client, stream=False, **kwargs):
        """带采样参数发起请求，上游拒哪个就去掉哪个重试，不让一个参数把整条直播链路挂掉。"""
        params = self.get_sampling_params()
        while True:
            request = dict(kwargs)
            request.update(params)
            if stream:
                request["stream"] = True
            try:
                return client.chat.completions.create(**request)
            except openai.BadRequestError as error:
                # 报文里点名的参数才丢，避免把无关的 400 也吞成重试
                dropped = [key for key in params if key in str(error)]
                if not dropped:
                    raise
                for key in dropped:
                    params.pop(key, None)
                    Chatgpt.unsupported_sampling.add((self.data_openai.get("api"), self.data_chatgpt.get("model"), key))
                logger.warning(f"上游不接受参数 {dropped}，去掉后重试")

    def _model_candidates(self):
        configs = list(live_model_profiles(self.data_chatgpt, self.data_openai))
        active = getattr(self, "active_model_slot", None)
        start = next((i for i, config in enumerate(configs) if config[0] == active), 0)
        for index, (slot, settings, endpoint) in enumerate(configs[start:] + configs[:start]):
            if index:
                time.sleep(3)
            candidate = copy(self)
            candidate.data_chatgpt = settings
            candidate.data_openai = endpoint
            if slot:
                candidate.current_key_index = 0
            yield slot, settings["model"], candidate

    def _profile_messages(self, messages):
        if not messages:
            return messages
        return [{"role": "system", "content": self.data_chatgpt.get("preset") or ""}, *messages[1:]]

    def _model_failed(self, model, notify):
        logger.warning(f"直播回复模型不可用：{model}")
        if not getattr(self, "waiting_for_model", False):
            self.waiting_for_model = True
            notify("Token 不足了，正在后台充钱，请稍等。")

    def _model_ready(self, slot, notify):
        self.active_model_slot = slot
        if getattr(self, "waiting_for_model", False):
            self.waiting_for_model = False
            notify("Token 已经充上了，请继续提问。")

    def _reply_with_failover(self, messages, notify):
        self.model_attempt_in_progress = True
        try:
            for slot, model, candidate in self._model_candidates():
                try:
                    answer = candidate.chat_with_gpt(candidate._profile_messages(messages))
                except (openai.OpenAIError, AttributeError, IndexError, ValueError):
                    answer = None
                if isinstance(answer, str) and answer.strip() and not answer.startswith("Your access was terminated"):
                    self._model_ready(slot, notify)
                    return answer
                self._model_failed(model, notify)
            return None
        finally:
            self.model_attempt_in_progress = False

    def chat_with_gpt(self, messages):
        """
        使用 ChatGPT 接口生成回复消息
        :param messages: 上下文消息列表
        :return: ChatGPT 返回的回复消息
        """
        max_length = len(self.data_openai['api_key']) - 1

        try:
            base_url = self.data_openai['api']

            if not self.data_openai['api_key']:
                logger.error(f"请设置openai Api Key")
                return None
            else:
                # 判断是否所有 API key 均已达到速率限制
                if self.current_key_index > max_length:
                    self.current_key_index = 0
                    logger.warning(f"全部Key均已达到速率限制,请等待一分钟后再尝试")
                    return None
                api_key = self.data_openai['api_key'][self.current_key_index]

            logger.debug(f"openai.__version__={openai.__version__}")

            # 判断openai库版本，1.x.x和0.x.x有破坏性更新
            if version.parse(openai.__version__) < version.parse('1.0.0'):
                legacy_base = {"api_base": base_url} if base_url else {}
                # 调用 ChatGPT 接口生成回复消息
                resp = openai.ChatCompletion.create(
                    model=self.data_chatgpt['model'],
                    messages=messages,
                    timeout=30,
                    api_key=api_key,
                    **legacy_base,
                    **self.get_sampling_params()
                )

                resp = resp['choices'][0]['message']['content']
            else:
                client = openai.OpenAI(base_url=base_url, api_key=api_key, max_retries=0)
                # 调用 ChatGPT 接口生成回复消息
                resp = self.create_completion(
                    client,
                    model=self.data_chatgpt['model'],
                    messages=messages,
                    timeout=30
                )

                resp = resp.choices[0].message.content
        # 处理 OpenAIError 异常
        except openai.OpenAIError as e:
            if str(e).__contains__("Rate limit reached for default-gpt-3.5-turbo") and self.current_key_index <= max_length:
                self.current_key_index = self.current_key_index + 1
                logger.warning("速率限制，尝试切换key")
                msg = self.chat_with_gpt(messages)
                return msg
            elif str(e).__contains__(
                    "Your access was terminated due to violation of our policies") and self.current_key_index <= max_length:
                logger.warning("当前 API 密钥被拒绝，请检查其有效性")

                # 判断是否所有 API key 均已尝试
                if self.current_key_index + 1 > max_length:
                    return str(e)
                else:
                    logger.warning("访问被阻止，尝试切换Key")
                    self.current_key_index = self.current_key_index + 1
                    msg = self.chat_with_gpt(messages)
                    return msg
            else:
                logger.error(f"OpenAI 接口报错：{type(e).__name__}，状态 {getattr(e, 'status_code', '-')}")
                return None

        return resp

    def _stream_response(self, messages):
        keys = self.data_openai.get("api_key") or ["no-key"]
        key = keys[self.current_key_index % len(keys)]
        with openai.OpenAI(
            base_url=self.data_openai["api"], api_key=key, max_retries=0, timeout=55
        ) as client:
            with self.create_completion(
                client, stream=True, model=self.data_chatgpt["model"], messages=messages,
            ) as response:
                track_primary = not uses_live_profiles(self.data_chatgpt, self.data_openai)
                for chunk in response:
                    if track_primary and chunk.choices and (chunk.choices[0].delta.content or "").strip():
                        self.active_model_slot = 0
                        track_primary = False
                    yield chunk

    def chat_stream(self, msg, sessionid, notify=None):
        """
        ChatGPT 流式对话函数
        :param msg: 用户输入的消息
        :param sessionid: 当前会话 ID
        :return: resp - 响应消息
        """
        if notify:
            return self._stream_with_failover(msg, sessionid, notify)
        try:
            # 获取当前会话
            session = self.get_chat_session(sessionid)

            # 将用户输入的消息添加到会话中
            session['msg'].append({"role": "user", "content": msg})

            # 添加当前时间到会话中
            session['msg'][1] = {"role": "system", "content": "current time is:" + self.common.get_bj_time()}

            # logger.warning(sessionid)
            # logger.warning(session)

            messages = session['msg']

            max_length = len(self.data_openai['api_key']) - 1

            openai.api_base = self.data_openai['api']

            if not self.data_openai['api_key']:
                logger.error(f"请设置openai Api Key")
                return None
            else:
                # 判断是否所有 API key 均已达到速率限制
                if self.current_key_index > max_length:
                    self.current_key_index = 0
                    logger.warning(f"全部Key均已达到速率限制,请等待一分钟后再尝试")
                    return None
                openai.api_key = self.data_openai['api_key'][self.current_key_index]

            logger.debug(f"openai.__version__={openai.__version__}")

            # 判断openai库版本，1.x.x和0.x.x有破坏性更新
            if version.parse(openai.__version__) < version.parse('1.0.0'):
                # 调用 ChatGPT 接口生成回复消息
                resp = openai.ChatCompletion.create(
                    model=self.data_chatgpt['model'],
                    messages=messages,
                    timeout=30,
                    stream=True,
                    **self.get_sampling_params()
                )

            else:
                resp = self._stream_response(messages)

            return resp

        except Exception as e:
            logger.error(traceback.format_exc())
            return None

    def _stream_with_failover(self, msg, sessionid, notify):
        session = self.get_chat_session(sessionid)
        user_message = {"role": "user", "content": msg}
        session["msg"].append(user_message)
        session["msg"][1] = {"role": "system", "content": "current time is:" + self.common.get_bj_time()}
        started = False
        self.model_attempt_in_progress = True
        try:
            for slot, model, candidate in self._model_candidates():
                try:
                    messages = candidate._profile_messages(session["msg"])
                    if candidate.data_chatgpt.get("stream", True):
                        response = candidate._stream_response(messages)
                    else:
                        answer = candidate.chat_with_gpt(messages)
                        response = (SimpleNamespace(choices=[
                            SimpleNamespace(delta=SimpleNamespace(content=answer), finish_reason="stop"),
                        ]),) if answer and not answer.startswith("Your access was terminated") else ()
                    for chunk in response:
                        if not chunk.choices:
                            continue
                        content = chunk.choices[0].delta.content
                        if not started:
                            if not content or not content.strip():
                                continue
                            started = True
                            self._model_ready(slot, notify)
                        yield chunk
                except (openai.OpenAIError, AttributeError, ValueError) as error:
                    logger.warning(f"流式回复中断（{type(error).__name__}）")
                    if started:
                        self._model_failed(model, notify)
                        return
                if started:
                    return
                self._model_failed(model, notify)
        finally:
            self.model_attempt_in_progress = False
            if not started and session["msg"] and session["msg"][-1] is user_message:
                session["msg"].pop()


    # 调用gpt接口，获取返回内容
    def get_gpt_resp(self, username, prompt, stream=False):
        try:
            if not stream:
                # 调用 ChatGPT 接口生成回复消息
                resp_content = self.chat(prompt, username)
            else:
                resp_content = self.chat_stream(prompt, username)

            return resp_content
        except Exception as e:
            logger.error(traceback.format_exc())
            return None
    
    # 添加AI返回消息到会话，用于提供上下文记忆
    def add_assistant_msg_to_session(self, username, message):
        try:
            # 获取当前用户的会话
            session = self.get_chat_session(str(username))
            # 将 ChatGPT 返回的回复消息添加到会话中
            session['msg'].append({"role": "assistant", "content": message})

            # logger.warning(str(username))
            # logger.warning(session)

            return {"ret": True}
        except Exception as e:
            logger.error(traceback.format_exc())
            return {"ret": False}

