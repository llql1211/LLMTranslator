"""译文里 LaTeX 公式的本地转换"""

from __future__ import annotations

import formula


def test_greek_frac_and_sqrt():
    assert formula.symbolize(r"$$|H(j\omega)|=\frac{1}{\sqrt{2}}$$") == "|H(jω)|=1/√2"


def test_delimiters_and_subscript():
    assert formula.symbolize(r"在 $\omega_{c}=0$ 处") == "在 ω_c=0 处"


def test_plain_text_is_untouched():
    text = "普通译文，没有公式"
    assert formula.symbolize(text) is text


def test_unknown_command_is_kept():
    assert formula.symbolize(r"\unknown{x}") == r"\unknown{x}"


def test_layout_markers_are_removed():
    assert formula.symbolize(r"\Box\frac{1}{2}") == "1/2"
    assert formula.symbolize(r"\square\frac{1}{2}") == "1/2"
    assert formula.symbolize(r"\implies x") == "⇒ x"


def test_echoed_instruction_is_dropped():
    raw = "正文\n\n补充说明：数学公式和符号应使用易于阅读的普通文本形式表示。"
    assert formula.symbolize(raw) == "正文"


def test_ocr_split_command_and_line_break():
    raw = "$$ \\square\\frac{d^{n}|H(j\\omega)|}{d\\\n omega^{n}}\\bigg|_{\\omega=0}=0 $$"
    result = formula.symbolize(raw)
    assert "d^n|H(jω)|" in result
    assert "dω^n" in result
    assert "\\omega" not in result


def test_real_world_butterworth_excerpt():
    """OCR 输出的中文教材片段：公式要可读，复述的格式要求要消失"""
    raw = r"""$N^{\text{th}}$ 阶巴特沃斯滤波器的幅频响应为：

$$ |H(j\omega)|=\frac{1}{\sqrt{1+\left(\frac{\omega}{\omega_c}\right)^{2N}}} $$

当 $\omega = \omega_{c}$ 时，有 $|H(j\omega)|=\frac{1}{\sqrt{2}}$。

补充说明：数学公式和符号应使用易于阅读的普通文本形式表示。"""

    result = formula.symbolize(raw)

    assert "N^th 阶巴特沃斯滤波器" in result
    assert "1/√(" in result
    assert "(ω/ω_c)" in result
    assert "^2N" in result
    assert "1/√2" in result
    assert "补充说明" not in result
    assert "$" not in result
    assert "\\frac" not in result


def test_is_pending_waits_for_math_to_close():
    assert formula.is_pending("普通译文") is False
    assert formula.is_pending("公式为 $") is True
    assert formula.is_pending("公式为 $\\frac{1}{2}$") is False
    assert formula.is_pending("收到 \\fra") is True
