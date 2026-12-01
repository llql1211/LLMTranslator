"""视觉模型 OCR 请求构造与调用"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import api


class FakeResponse:
    def __init__(self, body=None, error: Exception | None = None):
        self._body = body if body is not None else {}
        self._error = error
        self.status_code = 200
        self.headers = {}

    def close(self):
        pass

    def raise_for_status(self):
        if self._error is not None:
            raise self._error

    def json(self):
        return self._body


def _settings(api_key: str = "", base_url: str = "http://localhost:11434/api/generate"):
    return api.ApiSettings(
        base_url=base_url,
        api_key=api_key,
        model_name="vision-model",
        prompt_template="p",
        target_lang="Chinese",
        generation_params={},
        extra_params={},
    )


@pytest.fixture
def fake_post(monkeypatch):
    state = SimpleNamespace(calls=[], response=FakeResponse())
    def post(url, **kwargs):
        state.calls.append(SimpleNamespace(url=url, **kwargs))
        return state.response
    monkeypatch.setattr(api, "http_post", post)
    return state


# ===== 请求体 =====


def test_openai_vision_request_uses_data_url(app):
    """OpenAI 兼容格式把图片放在 image_url，且带 data: 前缀"""
    settings = _settings("sk-test", "https://example.com/v1/chat/completions")

    url, payload, headers = api.build_vision_request("QUJD", "请转录", settings, 0.0)

    assert url == "https://example.com/v1/chat/completions"
    assert headers["Authorization"] == "Bearer sk-test"
    content = payload["messages"][0]["content"]
    assert content[0] == {"type": "text", "text": "请转录"}
    assert content[1]["image_url"] == {
        "url": "data:image/jpeg;base64,QUJD",
        "detail": "high",
    }
    assert payload["temperature"] == 0.0
    assert payload["stream"] is False


def test_ollama_vision_request_uses_plain_base64(app):
    """Ollama 原生格式 images 里是纯 base64，不能带 data: 前缀"""
    settings = _settings()

    url, payload, headers = api.build_vision_request("QUJD", "请转录", settings, 0.0)

    assert url == "http://localhost:11434/api/generate"
    assert headers == {}
    assert payload["images"] == ["QUJD"]
    assert payload["prompt"] == "请转录"
    assert payload["options"] == {"temperature": 0.0}
    assert payload["stream"] is False


def test_temperature_can_be_omitted(app):
    settings = _settings()
    _, payload, _ = api.build_vision_request("QUJD", "p", settings, None)
    assert "options" not in payload


# ===== 调用与错误处理 =====


def test_ocr_image_parses_openai_response(app, fake_post):
    fake_post.response = FakeResponse({"choices": [{"message": {"content": " Hello "}}]})
    settings = _settings("sk-test", "https://example.com")

    result = api.ocr_image("QUJD", "p", settings, post=lambda **kwargs: fake_post.response)

    assert result == "Hello"
    assert len(fake_post.calls) == 1


def test_ocr_image_parses_ollama_response(app, fake_post):
    fake_post.response = FakeResponse({"response": "  你好 "})

    result = api.ocr_image("QUJD", "p", _settings(), post=lambda **kwargs: fake_post.response)

    assert result == "你好"


def test_ocr_image_empty_response_records_error(app, fake_post):
    fake_post.response = FakeResponse({"response": ""})

    result = api.ocr_image("QUJD", "p", _settings(), post=lambda **kwargs: fake_post.response)

    assert result == ""
    assert api.last_error().kind == "空响应"


def test_ocr_image_cancelled_before_call_does_not_post(app, fake_post):
    handle = api.CancelHandle()
    handle.cancel()

    result = api.ocr_image("QUJD", "p", _settings(), cancel=handle,
                           post=lambda **kwargs: pytest.fail("不应发送请求"))

    assert result == ""
    assert fake_post.calls == []
