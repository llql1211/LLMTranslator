"""把译文里的 LaTeX 公式转成弹窗可直接阅读的普通文本。

只替换认识的 LaTeX 命令，不认识的原样保留，避免把代码、路径或原文里的
反斜杠误当公式处理。模型偶尔会把「输出格式要求」复述进译文，这里也一并
去掉。转换是确定性的，不依赖模型是否遵守提示词。
"""

from __future__ import annotations

import re

_COMMAND_RE = re.compile(r"\\[A-Za-z]+")
_SIMPLE_RE = re.compile(r"[\w.]+", re.UNICODE)

# 长命令无需特殊排序：_COMMAND_RE 一次取完整命令名，再按整名查表
_SYMBOLS = {
    r"\alpha": "α", r"\beta": "β", r"\gamma": "γ", r"\delta": "δ",
    r"\epsilon": "ε", r"\varepsilon": "ε", r"\zeta": "ζ", r"\eta": "η",
    r"\theta": "θ", r"\vartheta": "ϑ", r"\iota": "ι", r"\kappa": "κ",
    r"\lambda": "λ", r"\mu": "μ", r"\nu": "ν", r"\xi": "ξ",
    r"\pi": "π", r"\varpi": "ϖ", r"\rho": "ρ", r"\varrho": "ϱ",
    r"\sigma": "σ", r"\varsigma": "ς", r"\tau": "τ", r"\upsilon": "υ",
    r"\phi": "φ", r"\varphi": "ϕ", r"\chi": "χ", r"\psi": "ψ", r"\omega": "ω",
    r"\Gamma": "Γ", r"\Delta": "Δ", r"\Theta": "Θ", r"\Lambda": "Λ",
    r"\Xi": "Ξ", r"\Pi": "Π", r"\Sigma": "Σ", r"\Upsilon": "Υ",
    r"\Phi": "Φ", r"\Psi": "Ψ", r"\Omega": "Ω",
    r"\times": "×", r"\cdot": "·", r"\pm": "±", r"\mp": "∓",
    r"\le": "≤", r"\leq": "≤", r"\ge": "≥", r"\geq": "≥",
    r"\ne": "≠", r"\neq": "≠", r"\approx": "≈", r"\simeq": "≃",
    r"\equiv": "≡", r"\propto": "∝", r"\infty": "∞",
    r"\sum": "∑", r"\prod": "∏", r"\int": "∫", r"\oint": "∮",
    r"\partial": "∂", r"\nabla": "∇",
    r"\in": "∈", r"\notin": "∉", r"\subset": "⊂", r"\supset": "⊃",
    r"\subseteq": "⊆", r"\cup": "∪", r"\cap": "∩", r"\emptyset": "∅",
    r"\forall": "∀", r"\exists": "∃", r"\neg": "¬",
    r"\Rightarrow": "⇒", r"\implies": "⇒", r"\rightarrow": "→", r"\to": "→",
    r"\Leftarrow": "⇐", r"\leftarrow": "←", r"\Leftrightarrow": "⇔", r"\iff": "⇔",
    r"\leftrightarrow": "↔", r"\uparrow": "↑", r"\downarrow": "↓",
    r"\ldots": "…", r"\dots": "…", r"\cdots": "···", r"\vdots": "⋮",
    r"\angle": "∠", r"\perp": "⊥", r"\parallel": "∥", r"\degree": "°",
    # OCR 常把微分d写成 \d
    r"\d": "d",
}

# 纯排版命令，去掉后内容不变
_REMOVE = frozenset({
    r"\left", r"\right", r"\!", r"\,", r"\;", r"\:", r"\quad", r"\qquad",
    r"\displaystyle", r"\limits", r"\big", r"\Big", r"\bigg", r"\Bigg",
    r"\square", r"\Box", r"\blacksquare", r"\blacktriangle",
})

# 带一个参数、只需保留参数内容的命令
_UNWRAP = frozenset({
    r"\text", r"\textrm", r"\mathrm", r"\mathbf", r"\mathit", r"\operatorname",
    r"\bar", r"\hat", r"\vec", r"\overline", r"\widetilde",
})

# 模型复述输出格式要求时的典型开头；命中即截掉该段及其后内容
_ECHO_MARKERS = (
    "补充说明：数学", "补充说明:数学", "补充要求：数学", "补充要求:数学",
    "数学公式和符号应", "数学公式和符号请",
    "请勿使用 LaTeX 命令", "不要输出 LaTeX 命令",
    "Additional note: mathematical", "Output format: mathematical",
)


def _group(text: str, start: int) -> tuple[str, int] | None:
    """解析从 start 开始的 { ... }，返回 (内容, 结束位置+1)。"""
    if start >= len(text) or text[start] != "{":
        return None
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return text[start + 1:i], i + 1
    return None


def _simple(value: str) -> str:
    """简单参数直接拼接，含运算符的复杂参数加括号。"""
    if value.startswith("√") or _SIMPLE_RE.fullmatch(value):
        return value
    return f"({value})"


def _convert(text: str) -> str:
    """递归替换 LaTeX 命令，保留未知命令。"""
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]

        if ch == "\\":
            # \( \) \[ \] 是数学环境定界符，直接丢掉
            if i + 1 < n and text[i + 1] in "\\[]()":
                i += 2
                continue
            match = _COMMAND_RE.match(text, i)
            if match:
                cmd = match.group(0)
                i = match.end()
                if cmd in _REMOVE:
                    # \left. / \right. 里的点是占位符，不能留下
                    if cmd in (r"\left", r"\right") and i < n and text[i] == ".":
                        i += 1
                    continue
                if cmd in (r"\frac", r"\dfrac", r"\tfrac", r"\cfrac"):
                    a = _group(text, i)
                    b = _group(text, a[1]) if a else None
                    if a and b:
                        out.append(f"{_simple(_convert(a[0]))}/{_simple(_convert(b[0]))}")
                        i = b[1]
                    else:
                        out.append("/")
                    continue
                if cmd == r"\sqrt":
                    group = _group(text, i)
                    if group:
                        out.append("√" + _simple(_convert(group[0])))
                        i = group[1]
                    else:
                        out.append("√")
                    continue
                if cmd in _UNWRAP:
                    group = _group(text, i)
                    if group:
                        out.append(_convert(group[0]))
                        i = group[1]
                    continue
                out.append(_SYMBOLS.get(cmd, cmd))
                continue
            # OCR 拆行会留下「反斜杠 + 空白」或行尾反斜杠，吞掉即可
            if i + 1 < n and text[i + 1].isspace():
                j = i + 1
                while j < n and text[j].isspace():
                    j += 1
                # 若拆开的是 \omega 这类命令，把后面的单词补成符号
                word = re.match(r"[A-Za-z]+", text[j:])
                if word:
                    symbol = _SYMBOLS.get("\\" + word.group(0))
                    if symbol:
                        out.append(symbol)
                        j += word.end()
                i = j
                continue
            out.append(text[i + 1] if i + 1 < n else "\\")
            i += 2
            continue

        if ch in "^_" and i + 1 < n:
            if text[i + 1] == "{":
                group = _group(text, i + 1)
                if group:
                    out.append(ch + _simple(_convert(group[0])))
                    i = group[1]
                    continue
            out.append(ch + _convert(text[i + 1]))
            i += 2
            continue

        out.append(ch)
        i += 1
    return "".join(out)


def _prepare(text: str) -> str:
    """去掉 $ / $$ 定界符；公式内部被 OCR 折断的行拼回一行。"""
    out: list[str] = []
    display = False
    inline = False
    i = 0
    n = len(text)
    while i < n:
        if text.startswith("$$", i):
            display = not display
            i += 2
            continue
        if text[i] == "$" and not display and (i == 0 or text[i - 1] != "\\"):
            # 金额里的 $（后面紧跟数字）不当定界符
            if not text[i + 1:i + 2].isdigit():
                inline = not inline
                i += 1
                continue
        if text[i] == "\n" and (display or inline):
            out.append(" ")
            i += 1
            continue
        out.append(text[i])
        i += 1
    return "".join(out)


def _strip_echo(text: str) -> str:
    """模型把格式要求复述进译文时，从复述处截断。"""
    positions = [text.find(marker) for marker in _ECHO_MARKERS]
    positions = [position for position in positions if position >= 0]
    if not positions:
        return text
    return text[:min(positions)].rstrip()


def symbolize(text: str) -> str:
    """把译文里的 LaTeX 转成可读文本；没有公式时原样返回。"""
    if not text:
        return text
    if "$" not in text and "\\" not in text and not any(m in text for m in _ECHO_MARKERS):
        return text
    text = _strip_echo(text)
    if not text:
        return ""
    text = _convert(_prepare(text))
    text = re.sub(r"[ \t]{2,}", " ", text)
    return text.strip()


def is_in_math(text: str) -> bool:
    """扫描定界符，判断结尾是否仍处于未闭合的 $...$ / $$...$$ 里。"""
    display = False
    inline = False
    i = 0
    n = len(text)
    while i < n:
        if text.startswith("$$", i):
            display = not display
            i += 2
            continue
        if text[i] == "$" and not display and (i == 0 or text[i - 1] != "\\"):
            if not text[i + 1:i + 2].isdigit():
                inline = not inline
            i += 1
            continue
        i += 1
    return display or inline


def is_pending(text: str) -> bool:
    """流式缓冲用：数学环境未闭合，或行尾是还没收全的 LaTeX 命令。"""
    if is_in_math(text):
        return True
    return bool(re.search(r"\\[A-Za-z]*$", text))
