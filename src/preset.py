"""按配置里的 preset 名称动态加载 presets/<name>.py。

preset 用于接管某一类请求的构造与解析。目前唯一的用途是 OCR：把某个服务商
特有的接口（例如 DeepSeek 的 /v1/tools/ocr）包装成和普通视觉模型一致的
「图片 → 纯文本」调用，这样主流程不需要知道服务商差异。

约定：preset 模块必须提供一个 recognize() 函数，签名为

    recognize(image_b64, *, settings, prompt, cancel=None,
              timeout=120, post=None, options=None) -> str

返回识别出的原文；失败时返回空串并调用 api.record_error 记录原因。
"""

from __future__ import annotations

import importlib.util
import os
import sys
from types import ModuleType

from logger import debug

PRESETS_DIR_NAME = "presets"

# 已加载的 preset 模块，按文件绝对路径缓存，避免重复执行模块代码
_CACHE: dict[str, ModuleType] = {}


class PresetError(Exception):
    """preset 文件缺失、无法导入或缺少必需函数"""


def presets_dir(base_dir: str) -> str:
    """返回 preset 目录的绝对路径"""
    return os.path.join(base_dir, PRESETS_DIR_NAME)


def preset_path(name: str, base_dir: str) -> str:
    """返回指定 preset 的文件路径（不检查是否存在）"""
    return os.path.join(presets_dir(base_dir), f"{name}.py")


def available_presets(base_dir: str) -> list[str]:
    """列出目录中可用的 preset 名；忽略下划线开头的模板文件"""
    directory = presets_dir(base_dir)
    if not os.path.isdir(directory):
        return []
    return sorted(
        filename[:-3]
        for filename in os.listdir(directory)
        if filename.endswith(".py") and not filename.startswith("_")
    )


def load_preset(name: str, base_dir: str) -> ModuleType:
    """
    按名称加载 preset 模块并缓存

    用文件路径直接导入，不依赖包结构，也不要求项目根目录在 sys.path 上。
    文件缺失、导入报错或缺少 recognize() 时抛出 PresetError。
    """
    path = os.path.abspath(preset_path(name, base_dir))
    cached = _CACHE.get(path)
    if cached is not None:
        return cached

    if not os.path.isfile(path):
        available = available_presets(base_dir)
        hint = f"，可用：{', '.join(available)}" if available else ""
        raise PresetError(f"找不到 preset：{name}（应位于 {path}）{hint}")

    module_name = f"llmtranslator_preset_{name}"
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise PresetError(f"preset 无法加载：{path}")

    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    except Exception as exc:
        sys.modules.pop(module_name, None)
        raise PresetError(f"preset {name} 导入失败：{exc}") from exc

    if not callable(getattr(module, "recognize", None)):
        sys.modules.pop(module_name, None)
        raise PresetError(f"preset {name} 缺少 recognize() 函数")

    _CACHE[path] = module
    debug(f"已加载 preset：{name}")
    return module


def clear_cache() -> None:
    """清空缓存，供测试在切换 preset 目录后重新加载"""
    _CACHE.clear()
