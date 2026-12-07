"""Tkinter 弹窗、右上角提示框与流式增量显示。"""

from __future__ import annotations

import base64
import io
import queue
import sys
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from typing import Literal

import tkinter
import tkinter.font

import pyautogui
from PIL import Image
from pynput import mouse

from api import record_error, record_error_message
from logger import error, info, warn

STREAM_POLL_MS = 50
# 弹窗刚出现的一小段时间忽略外部点击，避免选中文本后的松手/误触立刻把它关掉
CLOSE_CLICK_GRACE_S = 0.25

# 译文窗右侧外面的圆形大头针按钮：独立小窗，顶边与译文窗平齐
PIN_BUTTON_SIZE = 32
PIN_BUTTON_GAP = 4
PINNED_TITLE = "译文已固定"
# 固定栏按下后要移动多少像素才算真正拖动：纯点标题不挪窗口，又不像长按方案
# 那样让窗口先僵住一段时间再突然跳到光标处（拖动初期的卡顿）
PIN_DRAG_THRESHOLD_PX = 4

# 框选遮罩：选区外压暗，选区内贴回原亮度画面
OVERLAY_DIM_RATIO = 0.55
SELECTION_OUTLINE_COLOR = "#FFFFFF"
OVERLAY_HINT_TEXT = "拖动框选要识别的区域，Esc 取消"


# ---------------------------------------------------------------------------
# 弹窗定位
#
# 位置计算是纯函数：给光标、弹窗像素尺寸、屏幕范围和鼠标间距，返回左上角坐标。
# 它不碰 Tk，便于用几组边界值直接测试；屏幕范围与尺寸估算单独封装，异常时降级。
# ---------------------------------------------------------------------------

Placement = Literal["RB", "LB", "RT", "LT"]
DEFAULT_PLACEMENTS: tuple[Placement, ...] = ("RB", "LB", "RT", "LT")


def compute_tooltip_position(
    cursor: tuple[int, int],
    size: tuple[int, int],
    bounds: tuple[int, int, int, int],
    gap: tuple[int, int] = (0, 0),
    preferences: Sequence[Placement] = DEFAULT_PLACEMENTS,
) -> tuple[int, int]:
    """
    在光标四周找一个能完整放下弹窗的位置，返回窗口左上角坐标。

    - cursor: 光标屏幕坐标 (x, y)
    - size: 弹窗像素尺寸 (w, h)
    - bounds: 虚拟桌面范围 (left, top, right, bottom)，跨屏时允许负坐标
    - gap: 弹窗与光标的间距 (x, y)，正值为隔开；贴左侧/上方时反向使用
    - preferences: 尝试顺序，默认右下→左下→右上→左上

    四个方向都放不下时（例如弹窗比屏幕还大），夹进范围，最多只裁一边。
    """
    cx, cy = cursor
    w, h = max(1, size[0]), max(1, size[1])
    gx, gy = gap
    left, top, right, bottom = bounds
    right, bottom = max(right, left), max(bottom, top)

    candidates = {
        "RB": (cx + gx, cy + gy),
        "LB": (cx - gx - w, cy + gy),
        "RT": (cx + gx, cy - gy - h),
        "LT": (cx - gx - w, cy - gy - h),
    }
    for pref in preferences:
        if pref not in candidates:
            continue
        x, y = candidates[pref]
        if left <= x and top <= y and x + w <= right and y + h <= bottom:
            return x, y

    x = min(max(cx + gx, left), max(left, right - w))
    y = min(max(cy + gy, top), max(top, bottom - h))
    return x, y


def virtual_screen_bounds() -> tuple[int, int, int, int]:
    """返回覆盖所有显示器的虚拟桌面范围 (left, top, right, bottom)。"""
    if sys.platform == "win32":
        try:
            import ctypes

            metrics = ctypes.windll.user32.GetSystemMetrics
            left = metrics(76)   # SM_XVIRTUALSCREEN
            top = metrics(77)    # SM_YVIRTUALSCREEN
            width = metrics(78)  # SM_CXVIRTUALSCREEN
            height = metrics(79)  # SM_CYVIRTUALSCREEN
            if width > 0 and height > 0:
                return left, top, left + width, top + height
        except Exception:
            pass
    try:
        size = pyautogui.size()
        return 0, 0, int(size.width), int(size.height)
    except Exception:
        return 0, 0, 1920, 1080


def decode_snapshot(png_b64: str) -> Image.Image | None:
    """把 base64 PNG 快照解码成 RGB 图，失败返回 None（遮罩退化为纯色背景）。"""
    if not png_b64:
        return None
    try:
        image = Image.open(io.BytesIO(base64.b64decode(png_b64)))
        return image.convert("RGB")
    except Exception as exc:
        warn(f"快照解码失败：{exc}")
        return None


def encode_png(image: Image.Image) -> str:
    """PIL 图像编码成 base64 PNG，供 Tk PhotoImage 直接读取。"""
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def dim_snapshot(image: Image.Image, ratio: float = OVERLAY_DIM_RATIO) -> Image.Image:
    """整屏与纯黑按比例混合，得到压暗后的遮罩背景。"""
    ratio = min(1.0, max(0.0, ratio))
    return Image.blend(image, Image.new("RGB", image.size, (0, 0, 0)), ratio)


def snapshot_region_png_b64(
    image: Image.Image,
    bbox: tuple[int, int, int, int],
    bounds: tuple[int, int, int, int],
) -> str | None:
    """按屏幕绝对坐标裁出原亮度选区并编码；越界夹到快照范围内，空矩形返回 None。"""
    left, top, right, bottom = bounds
    x1 = max(bbox[0], left) - left
    y1 = max(bbox[1], top) - top
    x2 = min(bbox[2], right) - left
    y2 = min(bbox[3], bottom) - top
    if x2 <= x1 or y2 <= y1:
        return None
    return encode_png(image.crop((x1, y1, x2, y2)))


def _raise_hint_above_overlay() -> None:
    """让右上角状态栏浮在框选遮罩之上，框选期间仍能看到当前状态。"""
    root = _HINT_ROOT
    if root is None:
        return
    try:
        if root.winfo_exists():
            root.attributes("-topmost", True)
            root.lift()
    except (AttributeError, tkinter.TclError):
        pass


# 当前框选会话：新一轮开始前先关掉旧的遮罩，避免多个窗口叠在一起
_REGION_SESSION: dict[str, object] = {}


def select_region(
    background_png_b64: str | None = None,
    cancel=None,
    timeout_s: float = 30.0,
) -> tuple[int, int, int, int] | None:
    """
    显示覆盖虚拟桌面的快照遮罩，让用户拖拽框选 OCR 区域。

    - background_png_b64：base64 PNG 快照；给出时遮罩显示压暗后的它，选区内贴回原亮度
    - 返回屏幕绝对坐标的 (left, top, right, bottom)；Esc、超时、取消或框太小返回 None
    - 所有 Tk 操作都投递到唯一的 UI 线程；调用方可以在任意 worker 线程等待
    """
    result: dict[str, object] = {}
    done = threading.Event()
    holder: dict[str, object] = {}
    left, top, right, bottom = virtual_screen_bounds()
    bounds = (left, top, right, bottom)
    width, height = max(1, right - left), max(1, bottom - top)

    previous = _REGION_SESSION.pop("close", None)
    if callable(previous):
        try:
            run_in_tk(previous)
        except Exception:
            pass

    def close(bbox: tuple[int, int, int, int] | None) -> None:
        """只能在 Tk 线程里调用：销毁遮罩并唤醒等待中的调用方"""
        if done.is_set():
            return
        window = holder.get("window")
        if holder.get("after") and window is not None:
            try:
                window.after_cancel(holder["after"])  # type: ignore[arg-type]
            except Exception:
                pass
            holder["after"] = None
        if window is not None:
            try:
                if window.winfo_exists():
                    window.destroy()
            except tkinter.TclError:
                pass
            holder["window"] = None
        if _REGION_SESSION.get("close") is close:
            _REGION_SESSION.pop("close", None)
        result["bbox"] = bbox
        done.set()

    def build() -> None:
        nonlocal_close = close
        _REGION_SESSION["close"] = nonlocal_close
        try:
            window = tkinter.Toplevel(_tk_root)
            window.overrideredirect(True)
            window.attributes("-topmost", True)
            window.geometry(f"{width}x{height}+{left}+{top}")
            window.configure(bg="#000000")

            canvas = tkinter.Canvas(window, highlightthickness=0, bg="#000000")
            canvas.pack(fill="both", expand=True)

            # 快照只解码一次：拖拽时从同一张原图裁选区，避免每帧重新解码整屏
            source_image = decode_snapshot(background_png_b64 or "")
            dim_b64 = encode_png(dim_snapshot(source_image)) if source_image is not None else ""
            # PhotoImage(data=...) 接受 base64 字符串；引用挂在 canvas 上防止被回收
            background = dim_b64 or (background_png_b64 or "")
            if background:
                image = tkinter.PhotoImage(data=background, format="png")
                canvas.create_image(0, 0, anchor="nw", image=image)
                canvas._region_dim_image = image  # type: ignore[attr-defined]

            # 遮罩顶部的操作提示：状态栏被整屏遮罩盖住时也能看到当前处于框选态
            banner_w, banner_h = 300, 38
            canvas.create_rectangle(
                (width - banner_w) // 2, 18, (width + banner_w) // 2, 18 + banner_h,
                fill="#1F1F1F", outline="",
            )
            canvas.create_text(
                width // 2, 18 + banner_h // 2,
                text=OVERLAY_HINT_TEXT,
                fill="#FFFFFF", font=("Microsoft YaHei", 11, "bold"),
            )

            holder["window"] = window
            holder["canvas"] = canvas
            holder["start"] = None
            holder["rect"] = None
            holder["bright_item"] = None
            holder["size_item"] = None

            def clear_selection_items() -> None:
                """删掉上一帧的选区元素，重建时保持绘制顺序：原图 → 边框 → 尺寸。"""
                for key in ("rect", "bright_item", "size_item"):
                    item = holder.get(key)
                    if item is None:
                        continue
                    try:
                        canvas.delete(item)  # type: ignore[attr-defined]
                    except Exception:
                        pass
                    holder[key] = None

            def update_selection(x1_root: int, y1_root: int, x2_root: int, y2_root: int) -> None:
                """选区内贴回原亮度画面，选区外继续保持压暗。"""
                clear_selection_items()
                x1, x2 = sorted((x1_root, x2_root))
                y1, y2 = sorted((y1_root, y2_root))
                if source_image is not None:
                    bright_b64 = snapshot_region_png_b64(source_image, (x1, y1, x2, y2), bounds)
                    if bright_b64:
                        try:
                            bright = tkinter.PhotoImage(data=bright_b64, format="png")
                        except Exception:
                            bright = None
                        if bright is not None:
                            canvas._region_bright_image = bright  # type: ignore[attr-defined]
                            holder["bright_item"] = canvas.create_image(
                                x1 - left, y1 - top, anchor="nw", image=bright
                            )
                holder["rect"] = canvas.create_rectangle(
                    x1 - left, y1 - top, x2 - left, y2 - top,
                    outline=SELECTION_OUTLINE_COLOR, width=2,
                )
                if x1_root != x2_root or y1_root != y2_root:
                    holder["size_item"] = canvas.create_text(
                        x2 - left + 10, y2 - top + 16,
                        text=f"{x2 - x1} × {y2 - y1}",
                        fill="#FFFFFF", anchor="nw", font=("Microsoft YaHei", 10),
                    )

            def on_press(event) -> None:
                start = (event.x_root, event.y_root)
                holder["start"] = start
                update_selection(*start, *start)

            def on_move(event) -> None:
                start = holder.get("start")
                if start is None:
                    return
                update_selection(start[0], start[1], event.x_root, event.y_root)

            def on_release(event) -> None:
                start = holder.get("start")
                if start is None:
                    return
                x1, x2 = sorted((start[0], event.x_root))
                y1, y2 = sorted((start[1], event.y_root))
                holder["start"] = None
                if x2 - x1 < 10 or y2 - y1 < 10:
                    close(None)
                    return
                close((x1, y1, x2, y2))

            def on_escape(_event=None) -> None:
                close(None)

            def poll() -> None:
                if done.is_set():
                    return
                if cancel is not None and cancel.cancelled:
                    close(None)
                    return
                holder["after"] = window.after(50, poll)

            canvas.bind("<ButtonPress-1>", on_press)
            canvas.bind("<B1-Motion>", on_move)
            canvas.bind("<ButtonRelease-1>", on_release)
            canvas.bind("<Escape>", on_escape)
            window.bind("<Escape>", on_escape)
            window.focus_force()
            _raise_hint_above_overlay()

            window.after(int(max(1, timeout_s) * 1000), lambda: close(None))
            poll()
        except Exception as exc:
            error(f"框选窗口创建失败：{exc}")
            close(None)

    run_in_tk(build)
    if not done.wait(timeout=timeout_s + 5):
        warn("框选等待超时")
        return None
    bbox = result.get("bbox")
    return bbox if isinstance(bbox, tuple) else None


def tooltip_pixel_size(w: int, h: int, settings: UiSettings) -> tuple[int, int]:
    """
    按配置的字符宽 / 行数估算弹窗像素尺寸，作为定位时的占位大小。

    流式弹窗从一行长到上限，定位时直接按上限预留，避免它边长大边挪位置。
    字体测量拿不到时退回粗略估值，只影响贴边精度，不影响弹窗内容。
    """
    char_w, line_h = 8, 18
    try:
        font = tkinter.font.Font(
            root=_tk_root,
            family=settings.font_family,
            size=settings.font_size,
        )
        char_w = max(1, font.measure("0"))
        line_h = max(1, font.metrics("linespace"))
    except Exception:
        pass
    # Text 的 padx/pady 与高亮边框各占几个像素
    return char_w * w + 24, line_h * h + 20


def tooltip_position(
    w: int, h: int, settings: UiSettings, cursor: tuple[int, int] | None = None
) -> tuple[int, int]:
    """综合光标、弹窗尺寸和屏幕范围，算出弹窗最终左上角坐标。"""
    if cursor is None:
        cursor = tuple(pyautogui.position())
    return compute_tooltip_position(
        cursor,
        tooltip_pixel_size(w, h, settings),
        virtual_screen_bounds(),
        (settings.offset_x, settings.offset_y),
    )


# ---------------------------------------------------------------------------
# 单线程 Tk 运行时
#
# Tcl 解释器与创建它的线程绑定：Tk 对象若在别的线程里销毁或回收，_tkinter 会
# 用 Tcl_AsyncDelete 跨线程删除解释器，触发
# "Tcl_AsyncDelete: async handler deleted by the wrong thread" 并直接终止进程。
# 这里整个进程只在一个常驻线程里创建一个 Tk 根窗口，提示框与译文弹窗都是它的
# Toplevel；其它线程只能通过线程安全队列把操作投递进来，由该线程统一执行。
# ---------------------------------------------------------------------------

_TK_TICK_MS = 10

_tk_root = None
_tk_error: Exception | None = None
_tk_tasks: queue.Queue[Callable[[], object]] = queue.Queue()
_tk_ready = threading.Event()
_tk_start_lock = threading.Lock()


def _tk_pump() -> None:
    """在 Tk 线程里消费其它线程投递过来的任务"""
    while True:
        try:
            task = _tk_tasks.get_nowait()
        except queue.Empty:
            break
        try:
            task()
        except Exception as exc:
            # 单个任务失败不能拖垮事件循环，否则后续提示框会全部失效
            error(f"UI 任务执行失败：{exc}")
    if _tk_root is not None:
        _tk_root.after(_TK_TICK_MS, _tk_pump)


def _tk_mainloop() -> None:
    """Tk 线程入口：创建唯一的根窗口并常驻运行事件循环"""
    global _tk_root, _tk_error
    try:
        root = tkinter.Tk()
        root.withdraw()  # 根窗口只作容器，真正显示出来的都是 Toplevel
        _tk_root = root
        root.after(_TK_TICK_MS, _tk_pump)
        _tk_ready.set()
        root.mainloop()
    except Exception as exc:
        _tk_error = exc
        _tk_ready.set()
        error(f"UI 线程启动失败：{exc}")


def _ensure_tk_thread() -> None:
    """确保 Tk 线程已启动；幂等，多线程同时调用也只会创建一个"""
    if _tk_ready.is_set():
        return
    with _tk_start_lock:
        if _tk_ready.is_set():
            return
        threading.Thread(target=_tk_mainloop, name="LLMTranslator-UI", daemon=True).start()
        _tk_ready.wait(timeout=5)


def run_in_tk(task: Callable[[], object], wait: bool = False) -> object | None:
    """
    把任务投递到唯一的 Tk 线程执行。

    wait=True 阻塞到任务完成，并把任务里的异常抛回调用方；wait=False 立即返回。
    """
    _ensure_tk_thread()
    if _tk_error is not None:
        if wait:
            raise _tk_error
        return None
    if not wait:
        _tk_tasks.put(task)
        return None

    done = threading.Event()
    box: dict[str, object] = {}

    def wrapped() -> None:
        try:
            box["value"] = task()
        except Exception as exc:
            box["error"] = exc
        finally:
            done.set()

    _tk_tasks.put(wrapped)
    if not done.wait(timeout=5):
        raise RuntimeError("UI 线程无响应")
    if "error" in box:
        raise box["error"]  # type: ignore[misc]
    return box.get("value")


def _blend_color(base: str, other: str, ratio: float) -> str:
    """把两种 #RRGGBB 颜色按比例混合，ratio 为 other 所占份额"""
    try:
        b = [int(base[i:i + 2], 16) for i in (1, 3, 5)]
        o = [int(other[i:i + 2], 16) for i in (1, 3, 5)]
    except (ValueError, IndexError):
        return base
    return "#" + "".join(f"{round(x + (y - x) * ratio):02X}" for x, y in zip(b, o))


def normalize_result(text: str) -> str:
    """
    整理模型输出，让结果弹窗里的排版更干净

    - 统一换行符，去掉每行首尾空白
    - 连续空行压成一个，保留段落结构
    - 去掉整体首尾空行
    """
    lines = [line.strip() for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    cleaned: list[str] = []
    blank = False
    for line in lines:
        if line.strip():
            cleaned.append(line)
            blank = False
        elif not blank:
            cleaned.append("")
            blank = True
    while cleaned and not cleaned[0]:
        cleaned.pop(0)
    while cleaned and not cleaned[-1]:
        cleaned.pop()
    return "\n".join(cleaned)


@dataclass(frozen=True)
class UiSettings:
    """弹窗外观与行为所需的配置快照"""

    background_color: str
    text_color: str
    offset_x: int
    offset_y: int
    duration_ms: int
    font_family: str
    font_size: int


# 全局 Tkinter 窗口，复用避免重复创建
_TOOLTIP_ROOT = None
_TOOLTIP_TEXT = None

# 当前弹窗关闭方式的清理函数（停鼠标监听、取消定时器）
_TOOLTIP_CLEANUP: Callable[[], None] | None = None

# 译文窗是单例：每一次显示都会递增代次，延迟写入据此丢弃上一轮的残留回调
_TOOLTIP_GEN = 0

# 已固定的译文窗：从单例槽摘下后登记在这里，每扇窗靠自己的 × 关闭
_PINNED: list = []

# 刚关掉的固定窗矩形：× 的点击会被新译文窗的全局监听看到，短暂保留命中区避免误关
_PINNED_JUST_CLOSED: tuple[int, int, int, int, float] | None = None

# 当前译文窗外侧的大头针按钮（独立 Toplevel，跟随译文窗移动）
_PIN_BUTTON_ROOT = None

# 右上角常驻提示框
_HINT_ROOT = None
_HINT_LABEL = None
_HINT_ACCENT = None
_HINT_THEME = "light"

# 状态栏文案集中在这里，主流程与建窗时共用，避免各处写死字符串
HINT_WAITING_TEXT = "等待快捷键..."
HINT_BUSY_TEXT = "翻译中..."
HINT_NO_SELECTION_TEXT = "未获取到文本"
HINT_FAILURE_TEXT = "翻译失败"
HINT_INTERRUPTED_TEXT = "翻译已中断"
HINT_EXIT_TEXT = "正在退出..."
HINT_OCR_SELECTING_TEXT = "框选区域，Esc 取消"
HINT_OCR_BUSY_TEXT = "识别中..."
HINT_OCR_CANCELLED_TEXT = "OCR 已取消"
HINT_OCR_FAILURE_TEXT = "OCR 失败"

# 定时复位用的代次与 after 句柄：只有最后一次状态更新有权复位
_HINT_TOKEN = 0
_HINT_RESET_AFTER = None

# 主题 → 状态 → (底色, 文字色, 左侧强调条颜色)
# 浅色模式统一白底，靠文字色与左侧强调条区分状态；深色模式沿用原有的深色配色
_HINT_STYLES = {
    "light": {
        "idle": ("#FFFFFF", "#24292F", "#2E7D32"),
        "selecting": ("#FFF8E1", "#5D4037", "#F9A825"),
        "busy": ("#FFFFFF", "#24292F", "#1976D2"),
        "error": ("#FFFFFF", "#B3261E", "#D32F2F"),
        "exit": ("#FFFFFF", "#6B7280", "#9CA3AF"),
    },
    "dark": {
        "idle": ("#2B3038", "#F0F2F5", "#66BB6A"),
        "selecting": ("#4A3B1E", "#FFF4D6", "#FFB300"),
        "busy": ("#1B3A4B", "#EAF6FF", "#29B6F6"),
        "error": ("#452A2A", "#FFE9E9", "#EF5350"),
        "exit": ("#33383F", "#E0E0E0", "#90A4AE"),
    },
}


def _hint_style(msg: str, theme: str | None = None) -> tuple[str, str, str]:
    """根据提示文案与主题挑选配色，让等待/框选/翻译/出错/退出一眼可辨"""
    palette = _HINT_STYLES.get(theme or _HINT_THEME, _HINT_STYLES["light"])
    # 先判错误：「翻译中断」也含「翻译中」，不能误判成忙碌
    if any(key in msg for key in ("失败", "未获取", "中断", "错误")):
        return palette["error"]
    if "框选" in msg:
        return palette["selecting"]
    if any(key in msg for key in ("翻译中", "识别中")):
        return palette["busy"]
    if any(key in msg for key in ("退出", "取消")):
        return palette["exit"]
    return palette["idle"]


def _apply_hint_message(msg: str) -> None:
    """在 Tk 线程内更新提示框的文本与配色"""
    bg, fg, accent = _hint_style(msg)
    try:
        if _HINT_ROOT:
            _HINT_ROOT.configure(bg=bg)
        if _HINT_LABEL:
            _HINT_LABEL.config(text=msg, bg=bg, fg=fg)
        if _HINT_ACCENT:
            _HINT_ACCENT.config(bg=accent)
    except tkinter.TclError:
        pass


def set_hint_message(msg: str, hold_ms: int = 0, reset_to: str | None = None) -> None:
    """
    线程安全地更新右上角常驻提示框的文本与状态配色

    - hold_ms > 0 且给了 reset_to 时，到点自动复位到 reset_to
    - 任何新的状态更新都会递增代次并取消待执行的复位：下一次热键（「翻译中...」）
      会立刻打断「翻译失败」的保持，过期定时器不会把新状态改回「等待」
    """
    def apply() -> None:
        global _HINT_TOKEN, _HINT_RESET_AFTER
        if _HINT_RESET_AFTER is not None:
            try:
                if _tk_root is not None:
                    _tk_root.after_cancel(_HINT_RESET_AFTER)
            except Exception:
                # 根窗口可能已销毁，或测试替身没有 after_cancel；复位失败不影响新文案
                pass
            _HINT_RESET_AFTER = None
        _HINT_TOKEN += 1
        token = _HINT_TOKEN
        if _HINT_ROOT and _HINT_ROOT.winfo_exists():
            _apply_hint_message(msg)
        if hold_ms > 0 and reset_to is not None:
            def reset() -> None:
                global _HINT_TOKEN, _HINT_RESET_AFTER
                if token != _HINT_TOKEN:
                    return
                _HINT_RESET_AFTER = None
                if _HINT_ROOT and _HINT_ROOT.winfo_exists():
                    _apply_hint_message(reset_to)

            if _tk_root is not None:
                _HINT_RESET_AFTER = _tk_root.after(hold_ms, reset)

    run_in_tk(apply)


def is_point_in_hint(x: int, y: int) -> bool:
    """屏幕坐标是否落在右上角状态栏内；点它不算「点击译文窗外部」"""
    root = _HINT_ROOT
    if root is None:
        return False
    try:
        if not root.winfo_exists():
            return False
        return (
            root.winfo_rootx() <= x <= root.winfo_rootx() + root.winfo_width()
            and root.winfo_rooty() <= y <= root.winfo_rooty() + root.winfo_height()
        )
    except (AttributeError, tkinter.TclError):
        return False


def _widget_rect(root) -> tuple[int, int, int, int] | None:
    """取窗口的屏幕矩形 (left, top, right, bottom)，拿不到时返回 None"""
    try:
        if not root.winfo_exists():
            return None
        x1, y1 = root.winfo_rootx(), root.winfo_rooty()
        return x1, y1, x1 + root.winfo_width(), y1 + root.winfo_height()
    except (AttributeError, tkinter.TclError):
        return None


def is_point_in_pin_button(x: int, y: int) -> bool:
    """屏幕坐标是否落在大头针按钮上；点它不算「点击译文窗外部」"""
    rect = _widget_rect(_PIN_BUTTON_ROOT)
    return rect is not None and rect[0] <= x <= rect[2] and rect[1] <= y <= rect[3]


def is_point_in_pinned(x: int, y: int) -> bool:
    """屏幕坐标是否落在任一固定窗内；点固定窗也不算「点击当前译文窗外部」"""
    for root in _PINNED:
        rect = _widget_rect(root)
        if rect is not None and rect[0] <= x <= rect[2] and rect[1] <= y <= rect[3]:
            return True

    # 刚关闭的固定窗：× 的按下事件早于按钮回调，等全局监听真正检查时窗口已销毁，
    # 靠这段短暂的残留命中区避免把同一次点击当成「点了当前译文窗外部」。
    recent = _PINNED_JUST_CLOSED
    if recent is not None and time.monotonic() - recent[4] < CLOSE_CLICK_GRACE_S:
        if recent[0] <= x <= recent[2] and recent[1] <= y <= recent[3]:
            return True
    return False


def create_tooltip_window(
    x: int, y: int, w: int, h: int, settings: UiSettings, tk=tkinter, master=None
) -> tuple:
    """
    在指定屏幕坐标创建无边框置顶弹窗

    x/y 是最终左上角坐标，由 tooltip_position 算好传入；本函数不再叠加偏移。
    返回 (root, text_area)，须在 Tk 线程中调用。master 给定时创建该根窗口的
    Toplevel；不给定时退回独立的 Tk 根窗口（供测试注入假 tkinter 使用）。
    """
    root = tk.Toplevel(master) if master is not None else tk.Tk()
    root.overrideredirect(True)
    root.attributes('-topmost', True)
    root.configure(bg=settings.background_color)
    root.geometry(f"+{x}+{y}")

    # 边框与选中高亮都从主题色推导，浅色/深色背景都能自动适配
    border = _blend_color(settings.background_color, settings.text_color, 0.3)
    selection = _blend_color(settings.background_color, settings.text_color, 0.35)

    text_area = tk.Text(
        root,
        # 折行由 TooltipFolder 自己算并写成硬换行，交给 Tk 会回流或拆英文单词
        wrap=tk.NONE,
        font=(settings.font_family, settings.font_size),
        width=w,
        height=h,
        relief=tk.FLAT,
        bg=settings.background_color,
        fg=settings.text_color,
        # 文本光标跟随文字颜色，深色背景下不会留下一道刺眼的黑竖线
        insertbackground=settings.text_color,
        bd=0,
        padx=10,
        pady=8,
        # 段前/行间/段后留白，避免译文挤成一片
        spacing1=2,
        spacing2=3,
        spacing3=2,
        highlightthickness=1,
        highlightbackground=border,
        highlightcolor=border,
        selectbackground=selection,
        selectforeground=settings.text_color,
    )
    text_area.pack(fill=tk.BOTH, expand=True)

    try:
        root._tooltip_settings = settings  # type: ignore[attr-defined]
    except Exception:
        pass
    _create_pin_button(root, settings, border, tk, master)

    return root, text_area


def _create_pin_button(parent, settings: UiSettings, border: str, tk, master) -> object | None:
    """在译文窗右侧外面建一个独立的大头针按钮，顶边与译文窗平齐。

    单独用 Toplevel 才能落到窗口外面；透明底色让方形窗口只剩圆形按钮。
    译文窗移动时通过 <Configure> 跟随，假 tkinter 不支持时静默降级。
    """
    global _PIN_BUTTON_ROOT
    button_root = None
    try:
        button_root = tk.Toplevel(master) if master is not None else tk.Tk()
        button_root.overrideredirect(True)
        button_root.attributes("-topmost", True)
        button_root.attributes("-transparentcolor", settings.background_color)
        button_root.configure(bg=settings.background_color)
        size = PIN_BUTTON_SIZE
        button_root.geometry(f"{size}x{size}")

        canvas = tk.Canvas(
            button_root,
            width=size,
            height=size,
            bg=settings.background_color,
            highlightthickness=0,
            bd=0,
        )
        canvas.pack(fill="both", expand=True)
        circle_fill = _blend_color(settings.background_color, settings.text_color, 0.12)
        canvas.create_oval(1, 1, size - 1, size - 1, fill=circle_fill, outline=border)
        # 简笔图钉：横向平顶 → 窄颈 → 下摆外扩的锥身 → 短针尖，只画轮廓。
        # joinstyle 显式用 miter：默认的 round 会把顶角削掉一块，看起来像左上角缺个口。
        outline = {"outline": settings.text_color, "width": 2, "fill": "", "joinstyle": "miter"}
        canvas.create_polygon(
            16, 20, 8, 20, 12, 15, 12, 7, 20, 7, 20, 15, 24, 20,
            **outline,
        )
        canvas.create_line(16, 20, 16, 26, fill=settings.text_color, width=2)
        canvas.bind("<Button-1>", lambda _event, p=parent: _on_pin_clicked(p))

        def follow(_event=None) -> None:
            rect = _widget_rect(parent)
            if rect is None or not button_root.winfo_exists():
                return
            button_root.geometry(f"+{rect[2] + PIN_BUTTON_GAP}+{rect[1]}")

        parent.bind("<Configure>", follow)
        try:
            button_root.after(0, follow)
        except (AttributeError, tkinter.TclError):
            pass
    except (AttributeError, tkinter.TclError):
        pass

    if button_root is not None:
        previous, _PIN_BUTTON_ROOT = _PIN_BUTTON_ROOT, button_root
        if previous is not None:
            try:
                if previous.winfo_exists():
                    previous.destroy()
            except (AttributeError, tkinter.TclError):
                pass
    return button_root


def _destroy_pin_button(root=None) -> None:
    """销毁译文窗外侧的大头针按钮（Tk 线程内）。"""
    global _PIN_BUTTON_ROOT
    button_root, _PIN_BUTTON_ROOT = _PIN_BUTTON_ROOT, None
    if root is not None:
        try:
            root.bind("<Configure>", "")
        except (AttributeError, tkinter.TclError):
            pass
    if button_root is None:
        return
    try:
        if button_root.winfo_exists():
            button_root.destroy()
    except (AttributeError, tkinter.TclError):
        pass


def _on_pin_clicked(root) -> None:
    """大头针点击回调（Tk 线程内）：把当前译文窗摘成独立固定窗。"""
    global _TOOLTIP_ROOT, _TOOLTIP_TEXT, _TOOLTIP_CLEANUP, _TOOLTIP_GEN, _PIN_BUTTON_ROOT
    if _TOOLTIP_ROOT is not root or _TOOLTIP_TEXT is None:
        return
    try:
        if not root.winfo_exists():
            return
    except tkinter.TclError:
        return
    text_area = _TOOLTIP_TEXT

    # 停掉点外部关闭/定时关闭的监听，并递增代次让在途的流式写入与延迟回调作废
    cleanup, _TOOLTIP_CLEANUP = _TOOLTIP_CLEANUP, None
    if cleanup:
        cleanup()
    _TOOLTIP_GEN += 1
    _TOOLTIP_ROOT = None
    _TOOLTIP_TEXT = None

    # 大头针按钮随译文窗消失，不再跟随移动
    _destroy_pin_button(root)

    _pin_window(root, text_area)


def _pin_window(root, text_area) -> None:
    """给窗口加一行带 × 的固定栏，并登记为固定窗（Tk 线程内）。"""
    settings = getattr(root, "_tooltip_settings", None)
    bg = settings.background_color if settings is not None else "#FFFFE0"
    fg = settings.text_color if settings is not None else "#000000"
    try:
        header = tkinter.Frame(root, bg=bg)
        text_area.pack_forget()
        header.pack(side="top", fill="x")

        label = tkinter.Label(
            header, text=PINNED_TITLE, font=("Microsoft YaHei", 9),
            bg=bg, fg=fg, anchor="w",
        )
        label.pack(side="left", padx=(8, 4), pady=(2, 2))

        close_button = tkinter.Button(
            header, text="×", font=("Microsoft YaHei", 11, "bold"),
            bg=bg, fg=fg, activebackground=bg, activeforeground=fg,
            relief="flat", bd=0, width=2,
        )
        close_button.pack(side="right", padx=(4, 6), pady=(2, 2))
        close_button.config(command=lambda r=root: _close_pinned(r))

        text_area.pack(side="top", fill=tkinter.BOTH, expand=True)

        # 按下后移动超过阈值才进入拖动：纯点标题不会误挪窗口，而真正的拖动
        # 从第一个越过阈值的运动事件起就跟住光标，没有长按带来的起步卡顿
        drag = {
            "pressed": False,
            "dragging": False,
            "press": (0, 0),
            "offset": (0, 0),
        }

        def on_press(event) -> None:
            drag["pressed"] = True
            drag["dragging"] = False
            drag["press"] = (event.x_root, event.y_root)
            drag["offset"] = (
                event.x_root - root.winfo_rootx(),
                event.y_root - root.winfo_rooty(),
            )

        def on_move(event) -> None:
            if not drag["pressed"]:
                return
            if not drag["dragging"]:
                px, py = drag["press"]
                if (
                    abs(event.x_root - px) < PIN_DRAG_THRESHOLD_PX
                    and abs(event.y_root - py) < PIN_DRAG_THRESHOLD_PX
                ):
                    return
                drag["dragging"] = True
            ox, oy = drag["offset"]
            root.geometry(f"+{event.x_root - ox}+{event.y_root - oy}")

        def on_release(_event=None) -> None:
            drag["pressed"] = False
            drag["dragging"] = False

        for widget in (header, label):
            widget.bind("<ButtonPress-1>", on_press)
            widget.bind("<B1-Motion>", on_move)
            widget.bind("<ButtonRelease-1>", on_release)
    except (AttributeError, tkinter.TclError):
        pass

    # 即使固定栏创建失败，也留一条 Esc 退路，避免固定窗关不掉
    root.bind("<Escape>", lambda _event, r=root: _close_pinned(r))
    if root not in _PINNED:
        _PINNED.append(root)
    root.lift()


def _close_pinned(root) -> None:
    """关闭一扇固定窗：从登记表移除并销毁（Tk 线程内）。"""
    global _PINNED_JUST_CLOSED
    if root in _PINNED:
        _PINNED.remove(root)
    try:
        if root.winfo_exists():
            x1, y1 = root.winfo_rootx(), root.winfo_rooty()
            _PINNED_JUST_CLOSED = (
                x1, y1, x1 + root.winfo_width(), y1 + root.winfo_height(), time.monotonic()
            )
            root.destroy()
    except tkinter.TclError:
        pass


def attach_close_handlers(
    root,
    on_close: Callable[[], None],
    mode: Literal["timed", "persistent"],
    settings: UiSettings,
) -> Callable[[], None]:
    """
    给弹窗绑定关闭方式，返回清理函数

    - "timed"：duration_ms 毫秒后自动关闭
    - "persistent"：点击弹窗外部或按 Esc 关闭

    销毁窗口前必须先调用清理函数
    """
    holder = {"listener": None, "timer": None}
    opened_at = time.monotonic()

    def stop_listener():
        listener = holder["listener"]
        if listener and listener.running:
            listener.stop()
        holder["listener"] = None

    def on_click(x, y, _, pressed):
        """全局鼠标点击回调——点击外部关闭弹窗

        这个回调跑在鼠标监听线程里，不能碰 Tk 对象；把几何判断与关闭都
        投递到 Tk 线程执行，否则同样会触发跨线程访问 Tcl 解释器。
        """
        if not pressed:
            return
        if time.monotonic() - opened_at < CLOSE_CLICK_GRACE_S:
            return

        def check_and_close():
            try:
                if not root.winfo_exists():
                    return
                if (
                    is_point_in_hint(x, y)
                    or is_point_in_pin_button(x, y)
                    or is_point_in_pinned(x, y)
                ):
                    return
                x1 = root.winfo_rootx()
                y1 = root.winfo_rooty()
                x2 = x1 + root.winfo_width()
                y2 = y1 + root.winfo_height()
                if not (x1 <= x <= x2 and y1 <= y <= y2):
                    on_close()
            except tkinter.TclError:
                pass

        run_in_tk(check_and_close)

    def start_listener():
        stop_listener()
        listener = mouse.Listener(on_click=on_click)
        listener.daemon = True
        listener.start()
        holder["listener"] = listener

    if mode == "timed":
        holder["timer"] = root.after(settings.duration_ms, on_close)
    else:
        start_listener()

    root.bind("<Escape>", lambda _e: on_close())

    def cleanup():
        stop_listener()
        if holder["timer"]:
            try:
                root.after_cancel(holder["timer"])
            except tkinter.TclError:
                pass
            holder["timer"] = None

    return cleanup


def estimate_display_lines(text: str, width: int) -> int:
    """
    估算文本在给定宽度下占用的显示行数

    Text 的 width 以「平均字符宽度」为单位，中日韩字符约占两倍，其余按一倍计

    以估算代替 Tk 的 displaylines：后者要求控件已完成布局，刷新过程中拿到的
    数值并不可靠。此处宁可粗糙，只要随内容单调增长即可
    """
    total = 0
    for line in text.split("\n"):
        units = sum(2 if ord(ch) > 0x2E80 else 1 for ch in line)
        total += max(1, -(-units // width))
    return total


def fit_tooltip_height(text_area, text: str, w: int, max_height: int) -> int:
    """
    按内容真实折行数伸展，到 max_height 行封顶，超出部分靠内部滚动查看

    字号、内边距和字体的实际宽度都会影响折行，粗略估算可能少算一行而裁掉末行；
    控件已映射时直接问 Tk，未映射（或测试替身）时才退回估算。返回实际折行数，
    供流式刷新判断内容是否真的超出可视区。

    不在这里调 update_idletasks()：控件映射后 count 立即返回准确值，而强制刷新
    会让一帧之内出现多次重绘，用户看到文字先偏一下再弹回来。
    """
    lines = None
    try:
        if text_area.winfo_width() > 1:
            lines = text_area.count("1.0", "end", "displaylines")[0]
        else:
            # 首次测量时控件还没布局，刷新一次即可
            text_area.update_idletasks()
            if text_area.winfo_width() > 1:
                lines = text_area.count("1.0", "end", "displaylines")[0]
    except (AttributeError, IndexError, TypeError, tkinter.TclError):
        pass
    if lines is None:
        lines = estimate_display_lines(text, w)
    try:
        text_area.config(height=max(1, min(max_height, lines)))
    except tkinter.TclError:
        # 延迟回调执行时窗口可能已被关掉
        return 0
    return lines


def _common_prefix_len(a: str, b: str) -> int:
    """两个字符串的最长公共前缀长度"""
    limit = min(len(a), len(b))
    i = 0
    while i < limit and a[i] == b[i]:
        i += 1
    return i


def is_at_bottom(text_area) -> bool:
    """判断视口是否停在末尾；拿不到滚动信息时按停在末尾处理，保持自动跟随"""
    try:
        return text_area.yview()[1] >= 0.999
    except (AttributeError, IndexError, TypeError, tkinter.TclError):
        return True


def sync_stream_text(text_area, current: str, display: str) -> str:
    """
    增量写入流式文本，只改动与上一帧不同的尾部

    整段删光重插会重置滚动位置，用户滚上去读的内容会被下一轮冲掉；
    这里只删除公共前缀之后的内容，再补上新的后缀。返回 display 供下次比较。
    """
    prefix = _common_prefix_len(current, display)
    if prefix < len(current):
        text_area.delete(f"1.0 + {prefix} chars", tkinter.END)
    suffix = display[prefix:]
    if suffix:
        text_area.insert(tkinter.END, suffix)
    return display


def _is_word_char(ch: str) -> bool:
    """英文字母与数字算作单词的一部分，换行时不拆开"""
    return ("a" <= ch <= "z") or ("A" <= ch <= "Z") or ("0" <= ch <= "9")


class TooltipFolder:
    """
    增量折行：已提交的行冻结，英文单词作为整体换行，中日韩字符按单字断行

    每行按控件当前字体的像素宽度计算，避免 Tk 自带折行的两种问题：WORD 会
    在标点处重排整段中日韩文字，CHAR 会把英文单词从中间拆开。
    """

    def __init__(self, measure, max_width: int):
        self._measure = measure
        self._max_width = max_width
        self.lines: list[str] = []
        self._open = ""
        self._word = ""

    def _fits(self, text: str) -> bool:
        return self._max_width <= 0 or self._measure(text) <= self._max_width

    def _commit(self) -> None:
        self.lines.append(self._open)
        self._open = ""

    def _place(self, chunk: str) -> None:
        if not chunk:
            return
        if self._open and not self._fits(self._open + chunk):
            self._commit()
        self._open += chunk

    def feed(self, suffix: str) -> None:
        """喂入新增文本；只有新内容会改变当前行，已提交的行不再变动"""
        for ch in suffix:
            if ch == "\n":
                if self._word:
                    self._place(self._word)
                    self._word = ""
                self._commit()
            elif _is_word_char(ch):
                self._word += ch
                # 当前行连同这个词放不下时先换行，词本身保持完整；
                # 词比整行还长时宁可让它超出，也不制造空行
                if self._open and not self._fits(self._open + self._word):
                    self._commit()
            else:
                if self._word:
                    self._place(self._word)
                    self._word = ""
                self._place(ch)

    @property
    def text(self) -> str:
        """写入控件的文本：硬换行即已冻结的行边界"""
        return "\n".join(self.lines + [self._open + self._word])


def _widget_measure(text_area) -> tuple[Callable, int]:
    """取当前字体的像素测量函数与可用宽度；拿不到时用字符数兜底"""
    try:
        font = tkinter.font.Font(root=text_area, font=text_area.cget("font"))
        measure = font.measure
    except (AttributeError, TypeError, ValueError, tkinter.TclError):
        measure = lambda s: len(s) * 8
    try:
        padding = int(text_area.cget("padx")) + int(text_area.cget("bd"))
        max_width = text_area.winfo_width() - 2 * padding
    except (AttributeError, TypeError, ValueError, tkinter.TclError):
        max_width = 0
    return measure, max_width


class TooltipLayout:
    """维护一份流式译文的折行状态与写入控件后的文本"""

    def __init__(self, text_area):
        self.area = text_area
        self.folder = TooltipFolder(*_widget_measure(text_area))
        self.logical = ""
        self.widget_text = ""

    def update(self, display: str) -> int:
        """写入新一帧文本，返回文本占用的行数"""
        prefix = _common_prefix_len(self.logical, display)
        if prefix < len(self.logical):
            # 前文变化极少见；此时只能从头重折，无法保留旧行
            self.folder = TooltipFolder(*_widget_measure(self.area))
            prefix = 0
        self.folder.feed(display[prefix:])
        self.logical = display
        text = self.folder.text
        sync_stream_text(self.area, self.widget_text, text)
        self.widget_text = text
        return len(self.folder.lines) + 1


def refresh_stream_text(text_area, layout: TooltipLayout, display: str, w: int, h: int) -> int:
    """
    刷新一帧流式译文：折行、伸展高度，并仅在用户原本停在底部时跟随

    先记录滚动位置再改文本：只有用户没主动滚上去看别处，才把视口拉到最新一行。
    返回实际行数。
    """
    follow = is_at_bottom(text_area)
    lines = layout.update(display)
    visible = fit_tooltip_height(text_area, layout.widget_text, w, h)
    # 只有内容真的超出可视区才滚动。此前每帧都调用 see(END)，即使行数没变：
    # Tk 会为末尾隐式换行多滚几个像素，下一帧布局重算又弹回，形成轻微闪烁。
    if follow and visible > h:
        text_area.see(tkinter.END)
    return lines


def _apply_folded_text(text_area, text: str, w: int, h: int) -> None:
    """按当前字体折行后写入控件，再按折好的行数伸展高度"""
    folder = TooltipFolder(*_widget_measure(text_area))
    folder.feed(text)
    folded = folder.text
    try:
        text_area.delete("1.0", tkinter.END)
        text_area.insert(tkinter.END, folded)
    except tkinter.TclError:
        # 延迟回调执行时窗口可能已被关掉
        return
    fit_tooltip_height(text_area, folded, w, h)


def _apply_folded_text_if_current(gen: int, text_area, text: str, w: int, h: int) -> None:
    """延迟写入前核对代次；同一窗口被下一轮翻译复用时，旧回调直接作废"""
    if gen == _TOOLTIP_GEN:
        _apply_folded_text(text_area, text, w, h)


def _write_text_if_current(gen: int, text_area, text: str) -> None:
    """只换文本不动尺寸：错误提示复用流式译文窗时保持原来的宽高与位置"""
    if gen != _TOOLTIP_GEN:
        return
    try:
        text_area.delete("1.0", tkinter.END)
        text_area.insert(tkinter.END, text)
    except tkinter.TclError:
        pass


def show_tooltip(
    text: str,
    w: int,
    h: int,
    mode: Literal["timed", "persistent"],
    settings: UiSettings,
    preserve_size: bool = False,
) -> None:
    """
    在鼠标右下角显示无边框矩形文本框

    - w: 字符, h: 行
    - "timed" 定时关闭，"persistent" 点击外部或按 Esc 关闭
    - preserve_size：复用已有窗口时只换文本，不改宽高和位置（错误提示用）
    - 不抢焦点，点击弹窗内部可选中文本，鼠标悬停可滚动
    """
    global _TOOLTIP_ROOT, _TOOLTIP_TEXT, _TOOLTIP_CLEANUP
    text = normalize_result(text)

    def safe_destroy(_event=None):
        """安全销毁窗口（接受可选 event 参数用于 bind 回调）"""
        global _TOOLTIP_ROOT, _TOOLTIP_TEXT, _TOOLTIP_CLEANUP
        cleanup, _TOOLTIP_CLEANUP = _TOOLTIP_CLEANUP, None
        if cleanup:
            cleanup()
        _destroy_pin_button()
        try:
            if _TOOLTIP_ROOT and _TOOLTIP_ROOT.winfo_exists():
                _TOOLTIP_ROOT.destroy()
        except tkinter.TclError:
            pass
        _TOOLTIP_ROOT = None
        _TOOLTIP_TEXT = None

    def update_or_create():
        global _TOOLTIP_ROOT, _TOOLTIP_TEXT, _TOOLTIP_CLEANUP, _TOOLTIP_GEN

        x, y = tooltip_position(w, h, settings)
        _TOOLTIP_GEN += 1
        gen = _TOOLTIP_GEN

        if _TOOLTIP_TEXT and _TOOLTIP_ROOT and _TOOLTIP_ROOT.winfo_exists():
            # 复用已有窗口：重绑关闭方式；错误提示保留原来的宽高与位置
            root, text_area = _TOOLTIP_ROOT, _TOOLTIP_TEXT
            if _TOOLTIP_CLEANUP:
                _TOOLTIP_CLEANUP()
            if preserve_size:
                root.after(0, lambda: _write_text_if_current(gen, text_area, text))
                _TOOLTIP_CLEANUP = attach_close_handlers(root, safe_destroy, mode, settings)
                root.lift()
                return
            root.geometry(f"+{x}+{y}")
            text_area.config(width=w)
            text_area.delete(1.0, tkinter.END)
            # 窗口映射后才能按当前字体宽度折行
            root.after(0, lambda: _apply_folded_text_if_current(gen, text_area, text, w, h))
            _TOOLTIP_CLEANUP = attach_close_handlers(root, safe_destroy, mode, settings)
            root.lift()
            return

        # 首次创建窗口：挂在唯一的 Tk 根窗口下，不新建 Tcl 解释器
        root, text_area = create_tooltip_window(x, y, w, h, settings, master=_tk_root)
        root.after(0, lambda: _apply_folded_text_if_current(gen, text_area, text, w, h))

        _TOOLTIP_ROOT = root
        _TOOLTIP_TEXT = text_area
        _TOOLTIP_CLEANUP = attach_close_handlers(root, safe_destroy, mode, settings)
        # 事件循环由 Tk 线程常驻运行，这里不能也不必再开 mainloop

    # 所有 Tk 操作都投递到唯一的 Tk 线程，避免跨线程销毁解释器
    run_in_tk(update_or_create)


def show_streaming_tooltip(
    chunks: Iterator[str],
    w: int,
    h: int,
    settings: UiSettings,
    cancel=None,
) -> str | None:
    """
    边接收边刷新弹窗，返回最终文本

    用户在中途关闭弹窗、或新一轮热键取消本轮时，停止接收并返回 None

    - 弹窗先于首个分块创建，用户立刻有反馈
    - 高度随内容增长，到 h 行封顶后靠内部滚动
    - 全程 persistent 语义：点击外部或按 Esc 关闭，并中断请求
    - cancel 由调用方提供：取消时关闭 HTTP 响应，不必等下一个分块
    """
    global _TOOLTIP_ROOT, _TOOLTIP_TEXT, _TOOLTIP_CLEANUP

    updates: queue.Queue[str] = queue.Queue()
    window_ready = threading.Event()
    finished = threading.Event()
    cancelled = threading.Event()
    # 传输失败后冻结窗口内容：迟到的分块不得覆盖「翻译失败」
    failed = threading.Event()

    def is_cancelled() -> bool:
        return cancelled.is_set() or (cancel is not None and cancel.cancelled)

    def request_cancel() -> None:
        """关窗或被取代时都要停：关掉响应让阻塞中的读立刻返回"""
        cancelled.set()
        if cancel is not None:
            cancel.cancel()

    def safe_destroy(_event=None):
        """关闭弹窗，并通知接收循环停下来"""
        global _TOOLTIP_ROOT, _TOOLTIP_TEXT, _TOOLTIP_CLEANUP
        request_cancel()
        cleanup, _TOOLTIP_CLEANUP = _TOOLTIP_CLEANUP, None
        if cleanup:
            cleanup()
        _destroy_pin_button()
        try:
            if _TOOLTIP_ROOT and _TOOLTIP_ROOT.winfo_exists():
                _TOOLTIP_ROOT.destroy()
        except tkinter.TclError:
            pass
        _TOOLTIP_ROOT = None
        _TOOLTIP_TEXT = None

    def drain() -> str | None:
        """取走队列中的全部文本，只留最后一条——中间的中间态没有显示价值"""
        latest = None
        while True:
            try:
                latest = updates.get_nowait()
            except queue.Empty:
                return latest

    layout: TooltipLayout | None = None

    def poll(gen: int):
        """在 Tk 线程内刷新弹窗；窗口被新一轮复用或接收失败时立即停手"""
        nonlocal layout
        if gen != _TOOLTIP_GEN or failed.is_set():
            return
        root, text_area = _TOOLTIP_ROOT, _TOOLTIP_TEXT
        if not root or not text_area or not root.winfo_exists():
            return

        latest = drain()
        # 失败信号可能在 drain 期间到达，写入前再核对一次
        if failed.is_set():
            return
        if latest is not None:
            display = normalize_result(latest)
            if layout is None:
                layout = TooltipLayout(text_area)
            refresh_stream_text(text_area, layout, display, w, h)

        if not finished.is_set():
            root.after(STREAM_POLL_MS, lambda: poll(gen))

    def create_and_run():
        global _TOOLTIP_ROOT, _TOOLTIP_TEXT, _TOOLTIP_CLEANUP, _TOOLTIP_GEN

        x, y = tooltip_position(w, h, settings)
        _TOOLTIP_GEN += 1
        gen = _TOOLTIP_GEN

        if _TOOLTIP_ROOT and _TOOLTIP_TEXT and _TOOLTIP_ROOT.winfo_exists():
            # 复用已有窗口：清空内容、重绑关闭方式
            # 轮询回调交给该窗口自己的事件循环执行
            root, text_area = _TOOLTIP_ROOT, _TOOLTIP_TEXT
            if _TOOLTIP_CLEANUP:
                _TOOLTIP_CLEANUP()
            root.geometry(f"+{x}+{y}")
            text_area.config(width=w, height=1)
            text_area.delete("1.0", tkinter.END)
            _TOOLTIP_CLEANUP = attach_close_handlers(root, safe_destroy, "persistent", settings)
            root.lift()
            window_ready.set()
            root.after(0, lambda: poll(gen))
            return

        root, text_area = create_tooltip_window(x, y, w, 1, settings, master=_tk_root)
        _TOOLTIP_ROOT = root
        _TOOLTIP_TEXT = text_area
        _TOOLTIP_CLEANUP = attach_close_handlers(root, safe_destroy, "persistent", settings)

        window_ready.set()
        # 放到事件循环里执行，确保第一次测量时窗口已经完成布局
        root.after(0, lambda: poll(gen))
        # 事件循环由 Tk 线程常驻运行，这里不能也不必再开 mainloop

    run_in_tk(create_and_run)
    # 等窗口就绪，避免失败时与随后的 show_tooltip 争夺全局窗口
    window_ready.wait(timeout=5)

    parts: list[str] = []
    failure: Exception | None = None
    try:
        info("开始流式接收译文")
        for chunk in chunks:
            if is_cancelled():
                break
            parts.append(chunk)
            updates.put("".join(parts))
    except Exception as e:
        failure = e
        if not is_cancelled():
            # 取消连接本身可能抛异常，那不是翻译失败，不能污染错误快照
            # 先冻结窗口，再让等待窗口就绪的线程去弹错误提示
            failed.set()
            record_error(e, "流式接收失败")
    finally:
        finished.set()

    if is_cancelled():
        warn("翻译已中断")
        return None

    result_text = normalize_result("".join(parts))
    # 传输异常的完整报错已由 record_error 输出，这里只处理没有异常的路径
    if failure is None and result_text == "":
        warn("流式响应未返回任何内容")
        record_error_message("空响应", "流式响应未返回任何内容")
    elif failure is None:
        info(f"译文接收完成，共 {len(result_text)} 字符")

    return result_text


def show_startup_hint(theme: str = "light") -> None:
    """
    显示常驻右上角的状态提示框（无边框置顶、半透明、可拖动）

    左侧的强调条会随状态变色：绿色等待、蓝色翻译中、红色出错、灰色退出；
    浅色模式为白底深字，深色模式为深色底浅色字
    """
    def build() -> None:
        global _HINT_ROOT, _HINT_LABEL, _HINT_ACCENT, _HINT_THEME

        _HINT_THEME = theme if theme in _HINT_STYLES else "light"
        bg, fg, accent_color = _hint_style(HINT_WAITING_TEXT, _HINT_THEME)

        # 挂在唯一的 Tk 根窗口下，不在调用线程里新建 Tcl 解释器
        root = tkinter.Toplevel(_tk_root)
        root.overrideredirect(True)
        root.attributes('-topmost', True)
        root.attributes('-alpha', 0.85)
        root.configure(bg=bg)

        root.update_idletasks()
        screen_width = root.winfo_screenwidth()

        accent = tkinter.Frame(root, bg=accent_color, width=4)
        accent.pack(side="left", fill="y", padx=(8, 0), pady=8)

        label = tkinter.Label(
            root,
            text=HINT_WAITING_TEXT,
            font=("Microsoft YaHei", 11, "bold"),
            bg=bg,
            fg=fg,
            width=16,
            anchor="center",
            padx=8,
            pady=9,
        )
        label.pack(side="left", padx=(8, 10))
        root.update_idletasks()

        # 固定窗口宽度，不让文本变化导致窗口伸缩
        win_w = root.winfo_reqwidth()

        # 赋值到全局，供 set_hint_message() 使用
        _HINT_ROOT = root
        _HINT_LABEL = label
        _HINT_ACCENT = accent

        # 拖动功能：强调条与文字区域都可以拖动
        drag_data = {"x": 0, "y": 0}

        def on_mouse_down(event):
            drag_data["x"] = event.x_root - root.winfo_x()
            drag_data["y"] = event.y_root - root.winfo_y()

        def on_mouse_move(event):
            root.geometry(f"+{event.x_root - drag_data['x']}+{event.y_root - drag_data['y']}")

        for widget in (label, accent):
            widget.bind("<Button-1>", on_mouse_down)
            widget.bind("<B1-Motion>", on_mouse_move)

        # 放在屏幕右上角
        root.geometry(f"+{screen_width - win_w - 250}+{30}")
        # 事件循环由 Tk 线程常驻运行，这里不能也不必再开 mainloop

    run_in_tk(build, wait=True)
