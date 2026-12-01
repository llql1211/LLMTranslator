"""右上角状态栏各状态的配色区分"""

from __future__ import annotations

import ui


def test_selecting_state_is_visually_distinct_from_waiting():
    waiting = ui._hint_style(ui.HINT_WAITING_TEXT, "light")
    selecting = ui._hint_style(ui.HINT_OCR_SELECTING_TEXT, "light")

    assert selecting == ui._HINT_STYLES["light"]["selecting"]
    assert selecting[2] != waiting[2]  # 强调条颜色不同
    assert selecting != ui._hint_style(ui.HINT_BUSY_TEXT, "light")


def test_selecting_state_in_dark_theme():
    selecting = ui._hint_style(ui.HINT_OCR_SELECTING_TEXT, "dark")

    assert selecting == ui._HINT_STYLES["dark"]["selecting"]
    assert selecting[2] != ui._hint_style(ui.HINT_WAITING_TEXT, "dark")[2]


def test_error_and_cancelled_states_keep_their_colors():
    assert ui._hint_style("OCR 失败", "light") == ui._HINT_STYLES["light"]["error"]
    assert ui._hint_style("OCR 已取消", "light") == ui._HINT_STYLES["light"]["exit"]
