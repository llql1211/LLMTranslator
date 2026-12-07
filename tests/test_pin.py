"""译文窗大头针：外侧按钮、固定窗的拖动/关闭与点击守卫。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
import tkinter as real_tkinter

import ui


class FakeCanvas:
    """记录圆形按钮的绘制、摆放与事件绑定。"""

    def __init__(self, master, **kwargs):
        self.master = master
        self.kwargs = kwargs
        self.ovals = []
        self.polygons = []
        self.lines = []
        self.packed = False
        self.bindings = {}
        self.destroyed = False

    def create_oval(self, *args, **kwargs):
        self.ovals.append((args, kwargs))

    def create_polygon(self, *args, **kwargs):
        self.polygons.append((args, kwargs))

    def create_line(self, *args, **kwargs):
        self.lines.append((args, kwargs))

    def pack(self, **_kwargs):
        self.packed = True

    def bind(self, sequence, callback):
        self.bindings[sequence] = callback

    def destroy(self):
        self.destroyed = True


class FakeWidget:
    """够用的假控件：记录 pack 参数与按钮回调。"""

    def __init__(self, master, **kwargs):
        self.master = master
        self.kwargs = kwargs
        self.packed = False
        self.pack_kwargs = None
        self.command = None
        self.bindings = {}

    def bind(self, sequence, callback):
        self.bindings[sequence] = callback

    def pack(self, **kwargs):
        self.packed = True
        self.pack_kwargs = kwargs

    def pack_forget(self):
        self.packed = False

    def config(self, **kwargs):
        if "command" in kwargs:
            self.command = kwargs["command"]


class FakeRoot:
    """假窗口：带屏幕矩形，便于验证点击命中判断。"""

    def __init__(self, x=100, y=200, w=300, h=120):
        self.x, self.y, self.w, self.h = x, y, w, h
        self.destroyed = False
        self.bindings = {}
        self.lifted = False
        self.geometry_value = None
        self.config_kwargs = {}
        self.after_calls = []
        self.cancelled = []
        self._tooltip_settings = None

    def overrideredirect(self, _value):
        pass

    def attributes(self, *_args):
        pass

    def configure(self, **kwargs):
        self.config_kwargs.update(kwargs)

    def geometry(self, value):
        self.geometry_value = value

    def winfo_exists(self):
        return not self.destroyed

    def winfo_rootx(self):
        return self.x

    def winfo_rooty(self):
        return self.y

    def winfo_width(self):
        return self.w

    def winfo_height(self):
        return self.h

    def destroy(self):
        self.destroyed = True

    def lift(self):
        self.lifted = True

    def bind(self, sequence, callback):
        self.bindings[sequence] = callback

    def after(self, ms, fn):
        self.after_calls.append((ms, fn))
        return len(self.after_calls)

    def after_cancel(self, handle):
        self.cancelled.append(handle)


class FakeTkinter:
    """假 tkinter：提供建窗与固定栏需要的控件。"""

    NONE = "none"
    FLAT = "flat"
    BOTH = "both"
    TclError = real_tkinter.TclError

    def __init__(self):
        self.toplevels = []
        self.canvas = None
        self.header = None
        self.label = None
        self.close_button = None

    def Toplevel(self, master):
        root = FakeRoot()
        self.toplevels.append(root)
        return root

    def Tk(self):
        return self.Toplevel(None)

    def Text(self, master, **kwargs):
        return FakeWidget(master, **kwargs)

    def Canvas(self, master, **kwargs):
        self.canvas = FakeCanvas(master, **kwargs)
        return self.canvas

    def Frame(self, master, **kwargs):
        self.header = FakeWidget(master, **kwargs)
        return self.header

    def Label(self, master, **kwargs):
        self.label = FakeWidget(master, **kwargs)
        return self.label

    def Button(self, master, **kwargs):
        self.close_button = FakeWidget(master, **kwargs)
        return self.close_button


SETTINGS = ui.UiSettings("#FFFFE0", "#000000", 20, 20, 1500, "Microsoft YaHei", 11)


@pytest.fixture
def pin_state(monkeypatch):
    """隔离单例槽与固定窗登记表，避免用例之间互相污染。"""
    state = {
        "_TOOLTIP_ROOT": None,
        "_TOOLTIP_TEXT": None,
        "_TOOLTIP_CLEANUP": None,
        "_TOOLTIP_GEN": 0,
        "_PINNED": [],
        "_PINNED_JUST_CLOSED": None,
        "_PIN_BUTTON_ROOT": None,
        "_HINT_ROOT": None,
    }
    for name, value in state.items():
        monkeypatch.setattr(ui, name, value)
    return state


def test_pin_button_sits_outside_tooltip_top_aligned(pin_state, monkeypatch):
    """大头针是译文窗右侧外面的独立圆形按钮，顶边与译文窗平齐"""
    fake = FakeTkinter()
    monkeypatch.setattr(ui, "tkinter", fake)

    root, _text = ui.create_tooltip_window(11, 22, 30, 8, SETTINGS, tk=fake, master=FakeRoot())

    canvas = fake.canvas
    pin_root = fake.toplevels[1]
    assert canvas is not None and canvas.packed is True
    assert len(canvas.ovals) == 1, "按钮外圈是圆形"
    assert len(canvas.polygons) == 1, "帽、颈、身连成一笔轮廓"
    assert len(canvas.lines) == 1, "针尖是一条竖线"
    assert canvas.polygons[0][1]["fill"] == "", "只画轮廓不填充"
    assert canvas.polygons[0][1]["outline"] == SETTINGS.text_color

    # 轮廓比例跟着参考图走：帽与颈同宽、下摆明显外扩、针尖落在水平中线上
    points = canvas.polygons[0][0]
    xs, ys = points[0::2], points[1::2]
    head_xs = [x for x, y in zip(xs, ys) if y == min(ys)]
    base_xs = [x for x, y in zip(xs, ys) if y == max(ys)]
    assert max(head_xs) - min(head_xs) < max(base_xs) - min(base_xs), "下摆要比顶部宽"
    assert canvas.lines[0][0][0] == (max(xs) + min(xs)) / 2 == 16, "针尖居中"
    assert "<Button-1>" in canvas.bindings
    assert ui._PIN_BUTTON_ROOT is pin_root
    assert pin_root.geometry_value == f"{ui.PIN_BUTTON_SIZE}x{ui.PIN_BUTTON_SIZE}"

    # 译文窗移动时大头针跟随：<Configure> 回调把它摆到右外侧、顶边平齐
    pin_root.after_calls[0][1]()
    expected_x = root.winfo_rootx() + root.winfo_width() + ui.PIN_BUTTON_GAP
    assert pin_root.geometry_value == f"+{expected_x}+{root.winfo_rooty()}"
    assert root.bindings["<Configure>"] is not None


def test_pin_detaches_tooltip_from_singleton(pin_state, monkeypatch):
    """点大头针后全局槽被清空，窗口变成带 × 栏的固定窗"""
    fake = FakeTkinter()
    monkeypatch.setattr(ui, "tkinter", fake)

    root, text = ui.create_tooltip_window(11, 22, 30, 8, SETTINGS, tk=fake, master=FakeRoot())
    canvas = fake.canvas
    cleanup_calls = []
    monkeypatch.setattr(ui, "_TOOLTIP_ROOT", root)
    monkeypatch.setattr(ui, "_TOOLTIP_TEXT", text)
    monkeypatch.setattr(ui, "_TOOLTIP_CLEANUP", lambda: cleanup_calls.append(1))
    monkeypatch.setattr(ui, "_TOOLTIP_GEN", 5)

    canvas.bindings["<Button-1>"](None)

    assert cleanup_calls == [1], "原来的点外部关闭监听必须停掉"
    assert ui._TOOLTIP_ROOT is None and ui._TOOLTIP_TEXT is None
    assert ui._TOOLTIP_CLEANUP is None
    assert ui._TOOLTIP_GEN == 6, "递增代次让在途的流式写入作废"
    assert ui._PINNED == [root]
    assert ui._PIN_BUTTON_ROOT is None
    assert fake.toplevels[1].destroyed is True, "固定后大头针按钮整窗消失"
    assert root.bindings["<Configure>"] == "", "不再跟随译文窗移动"

    assert fake.header.packed is True
    assert fake.label.kwargs["text"] == "译文已固定"
    assert fake.close_button.kwargs["text"] == "×"
    assert fake.close_button.command is not None
    assert text.packed is True, "文本区重新摆到固定栏下方"
    assert "<Escape>" in root.bindings


def test_pinned_window_closes_with_x_button(pin_state, monkeypatch):
    """点固定栏的 × 只关掉这一扇窗，并把它从登记表移除"""
    fake = FakeTkinter()
    monkeypatch.setattr(ui, "tkinter", fake)

    root, text = ui.create_tooltip_window(11, 22, 30, 8, SETTINGS, tk=fake, master=FakeRoot())
    monkeypatch.setattr(ui, "_TOOLTIP_ROOT", root)
    monkeypatch.setattr(ui, "_TOOLTIP_TEXT", text)
    ui._on_pin_clicked(root)

    fake.close_button.command()

    assert root.destroyed is True
    assert ui._PINNED == []


def test_closing_tooltip_also_destroys_pin_button(pin_state, monkeypatch):
    """普通关闭译文窗时外侧按钮一起消失，不会孤零零留在桌面上"""
    fake = FakeTkinter()
    monkeypatch.setattr(ui, "tkinter", fake)

    root, text = ui.create_tooltip_window(11, 22, 30, 8, SETTINGS, tk=fake, master=FakeRoot())
    pin_root = ui._PIN_BUTTON_ROOT
    monkeypatch.setattr(ui, "_TOOLTIP_ROOT", root)
    monkeypatch.setattr(ui, "_TOOLTIP_TEXT", text)
    monkeypatch.setattr(ui, "_TOOLTIP_CLEANUP", None)
    monkeypatch.setattr(ui, "run_in_tk", lambda task, wait=False: task())
    monkeypatch.setattr(ui, "tooltip_position", lambda *_args: (11, 22))

    ui.show_tooltip("译文", 30, 8, "timed", SETTINGS, preserve_size=True)
    root.bindings["<Escape>"](None)

    assert root.destroyed is True
    assert pin_root.destroyed is True
    assert ui._PIN_BUTTON_ROOT is None


def test_pinned_window_drags_after_threshold(pin_state, monkeypatch):
    """按下后位移超过阈值才拖动：点标题不误挪，真正拖动立即跟随光标"""
    fake = FakeTkinter()
    monkeypatch.setattr(ui, "tkinter", fake)

    root, text = ui.create_tooltip_window(11, 22, 30, 8, SETTINGS, tk=fake, master=FakeRoot())
    monkeypatch.setattr(ui, "_TOOLTIP_ROOT", root)
    monkeypatch.setattr(ui, "_TOOLTIP_TEXT", text)
    ui._on_pin_clicked(root)

    on_press = fake.header.bindings["<ButtonPress-1>"]
    on_move = fake.header.bindings["<B1-Motion>"]
    on_release = fake.header.bindings["<ButtonRelease-1>"]

    # 固定窗在 (100, 200)，按下点 (110, 210) → 拖拽偏移 (10, 10)
    on_press(SimpleNamespace(x_root=110, y_root=210))
    on_move(SimpleNamespace(x_root=112, y_root=212))  # 手抖 2px，未过阈值
    assert root.geometry_value == "+11+22", "轻微抖动不该挪窗口"

    on_move(SimpleNamespace(x_root=160, y_root=250))  # 越过阈值后立刻跟随
    assert root.geometry_value == "+150+240"

    on_release()
    on_move(SimpleNamespace(x_root=200, y_root=300))  # 松手后事件不再生效
    assert root.geometry_value == "+150+240", "松手后不该继续拖动"


def test_recently_closed_pinned_still_blocks_click(pin_state, monkeypatch):
    """关掉固定窗的 × 点击不会转头把当前译文窗也关掉"""
    root = FakeRoot(x=100, y=200, w=300, h=120)
    pin_state["_PINNED"].append(root)

    ui._close_pinned(root)

    assert ui._PINNED == []
    assert ui.is_point_in_pinned(150, 250) is True, "刚关闭时仍保留命中区"

    monkeypatch.setattr(ui, "CLOSE_CLICK_GRACE_S", -1)
    assert ui.is_point_in_pinned(150, 250) is False, "超过宽限期后不再拦截"


def test_point_in_pinned_window(pin_state):
    """固定窗的矩形只覆盖它自己，外面的点不算命中"""
    root = FakeRoot(x=100, y=200, w=300, h=120)
    pin_state["_PINNED"].append(root)

    assert ui.is_point_in_pinned(150, 250) is True
    assert ui.is_point_in_pinned(500, 250) is False
    assert ui.is_point_in_pinned(150, 500) is False


def test_clicking_pinned_window_does_not_close_current_tooltip(pin_state, monkeypatch):
    """点固定窗不算点当前译文窗外部，否则固定反而会误关新译文"""
    listeners = []

    class FakeListener:
        def __init__(self, on_click=None, **_kwargs):
            self.on_click = on_click
            self.running = False
            listeners.append(self)

        def start(self):
            self.running = True

        def stop(self):
            self.running = False

    class FakeMouse:
        Listener = FakeListener

    monkeypatch.setattr(ui, "mouse", FakeMouse)
    monkeypatch.setattr(ui, "run_in_tk", lambda task, wait=False: task())
    monkeypatch.setattr(ui, "CLOSE_CLICK_GRACE_S", -1)

    pinned = FakeRoot(x=100, y=200, w=300, h=120)
    pin_state["_PINNED"].append(pinned)
    pin_button = FakeRoot(x=500, y=100, w=32, h=32)
    monkeypatch.setattr(ui, "_PIN_BUTTON_ROOT", pin_button)

    current = FakeRoot(x=800, y=200, w=300, h=120)
    closed = []
    cleanup = ui.attach_close_handlers(current, lambda: closed.append(1), "persistent", SETTINGS)

    on_click = listeners[0].on_click
    on_click(150, 250, None, True)  # 点在固定窗里
    assert closed == []
    on_click(510, 110, None, True)  # 点在大头针按钮上
    assert closed == []

    on_click(500, 500, None, True)  # 点在两扇窗外面
    assert closed == [1]

    cleanup()
    assert listeners[0].running is False
