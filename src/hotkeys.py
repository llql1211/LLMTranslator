"""热键字符串的解析与按键匹配（不持有按键状态）。"""

from __future__ import annotations

MODIFIERS = {"ctrl", "shift", "alt", "cmd"}


def parse_hotkey(spec: str) -> tuple[set[str], str]:
    """
    解析 '<ctrl>+<shift>+e' 格式的热键，返回 (修饰键集合, 主键)

    容忍配置中书写时多余的空白，如 '<ctrl> + <shift> + e'
    """
    parts = spec.lower().split("+")
    mods: set[str] = set()
    key_char = ""
    for part in parts:
        part = part.strip().strip("<>")
        if part in MODIFIERS:
            mods.add(part)
        else:
            key_char = part
    return mods, key_char


def matches_key(key: object, expected_char: str) -> bool:
    """
    判断按键是否匹配期望字符（通过 VK 精确匹配，不受 Ctrl/Shift 修饰键影响）

    Windows 下字母 VK 等于其大写 ASCII 码
    """
    vk = getattr(key, 'vk', None)
    if vk is None:
        return False
    return vk == ord(expected_char.upper())


def is_same_key(a: object, b: object) -> bool:
    """
    判断两个按键事件是否来自同一个物理键。

    不能用 pynput 的 ``KeyCode.__eq__``：它在双方都有 char 时只比 char，
    而 Shift+字母按下/松开时的 char 可能是 'E' / 'e'（取文本时合成释放
    Shift 也会改变键盘状态），同一物理键会被误判为不同。这里优先按 VK 比较。
    """
    if a is None or b is None:
        return a is b
    a_vk = getattr(a, 'vk', None)
    b_vk = getattr(b, 'vk', None)
    if a_vk is not None and b_vk is not None:
        return a_vk == b_vk
    return a == b
