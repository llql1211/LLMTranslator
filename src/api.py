"""LLM 请求构造、重定向处理与翻译调用（依赖通过参数传入，便于测试）。"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any
from urllib.parse import urljoin

import requests

import formula
from config import DEFAULT_FORMULA_STYLE, GEN_PARAM_MAP
from logger import Usage, debug, error

MAX_REDIRECTS = 5
REDIRECT_STATUS = frozenset({301, 302, 303, 307, 308})

PostFunc = Callable[..., requests.Response]

# 最近一次翻译的 token 统计。由请求层记录，主流程在结束后读取并输出。
_last_usage = Usage()


def last_usage() -> Usage:
    """返回最近一次翻译的 token 统计快照"""
    return _last_usage


@dataclass(frozen=True)
class TranslationError:
    """一次失败的分类信息：kind 给状态栏看，detail 给控制台看"""

    kind: str
    detail: str


# 最近一次翻译的错误信息。请求层与流式接收层写入，主流程读取后决定提示文案。
_last_error: TranslationError | None = None


def last_error() -> TranslationError | None:
    """返回最近一次翻译的错误快照；没有错误时为 None"""
    return _last_error


def clear_error() -> None:
    """每轮翻译开始时清空上一轮的错误，避免旧错误被带到新提示里"""
    global _last_error
    _last_error = None


def _error_kind(exc: BaseException) -> str:
    """把异常归成一句短分类，状态栏标签宽度有限，只能用几个字"""
    if isinstance(exc, requests.exceptions.Timeout):
        return "请求超时"
    if isinstance(exc, requests.exceptions.ConnectionError):
        return "连接失败"
    if isinstance(exc, requests.exceptions.HTTPError):
        response = getattr(exc, "response", None)
        code = getattr(response, "status_code", None)
        if code in (401, 403):
            return "鉴权失败"
        if code == 404:
            return "模型不存在"
        if isinstance(code, int) and code >= 500:
            return "服务错误"
        return "请求失败"
    if isinstance(exc, (ValueError, KeyError, IndexError, TypeError)):
        return "响应异常"
    return "未知错误"


def record_error(exc: BaseException, context: str = "") -> TranslationError:
    """记录并打印一条完整错误，返回同一份快照供调用方使用"""
    global _last_error
    kind = _error_kind(exc)
    code = None
    if isinstance(exc, requests.exceptions.HTTPError):
        code = getattr(getattr(exc, "response", None), "status_code", None)
    detail = f"{type(exc).__name__}: {exc}"
    if code is not None:
        detail = f"HTTP {code} · {detail}"
    if context:
        detail = f"{context}：{detail}"
    _last_error = TranslationError(kind, detail)
    error(detail)
    return _last_error


def record_error_message(kind: str, detail: str) -> TranslationError:
    """记录一条没有异常对象的错误（例如模型返回空内容）"""
    global _last_error
    _last_error = TranslationError(kind, detail)
    error(detail)
    return _last_error


def brief_error(prefix: str = "翻译失败") -> str:
    """状态栏用的短文案，前缀保证命中错误配色（含「失败」关键词）"""
    if _last_error is None:
        return prefix
    return f"{prefix}：{_last_error.kind}"


class CancelHandle:
    """
    一次翻译的取消句柄。

    - event 让接收循环在分块之间停手
    - response 让阻塞中的 iter_lines() 立刻返回，不必等下一个 token

    cancel() 可在任意线程调用；attach() 时若取消已先到，也会马上关掉刚拿到的
    响应，避免「取消发生在建连之前」的时序漏掉。
    """

    def __init__(self) -> None:
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._response: Any | None = None

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def attach(self, response: Any) -> None:
        """登记响应；若已被取消则立即关闭"""
        with self._lock:
            self._response = response
        if self._event.is_set():
            self.close_response()

    def close_response(self) -> None:
        """关闭登记过的响应；重复关闭是安全的"""
        with self._lock:
            response = self._response
        if response is not None:
            try:
                response.close()
            except Exception:
                # 连接可能已经断了；取消路径不该再抛异常给调用方
                pass

    def cancel(self) -> None:
        self._event.set()
        self.close_response()


@dataclass(frozen=True)
class ApiSettings:
    """构造翻译请求所需的配置快照"""

    base_url: str
    api_key: str
    model_name: str
    prompt_template: str
    target_lang: str
    generation_params: dict[str, Any]
    # 模型配置里的 extra_body，仅对 OpenAI 兼容格式生效
    extra_params: dict[str, Any]
    # OpenAI 流式请求是否要求服务端在末帧返回 usage 统计
    include_stream_usage: bool = True
    # unicode 对译文做本地符号化转换；latex 保持模型原始输出
    formula_style: str = DEFAULT_FORMULA_STYLE


def chat_completions_url(base_url: str) -> str:
    """把服务根地址补全为 /v1/chat/completions，已是完整地址则原样返回"""
    url = base_url.rstrip("/")
    if url.endswith("/v1/chat/completions"):
        return url
    if url.endswith("/v1"):
        return url + "/chat/completions"
    return url + "/v1/chat/completions"


def build_request(text: str, stream: bool, settings: ApiSettings) -> tuple[str, dict, dict]:
    """
    构造翻译请求，返回 (url, payload, headers)

    - api_key 为空 → Ollama 原生格式（/api/generate）
    - api_key 非空 → OpenAI 兼容格式（/v1/chat/completions）

    生成参数按格式转换后一并写入 payload
    """
    prompt = settings.prompt_template.format(
        target_lang=settings.target_lang, input_text=text
    )

    if settings.api_key:
        # OpenAI 兼容格式
        url = chat_completions_url(settings.base_url)
        headers = {
            "Authorization": f"Bearer {settings.api_key}",
            "Content-Type": "application/json"
        }
        payload = {
            # 模型自定义的额外请求字段（如 thinking 开关），核心字段优先于它
            **settings.extra_params,
            "model": settings.model_name,
            "messages": [{"role": "user", "content": prompt}],
            "stream": stream,
            # 流式时请求末帧带上 usage，才能统计 token；服务端不支持可关掉
            **(
                {"stream_options": {"include_usage": True}}
                if stream and settings.include_stream_usage
                else {}
            ),
            # OpenAI 兼容格式的生成参数平铺在顶层，字段名与配置项一致
            **settings.generation_params,
        }
    else:
        # Ollama 原生格式
        url = settings.base_url
        headers = {}
        payload = {
            "model": settings.model_name,
            "prompt": prompt,
            "stream": stream
        }
        if settings.generation_params:
            # Ollama 原生格式的生成参数统一放在 options 中，且部分字段名与 OpenAI 不同
            payload["options"] = {
                GEN_PARAM_MAP[k]: v for k, v in settings.generation_params.items()
            }

    return url, payload, headers


def build_vision_request(
    image_b64: str,
    prompt: str,
    settings: ApiSettings,
    temperature: float | None = None,
) -> tuple[str, dict, dict]:
    """
    构造「图片 → 原文」请求，返回 (url, payload, headers)

    - OpenAI 兼容格式：content 数组里放 image_url（data URL，带 data: 前缀）
    - Ollama 原生格式：images 数组放纯 base64（不能带 data: 前缀）
    OCR 阶段统一非流式，避免半截原文被当成识别结果。
    """
    if settings.api_key:
        url = chat_completions_url(settings.base_url)
        headers = {
            "Authorization": f"Bearer {settings.api_key}",
            "Content-Type": "application/json",
        }
        content = [
            {"type": "text", "text": prompt},
            {
                "type": "image_url",
                "image_url": {
                    "url": f"data:image/jpeg;base64,{image_b64}",
                    "detail": "high",
                },
            },
        ]
        payload = {
            **settings.extra_params,
            "model": settings.model_name,
            "messages": [{"role": "user", "content": content}],
            "stream": False,
        }
        if temperature is not None:
            payload["temperature"] = temperature
    else:
        url = settings.base_url
        headers = {}
        payload = {
            "model": settings.model_name,
            "prompt": prompt,
            "images": [image_b64],
            "stream": False,
        }
        if temperature is not None:
            payload["options"] = {"temperature": temperature}
    return url, payload, headers


def ocr_image(
    image_b64: str,
    prompt: str,
    settings: ApiSettings,
    *,
    post: PostFunc = requests.post,
    cancel: CancelHandle | None = None,
    timeout: float = 120,
    temperature: float | None = None,
) -> str:
    """调用视觉模型识别图片文字，返回原文；失败或已取消返回空串。"""
    clear_error()
    if cancel is not None and cancel.cancelled:
        return ""
    url, payload, headers = build_vision_request(image_b64, prompt, settings, temperature)
    try:
        response = http_post(url, post=post, json=payload, headers=headers, timeout=timeout)
        if cancel is not None:
            cancel.attach(response)
            if cancel.cancelled:
                return ""
        response.raise_for_status()
        result = response.json()
        if settings.api_key:
            text = result["choices"][0]["message"]["content"].strip()
        else:
            text = result.get("response", "").strip()
    except Exception as e:
        if cancel is None or not cancel.cancelled:
            record_error(e, "图片识别请求失败")
        return ""

    if text == "" and (cancel is None or not cancel.cancelled):
        record_error_message("空响应", "视觉模型未返回识别结果")
    debug(f"图片识别完成，返回 {len(text)} 个字符")
    return text


def http_post(url: str, post: PostFunc = requests.post, **kwargs) -> requests.Response:
    """
    发送 POST 请求，并在跟随 3xx 重定向时保持原有的方法与请求体

    requests 默认在 301/302 后会改成 GET。若服务把 http 地址重定向到 https，
    且只接受 POST（如 /v1/chat/completions），改写成 GET 就会得到 405。
    这里手动跟随重定向并用同样的参数重新 POST。
    """
    for _ in range(MAX_REDIRECTS):
        response = post(url, allow_redirects=False, **kwargs)
        location = response.headers.get("Location")
        if response.status_code not in REDIRECT_STATUS or not location:
            return response
        response.close()
        url = urljoin(url, location)
    raise RuntimeError(f"重定向次数超过 {MAX_REDIRECTS} 次：{url}")


def _as_int(value: object) -> int:
    """把服务端返回的计数安全地转成非负整数"""
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return max(0, value)
    if isinstance(value, float):
        return max(0, int(value))
    if isinstance(value, str):
        try:
            return max(0, int(float(value)))
        except ValueError:
            return 0
    return 0


def _parse_chunk(line: str, sse: bool) -> dict | None:
    """把 NDJSON / SSE 的一行解析成字典，忽略注释、结束标记与坏 JSON"""
    line = line.strip()
    if sse:
        if not line.startswith("data:"):
            return None
        data = line[len("data:"):].strip()
        if not data or data == "[DONE]":
            return None
    else:
        data = line
    if not data:
        return None
    try:
        chunk = json.loads(data)
    except json.JSONDecodeError:
        return None
    return chunk if isinstance(chunk, dict) else None


def extract_usage(result: object, api_key: bool) -> Usage:
    """从一次性响应中提取 token 用量，兼容 OpenAI 与 Ollama 两种格式"""
    if not isinstance(result, dict):
        return Usage()
    if api_key:
        raw = result.get("usage")
        raw = raw if isinstance(raw, dict) else {}
        return Usage(
            prompt_tokens=_as_int(raw.get("prompt_tokens")),
            completion_tokens=_as_int(raw.get("completion_tokens")),
            total_tokens=_as_int(raw.get("total_tokens")),
        )
    return Usage(
        prompt_tokens=_as_int(result.get("prompt_eval_count")),
        completion_tokens=_as_int(result.get("eval_count")),
    )


def stream_usage(line: str, api_key: bool) -> Usage | None:
    """
    从流式响应的一行中提取 token 用量

    - OpenAI：末帧的 usage 对象（需请求时带 stream_options）
    - Ollama：done 分块上的 prompt_eval_count / eval_count
    没有统计信息时返回 None
    """
    chunk = _parse_chunk(line, sse=api_key)
    if not chunk:
        return None
    if api_key:
        raw = chunk.get("usage")
        if not isinstance(raw, dict):
            return None
        return Usage(
            prompt_tokens=_as_int(raw.get("prompt_tokens")),
            completion_tokens=_as_int(raw.get("completion_tokens")),
            total_tokens=_as_int(raw.get("total_tokens")),
        )
    count_keys = ("prompt_eval_count", "eval_count")
    if not chunk.get("done") and not any(key in chunk for key in count_keys):
        return None
    return Usage(
        prompt_tokens=_as_int(chunk.get("prompt_eval_count")),
        completion_tokens=_as_int(chunk.get("eval_count")),
    )


def parse_ollama_stream_line(line: str) -> str | None:
    """
    解析 Ollama 流式响应的一行（NDJSON），返回增量文本

    空行、坏 JSON、无内容的分块一律返回 None，不让单行异常打断整段翻译
    """
    chunk = _parse_chunk(line, sse=False)
    if not chunk:
        return None
    text = chunk.get("response")
    return text if isinstance(text, str) and text else None


def parse_openai_stream_line(line: str) -> str | None:
    """
    解析 OpenAI 流式响应的一行（SSE），返回增量文本

    非 data: 开头的行、结束标记 [DONE]、坏 JSON、无内容的分块一律返回 None
    """
    chunk = _parse_chunk(line, sse=True)
    if not chunk:
        return None
    choices = chunk.get("choices")
    if not isinstance(choices, list) or not choices:
        return None

    delta = choices[0].get("delta") if isinstance(choices[0], dict) else None
    text = delta.get("content") if isinstance(delta, dict) else None
    return text if isinstance(text, str) and text else None


def translate_once(
    text: str,
    settings: ApiSettings,
    post: PostFunc = requests.post,
    cancel: CancelHandle | None = None,
) -> str:
    """调用 LLM API 翻译，等全部生成完再返回；报错或已被取消返回空串"""
    global _last_usage
    clear_error()
    _last_usage = Usage()
    if cancel is not None and cancel.cancelled:
        return ""
    url, payload, headers = build_request(text, stream=False, settings=settings)

    result_text = ""
    try:
        response = http_post(url, post=post, json=payload, headers=headers, timeout=30)
        if cancel is not None:
            cancel.attach(response)
            if cancel.cancelled:
                return ""
        response.raise_for_status()
        result = response.json()
        # 被取消的旧轮不能覆盖新一轮的用量与错误快照
        if cancel is None or not cancel.cancelled:
            _last_usage = extract_usage(result, bool(settings.api_key))
        if settings.api_key:
            # OpenAI 格式：response.choices[0].message.content
            result_text = result["choices"][0]["message"]["content"].strip()
        else:
            # Ollama 格式：response
            result_text = result.get("response", "").strip()
    except Exception as e:
        if cancel is None or not cancel.cancelled:
            record_error(e, "翻译请求失败")

    if result_text and settings.formula_style == "unicode":
        result_text = formula.symbolize(result_text)

    if result_text == "" and _last_error is None and (cancel is None or not cancel.cancelled):
        record_error_message("空响应", "模型返回了空内容")
    debug(f"请求完成，返回 {len(result_text)} 个字符")
    return result_text


def translate_stream(
    text: str,
    settings: ApiSettings,
    post: PostFunc = requests.post,
    cancel: CancelHandle | None = None,
) -> Iterator[str]:
    """
    流式调用 LLM API 翻译，逐块产出增量文本

    网络或服务端出错时抛异常，调用方已收到的部分由调用方自己保留

    调用方提前结束迭代（如 break）时，生成器被关闭并断开连接。传入 cancel
    时可在另一线程取消：除设 event 外还会关闭响应，让阻塞中的读立刻返回。
    """
    global _last_usage
    clear_error()
    _last_usage = Usage()
    if cancel is not None and cancel.cancelled:
        return
    url, payload, headers = build_request(text, stream=True, settings=settings)
    parse_line = parse_openai_stream_line if settings.api_key else parse_ollama_stream_line

    response = http_post(url, post=post, json=payload, headers=headers, timeout=30, stream=True)
    if cancel is not None:
        cancel.attach(response)
    latest = Usage()
    buffer = ""
    symbolize = settings.formula_style == "unicode"

    def emit(segment: str) -> str | None:
        converted = formula.symbolize(segment)
        if not converted:
            return None
        if converted == segment:
            # 没有公式时 symbolize 原样返回，换行已在其中
            return converted
        # 有转换时 symbolize 会 strip，分段显示用的换行在这里补回
        return converted + segment[len(segment.rstrip("\n")):]

    try:
        if cancel is not None and cancel.cancelled:
            return
        response.raise_for_status()
        for raw_line in response.iter_lines():
            if cancel is not None and cancel.cancelled:
                break
            line = raw_line.decode("utf-8", errors="replace").strip()
            if line.removeprefix("data:").strip() == "[DONE]":
                # OpenAI 兼容格式的结束标记，收到即停止
                break
            usage = stream_usage(line, bool(settings.api_key))
            if usage and not usage.is_empty:
                latest = usage
            chunk = parse_line(line)
            if chunk:
                if not symbolize:
                    yield chunk
                    continue
                # 普通文本立即显示；只有公式还没收全时才攒着
                buffer += chunk
                if formula.is_pending(buffer):
                    continue
                out = emit(buffer)
                buffer = ""
                if out:
                    yield out
        if symbolize and buffer:
            out = emit(buffer)
            if out:
                yield out
    finally:
        # 被取消的旧轮不再写统计，避免覆盖新一轮的用量
        if cancel is None or not cancel.cancelled:
            _last_usage = latest
        response.close()
