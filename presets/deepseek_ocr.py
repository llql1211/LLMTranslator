"""DeepSeek OCR preset。

把 DeepSeek 的专用接口 /v1/tools/ocr 包装成和其他视觉模型一致的
「图片 → 纯文本」调用。启用方式：在某个 [[models]] 条目里写

    preset = "deepseek_ocr"

主程序读配置后会自动加载本文件，并用它的 recognize() 接管 OCR 请求，
翻译流程、弹窗、取消逻辑都不受影响。

可选的模型条目光段：
    purpose = "text_recognition"        # 默认；或 rich_layout_recognition

请求地址由该模型引用的平台决定：base_url 为 https://api.deepseek.com 时
自动拼成 https://api.deepseek.com/v1/tools/ocr。
密钥照旧用 `pixi run config set-key <平台名> <密钥>` 保存。

注意：
    - 官方总时长上限 180 秒，建议把 ocr_request_timeout_s 调到 200。
    - 客户端断开不会取消服务端已开始的识别，照常按页计费。
"""

from __future__ import annotations

import base64
import binascii
import io
import json
import re
from typing import Any

import requests

from api import record_error, record_error_message
from logger import debug, warn

PRESET_NAME = "deepseek_ocr"

PURPOSES = ("text_recognition", "rich_layout_recognition")
DEFAULT_PURPOSE = "text_recognition"

# 逐页识别结果里的布局标记，坐标信息对翻译无用，直接去掉
_BOX_RE = re.compile(r"<｜box｜>.*?<｜/box｜>", re.S)
# 供测试与调用方检查的超时参考值（秒）
RECOMMENDED_TIMEOUT_S = 200


def ocr_url(base_url: str) -> str:
    """把平台根地址补全为 /v1/tools/ocr，已完整则原样返回。"""
    url = base_url.rstrip("/")
    if url.endswith("/tools/ocr"):
        return url
    if url.endswith("/v1"):
        return url + "/tools/ocr"
    return url + "/v1/tools/ocr"


def clean_page_text(text: object) -> str:
    """去掉 <｜ref｜> / <｜box｜> 标记，保留纯文本与换行。"""
    if not isinstance(text, str):
        return ""
    text = text.replace("<｜ref｜>", "").replace("<｜/ref｜>", "")
    return _BOX_RE.sub("", text).strip()


def extract_error(result: dict) -> str | None:
    """识别开始后仍可能返回 error 对象，取出人读的原因。"""
    if "error" not in result:
        return None
    detail: Any = result["error"]
    if isinstance(detail, dict):
        detail = detail.get("message") or json.dumps(detail, ensure_ascii=False)
    return str(detail)


def _decode_image(image_b64: str) -> bytes | None:
    try:
        return base64.b64decode(image_b64, validate=True)
    except (binascii.Error, ValueError):
        return None


def recognize(
    image_b64: str,
    *,
    settings: Any,
    prompt: str = "",
    cancel: Any = None,
    timeout: float = 120,
    post: Any = None,
    options: dict | None = None,
) -> str:
    """
    调用 DeepSeek OCR 识别图片，返回纯文本原文

    失败或已取消时返回空串，并写入与其它请求一致的错误快照。
    """
    post = post or requests.post
    options = options or {}

    purpose = options.get("purpose", DEFAULT_PURPOSE)
    if purpose not in PURPOSES:
        record_error_message(
            "识别参数错误", f"不支持的 purpose：{purpose}（可选 {'/'.join(PURPOSES)}）"
        )
        return ""

    if cancel is not None and cancel.cancelled:
        return ""

    image_bytes = _decode_image(image_b64)
    if image_bytes is None:
        record_error_message("图片异常", "无法解码待识别的图片数据")
        return ""

    url = ocr_url(settings.base_url)
    headers = {"Authorization": f"Bearer {settings.api_key}"}
    files = {"file": ("screenshot.jpg", io.BytesIO(image_bytes), "image/jpeg")}

    try:
        response = post(
            url,
            headers=headers,
            data={"purpose": purpose},
            files=files,
            timeout=timeout,
        )
        if cancel is not None:
            cancel.attach(response)
            if cancel.cancelled:
                return ""
        response.raise_for_status()
        result = response.json()
    except Exception as exc:
        if cancel is None or not cancel.cancelled:
            record_error(exc, "图片识别请求失败")
        return ""

    if not isinstance(result, dict):
        record_error_message("响应异常", "OCR 返回的不是 JSON 对象")
        return ""

    detail = extract_error(result)
    if detail is not None:
        record_error_message("识别失败", detail)
        return ""

    pages = result.get("pages")
    if not isinstance(pages, list) or not pages:
        record_error_message("空响应", "OCR 未返回任何页面")
        return ""

    parts: list[str] = []
    truncated: list[object] = []
    for page in pages:
        if not isinstance(page, dict):
            continue
        if page.get("finish_reason") == "length":
            truncated.append(page.get("index"))
        text = clean_page_text(page.get("text"))
        if text:
            parts.append(text)

    if truncated:
        warn(f"OCR 有 {len(truncated)} 页输出被截断（页 {truncated}），结果可能不完整")

    text = "\n\n".join(parts)
    if text == "":
        record_error_message("空响应", "OCR 未识别出文字")
        return ""
    debug(f"OCR 完成：{len(pages)} 页，{len(text)} 字符")
    return text
