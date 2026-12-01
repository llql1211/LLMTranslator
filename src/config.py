"""配置文件的定位、读取与校验（无副作用，可在任意时刻调用）。"""

from __future__ import annotations

import os
import tomllib

import preset

# src/config.py 的上两级即为项目根目录
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_CONFIG_PATH = os.path.join(BASE_DIR, "data", "config.toml")
CONFIG_EXAMPLE_PATH = os.path.join(BASE_DIR, "data", "config.example.toml")

# 可用该环境变量指定其他配置文件，覆盖默认路径
CONFIG_PATH_ENV_VAR = "LLMTRANSLATOR_CONFIG"

# 全局必填配置项（平台与模型相关字段放在各自的表格数组里）
REQUIRED_KEYS = (
    "target_lang",
    "prompt_template",
    "hotkey_translate",
    "hotkey_quit",
    "tooltip_background_color",
    "tooltip_text_color",
    "tooltip_offset_x",
    "tooltip_offset_y",
    "tooltip_result_max_width",
    "tooltip_result_max_height",
    "tooltip_duration_ms",
    "restore_clipboard",
    "stream",
)

# 旧扁平格式（既无 platforms 也无 models 时）需要的 API 字段
LEGACY_API_KEYS = ("base_url", "api_key", "model_name")

# 平台的必填字段；api_key 允许为空（表示走 Ollama 原生格式）
PLATFORM_REQUIRED_KEYS = ("name", "base_url")

# 模型的必填字段；platform 指向平台名称，prompt_template 可选
MODEL_REQUIRED_KEYS = ("name", "platform", "model_name")

# resolve_model 输出的标准字段；模型条目里的其他键会作为 preset 选项透传
RESOLVED_MODEL_KEYS = (
    "name",
    "platform",
    "base_url",
    "api_key",
    "model_name",
    "prompt_template",
    "extra_body",
    "preset",
)

# 必填且不能为空的字段
NON_EMPTY_KEYS = ("base_url", "model_name")

# 界面主题：light 用便签黄弹窗 + 白底提示框，dark 用深灰弹窗 + 深色提示框
THEME_VALUES = ("light", "dark")

# 译文公式排版：unicode 追加提示词让模型输出可读符号，latex 保留模型原始输出
FORMULA_STYLE_VALUES = ("unicode", "latex")
DEFAULT_FORMULA_STYLE = "unicode"

# 译文弹窗字体与字号（磅）：旧配置未写时沿用原内置值，字号范围避免误填后弹窗不可用
DEFAULT_FONT_FAMILY = "Microsoft YaHei"
DEFAULT_FONT_SIZE = 11
FONT_SIZE_MIN = 6
FONT_SIZE_MAX = 72

# 右上角状态栏保持错误文案的时长；新热键会立刻打断，0 表示不保持
DEFAULT_HINT_ERROR_DURATION_MS = 3000

# OCR 默认值：全部可选，配置文件不写这些项也能正常启动
DEFAULT_HOTKEY_OCR = "<ctrl>+<shift>+r"
DEFAULT_OCR_RECOGNITION_PROMPT = (
    "请逐字转录图片中的全部文字，保留原有换行与段落结构。"
    "只输出识别出的文字，不要解释、不要翻译、不要添加任何前后缀。"
)
DEFAULT_OCR_MAX_IMAGE_SIDE = 2048
DEFAULT_OCR_IMAGE_QUALITY = 85
DEFAULT_OCR_REQUEST_TIMEOUT_S = 120
DEFAULT_OCR_SELECTION_TIMEOUT_S = 30
# 设为 -1 表示不向 OCR 请求发送 temperature（部分推理模型不接受该字段）
DEFAULT_OCR_TEMPERATURE = 0.0
OCR_TEMPERATURE_MIN = -1.0
OCR_TEMPERATURE_MAX = 2.0

# 改名后不再兼容旧键：检出旧键时给出明确的迁移提示，避免静默使用旧值或默认行为
RENAMED_KEYS = {
    "active_model": "active_translate_model",
    "ocr_model": "active_ocr_model",
    "ocr_prompt": "ocr_recognition_prompt",
    "ocr_show_source": "ocr_show_recognized_text",
    "ocr_timeout_s": "ocr_request_timeout_s",
    "ocr_region_timeout_s": "ocr_selection_timeout_s",
}

# 生成参数：配置项名 → Ollama 原生格式对应的 options 字段名
GEN_PARAM_MAP = {
    "temperature": "temperature",
    "top_p": "top_p",
    "top_k": "top_k",
    "repetition_penalty": "repeat_penalty",
    "max_tokens": "num_predict",
}


class ConfigError(Exception):
    """配置文件缺失、格式错误或内容不合法"""


def resolve_config_path(path: str | None = None) -> str:
    """按 显式参数 → 环境变量 → 默认路径 的优先级确定配置文件位置"""
    if path:
        return path
    return os.environ.get(CONFIG_PATH_ENV_VAR) or DEFAULT_CONFIG_PATH


def _check_table_array(config: dict, key: str, required: tuple[str, ...]) -> list[dict]:
    """校验一个表格数组：非空、元素为字典、必填字段齐全、名称唯一"""
    items = config.get(key)
    if not isinstance(items, list) or not items:
        raise ConfigError(f"{key} 至少要包含一项")

    seen: set[str] = set()
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            raise ConfigError(f"{key}[{index}] 必须是一个配置表")
        # 指定了 preset 的模型由 preset 决定请求目标，model_name 既可不写也可为空
        relaxed = ("model_name",) if item.get("preset") else ()
        missing = [field for field in required if field not in item and field not in relaxed]
        if missing:
            raise ConfigError(f"{key}[{index}] 缺少必要项：{', '.join(missing)}")
        for field in NON_EMPTY_KEYS:
            if field in item and not item[field]:
                if field in relaxed:
                    continue
                raise ConfigError(f"{key}[{index}] 的 {field} 不能为空")
        name = item["name"]
        if name in seen:
            raise ConfigError(f"{key} 名称重复：{name}")
        seen.add(name)
    return items


def resolve_model(config: dict, name: str | None = None) -> dict:
    """
    按模型名返回其配置，合并依赖的平台配置；name 为空时等价于 resolve_active_model

    统一返回含 name/platform/base_url/api_key/model_name 的字典；
    模型未写 prompt_template 时不补默认值，由调用方用全局默认提示词兜底。

    - 新格式：[[platforms]] 存 API 地址与密钥，[[models]] 存模型名与提示词
    - 旧格式：无表格数组时把扁平的 API 字段当成一个模型，保持向后兼容
    """
    if "platforms" not in config and "models" not in config:
        return {
            "name": "default",
            "platform": "default",
            "base_url": config["base_url"],
            "api_key": config["api_key"],
            "model_name": config["model_name"],
        }

    platforms = _check_table_array(config, "platforms", PLATFORM_REQUIRED_KEYS)
    models = _check_table_array(config, "models", MODEL_REQUIRED_KEYS)
    platform_by_name = {p["name"]: p for p in platforms}

    for model in models:
        if model["platform"] not in platform_by_name:
            raise ConfigError(f"模型 {model['name']} 引用了不存在的平台：{model['platform']}")
        if "extra_body" in model and not isinstance(model["extra_body"], dict):
            raise ConfigError(f"模型 {model['name']} 的 extra_body 必须是键值表")
        _check_model_preset(model)

    if name:
        selected = next((m for m in models if m["name"] == name), None)
        if selected is None:
            raise ConfigError(f"指定的模型不存在：{name}")
    else:
        active = config.get("active_translate_model")
        if active:
            selected = next((m for m in models if m["name"] == active), None)
            if selected is None:
                raise ConfigError(f"active_translate_model 指向不存在的模型：{active}")
        else:
            selected = models[0]

    platform = platform_by_name[selected["platform"]]
    # 标准字段之外的键按约定作为 preset 选项透传，例如 purpose
    preset_options = {
        key: value for key, value in selected.items() if key not in RESOLVED_MODEL_KEYS
    }
    return {
        "name": selected["name"],
        "platform": platform["name"],
        "base_url": platform["base_url"],
        "api_key": platform.get("api_key", ""),
        "model_name": selected.get("model_name", ""),
        **({"prompt_template": selected["prompt_template"]} if "prompt_template" in selected else {}),
        **({"extra_body": selected["extra_body"]} if "extra_body" in selected else {}),
        **({"preset": selected["preset"]} if "preset" in selected else {}),
        **({"preset_options": preset_options} if preset_options else {}),
    }


def _check_model_preset(model: dict) -> None:
    """校验模型条目里的 preset：必须是字符串，且对应文件存在"""
    name = model.get("preset", "")
    if not name:
        return
    if not isinstance(name, str):
        raise ConfigError(f"模型 {model['name']} 的 preset 必须是字符串：{name!r}")
    path = preset.preset_path(name, BASE_DIR)
    if not os.path.isfile(path):
        available = preset.available_presets(BASE_DIR)
        hint = f"，可用：{', '.join(available)}" if available else ""
        raise ConfigError(f"模型 {model['name']} 引用了不存在的 preset：{name}{hint}")


def resolve_active_model(config: dict) -> dict:
    """返回当前生效的模型配置（name 为空时的默认选择）"""
    return resolve_model(config)


def load_config(path: str | None = None) -> dict:
    """
    读取并校验配置

    出错时抛出 ConfigError，由调用方决定如何提示与退出
    """
    config_path = resolve_config_path(path)

    if not os.path.exists(config_path):
        raise ConfigError(
            f"未找到配置文件：{config_path}\n"
            "请复制模板后按需修改：\n"
            f"    copy {CONFIG_EXAMPLE_PATH} {config_path}"
        )

    try:
        with open(config_path, "rb") as f:
            config = tomllib.load(f)
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"配置文件解析失败：{config_path}\n{e}") from e

    obsolete = [f"{old} → {new}" for old, new in RENAMED_KEYS.items() if old in config]
    if obsolete:
        raise ConfigError(
            "配置项已改名，请更新配置文件：\n    " + "\n    ".join(obsolete)
        )

    missing = [k for k in REQUIRED_KEYS if k not in config]
    if missing:
        raise ConfigError(
            f"配置文件缺少必要项：{', '.join(missing)}\n"
            f"请参考模板：{CONFIG_EXAMPLE_PATH}"
        )

    if config.get("theme", "light") not in THEME_VALUES:
        raise ConfigError(f"theme 只能是 light 或 dark：{config.get('theme')!r}")

    formula_style = config.get("formula_style", DEFAULT_FORMULA_STYLE)
    if formula_style not in FORMULA_STYLE_VALUES:
        raise ConfigError(
            f"formula_style 只能是 {' 或 '.join(FORMULA_STYLE_VALUES)}：{formula_style!r}"
        )

    font_family = config.get("tooltip_font_family", DEFAULT_FONT_FAMILY)
    if not isinstance(font_family, str) or not font_family.strip():
        raise ConfigError(f"tooltip_font_family 必须是非空字符串：{font_family!r}")

    font_size = config.get("tooltip_font_size", DEFAULT_FONT_SIZE)
    if (
        isinstance(font_size, bool)
        or not isinstance(font_size, int)
        or not FONT_SIZE_MIN <= font_size <= FONT_SIZE_MAX
    ):
        raise ConfigError(
            f"tooltip_font_size 必须是 {FONT_SIZE_MIN}~{FONT_SIZE_MAX} 的整数：{font_size!r}"
        )

    hint_error_ms = config.get("hint_error_duration_ms", DEFAULT_HINT_ERROR_DURATION_MS)
    if isinstance(hint_error_ms, bool) or not isinstance(hint_error_ms, int) or hint_error_ms < 0:
        raise ConfigError(f"hint_error_duration_ms 必须是非负整数：{hint_error_ms!r}")

    if "platforms" not in config and "models" not in config:
        # 兼容旧格式：API 字段直接写在顶层
        missing = [k for k in LEGACY_API_KEYS if k not in config]
        if missing:
            raise ConfigError(f"配置文件缺少必要项：{', '.join(missing)}")
        empty = [k for k in NON_EMPTY_KEYS if not config[k]]
        if empty:
            raise ConfigError(
                f"以下配置项不能为空：{', '.join(empty)}\n请在 {config_path} 中填写"
            )
    else:
        # 选模型时一并校验平台与模型配置
        resolve_active_model(config)

    _validate_ocr_config(config)
    return config


def _validate_ocr_config(config: dict) -> None:
    """校验 OCR 相关可选配置：留空即用默认值，写错则尽早报错"""
    hotkey = config.get("hotkey_ocr", DEFAULT_HOTKEY_OCR)
    if not isinstance(hotkey, str) or not hotkey.strip():
        raise ConfigError(f"hotkey_ocr 必须是非空字符串：{hotkey!r}")

    def normalized(value: str) -> str:
        return "".join(part.strip().strip("<>") for part in value.lower().split("+"))

    if normalized(hotkey) in {
        normalized(config.get("hotkey_translate", "")),
        normalized(config.get("hotkey_quit", "")),
    }:
        raise ConfigError("hotkey_ocr 不能与 hotkey_translate 或 hotkey_quit 相同")

    active_ocr_model = config.get("active_ocr_model", "")
    if not isinstance(active_ocr_model, str):
        raise ConfigError(f"active_ocr_model 必须是字符串：{active_ocr_model!r}")
    if active_ocr_model and "models" in config:
        resolve_model(config, active_ocr_model)

    prompt = config.get("ocr_recognition_prompt", DEFAULT_OCR_RECOGNITION_PROMPT)
    if not isinstance(prompt, str):
        raise ConfigError(f"ocr_recognition_prompt 必须是字符串：{prompt!r}")

    side = config.get("ocr_max_image_side", DEFAULT_OCR_MAX_IMAGE_SIDE)
    if isinstance(side, bool) or not isinstance(side, int) or side < 64:
        raise ConfigError(f"ocr_max_image_side 必须是不小于 64 的整数：{side!r}")

    quality = config.get("ocr_image_quality", DEFAULT_OCR_IMAGE_QUALITY)
    if isinstance(quality, bool) or not isinstance(quality, int) or not 1 <= quality <= 100:
        raise ConfigError(f"ocr_image_quality 必须是 1~100 的整数：{quality!r}")

    show_recognized = config.get("ocr_show_recognized_text", False)
    if not isinstance(show_recognized, bool):
        raise ConfigError(f"ocr_show_recognized_text 必须是布尔值：{show_recognized!r}")

    timeout = config.get("ocr_request_timeout_s", DEFAULT_OCR_REQUEST_TIMEOUT_S)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
        raise ConfigError(f"ocr_request_timeout_s 必须是正数：{timeout!r}")

    selection_timeout = config.get("ocr_selection_timeout_s", DEFAULT_OCR_SELECTION_TIMEOUT_S)
    if (
        isinstance(selection_timeout, bool)
        or not isinstance(selection_timeout, (int, float))
        or selection_timeout <= 0
    ):
        raise ConfigError(f"ocr_selection_timeout_s 必须是正数：{selection_timeout!r}")

    temperature = config.get("ocr_temperature", DEFAULT_OCR_TEMPERATURE)
    if (
        isinstance(temperature, bool)
        or not isinstance(temperature, (int, float))
        or not OCR_TEMPERATURE_MIN <= temperature <= OCR_TEMPERATURE_MAX
    ):
        raise ConfigError(
            f"ocr_temperature 必须是 {OCR_TEMPERATURE_MIN}~{OCR_TEMPERATURE_MAX} 的数字："
            f"{temperature!r}"
        )
