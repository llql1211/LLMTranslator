"""弹窗定位：四角选位、边界夹取与屏幕范围探测。"""

from __future__ import annotations

from types import SimpleNamespace

import ui

SCREEN = (0, 0, 1920, 1080)
SIZE = (200, 100)
GAP = (20, 20)


# ===== 纯函数：四角选位 =====


def test_default_places_down_right_with_gap():
    assert ui.compute_tooltip_position((100, 100), SIZE, SCREEN, GAP) == (120, 120)


def test_flips_left_near_right_edge():
    assert ui.compute_tooltip_position((1850, 100), SIZE, SCREEN, GAP) == (1630, 120)


def test_flips_up_near_bottom_edge():
    assert ui.compute_tooltip_position((100, 1000), SIZE, SCREEN, GAP) == (120, 880)


def test_flips_up_and_left_near_bottom_right_corner():
    assert ui.compute_tooltip_position((1850, 1000), SIZE, SCREEN, GAP) == (1630, 880)


def test_honors_custom_preference_order():
    assert ui.compute_tooltip_position((500, 100), SIZE, SCREEN, GAP, ("LB", "RB")) == (280, 120)


def test_ignores_unknown_preference():
    assert ui.compute_tooltip_position((100, 100), SIZE, SCREEN, GAP, ("XX", "RB")) == (120, 120)


def test_gap_can_be_zero():
    assert ui.compute_tooltip_position((100, 100), SIZE, SCREEN, (0, 0)) == (100, 100)


def test_supports_negative_monitor_origin():
    """左侧扩展屏范围 -1920..0，右下放不下时翻到左下，坐标保持为负"""
    bounds = (-1920, 0, 0, 1080)
    assert ui.compute_tooltip_position((-50, 100), SIZE, bounds, GAP) == (-270, 120)


# ===== 纯函数：夹取兜底 =====


def test_clamps_when_window_larger_than_screen():
    assert ui.compute_tooltip_position((100, 100), (3000, 2000), SCREEN, GAP) == (0, 0)


def test_clamp_keeps_other_axis_inside_screen():
    bounds = (0, 0, 300, 200)
    assert ui.compute_tooltip_position((150, 100), (250, 150), bounds, (0, 0)) == (50, 50)


def test_clamp_handles_inverted_bounds():
    assert ui.compute_tooltip_position((100, 100), SIZE, (0, 0, 0, 0), GAP) == (0, 0)


# ===== 辅助函数 =====


def test_virtual_screen_bounds_falls_back_to_pyautogui(monkeypatch):
    monkeypatch.setattr(ui, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(
        ui, "pyautogui", SimpleNamespace(size=lambda: SimpleNamespace(width=1366, height=768))
    )
    assert ui.virtual_screen_bounds() == (0, 0, 1366, 768)


def test_tooltip_position_combines_helpers(app, monkeypatch):
    monkeypatch.setattr(ui, "pyautogui", SimpleNamespace(position=lambda: (1850, 1000)))
    monkeypatch.setattr(ui, "tooltip_pixel_size", lambda w, h, s: SIZE)
    monkeypatch.setattr(ui, "virtual_screen_bounds", lambda: SCREEN)

    assert ui.tooltip_position(36, 12, app._ui_settings()) == (1630, 880)
