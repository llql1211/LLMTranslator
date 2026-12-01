"""快照裁剪与内存编码（纯图像逻辑，不碰 UI）"""

from __future__ import annotations

import base64
import io

from PIL import Image

import capture


BOUNDS = (-50, -30, 150, 70)


def test_crop_handles_negative_virtual_screen_origin():
    """虚拟桌面左上角可以是负数，裁剪要换算到快照内的像素坐标"""
    image = Image.new("RGB", (200, 100), "white")

    cropped = capture.crop_screen_region(image, (-20, -10, 100, 50), BOUNDS)

    assert cropped.size == (120, 60)


def test_crop_clamps_out_of_screen_region():
    image = Image.new("RGB", (200, 100), "white")

    cropped = capture.crop_screen_region(image, (-100, -100, 500, 500), BOUNDS)

    assert cropped.size == (200, 100)


def test_crop_rejects_empty_region():
    image = Image.new("RGB", (200, 100), "white")

    assert capture.crop_screen_region(image, (10, 10, 5, 5), BOUNDS) is None
    assert capture.crop_screen_region(image, (200, 200, 300, 300), BOUNDS) is None


def test_encode_image_produces_scaled_jpeg():
    image = Image.new("RGB", (4000, 2000), "red")

    encoded = capture.encode_image(image, 100, 80)
    raw = base64.b64decode(encoded)

    assert raw[:2] == b"\xff\xd8"  # JPEG magic
    decoded = Image.open(io.BytesIO(raw))
    assert max(decoded.size) == 100


def test_encode_png_base64_roundtrip():
    image = Image.new("RGB", (20, 10), "blue")

    raw = base64.b64decode(capture.encode_png_base64(image))

    decoded = Image.open(io.BytesIO(raw))
    assert decoded.format == "PNG"
    assert decoded.size == (20, 10)
