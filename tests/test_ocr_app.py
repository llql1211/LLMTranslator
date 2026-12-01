"""OCR 主流程编排：截图 → 框选 → 识别 → 复用翻译链路"""

from __future__ import annotations

from types import SimpleNamespace

import pytest


@pytest.fixture
def ocr(app, monkeypatch):
    """拦下所有外部交互，返回记录容器与可控返回值"""
    state = {
        "hints": [],
        "tooltips": [],
        "translated": [],
        "bbox": (0, 0, 100, 100),
        "source": "Hello",
        "image": object(),
    }

    monkeypatch.setattr(app, "set_hint_message", lambda msg, **_kwargs: state["hints"].append(msg))
    monkeypatch.setattr(app, "grab_screen", lambda: state["image"])
    monkeypatch.setattr(app, "encode_png", lambda _image: "PNG")
    monkeypatch.setattr(app, "select_ocr_region", lambda *_a, **_k: state["bbox"])
    monkeypatch.setattr(app, "crop_screen_region", lambda *_a, **_k: state["image"])
    monkeypatch.setattr(app, "encode_image_for_ocr", lambda _image: "BASE64")
    monkeypatch.setattr(app, "recognize_image", lambda *_a, **_k: state["source"])
    monkeypatch.setattr(app, "translate_with_llm", lambda text, **_k: state["translated"].append(text) or "你好")
    monkeypatch.setattr(
        app, "show_tooltip", lambda text, w, h, mode, **_k: state["tooltips"].append((text, w, h, mode))
    )
    return state


def test_ocr_success_translates_recognized_text(app, ocr):
    app.main_ocr()

    assert ocr["translated"] == ["Hello"]
    assert ocr["tooltips"] == [("你好", app.RESULT_MAX_WIDTH, app.RESULT_MAX_HEIGHT, "persistent")]
    assert ocr["hints"] == ["框选区域，Esc 取消", "识别中...", "翻译中...", "等待快捷键..."]


def test_ocr_cancel_does_not_translate(app, ocr, monkeypatch):
    ocr["bbox"] = None
    monkeypatch.setattr(app, "translate_with_llm", lambda *_a, **_k: pytest.fail("不应翻译"))

    app.main_ocr()

    assert ocr["translated"] == []
    assert ocr["tooltips"] == []
    assert ocr["hints"] == ["框选区域，Esc 取消", "OCR 已取消"]


def test_ocr_failure_shows_timed_error(app, ocr):
    ocr["source"] = ""

    app.main_ocr()

    assert ocr["tooltips"] == [("OCR 失败", 15, 1, "timed")]
    assert ocr["translated"] == []


def test_ocr_snapshot_failure_does_not_leave_selecting_hint(app, ocr, monkeypatch):
    monkeypatch.setattr(app, "grab_screen", lambda: None)
    monkeypatch.setattr(app, "select_ocr_region", lambda *_a, **_k: pytest.fail("不应框选"))

    app.main_ocr()

    assert ocr["hints"] == ["框选区域，Esc 取消", "OCR 失败"]
    assert ocr["translated"] == []


def test_ocr_hotkey_callback_runs_main_ocr(app, monkeypatch):
    called = []
    monkeypatch.setattr(app, "main_ocr", lambda: called.append(True))

    app.on_activate_ocr()

    assert called == [True]


def test_recognize_image_uses_preset_when_configured(app, monkeypatch):
    """配置了 preset 时，OCR 请求交给 preset，不再走通用视觉模型"""
    calls = []

    def fake_recognize(image, **kwargs):
        calls.append((image, kwargs))
        return "识别原文"

    monkeypatch.setattr(app, "OCR_PRESET", SimpleNamespace(recognize=fake_recognize))
    monkeypatch.setattr(
        app.api, "ocr_image", lambda *_a, **_k: pytest.fail("不应走通用视觉模型")
    )

    assert app.recognize_image("BASE64") == "识别原文"
    assert calls[0][0] == "BASE64"
    assert calls[0][1]["prompt"] == app.OCR_RECOGNITION_PROMPT
    assert calls[0][1]["options"] == app.OCR_PRESET_OPTIONS


def test_recognize_image_falls_back_without_preset(app, monkeypatch):
    """没有 preset 时保持原行为"""
    seen = []
    monkeypatch.setattr(app, "OCR_PRESET", None)
    monkeypatch.setattr(
        app.api, "ocr_image", lambda image, prompt, *_a, **_k: seen.append(image) or "原文"
    )

    assert app.recognize_image("BASE64") == "原文"
    assert seen == ["BASE64"]


def test_ocr_uses_own_hotkey_config(app):
    assert app.HOTKEY_OCR == "<ctrl>+<shift>+r"
    assert app.HOTKEY_OCR_MODS == {"ctrl", "shift"}
    assert app.HOTKEY_OCR_KEY == "r"
