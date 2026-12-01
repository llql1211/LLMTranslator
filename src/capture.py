"""屏幕快照捕获、区域裁剪与图像编码。

只做纯图像操作，不碰 Tk / 热键，可在 worker 线程直接调用。
坐标系统一使用 Windows 虚拟桌面的物理像素（允许负坐标）。
"""

from __future__ import annotations

import base64
import io

from PIL import Image, ImageGrab


def grab_virtual_screen() -> Image.Image:
    """抓取覆盖所有显示器的虚拟桌面快照。"""
    return ImageGrab.grab(all_screens=True)


def crop_screen_region(
    image: Image.Image,
    bbox: tuple[int, int, int, int],
    bounds: tuple[int, int, int, int],
) -> Image.Image | None:
    """
    把屏幕绝对坐标的矩形转成快照内的裁剪结果。

    bbox / bounds 均为 (left, top, right, bottom)；越界部分夹到快照范围内。
    矩形无效时返回 None。
    """
    screen_left, screen_top, screen_right, screen_bottom = bounds
    x1 = max(bbox[0], screen_left) - screen_left
    y1 = max(bbox[1], screen_top) - screen_top
    x2 = min(bbox[2], screen_right) - screen_left
    y2 = min(bbox[3], screen_bottom) - screen_top
    if x2 <= x1 or y2 <= y1:
        return None
    return image.crop((x1, y1, x2, y2))


def encode_image(image: Image.Image, max_side: int, quality: int) -> str:
    """
    缩放并编码为 base64 JPEG（不含 data: 前缀，由请求层按格式添加）。

    不用落盘，图片只在内存中流转。
    """
    result = image if image.mode == "RGB" else image.convert("RGB")
    if max_side > 0:
        result = result.copy()
        result.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    result.save(buffer, format="JPEG", quality=quality, optimize=True)
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def encode_png_base64(image: Image.Image) -> str:
    """把快照编码为 base64 PNG，供 Tk 遮罩作为背景显示（无损，所见即所得）。"""
    result = image if image.mode in ("RGB", "RGBA") else image.convert("RGBA")
    buffer = io.BytesIO()
    result.save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode("ascii")
