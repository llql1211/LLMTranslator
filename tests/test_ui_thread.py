"""Tk 线程模型回归测试：防止 Tcl_AsyncDelete 跨线程崩溃再次出现。"""

from __future__ import annotations

import queue
import threading

import pytest

import ui


class FakeRoot:
    """够用的假 Tk 根窗口：记录创建线程，并用一个假事件循环执行 after 回调。"""

    def __init__(self):
        self.creator = threading.current_thread()
        self.jobs: queue.Queue = queue.Queue()
        self.stop = threading.Event()
        self.toplevels = []
        self.config = {}
        self.geometry_value = None

    # 根窗口相关
    def withdraw(self):
        pass

    def after(self, _ms, fn):
        self.jobs.put(fn)

    def mainloop(self):
        while not self.stop.is_set():
            try:
                fn = self.jobs.get(timeout=0.01)
            except queue.Empty:
                continue
            fn()

    def quit(self):
        self.stop.set()

    # 建窗用得到的方法
    def winfo_exists(self):
        return True

    def overrideredirect(self, _value):
        pass

    def attributes(self, *_args):
        pass

    def configure(self, **kwargs):
        self.config.update(kwargs)

    def geometry(self, value):
        self.geometry_value = value


class FakeWidget:
    def __init__(self, _master, **kwargs):
        self.kwargs = kwargs

    def pack(self, **_kwargs):
        pass


class FakeTkinter:
    """假 tkinter：统计 Tk() 调用次数，并记录 Toplevel 的创建线程。"""

    NONE = "none"
    FLAT = "flat"
    BOTH = "both"

    def __init__(self):
        self.root = None
        self.tk_count = 0

    def Tk(self):
        self.tk_count += 1
        self.root = FakeRoot()
        return self.root

    def Toplevel(self, master):
        child = FakeRoot()
        master.toplevels.append(threading.current_thread())
        return child

    def Text(self, master, **kwargs):
        return FakeWidget(master, **kwargs)


@pytest.fixture
def tk_runtime(monkeypatch):
    """替换成假 Tk 运行时，并隔离模块级的全局状态。"""
    fake = FakeTkinter()
    fresh_state = {
        "_tk_root": None,
        "_tk_error": None,
        "_tk_ready": threading.Event(),
        "_tk_tasks": queue.Queue(),
        "_tk_start_lock": threading.Lock(),
    }
    for name, value in fresh_state.items():
        monkeypatch.setattr(ui, name, value)
    monkeypatch.setattr(ui, "tkinter", fake)
    yield fake
    if fake.root is not None:
        fake.root.quit()


def test_all_tk_work_runs_in_one_dedicated_thread(tk_runtime):
    """多个线程同时投递任务，Tk 操作始终在同一个 Tk 线程里执行"""
    returned: list[threading.Thread] = []

    def task():
        ui.tkinter.Toplevel(ui._tk_root)
        return threading.current_thread()

    callers = [
        threading.Thread(target=lambda: returned.append(ui.run_in_tk(task, wait=True)))
        for _ in range(6)
    ]
    for caller in callers:
        caller.start()
    for caller in callers:
        caller.join(timeout=5)

    assert not any(caller.is_alive() for caller in callers)
    tk_thread = tk_runtime.root.creator
    assert all(t is not tk_thread for t in callers)  # 调用方确实是不同的线程
    assert set(returned) == {tk_thread}
    assert set(tk_runtime.root.toplevels) == {tk_thread}


def test_only_one_tk_root_is_created(tk_runtime):
    """无论投递多少次任务，Tcl 解释器只创建一次"""
    for _ in range(5):
        ui.run_in_tk(lambda: None, wait=True)

    assert tk_runtime.tk_count == 1


def test_set_hint_message_updates_in_tk_thread(tk_runtime, monkeypatch):
    """提示框更新不会在调用线程里直接碰 Tk 对象"""
    seen = []
    monkeypatch.setattr(ui, "_HINT_ROOT", FakeRoot())
    monkeypatch.setattr(
        ui, "_apply_hint_message", lambda msg: seen.append((msg, threading.current_thread()))
    )

    ui.set_hint_message("翻译中...")
    # 队列是 FIFO，等一个后续任务完成即说明前一条已执行
    ui.run_in_tk(lambda: None, wait=True)

    assert seen == [("翻译中...", tk_runtime.root.creator)]


def test_hint_message_holds_then_resets(tk_runtime, monkeypatch):
    """带 hold_ms 的状态更新到点后复位到指定文案"""
    seen = []
    monkeypatch.setattr(ui, "_HINT_ROOT", FakeRoot())
    monkeypatch.setattr(ui, "_apply_hint_message", lambda msg: seen.append(msg))
    monkeypatch.setattr(ui, "_HINT_TOKEN", 0)
    monkeypatch.setattr(ui, "_HINT_RESET_AFTER", None)
    ui.run_in_tk(lambda: None, wait=True)

    # 只截获定时复位回调，Tk 事件循环自己的 after 仍走原实现
    root = ui._tk_root
    original_after = root.after
    captured = []

    def record_after(ms, fn):
        if ms == 3000:
            captured.append(fn)
            return len(captured)
        return original_after(ms, fn)

    monkeypatch.setattr(root, "after", record_after)

    ui.set_hint_message("翻译失败：连接失败", hold_ms=3000, reset_to="等待快捷键...")
    ui.run_in_tk(lambda: None, wait=True)
    assert seen == ["翻译失败：连接失败"]

    captured[0]()
    assert seen == ["翻译失败：连接失败", "等待快捷键..."]


def test_new_hint_interrupts_pending_reset(tk_runtime, monkeypatch):
    """下一次热键立刻打断错误保持，过期的定时器不能再把状态改回等待"""
    seen = []
    monkeypatch.setattr(ui, "_HINT_ROOT", FakeRoot())
    monkeypatch.setattr(ui, "_apply_hint_message", lambda msg: seen.append(msg))
    monkeypatch.setattr(ui, "_HINT_TOKEN", 0)
    monkeypatch.setattr(ui, "_HINT_RESET_AFTER", None)
    ui.run_in_tk(lambda: None, wait=True)

    root = ui._tk_root
    original_after = root.after
    captured = []

    def record_after(ms, fn):
        if ms == 3000:
            captured.append(fn)
            return len(captured)
        return original_after(ms, fn)

    monkeypatch.setattr(root, "after", record_after)

    ui.set_hint_message("翻译失败：连接失败", hold_ms=3000, reset_to="等待快捷键...")
    ui.set_hint_message("翻译中...")
    ui.run_in_tk(lambda: None, wait=True)

    # 旧定时器即便被执行，代次也已过期
    captured[0]()
    assert seen == ["翻译失败：连接失败", "翻译中..."]


def test_create_tooltip_window_uses_toplevel_when_master_given():
    """真实运行时弹窗挂在共享根窗口下，而不是各建一个 Tk 解释器"""
    fake = FakeTkinter()
    master = FakeRoot()
    settings = ui.UiSettings(
        background_color="#FFFFE0",
        text_color="#000000",
        offset_x=20,
        offset_y=20,
        duration_ms=1500,
        font_family="Microsoft YaHei",
        font_size=11,
    )

    ui.create_tooltip_window(11, 22, 30, 8, settings, tk=fake, master=master)

    # 一个译文窗 + 一个外侧大头针按钮，两个 Toplevel 都在 Tk 线程里创建
    assert master.toplevels == [threading.current_thread(), threading.current_thread()]
    assert fake.tk_count == 0
