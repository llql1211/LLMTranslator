"""程序入口与各子系统的组装层。

具体逻辑按职责拆分在同级的 config / text / api / hotkeys / clipboard / ui 模块中；
本模块保留原有的模块级接口，既作为对外入口，也让现有测试可以继续以 main.X 的方式打桩。
"""

from __future__ import annotations

import os
import queue
import signal
import sys
import threading
import time
import tkinter
from dataclasses import dataclass, field

# DPI 感知必须在 pyautogui / pynput 导入之前设置：它们 import 时就会锁定进程模式，
# 之后再设置无效。统一用物理像素，避免混合缩放多屏时快照与鼠标坐标错位。
if sys.platform == "win32":
    try:
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwarenessContext(-4)  # Per-Monitor V2
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass

import pyautogui
from pynput import keyboard, mouse
import pyperclip
import requests

import api, capture, clipboard, credentials, hotkeys, preset, text, ui
from logger import Timer, error, info, report, set_context, shorten, warn
from config import (
    BASE_DIR,
    CONFIG_EXAMPLE_PATH,
    CONFIG_PATH_ENV_VAR,
    DEFAULT_CONFIG_PATH,
    DEFAULT_FONT_FAMILY,
    DEFAULT_FONT_SIZE,
    DEFAULT_FORMULA_STYLE,
    DEFAULT_HINT_ERROR_DURATION_MS,
    DEFAULT_HOTKEY_OCR,
    DEFAULT_OCR_IMAGE_QUALITY,
    DEFAULT_OCR_MAX_IMAGE_SIDE,
    DEFAULT_OCR_RECOGNITION_PROMPT,
    DEFAULT_OCR_REQUEST_TIMEOUT_S,
    DEFAULT_OCR_SELECTION_TIMEOUT_S,
    DEFAULT_OCR_TEMPERATURE,
    GEN_PARAM_MAP,
    NON_EMPTY_KEYS,
    REQUIRED_KEYS,
    ConfigError,
    load_config,
    resolve_active_model,
    resolve_config_path,
    resolve_model,
)
from hotkeys import parse_hotkey

# --------------------------------------------------------------------------
# 配置：启动时读取一次，运行期这些模块级变量即为各子系统的输入
# --------------------------------------------------------------------------

try:
    config_data = load_config()
except ConfigError as e:
    error(str(e))
    sys.exit(1)

active_model = resolve_active_model(config_data)
ACTIVE_MODEL_NAME = active_model["name"]
ACTIVE_PLATFORM_NAME = active_model["platform"]

API_BASE_URL = active_model["base_url"]
# 密钥存在用户数据目录的独立文件里，配置里的同名字段仅作旧配置兜底
API_KEY = credentials.resolve_api_key(ACTIVE_PLATFORM_NAME, active_model.get("api_key", ""))
MODEL_NAME = active_model["model_name"]

TARGET_LANG = config_data["target_lang"]
# 模型未写提示词时，用顶层默认提示词兜底
PROMPT_TEMPLATE = active_model.get("prompt_template") or config_data["prompt_template"]
# 译文公式排版：默认让模型输出 ε、a/b 这类可直接阅读的符号
FORMULA_STYLE = config_data.get("formula_style", DEFAULT_FORMULA_STYLE)

# 模型自定义的额外请求字段（如关闭 thinking），仅 OpenAI 兼容格式生效
EXTRA_BODY = active_model.get("extra_body", {})

HOTKEY_TRANSLATE = config_data["hotkey_translate"]
HOTKEY_QUIT = config_data["hotkey_quit"]

# OCR：以下字段全部可选，配置文件不写也能启动；留空 active_ocr_model 时复用翻译模型
HOTKEY_OCR = config_data.get("hotkey_ocr", DEFAULT_HOTKEY_OCR)
OCR_RECOGNITION_PROMPT = config_data.get(
    "ocr_recognition_prompt", DEFAULT_OCR_RECOGNITION_PROMPT
)
OCR_MAX_IMAGE_SIDE = config_data.get("ocr_max_image_side", DEFAULT_OCR_MAX_IMAGE_SIDE)
OCR_IMAGE_QUALITY = config_data.get("ocr_image_quality", DEFAULT_OCR_IMAGE_QUALITY)
OCR_SHOW_RECOGNIZED_TEXT = config_data.get("ocr_show_recognized_text", False)
OCR_REQUEST_TIMEOUT = config_data.get("ocr_request_timeout_s", DEFAULT_OCR_REQUEST_TIMEOUT_S)
OCR_SELECTION_TIMEOUT = config_data.get(
    "ocr_selection_timeout_s", DEFAULT_OCR_SELECTION_TIMEOUT_S
)
_OCR_TEMPERATURE = config_data.get("ocr_temperature", DEFAULT_OCR_TEMPERATURE)
# -1 表示不发送该字段（有些推理模型不接受 temperature）
OCR_TEMPERATURE = None if _OCR_TEMPERATURE < 0 else _OCR_TEMPERATURE

active_ocr_model_config = resolve_model(config_data, config_data.get("active_ocr_model", ""))
OCR_MODEL_NAME = active_ocr_model_config["name"]
OCR_BASE_URL = active_ocr_model_config["base_url"]
OCR_API_KEY = credentials.resolve_api_key(
    active_ocr_model_config["platform"], active_ocr_model_config.get("api_key", "")
)
OCR_MODEL_ID = active_ocr_model_config["model_name"]
OCR_EXTRA_BODY = active_ocr_model_config.get("extra_body", {})

# 模型条目写了 preset 时，由 presets/<preset>.py 接管「图片 → 文本」这一步；
# 读配置时动态加载，主流程与翻译链路不受影响
OCR_PRESET_NAME = active_ocr_model_config.get("preset", "")
OCR_PRESET_OPTIONS = active_ocr_model_config.get("preset_options", {})
OCR_PRESET = None
if OCR_PRESET_NAME:
    try:
        OCR_PRESET = preset.load_preset(OCR_PRESET_NAME, BASE_DIR)
    except preset.PresetError as exc:
        error(str(exc))
        sys.exit(1)

TOOLTIP_DURATION = config_data["tooltip_duration_ms"]
BACKGROUND_COLOR = config_data["tooltip_background_color"]
TEXT_COLOR = config_data["tooltip_text_color"]

# 深浅主题：显式设置 theme 后用主题专属配色；未设置时才用上面的旧字段兼容老配置
THEME = config_data.get("theme", "light")
THEME_SET = "theme" in config_data
TOOLTIP_LIGHT_BG = config_data.get("tooltip_background_color_light", "#FFFFE0")
TOOLTIP_LIGHT_FG = config_data.get("tooltip_text_color_light", "#000000")
TOOLTIP_DARK_BG = config_data.get("tooltip_background_color_dark", "#2B2B2B")
TOOLTIP_DARK_FG = config_data.get("tooltip_text_color_dark", "#EAEAEA")
TOOLTIP_OFFSET_X = config_data["tooltip_offset_x"]
TOOLTIP_OFFSET_Y = config_data["tooltip_offset_y"]
# 旧配置没写字体/字号时沿用内置默认值
TOOLTIP_FONT_FAMILY = config_data.get("tooltip_font_family", DEFAULT_FONT_FAMILY)
TOOLTIP_FONT_SIZE = config_data.get("tooltip_font_size", DEFAULT_FONT_SIZE)
RESULT_MAX_WIDTH = config_data["tooltip_result_max_width"]
RESULT_MAX_HEIGHT = config_data["tooltip_result_max_height"]

RESTORE_CLIPBOARD = config_data["restore_clipboard"]

# 状态栏文案与错误态保持时长（新热键会立即打断并保持为「翻译中」）
HINT_WAITING = ui.HINT_WAITING_TEXT
HINT_BUSY = ui.HINT_BUSY_TEXT
HINT_NO_SELECTION = ui.HINT_NO_SELECTION_TEXT
HINT_FAILURE = ui.HINT_FAILURE_TEXT
HINT_INTERRUPTED = ui.HINT_INTERRUPTED_TEXT
HINT_OCR_SELECTING = ui.HINT_OCR_SELECTING_TEXT
HINT_OCR_BUSY = ui.HINT_OCR_BUSY_TEXT
HINT_OCR_CANCELLED = ui.HINT_OCR_CANCELLED_TEXT
HINT_OCR_FAILURE = ui.HINT_OCR_FAILURE_TEXT
HINT_ERROR_DURATION = config_data.get("hint_error_duration_ms", DEFAULT_HINT_ERROR_DURATION_MS)

# 开：边翻译边显示；关：等整段翻完再一次性显示
STREAM = config_data["stream"]

# OpenAI 流式请求是否请服务端在末帧返回 token 统计；不兼容的服务可关掉
STREAM_INCLUDE_USAGE = config_data.get("stream_include_usage", True)

# 只在配置文件中写出的生成参数才会被发送，注释掉即使用服务端默认值
GENERATION_PARAMS = {k: config_data[k] for k in GEN_PARAM_MAP if k in config_data}

# 从 keyboard 创建 Controller 实例，用于模拟按键操作
KB_CONTR = keyboard.Controller()


def handler(signum: int, _: object) -> None:
    """将 handler 函数设置为空，忽略 Ctrl+C 中断信号"""
    pass


signal.signal(signal.SIGINT, handler)


# --------------------------------------------------------------------------
# 热键：状态机留在本模块，解析与按键匹配交给 hotkeys 子系统
# --------------------------------------------------------------------------

_matches_key = hotkeys.matches_key
_is_same_key = hotkeys.is_same_key

HOTKEY_TRANSLATE_MODS, HOTKEY_TRANSLATE_KEY = parse_hotkey(HOTKEY_TRANSLATE)
HOTKEY_QUIT_MODS, HOTKEY_QUIT_KEY = parse_hotkey(HOTKEY_QUIT)
HOTKEY_OCR_MODS, HOTKEY_OCR_KEY = parse_hotkey(HOTKEY_OCR)

# 同一个热键按住时 pynput 会持续发 keydown，按住期间只放行第一次
HOTKEY_DEBOUNCE_S = 0.25
_pressed_mods = set()
_pressed_trigger_keys: dict[str, object] = {}
_last_trigger_time = 0.0


def _fire_once(slot: str, key, action) -> None:
    """热键去抖：按住不重复、短时间内的二次触发也忽略"""
    global _last_trigger_time
    if slot in _pressed_trigger_keys:
        return
    now = time.monotonic()
    if now - _last_trigger_time < HOTKEY_DEBOUNCE_S:
        return
    _pressed_trigger_keys[slot] = key
    _last_trigger_time = now
    threading.Thread(target=action, daemon=True).start()


def on_activate() -> None:
    """翻译热键触发时的回调函数"""
    main()


def on_activate_ocr() -> None:
    """OCR 热键触发时的回调函数"""
    main_ocr()


def on_quit() -> None:
    """退出热键触发时的回调函数"""
    info("正在退出...")
    set_hint_message(ui.HINT_EXIT_TEXT)
    # 不能只用 sys.exit()（守护线程中只退出线程），用 os._exit 强制结束整个进程
    threading.Thread(target=lambda: (time.sleep(0.5), os._exit(0)), daemon=True).start()


def on_press(key: keyboard.Key | keyboard.KeyCode | None) -> None:
    """键盘按下监听"""
    global _pressed_mods

    try:
        # 记录修饰键
        if key in (keyboard.Key.ctrl, keyboard.Key.ctrl_l, keyboard.Key.ctrl_r):
            _pressed_mods.add("ctrl")
            return
        if key in (keyboard.Key.shift, keyboard.Key.shift_l, keyboard.Key.shift_r):
            _pressed_mods.add("shift")
            return
        if key in (keyboard.Key.alt, keyboard.Key.alt_l, keyboard.Key.alt_r):
            _pressed_mods.add("alt")
            return
        if key in (keyboard.Key.cmd, keyboard.Key.cmd_l, keyboard.Key.cmd_r):
            _pressed_mods.add("cmd")
            return

        # 检查翻译热键
        if _matches_key(key, HOTKEY_TRANSLATE_KEY) and _pressed_mods == HOTKEY_TRANSLATE_MODS:
            _fire_once("translate", key, on_activate)
            return

        # 检查 OCR 热键
        if _matches_key(key, HOTKEY_OCR_KEY) and _pressed_mods == HOTKEY_OCR_MODS:
            _fire_once("ocr", key, on_activate_ocr)
            return

        # 检查退出热键
        if _matches_key(key, HOTKEY_QUIT_KEY) and _pressed_mods == HOTKEY_QUIT_MODS:
            _fire_once("quit", key, on_quit)
            return

    except Exception:
        pass


def on_release(key: keyboard.Key | keyboard.KeyCode | None) -> None:
    """键盘释放监听"""
    global _pressed_mods
    try:
        # 松开触发键后才允许下一次触发，长按时不会连发
        for slot, pressed_key in list(_pressed_trigger_keys.items()):
            if _is_same_key(pressed_key, key):
                del _pressed_trigger_keys[slot]

        if key in (keyboard.Key.ctrl, keyboard.Key.ctrl_l, keyboard.Key.ctrl_r):
            _pressed_mods.discard("ctrl")
        elif key in (keyboard.Key.shift, keyboard.Key.shift_l, keyboard.Key.shift_r):
            _pressed_mods.discard("shift")
        elif key in (keyboard.Key.alt, keyboard.Key.alt_l, keyboard.Key.alt_r):
            _pressed_mods.discard("alt")
        elif key in (keyboard.Key.cmd, keyboard.Key.cmd_l, keyboard.Key.cmd_r):
            _pressed_mods.discard("cmd")
    except Exception:
        pass


# --------------------------------------------------------------------------
# 运行代次：热键重入时「后来者覆盖」，旧轮的迟到结果一律丢弃
#
# 状态栏、错误快照、token 统计都是全局的，必须保证只有最新一轮有权写它们。
# 新热键先取消上一轮（含关闭 HTTP 连接），再登记自己；旧轮结束后凭 token
# 自检，过期就直接返回，不碰 UI 也不读全局快照。
# --------------------------------------------------------------------------

CancelHandle = api.CancelHandle


@dataclass
class _Run:
    token: int
    cancel: CancelHandle = field(default_factory=CancelHandle)


_run_lock = threading.Lock()
_run_seq = 0
_current_run: _Run | None = None


def _begin_run() -> _Run:
    """登记新一轮；若上一轮还在跑，先取消它。"""
    global _run_seq, _current_run
    with _run_lock:
        previous = _current_run
        _run_seq += 1
        run = _Run(token=_run_seq)
        _current_run = run
    if previous is not None:
        info(f"新热键取代 #{previous.token}，取消其请求")
        previous.cancel.cancel()
    return run


def _is_current(run: _Run) -> bool:
    with _run_lock:
        return _current_run is run


def _end_run(run: _Run) -> None:
    """仅当自己仍是最新一轮时清理登记，旧轮不能把新轮注销掉"""
    global _current_run
    with _run_lock:
        if _current_run is run:
            _current_run = None


# --------------------------------------------------------------------------
# 文本清洗与剪贴板
# --------------------------------------------------------------------------

clean_english_text = text.clean_english_text


def get_selected_text() -> str:
    """模拟 Ctrl+C 获取当前选中文本，报错返回空串"""
    return clipboard.get_selected_text(
        controller=KB_CONTR,
        kb=keyboard,
        clipboard=pyperclip,
        restore=RESTORE_CLIPBOARD,
        sleep=time.sleep,
        clean=clean_english_text,
    )


# --------------------------------------------------------------------------
# API：每次调用都用当前模块级配置构造快照，测试可临时替换这些变量
# --------------------------------------------------------------------------

MAX_REDIRECTS = api.MAX_REDIRECTS
REDIRECT_STATUS = api.REDIRECT_STATUS
parse_ollama_stream_line = api.parse_ollama_stream_line
parse_openai_stream_line = api.parse_openai_stream_line
last_usage = api.last_usage


def _api_settings() -> api.ApiSettings:
    return api.ApiSettings(
        base_url=API_BASE_URL,
        api_key=API_KEY,
        model_name=MODEL_NAME,
        prompt_template=PROMPT_TEMPLATE,
        target_lang=TARGET_LANG,
        generation_params=GENERATION_PARAMS,
        extra_params=EXTRA_BODY,
        include_stream_usage=STREAM_INCLUDE_USAGE,
        formula_style=FORMULA_STYLE,
    )


def _ocr_api_settings() -> api.ApiSettings:
    """OCR 阶段单独用配置里的视觉模型构造请求快照"""
    return api.ApiSettings(
        base_url=OCR_BASE_URL,
        api_key=OCR_API_KEY,
        model_name=OCR_MODEL_ID,
        prompt_template=OCR_RECOGNITION_PROMPT,
        target_lang=TARGET_LANG,
        generation_params={},
        extra_params=OCR_EXTRA_BODY,
        include_stream_usage=False,
    )


def build_request(text_value: str, stream: bool) -> tuple[str, dict, dict]:
    return api.build_request(text_value, stream, _api_settings())


def http_post(url: str, **kwargs) -> requests.Response:
    return api.http_post(url, post=requests.post, **kwargs)


def translate_with_llm(text_value: str, cancel: CancelHandle | None = None) -> str:
    return api.translate_once(text_value, _api_settings(), post=requests.post, cancel=cancel)


def translate_stream(text_value: str, cancel: CancelHandle | None = None):
    return api.translate_stream(text_value, _api_settings(), post=requests.post, cancel=cancel)


def grab_screen():
    """抓取虚拟桌面快照（worker 线程调用）"""
    return capture.grab_virtual_screen()


def encode_png(image) -> str:
    return capture.encode_png_base64(image)


def select_ocr_region(background_png_b64: str, cancel: CancelHandle | None = None):
    return ui.select_region(background_png_b64, cancel=cancel, timeout_s=OCR_SELECTION_TIMEOUT)


def crop_screen_region(image, bbox, bounds):
    return capture.crop_screen_region(image, bbox, bounds)


def encode_image_for_ocr(image) -> str:
    return capture.encode_image(image, OCR_MAX_IMAGE_SIDE, OCR_IMAGE_QUALITY)


def recognize_image(image_b64: str, cancel: CancelHandle | None = None) -> str:
    """识别图片文字：配置了 preset 就交给 preset，否则走通用视觉模型。"""
    if OCR_PRESET is not None:
        return OCR_PRESET.recognize(
            image_b64,
            settings=_ocr_api_settings(),
            prompt=OCR_RECOGNITION_PROMPT,
            cancel=cancel,
            timeout=OCR_REQUEST_TIMEOUT,
            post=requests.post,
            options=OCR_PRESET_OPTIONS,
        )
    return api.ocr_image(
        image_b64,
        OCR_RECOGNITION_PROMPT,
        _ocr_api_settings(),
        post=requests.post,
        cancel=cancel,
        timeout=OCR_REQUEST_TIMEOUT,
        temperature=OCR_TEMPERATURE,
    )


# --------------------------------------------------------------------------
# UI：外观参数在调用时从模块级配置构造，窗口状态由 ui 子系统维护
# --------------------------------------------------------------------------

STREAM_POLL_MS = ui.STREAM_POLL_MS
estimate_display_lines = ui.estimate_display_lines
compute_tooltip_position = ui.compute_tooltip_position


def _tooltip_colors() -> tuple[str, str]:
    """
    按当前主题取弹窗配色

    - 显式写了 theme：用主题专属配色，旧字段不再干扰（避免旧配置里的深色值把浅色模式带偏）
    - 没写 theme：沿用旧的 tooltip_background_color / tooltip_text_color，保持向后兼容
    """
    if THEME == "dark":
        return TOOLTIP_DARK_BG, TOOLTIP_DARK_FG
    if THEME_SET:
        return TOOLTIP_LIGHT_BG, TOOLTIP_LIGHT_FG
    return BACKGROUND_COLOR, TEXT_COLOR


def _ui_settings() -> ui.UiSettings:
    background_color, text_color = _tooltip_colors()
    return ui.UiSettings(
        background_color=background_color,
        text_color=text_color,
        offset_x=TOOLTIP_OFFSET_X,
        offset_y=TOOLTIP_OFFSET_Y,
        duration_ms=TOOLTIP_DURATION,
        font_family=TOOLTIP_FONT_FAMILY,
        font_size=TOOLTIP_FONT_SIZE,
    )


def set_hint_message(msg: str, hold_ms: int = 0, reset_to: str | None = None) -> None:
    ui.set_hint_message(msg, hold_ms=hold_ms, reset_to=reset_to)


def _show_error_hint() -> None:
    """状态栏显示带原因的简略报错，到点自动回等待，可被下一次热键打断"""
    set_hint_message(api.brief_error(), hold_ms=HINT_ERROR_DURATION, reset_to=HINT_WAITING)


def _show_interrupt_hint() -> None:
    """用户关窗导致的中断：短暂提示后回等待，和「翻译失败」区分开"""
    set_hint_message(HINT_INTERRUPTED, hold_ms=HINT_ERROR_DURATION, reset_to=HINT_WAITING)


def _show_ocr_error_hint() -> None:
    """OCR 阶段失败时状态栏显示「OCR 失败：原因」，与翻译失败区分"""
    set_hint_message(
        api.brief_error(HINT_OCR_FAILURE), hold_ms=HINT_ERROR_DURATION, reset_to=HINT_WAITING
    )


def _create_tooltip_window(x: int, y: int, w: int, h: int) -> tuple:
    return ui.create_tooltip_window(x, y, w, h, _ui_settings(), tk=tkinter)


def _fit_tooltip_height(text_area, text_value: str, w: int, max_height: int) -> int:
    return ui.fit_tooltip_height(text_area, text_value, w, max_height)


def show_tooltip(text_value: str, w: int, h: int, mode, preserve_size: bool = False) -> None:
    ui.show_tooltip(text_value, w, h, mode, _ui_settings(), preserve_size=preserve_size)


def show_streaming_tooltip(chunks, w: int, h: int, cancel: CancelHandle | None = None):
    return ui.show_streaming_tooltip(chunks, w, h, _ui_settings(), cancel=cancel)


def show_startup_hint() -> None:
    ui.show_startup_hint(theme=THEME)


# --------------------------------------------------------------------------
# 主流程
# --------------------------------------------------------------------------


def _translate_and_show(source: str, run: _Run) -> None:
    """把一段文本交给现有翻译链路并显示结果；翻译热键与 OCR 热键共用。"""
    timer = Timer()
    if STREAM:
        # 流式：内容边到边显示；返回 None 表示用户关窗或被新热键取代
        translation = show_streaming_tooltip(
            translate_stream(source, cancel=run.cancel),
            RESULT_MAX_WIDTH,
            RESULT_MAX_HEIGHT,
            cancel=run.cancel,
        )
        if not _is_current(run):
            info("已被新一轮取代，丢弃结果")
            return
        if translation is None:
            info("翻译已中断")
            _show_interrupt_hint()
            return
        # 只要接收过程出错，即使已经收到部分内容也按失败处理，不把半截译文当结果
        if translation == "" or api.last_error() is not None:
            warn("翻译失败")
            show_tooltip(HINT_FAILURE, 15, 1, "timed", preserve_size=True)
            _show_error_hint()
            return
        report(timer, last_usage())
        set_hint_message(HINT_WAITING)
        return

    translation = translate_with_llm(source, cancel=run.cancel)
    if not _is_current(run):
        info(f"#{run.token} 已被新一轮取代，丢弃结果")
        return
    if translation == "":
        warn("翻译失败")
        show_tooltip(HINT_FAILURE, 15, 1, "timed", preserve_size=True)
        _show_error_hint()
        return
    report(timer, last_usage())
    show_tooltip(translation, RESULT_MAX_WIDTH, RESULT_MAX_HEIGHT, "persistent")
    info("结果已显示")
    set_hint_message(HINT_WAITING)


def main() -> None:
    run = _begin_run()
    set_context(f"#{run.token}")
    info("翻译热键触发")
    api.clear_error()
    set_hint_message(HINT_BUSY)

    try:
        selected = get_selected_text()
        if not _is_current(run):
            info("已被新一轮取代，丢弃")
            return
        if selected == "":
            warn("未获取到选中文本，翻译取消")
            # 没选到文本也是错误态，同样保持一段时间，而不是一闪而过
            set_hint_message(HINT_NO_SELECTION, hold_ms=HINT_ERROR_DURATION, reset_to=HINT_WAITING)
            return

        info(f"选中文本：{shorten(selected)}")
        _translate_and_show(selected, run)
    finally:
        set_context(None)
        _end_run(run)


def main_ocr() -> None:
    """OCR 热键流程：框选 → 视觉模型识别 → 复用现有翻译链路 → 弹窗显示。"""
    run = _begin_run()
    set_context(f"#{run.token}")
    info("OCR 热键触发")
    api.clear_error()
    set_hint_message(HINT_OCR_SELECTING)

    try:
        if run.cancel.cancelled:
            set_hint_message(HINT_WAITING)
            return
        snapshot = grab_screen()
        if not _is_current(run) or snapshot is None:
            if _is_current(run):
                # 截图失败也要把状态栏从「框选区域」拉回来
                warn("屏幕截图失败")
                set_hint_message(HINT_OCR_FAILURE, hold_ms=HINT_ERROR_DURATION, reset_to=HINT_WAITING)
            return

        # 遮罩里显示快照本身：用户框到的内容就是即将识别的内容
        background = encode_png(snapshot)
        bbox = select_ocr_region(background, cancel=run.cancel)
        if not _is_current(run):
            return
        if bbox is None:
            info("框选已取消")
            set_hint_message(
                HINT_OCR_CANCELLED, hold_ms=HINT_ERROR_DURATION, reset_to=HINT_WAITING
            )
            return

        cropped = crop_screen_region(snapshot, bbox, ui.virtual_screen_bounds())
        if cropped is None:
            warn("框选区域无效")
            set_hint_message(
                HINT_OCR_CANCELLED, hold_ms=HINT_ERROR_DURATION, reset_to=HINT_WAITING
            )
            return

        set_hint_message(HINT_OCR_BUSY)
        image_b64 = encode_image_for_ocr(cropped)
        source = recognize_image(image_b64, cancel=run.cancel)
        if not _is_current(run):
            info("已被新一轮取代，丢弃识别结果")
            return
        if source == "":
            warn("图片识别失败")
            show_tooltip(HINT_OCR_FAILURE, 15, 1, "timed", preserve_size=True)
            _show_ocr_error_hint()
            return

        info(f"识别原文：{shorten(source)}")
        if OCR_SHOW_RECOGNIZED_TEXT:
            show_tooltip(source, RESULT_MAX_WIDTH, RESULT_MAX_HEIGHT, "timed")
        # 识别与翻译是两段耗时操作，状态栏要如实反映当前阶段
        set_hint_message(HINT_BUSY)
        _translate_and_show(source, run)
    finally:
        set_context(None)
        _end_run(run)


if __name__ == "__main__":
    # 提示框由 ui 模块内唯一的 Tk 线程创建，这里只投递建窗任务
    show_startup_hint()

    # 启动时告知当前生效的模型：控制台留完整信息，状态栏只放得下简称
    info(f"当前模型：{ACTIVE_MODEL_NAME}（{ACTIVE_PLATFORM_NAME} / {MODEL_NAME}）")
    info(f"OCR 模型：{OCR_MODEL_NAME}（{OCR_MODEL_ID}，热键 {HOTKEY_OCR}）")
    if OCR_PRESET_NAME:
        info(f"OCR preset：{OCR_PRESET_NAME}")
    set_hint_message(
        f"模型 {shorten(ACTIVE_MODEL_NAME, limit=12)}",
        hold_ms=HINT_ERROR_DURATION,
        reset_to=HINT_WAITING,
    )
    info(HINT_WAITING)

    with keyboard.Listener(on_press=on_press, on_release=on_release) as listener:
        listener.join()
