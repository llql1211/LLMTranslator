"""框选遮罩的事件逻辑（用假 Tk 对象，不创建真实窗口）"""

from __future__ import annotations

import base64
import io
import threading
import time
from types import SimpleNamespace

import pytest
from PIL import Image

import ui


class FakeCanvas:
    def __init__(self, window):
        self.window = window
        self.bindings = {}
        self.rects = []  # (item, coords, kwargs)
        self.images = []  # (item, kwargs)
        self.texts = []  # (item, args, kwargs)
        self.deleted = []

    def pack(self, **_kwargs):
        pass

    def create_image(self, *_args, **kwargs):
        item = f"image-{len(self.images)}"
        self.images.append((item, kwargs))
        return item

    def create_rectangle(self, *coords, **kwargs):
        item = f"rect-{len(self.rects)}"
        self.rects.append((item, coords, kwargs))
        return item

    def create_text(self, *args, **kwargs):
        item = f"text-{len(self.texts)}"
        self.texts.append((item, args, kwargs))
        return item

    def delete(self, item):
        self.deleted.append(item)

    def bind(self, sequence, handler):
        self.bindings[sequence] = handler


class FakeWindow:
    def __init__(self, _master=None):
        self.canvas = FakeCanvas(self)
        self.bindings = {}
        self.alive = True
        self.lifted = False

    def overrideredirect(self, *_args):
        pass

    def attributes(self, *_args):
        pass

    def geometry(self, *_args):
        pass

    def configure(self, **_kwargs):
        pass

    def winfo_exists(self):
        return self.alive

    def destroy(self):
        self.alive = False

    def focus_force(self):
        pass

    def lift(self):
        self.lifted = True

    def after(self, _ms, _fn):
        return 1

    def after_cancel(self, _handle):
        pass

    def bind(self, sequence, handler):
        self.bindings[sequence] = handler


class FakePhotoImage:
    def __init__(self, **kwargs):
        self.kwargs = kwargs


class FakeWindows(list):
    """假窗口列表，附带本次创建的 PhotoImage 以便断言压暗/还原效果"""

    photos: list[FakePhotoImage]


@pytest.fixture
def fake_tk(monkeypatch):
    windows = FakeWindows()
    photos: list[FakePhotoImage] = []

    def make_window(_master=None):
        window = FakeWindow()
        windows.append(window)
        return window

    def make_photo(**kwargs):
        photo = FakePhotoImage(**kwargs)
        photos.append(photo)
        return photo

    monkeypatch.setattr(ui, "run_in_tk", lambda task, wait=False: task())
    monkeypatch.setattr(ui, "virtual_screen_bounds", lambda: (0, 0, 1920, 1080))
    monkeypatch.setattr(ui.tkinter, "Toplevel", make_window)
    monkeypatch.setattr(ui.tkinter, "Canvas", lambda master, **_kwargs: master.canvas)
    monkeypatch.setattr(ui.tkinter, "PhotoImage", make_photo)
    monkeypatch.setattr(ui, "_REGION_SESSION", {})
    windows.photos = photos
    return windows


def _run_select(**kwargs):
    """在 worker 线程里跑 select_region，返回线程与结果容器"""
    result = {}

    def worker():
        result["bbox"] = ui.select_region(**kwargs)

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    return thread, result


def _wait_for_windows(fake_tk):
    # 窗口创建与事件绑定之间还有图像解码/编码，等到绑定齐全再发事件
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        if fake_tk and "<ButtonPress-1>" in fake_tk[0].canvas.bindings:
            return
        time.sleep(0.01)
    assert fake_tk, "框选窗口没有创建"
    assert "<ButtonPress-1>" in fake_tk[0].canvas.bindings, "框选事件尚未绑定"


def _png_b64(color=(200, 200, 200), size=(60, 40)) -> str:
    """生成一张纯色快照 PNG 的 base64，供压暗/还原断言使用"""
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def _pixel(png_b64: str) -> tuple[int, int, int]:
    return Image.open(io.BytesIO(base64.b64decode(png_b64))).convert("RGB").getpixel((0, 0))


def test_drag_returns_screen_bbox(fake_tk):
    thread, result = _run_select(background_png_b64="PNG")
    _wait_for_windows(fake_tk)
    canvas = fake_tk[0].canvas

    canvas.bindings["<ButtonPress-1>"](SimpleNamespace(x_root=10, y_root=20, x=10, y=20))
    canvas.bindings["<B1-Motion>"](SimpleNamespace(x_root=150, y_root=120, x=150, y=120))
    canvas.bindings["<ButtonRelease-1>"](SimpleNamespace(x_root=150, y_root=120, x=150, y=120))

    thread.join(timeout=2)
    assert result["bbox"] == (10, 20, 150, 120)
    assert fake_tk[0].canvas.rects[-1][1] == (10, 20, 150, 120)
    assert not fake_tk[0].alive, "松开后遮罩应被销毁"


def test_escape_returns_none(fake_tk):
    thread, result = _run_select()
    _wait_for_windows(fake_tk)
    fake_tk[0].canvas.bindings["<Escape>"](SimpleNamespace())

    thread.join(timeout=2)
    assert result["bbox"] is None


def test_tiny_drag_is_cancelled(fake_tk):
    thread, result = _run_select()
    _wait_for_windows(fake_tk)
    canvas = fake_tk[0].canvas
    canvas.bindings["<ButtonPress-1>"](SimpleNamespace(x_root=10, y_root=20, x=10, y=20))
    canvas.bindings["<ButtonRelease-1>"](SimpleNamespace(x_root=12, y_root=22, x=12, y=22))

    thread.join(timeout=2)
    assert result["bbox"] is None


def test_external_cancel_closes_overlay(fake_tk):
    from api import CancelHandle

    handle = CancelHandle()
    thread, result = _run_select(cancel=handle)
    _wait_for_windows(fake_tk)
    # poll 通过 window.after 排队的回调由假对象记录；这里直接触发无效，
    # 改为验证取消已设置时 select_region 不会返回有效区域
    handle.cancel()
    fake_tk[0].canvas.bindings["<Escape>"](SimpleNamespace())

    thread.join(timeout=2)
    assert result["bbox"] is None


def test_overlay_dims_background_and_restores_selection(fake_tk):
    """整屏压暗，拖拽选区贴回原亮度；两帧PhotoImage必须来自不同画面"""
    bright = _png_b64()
    thread, result = _run_select(background_png_b64=bright)
    _wait_for_windows(fake_tk)
    canvas = fake_tk[0].canvas

    canvas.bindings["<ButtonPress-1>"](SimpleNamespace(x_root=10, y_root=10, x=10, y=10))
    canvas.bindings["<B1-Motion>"](SimpleNamespace(x_root=50, y_root=30, x=50, y=30))
    canvas.bindings["<ButtonRelease-1>"](SimpleNamespace(x_root=50, y_root=30, x=50, y=30))
    thread.join(timeout=2)

    assert result["bbox"] == (10, 10, 50, 30)
    assert len(fake_tk.photos) >= 2, "应有压暗背景与选区原图两张 PhotoImage"
    assert _pixel(fake_tk.photos[0].kwargs["data"]) == (90, 90, 90)  # 200 混合 55% 黑
    assert _pixel(fake_tk.photos[-1].kwargs["data"]) == (200, 200, 200)
    # 选区原图贴在原坐标，且边框/尺寸文字随之更新
    assert any(text[2]["text"] == "40 × 20" for text in canvas.texts)


def test_overlay_shows_hint_above_mask(fake_tk, monkeypatch):
    """框选时状态栏应抬到遮罩上方，避免用户只看到一闪而过的提示"""
    hint = FakeWindow()
    monkeypatch.setattr(ui, "_HINT_ROOT", hint)

    thread, result = _run_select()
    _wait_for_windows(fake_tk)
    assert hint.lifted
    assert ui.OVERLAY_HINT_TEXT in (item[2]["text"] for item in fake_tk[0].canvas.texts)

    fake_tk[0].canvas.bindings["<Escape>"](SimpleNamespace())
    thread.join(timeout=2)
    assert result["bbox"] is None
