"""弹窗的建窗参数、颜色配置与高度估算"""

from __future__ import annotations

import pytest

import ui


class FakeText:
    """只记录 height 设置的假 Text 控件"""

    def __init__(self):
        self.height = None

    def config(self, **kwargs):
        self.height = kwargs.get("height")


class FakeMeasuredText(FakeText):
    """能返回真实折行数的假 Text 控件，用于验证按实际行数伸展"""

    def __init__(self, display_lines):
        super().__init__()
        self.display_lines = display_lines

    def winfo_width(self):
        return 300

    def update_idletasks(self):
        pass

    def count(self, _start, _end, _option):
        return (self.display_lines,)


class FakeStreamText(FakeMeasuredText):
    """模拟流式刷新用到的 Text：文本缓冲、视口位置与增删改记录"""

    def __init__(self, display_lines=1, at_bottom=True):
        super().__init__(display_lines)
        self.value = ""
        self.deleted_at = []
        self.inserted = []
        self.at_bottom = at_bottom
        self.saw_end = False

    def yview(self):
        return (0.0, 1.0) if self.at_bottom else (0.2, 0.8)

    def see(self, _index):
        self.saw_end = True

    def delete(self, start, _end):
        # refresh_stream_text 只会用 "1.0 + N chars" 定位
        n = int(start.split("+")[1].replace("chars", "").strip())
        self.deleted_at.append(n)
        self.value = self.value[:n]

    def insert(self, _index, text):
        self.inserted.append(text)
        self.value += text


class FakeRoot:
    """假 Tk 根窗口"""

    def __init__(self):
        self.config_kwargs = {}
        self.geometry_str = None

    def overrideredirect(self, _value):
        pass

    def attributes(self, *_args):
        pass

    def configure(self, **kwargs):
        self.config_kwargs.update(kwargs)

    def geometry(self, value):
        self.geometry_str = value


class FakeWidget:
    """假 Text 控件，只记录建窗时传入的参数"""

    def __init__(self, _master, **kwargs):
        self.kwargs = kwargs

    def pack(self, **_kwargs):
        pass


class FakeTkinter:
    """只够 _create_tooltip_window 用的假 tkinter，避免测试真的弹出窗口"""

    WORD = "word"
    CHAR = "char"
    NONE = "none"
    FLAT = "flat"
    BOTH = "both"

    def __init__(self):
        self.root = None
        self.text = None

    def Tk(self):
        # 建窗会再建一个外侧按钮窗；fake.root 仍指向先创建的译文窗
        root = FakeRoot()
        if self.root is None:
            self.root = root
        return root

    def Text(self, master, **kwargs):
        self.text = FakeWidget(master, **kwargs)
        return self.text


def create_window(app, monkeypatch, x=11, y=22, w=30, h=8) -> FakeTkinter:
    """用假 tkinter 调一次 _create_tooltip_window，返回建窗过程中记录下的参数"""
    fake = FakeTkinter()
    monkeypatch.setattr(app, "tkinter", fake)
    app._create_tooltip_window(x, y, w, h)
    return fake


# ===== 建窗参数 =====


def test_window_uses_configured_background_color(make_app, build_config, monkeypatch):
    app = make_app(build_config(tooltip_background_color="#112233"))

    fake = create_window(app, monkeypatch)

    assert fake.text.kwargs["bg"] == "#112233"


def test_window_uses_configured_text_color(make_app, build_config, monkeypatch):
    app = make_app(build_config(tooltip_text_color="#AABBCC"))

    fake = create_window(app, monkeypatch)

    assert fake.text.kwargs["fg"] == "#AABBCC"


def test_window_cursor_follows_text_color(make_app, build_config, monkeypatch):
    """文本光标跟随文字颜色，深色背景下才不会留下一道刺眼的黑竖线"""
    app = make_app(
        build_config(tooltip_background_color="#323232", tooltip_text_color="#FFFFFF")
    )

    fake = create_window(app, monkeypatch)

    assert fake.text.kwargs["insertbackground"] == "#FFFFFF"


def test_root_background_matches_tooltip(app, monkeypatch):
    """窗口自身的底色也要设置，否则四角会露出系统默认灰"""
    fake = create_window(app, monkeypatch)

    assert fake.root.config_kwargs["bg"] == app.BACKGROUND_COLOR


def test_window_size_comes_from_arguments(app, monkeypatch):
    fake = create_window(app, monkeypatch, w=30, h=8)

    assert fake.text.kwargs["width"] == 30
    assert fake.text.kwargs["height"] == 8


def test_window_disables_tk_wrapping(app, monkeypatch):
    """折行交给 TooltipFolder，Tk 自带折行会回流或拆英文单词"""
    fake = create_window(app, monkeypatch)

    assert fake.text.kwargs["wrap"] == "none"


def test_window_is_positioned_at_given_coordinates(app, monkeypatch):
    """定位由 tooltip_position 算好，建窗函数只负责按给定坐标摆放"""
    fake = create_window(app, monkeypatch, x=11, y=22)

    assert fake.root.geometry_str == "+11+22"


# ===== estimate_display_lines =====


def test_empty_text_still_needs_one_line(app):
    assert app.estimate_display_lines("", 30) == 1


def test_short_text_needs_one_line(app):
    assert app.estimate_display_lines("你好", 30) == 1


def test_latin_text_wraps_by_width(app):
    """拉丁字符按一倍宽度计"""
    assert app.estimate_display_lines("a" * 30, 30) == 1
    assert app.estimate_display_lines("a" * 31, 30) == 2
    assert app.estimate_display_lines("a" * 60, 30) == 2


def test_cjk_text_counts_double_width(app):
    """中日韩字符约占两倍字符宽度"""
    assert app.estimate_display_lines("一" * 15, 30) == 1
    assert app.estimate_display_lines("一" * 16, 30) == 2
    assert app.estimate_display_lines("一" * 30, 30) == 2


def test_mixed_width_text(app):
    """中英混排时按各自宽度累加"""
    assert app.estimate_display_lines("你a" * 5, 30) == 1


def test_newlines_start_new_lines(app):
    assert app.estimate_display_lines("a\nb\nc", 30) == 3


def test_blank_lines_still_occupy_a_line(app):
    assert app.estimate_display_lines("a\n\nb", 30) == 3


def test_lines_are_measured_independently(app):
    """每行单独计算，上一行的剩余宽度不借给下一行"""
    assert app.estimate_display_lines("a" * 20 + "\n" + "a" * 20, 30) == 2


def test_estimate_grows_with_content(app):
    """估算值必须随内容单调增长，否则弹窗高度不会跟着长"""
    texts = ["", "短句", "一" * 60, "一" * 200, "一" * 600]
    lines = [app.estimate_display_lines(t, 30) for t in texts]

    assert lines == sorted(lines)
    assert lines[-1] > lines[0]


# ===== _fit_tooltip_height =====


def test_fit_height_grows_with_content(app):
    area = FakeText()

    app._fit_tooltip_height(area, "a" * 60, 30, 8)

    assert area.height == 2


def test_fit_height_is_capped(app):
    """超过上限即封顶，之后靠内部滚动查看"""
    area = FakeText()

    app._fit_tooltip_height(area, "a" * 300, 30, 8)

    assert area.height == 8


def test_fit_height_never_below_one(app):
    """空内容时至少占一行，避免窗口塌成零高度"""
    area = FakeText()

    app._fit_tooltip_height(area, "", 30, 8)

    assert area.height == 1


def test_fit_height_uses_real_display_lines(app):
    """字号与内边距会改变折行，按控件真实行数伸展才不会裁掉末行"""
    area = FakeMeasuredText(3)

    app._fit_tooltip_height(area, "全部 255 项测试通过。我先自查一下改动，再汇报结果。", 30, 8)

    assert area.height == 3


def test_fit_height_caps_real_display_lines(app):
    """真实行数也要受 max_height 封顶"""
    area = FakeMeasuredText(30)

    app._fit_tooltip_height(area, "一" * 300, 30, 8)

    assert area.height == 8


def test_fit_height_returns_display_lines(app):
    """返回真实折行数，供调用方判断内容是否超出可视区"""
    area = FakeMeasuredText(5)

    assert app._fit_tooltip_height(area, "一" * 100, 30, 8) == 5


def test_stream_refresh_appends_only_new_suffix():
    """流式刷新只追加新增部分，不整段删光重插（否则滚动位置会被重置）"""
    area = FakeStreamText()
    layout = ui.TooltipLayout(area)

    ui.refresh_stream_text(area, layout, "你好", 30, 8)
    ui.refresh_stream_text(area, layout, "你好，世界", 30, 8)

    assert area.value == "你好，世界"
    assert area.deleted_at == []
    assert area.inserted == ["你好", "，世界"]


def test_stream_refresh_only_rewrites_diverged_tail():
    """公共前缀之后的内容变化时，只重写变化的那一段"""
    area = FakeStreamText()
    layout = ui.TooltipLayout(area)

    ui.refresh_stream_text(area, layout, "hello X", 30, 8)
    ui.refresh_stream_text(area, layout, "hello world", 30, 8)

    assert area.value == "hello world"
    assert area.deleted_at == [6]  # 公共前缀 "hello " 之后被重写
    assert area.inserted == ["hello X", "world"]


def test_stream_refresh_never_scrolls_while_content_fits():
    """内容放得下时不调 see——每帧都调会因末尾隐式换行产生像素级闪烁"""
    area = FakeStreamText(display_lines=5, at_bottom=True)
    layout = ui.TooltipLayout(area)

    ui.refresh_stream_text(area, layout, "abc", 30, 8)

    assert area.saw_end is False


def test_stream_refresh_follows_only_when_overflowing_at_bottom():
    """只有内容超出上限、且用户原本停在底部时才跟随"""
    at_bottom = FakeStreamText(display_lines=12, at_bottom=True)
    scrolled_up = FakeStreamText(display_lines=12, at_bottom=False)

    ui.refresh_stream_text(at_bottom, ui.TooltipLayout(at_bottom), "abc", 30, 8)
    ui.refresh_stream_text(scrolled_up, ui.TooltipLayout(scrolled_up), "abc", 30, 8)

    assert at_bottom.saw_end is True
    assert scrolled_up.saw_end is False


# ===== TooltipFolder：自己折行 =====


def test_folder_breaks_cjk_per_char_and_freezes_committed_lines():
    """中文按字断行，已提交的行不因后续字符改变"""
    folder = ui.TooltipFolder(lambda s: len(s) * 10, 40)

    folder.feed("一二三四")
    before = folder.text
    folder.feed("五")

    assert folder.lines == ["一二三四"]
    assert folder.text == before + "\n五"


def test_folder_keeps_latin_word_whole():
    """英文单词作为整体换行，不从中间拆开"""
    folder = ui.TooltipFolder(lambda s: len(s) * 10, 60)

    folder.feed("abc defgh")

    assert folder.lines == ["abc "]
    assert folder.text == "abc \ndefgh"


def test_folder_keeps_mixed_latin_word_whole():
    """中英混排时英文单词同样不拆"""
    folder = ui.TooltipFolder(lambda s: len(s) * 10, 50)

    folder.feed("翻译viewport")

    assert folder.lines == ["翻译"]
    assert folder.text == "翻译\nviewport"


def test_folder_respects_explicit_newlines():
    """原文里的换行仍然生效"""
    folder = ui.TooltipFolder(lambda s: len(s) * 10, 100)

    folder.feed("第一段\n第二段")

    assert folder.lines == ["第一段"]
    assert folder.text == "第一段\n第二段"


def test_is_at_bottom_defaults_to_true_without_scroll_info():
    """拿不到滚动信息的测试替身按停在底部处理，保持原有自动跟随"""
    assert ui.is_at_bottom(FakeText()) is True


def test_fit_height_uses_configured_width(app):
    """宽度越大，同样的文本占的行数越少"""
    narrow, wide = FakeText(), FakeText()

    app._fit_tooltip_height(narrow, "a" * 60, 20, 8)
    app._fit_tooltip_height(wide, "a" * 60, 60, 8)

    assert narrow.height > wide.height


# ===== 外观与排版 =====


def test_window_uses_larger_font_and_subtle_border(app, monkeypatch):
    fake = create_window(app, monkeypatch)

    assert fake.text.kwargs["font"] == ("Microsoft YaHei", 11)
    assert fake.text.kwargs["highlightthickness"] == 1
    assert fake.text.kwargs["padx"] == 10


def test_window_uses_configured_font(make_app, build_config, monkeypatch):
    """字体与字号来自配置，而不是写死在代码里"""
    app = make_app(build_config(tooltip_font_family="Consolas", tooltip_font_size=16))

    assert app._ui_settings().font_family == "Consolas"
    assert app._ui_settings().font_size == 16
    fake = create_window(app, monkeypatch)
    assert fake.text.kwargs["font"] == ("Consolas", 16)


def test_window_uses_default_font_when_not_configured(make_app, build_config, missing, monkeypatch):
    """旧配置没写字体/字号时仍沿用原来的内置字体"""
    app = make_app(build_config(tooltip_font_family=missing, tooltip_font_size=missing))
    fake = create_window(app, monkeypatch)

    assert fake.text.kwargs["font"] == ("Microsoft YaHei", 11)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("  a  \r\n\r\n\r\nb  \n", "a\n\nb"),
        ("\n\nhi\n\n", "hi"),
        ("a\n\n\n\nb", "a\n\nb"),
        ("", ""),
    ],
)
def test_normalize_result_cleans_layout(raw, expected):
    assert ui.normalize_result(raw) == expected


@pytest.mark.parametrize(
    ("message", "style"),
    [
        ("等待快捷键...", "idle"),
        ("翻译中...", "busy"),
        ("未获取到文本", "error"),
        ("翻译失败", "error"),
        ("翻译中断", "error"),
        ("正在退出...", "exit"),
    ],
)
def test_hint_style_matches_status(message, style):
    assert ui._hint_style(message, "light") == ui._HINT_STYLES["light"][style]


@pytest.mark.parametrize(
    "message",
    ["等待快捷键...", "翻译中...", "未获取到文本", "翻译失败", "翻译中断", "正在退出..."],
)
def test_light_hint_always_has_white_background(message):
    """浅色模式的提示框保持白底，仅靠文字与强调条区分状态"""
    bg, _fg, _accent = ui._hint_style(message, "light")

    assert bg == "#FFFFFF"


def test_dark_hint_uses_dark_palette():
    assert ui._hint_style("翻译中...", "dark") == ui._HINT_STYLES["dark"]["busy"]
    assert ui._hint_style("等待快捷键...", "dark") == ui._HINT_STYLES["dark"]["idle"]


def test_error_tooltip_keeps_existing_window_size(monkeypatch):
    """流式失败写错误文案时复用原窗口，宽高与位置都保持不变"""

    class ErrorText:
        def __init__(self):
            self.width, self.height = 31, 5
            self.value = "半截译文"
            self.config_calls = []

        def config(self, **kwargs):
            self.config_calls.append(kwargs)
            if "width" in kwargs:
                self.width = kwargs["width"]
            if "height" in kwargs:
                self.height = kwargs["height"]

        def delete(self, _start, _end):
            self.value = ""

        def insert(self, _index, text):
            self.value += text

        def winfo_exists(self):
            return True

    class ErrorRoot:
        def __init__(self):
            self.geometry_calls = []
            self.after_calls = []

        def winfo_exists(self):
            return True

        def geometry(self, value):
            self.geometry_calls.append(value)

        def lift(self):
            pass

        def after(self, ms, fn):
            self.after_calls.append((ms, fn))

        def after_cancel(self, _handle):
            pass

        def bind(self, *_args):
            pass

    root, text = ErrorRoot(), ErrorText()
    monkeypatch.setattr(ui, "_TOOLTIP_ROOT", root)
    monkeypatch.setattr(ui, "_TOOLTIP_TEXT", text)
    monkeypatch.setattr(ui, "_TOOLTIP_CLEANUP", None)
    monkeypatch.setattr(ui, "_TOOLTIP_GEN", 0)
    monkeypatch.setattr(ui, "run_in_tk", lambda task, wait=False: task())
    monkeypatch.setattr(ui, "tooltip_position", lambda *_args: (10, 20))
    settings = ui.UiSettings("#FFFFE0", "#000000", 20, 20, 1500, "Microsoft YaHei", 11)

    ui.show_tooltip("翻译失败", 15, 1, "timed", settings, preserve_size=True)

    assert root.geometry_calls == []
    assert text.config_calls == []
    assert (text.width, text.height) == (31, 5)

    # 延迟写入执行后只替换文本，不触碰尺寸
    root.after_calls[0][1]()
    assert text.value == "翻译失败"


def test_click_on_hint_box_is_not_outside(monkeypatch):
    """点右上角状态栏不算点译文窗外部，避免拖状态栏时误关弹窗"""

    class HintRoot:
        def winfo_exists(self):
            return True

        def winfo_rootx(self):
            return 1500

        def winfo_rooty(self):
            return 30

        def winfo_width(self):
            return 200

        def winfo_height(self):
            return 40

    monkeypatch.setattr(ui, "_HINT_ROOT", HintRoot())

    assert ui.is_point_in_hint(1550, 50) is True
    assert ui.is_point_in_hint(100, 100) is False
