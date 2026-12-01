"""preset 加载器与 DeepSeek OCR preset 的行为"""

from __future__ import annotations

import base64
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import api
import preset


# ===== 加载器 =====


def test_load_preset_returns_real_module(tmp_path):
    directory = tmp_path / "presets"
    directory.mkdir()
    (directory / "demo.py").write_text(
        "def recognize(image, **kwargs):\n    return 'ok'\n", encoding="utf-8"
    )

    module = preset.load_preset("demo", str(tmp_path))

    assert module.recognize("x") == "ok"


def test_missing_preset_reports_available(tmp_path):
    directory = tmp_path / "presets"
    directory.mkdir()
    (directory / "other.py").write_text(
        "def recognize(*a, **k):\n    return ''\n", encoding="utf-8"
    )

    with pytest.raises(preset.PresetError, match="找不到 preset") as exc:
        preset.load_preset("nope", str(tmp_path))

    assert "other" in str(exc.value)


def test_preset_without_recognize_is_rejected(tmp_path):
    directory = tmp_path / "presets"
    directory.mkdir()
    (directory / "broken.py").write_text("VALUE = 1\n", encoding="utf-8")

    with pytest.raises(preset.PresetError, match="recognize"):
        preset.load_preset("broken", str(tmp_path))


def test_available_presets_skips_private_files(tmp_path):
    directory = tmp_path / "presets"
    directory.mkdir()
    for name in ("a.py", "_template.py", "readme.txt"):
        (directory / name).write_text("", encoding="utf-8")

    assert preset.available_presets(str(tmp_path)) == ["a"]


# ===== DeepSeek preset =====


@pytest.fixture
def deepseek():
    base = Path(__file__).resolve().parents[1]
    preset.clear_cache()
    return preset.load_preset("deepseek_ocr", str(base))


def _settings():
    return api.ApiSettings(
        base_url="https://api.deepseek.com",
        api_key="sk-test",
        model_name="deepseek-ocr",
        prompt_template="p",
        target_lang="Chinese",
        generation_params={},
        extra_params={},
    )


class FakeResponse:
    def __init__(self, body=None, status_code=200, exc=None):
        self._body = body
        self.status_code = status_code
        self._exc = exc
        self.closed = False

    def raise_for_status(self):
        if self._exc is not None:
            raise self._exc

    def json(self):
        return self._body

    def close(self):
        self.closed = True


@pytest.fixture
def fake_post(monkeypatch):
    state = SimpleNamespace(calls=[], response=FakeResponse({"pages": []}))
    def post(url, **kwargs):
        state.calls.append(SimpleNamespace(url=url, **kwargs))
        return state.response
    state.post = post
    return state


def test_ocr_url_variants(deepseek):
    assert deepseek.ocr_url("https://api.deepseek.com") == "https://api.deepseek.com/v1/tools/ocr"
    assert deepseek.ocr_url("https://api.deepseek.com/") == "https://api.deepseek.com/v1/tools/ocr"
    assert deepseek.ocr_url("https://api.deepseek.com/v1") == "https://api.deepseek.com/v1/tools/ocr"
    assert (
        deepseek.ocr_url("https://api.deepseek.com/v1/tools/ocr")
        == "https://api.deepseek.com/v1/tools/ocr"
    )


def test_clean_page_text_removes_markers(deepseek):
    raw = "<｜ref｜>标题<｜/ref｜><｜box｜>[[52, 40, 948, 96]]<｜/box｜>\n正文"
    assert deepseek.clean_page_text(raw) == "标题\n正文"


def test_recognize_posts_multipart_and_joins_pages(deepseek, fake_post):
    fake_post.response = FakeResponse({
        "pages": [
            {"index": 0, "text": "<｜ref｜>第一页<｜/ref｜><｜box｜>[[1,2,3,4]]<｜/box｜>", "finish_reason": "stop"},
            {"index": 1, "text": "第二页", "finish_reason": "stop"},
        ]
    })
    image_b64 = base64.b64encode(b"image-bytes").decode()

    result = deepseek.recognize(
        image_b64, settings=_settings(), cancel=None, timeout=200,
        post=fake_post.post, options={"purpose": "rich_layout_recognition"},
    )

    assert result == "第一页\n\n第二页"
    call = fake_post.calls[0]
    assert call.url == "https://api.deepseek.com/v1/tools/ocr"
    assert call.data == {"purpose": "rich_layout_recognition"}
    assert call.headers["Authorization"] == "Bearer sk-test"
    assert "file" in call.files
    assert api.last_error() is None


def test_recognize_reports_upstream_error_object(deepseek, fake_post):
    fake_post.response = FakeResponse({"error": {"message": "OCR did not finish in time"}})

    result = deepseek.recognize(
        base64.b64encode(b"x").decode(), settings=_settings(), post=fake_post.post
    )

    assert result == ""
    assert api.last_error().kind == "识别失败"
    assert "did not finish" in api.last_error().detail


def test_recognize_ignores_unknown_purpose(deepseek, fake_post):
    result = deepseek.recognize(
        base64.b64encode(b"x").decode(), settings=_settings(),
        post=fake_post.post, options={"purpose": "nope"},
    )

    assert result == ""
    assert api.last_error().kind == "识别参数错误"
    assert fake_post.calls == []


def test_recognize_rejects_bad_base64(deepseek, fake_post):
    result = deepseek.recognize("not-base64!!", settings=_settings(), post=fake_post.post)

    assert result == ""
    assert api.last_error().kind == "图片异常"


def test_recognize_returns_empty_when_no_text(deepseek, fake_post):
    fake_post.response = FakeResponse({"pages": [{"index": 0, "text": "  "}]})

    result = deepseek.recognize(
        base64.b64encode(b"x").decode(), settings=_settings(), post=fake_post.post
    )

    assert result == ""
    assert api.last_error().kind == "空响应"


def test_recognize_stops_when_cancelled(deepseek, fake_post):
    handle = api.CancelHandle()
    handle.cancel()

    result = deepseek.recognize(
        base64.b64encode(b"x").decode(), settings=_settings(),
        post=fake_post.post, cancel=handle,
    )

    assert result == ""
    assert fake_post.calls == []
