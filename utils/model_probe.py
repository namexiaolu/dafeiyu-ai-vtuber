"""Send a small streaming request through an OpenAI-compatible endpoint."""

import time

from openai import APIConnectionError, APIStatusError, APITimeoutError, OpenAI

from utils.model_fallbacks import valid_api_url


def stream_probe(api, model, api_key):
    api, model, api_key = ((value or "").strip() for value in (api, model, api_key))
    if not valid_api_url(api) or not model:
        yield "error", "请填写有效的 API 地址和模型名。"
        return
    start = time.monotonic()
    has_text = False
    try:
        with OpenAI(base_url=api, api_key=api_key or "no-key", timeout=55, max_retries=0) as client:
            with client.chat.completions.create(
                model=model, messages=[{"role": "user", "content": "请只回复：连接成功"}],
                stream=True, max_tokens=128,
            ) as response:
                for chunk in response:
                    if time.monotonic() - start > 60:
                        yield "error", "测试超过 60 秒。"
                        return
                    if chunk.choices and chunk.choices[0].delta.content:
                        has_text = True
                        yield "text", chunk.choices[0].delta.content
        if has_text:
            yield "success", f"流式测试成功 · {time.monotonic() - start:.1f} 秒"
        else:
            yield "error", "接口已响应，但没有返回文本。请确认模型支持流式聊天。"
    except APITimeoutError:
        yield "error", "请求超时。请检查服务状态或模型响应时间。"
    except APIStatusError as error:
        hints = {
            400: "请检查模型名及其流式支持。", 401: "请检查 API 密钥。",
            403: "请检查账号权限。", 404: "请检查 API 地址和模型名。",
            429: "请检查额度或请求限速。", 504: "上游响应超时。",
        }
        yield "error", f"HTTP {error.status_code} · {hints.get(error.status_code, '接口返回错误。')}"
    except APIConnectionError:
        yield "error", "无法连接接口。请检查地址、网络和服务是否运行。"
    except (AttributeError, TypeError, ValueError):
        yield "error", "接口返回的数据无法按 OpenAI 流式格式解析。"
