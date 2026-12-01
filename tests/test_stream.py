"""流式请求与逐块解析"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest


class FakeStreamResponse:
    """假流式响应：逐行产出给定内容，并记录是否被关闭"""

    def __init__(self, lines=(), error: Exception | None = None, status_code=200, headers=None):
        self._lines = list(lines)
        self._error = error
        self.status_code = status_code
        self.headers = headers or {}
        self.closed = False

    def raise_for_status(self):
        if self._error is not None:
            raise self._error

    def iter_lines(self):
        yield from self._lines

    def close(self):
        self.closed = True


def ndjson(*chunks) -> list[bytes]:
    """把若干分块编码成 Ollama 的 NDJSON 行"""
    return [json.dumps(c).encode("utf-8") for c in chunks]


def sse(*chunks) -> list[bytes]:
    """把若干分块编码成 OpenAI 的 SSE 行"""
    return [f"data: {json.dumps(c)}".encode("utf-8") for c in chunks]


@pytest.fixture
def stream_post(app, monkeypatch):
    """替换 requests.post，返回记录调用信息的容器"""
    state = SimpleNamespace(calls=[], response=FakeStreamResponse())

    def fake_post(url, json=None, headers=None, timeout=None, stream=False, **kwargs):
        state.calls.append(
            SimpleNamespace(
                url=url,
                payload=json,
                headers=headers,
                timeout=timeout,
                stream=stream,
            )
        )
        return state.response

    monkeypatch.setattr(app, "requests", SimpleNamespace(post=fake_post))
    return state


# ===== Ollama NDJSON 逐行解析 =====


def test_ollama_line_returns_delta(app):
    assert app.parse_ollama_stream_line('{"response": "你好", "done": false}') == "你好"


def test_ollama_line_tolerates_surrounding_whitespace(app):
    assert app.parse_ollama_stream_line('  {"response": "好"}  ') == "好"


@pytest.mark.parametrize(
    "line",
    [
        "",
        "   ",
        "not json",
        "[1, 2]",
        '"纯字符串"',
        "123",
        '{"other": 1}',
        '{"response": ""}',
        '{"response": null}',
        '{"response": 42}',
    ],
)
def test_ollama_line_without_text_is_skipped(app, line):
    """空行、坏 JSON、无内容的分块不应产出文本"""
    assert app.parse_ollama_stream_line(line) is None


# ===== OpenAI SSE 逐行解析 =====


def test_openai_line_returns_delta(app):
    line = 'data: {"choices": [{"delta": {"content": "你好"}}]}'
    assert app.parse_openai_stream_line(line) == "你好"


def test_openai_done_marker_has_no_text(app):
    assert app.parse_openai_stream_line("data: [DONE]") is None


@pytest.mark.parametrize(
    "line",
    [
        "",
        ": keep-alive",
        "event: message",
        "data:",
        "data: [DONE]",
        "data: {坏 json",
        "data: [1, 2]",
        "data: 123",
        'data: {"choices": []}',
        'data: {"choices": [{"delta": {}}]}',
        'data: {"choices": [{"delta": {"content": null}}]}',
        '{"choices": [{"delta": {"content": "你好"}}]}',
    ],
)
def test_openai_line_without_content_is_skipped(app, line):
    """非 data: 行、结束标记、坏 JSON、无内容的分块不应产出文本"""
    assert app.parse_openai_stream_line(line) is None


# ===== 流式请求 =====


def test_stream_request_is_flagged(app, stream_post, monkeypatch):
    """流式请求应带 stream=True，并以流式方式读取响应"""
    monkeypatch.setattr(app, "API_KEY", "")
    stream_post.response = FakeStreamResponse()

    list(app.translate_stream("hello"))

    call = stream_post.calls[0]
    assert call.payload["stream"] is True
    assert call.stream is True
    assert call.timeout == 30


def test_non_stream_request_is_not_flagged(app, monkeypatch):
    """一次性请求不应开启流式"""
    state = SimpleNamespace(calls=[], payload=None)

    class FakeJsonResponse:
        status_code = 200
        headers = {}

        def raise_for_status(self):
            pass

        def json(self):
            return {"response": "好"}

        def close(self):
            pass

    def fake_post(url, json=None, headers=None, timeout=None, **kwargs):
        state.calls.append(kwargs)
        return FakeJsonResponse()

    monkeypatch.setattr(app, "API_KEY", "")
    monkeypatch.setattr(app, "requests", SimpleNamespace(post=fake_post))

    app.translate_with_llm("hello")

    assert state.calls[0].get("stream") is None


def test_ollama_stream_yields_deltas(app, stream_post, monkeypatch):
    """Ollama 流式响应逐块产出增量文本，忽略无内容的收尾分块"""
    monkeypatch.setattr(app, "API_KEY", "")
    stream_post.response = FakeStreamResponse(
        ndjson(
            {"response": "你", "done": False},
            {"response": "好", "done": False},
            {"response": "", "done": True},
        )
    )

    assert list(app.translate_stream("hello")) == ["你", "好"]


def test_openai_stream_yields_deltas(app, stream_post, monkeypatch):
    """OpenAI 流式响应逐块产出增量文本，忽略注释行与结束标记"""
    monkeypatch.setattr(app, "API_KEY", "sk-test")
    stream_post.response = FakeStreamResponse(
        [
            *sse({"choices": [{"delta": {"content": "你"}}]}),
            b": keep-alive",
            *sse({"choices": [{"delta": {"content": "好"}}]}),
            b"data: [DONE]",
        ]
    )

    assert list(app.translate_stream("hello")) == ["你", "好"]


def test_openai_stream_stops_at_done_marker(app, stream_post, monkeypatch):
    """收到 [DONE] 后不再读取后续内容"""
    monkeypatch.setattr(app, "API_KEY", "sk-test")
    stream_post.response = FakeStreamResponse(
        [
            *sse({"choices": [{"delta": {"content": "好"}}]}),
            b"data: [DONE]",
            *sse({"choices": [{"delta": {"content": "不应出现"}}]}),
        ]
    )

    assert list(app.translate_stream("hello")) == ["好"]


def test_stream_prompt_uses_configured_template(app, stream_post, monkeypatch):
    """流式请求的 prompt 与一次性请求走同一套构造逻辑"""
    monkeypatch.setattr(app, "API_KEY", "")
    stream_post.response = FakeStreamResponse()

    list(app.translate_stream("hello"))

    assert stream_post.calls[0].payload["prompt"] == "把 hello 翻译成 Chinese"


def test_stream_symbolizes_formula_across_chunks(app, stream_post, monkeypatch):
    """公式被拆到多个分块时，缓冲到数学环境完整后再转换"""
    monkeypatch.setattr(app, "API_KEY", "")
    stream_post.response = FakeStreamResponse(
        ndjson(
            {"response": "结果为 $"},
            {"response": r"\frac{1}{\sqrt"},
            {"response": r"{2}}$" + "\n"},
            {"response": "结束\n"},
        )
    )

    assert list(app.translate_stream("hello")) == ["结果为 1/√2\n", "结束\n"]


# ===== 连接关闭 =====


def test_response_is_closed_after_read(app, stream_post, monkeypatch):
    monkeypatch.setattr(app, "API_KEY", "")
    response = FakeStreamResponse(ndjson({"response": "好", "done": True}))
    stream_post.response = response

    list(app.translate_stream("hello"))

    assert response.closed is True


def test_response_is_closed_when_consumer_stops_early(app, stream_post, monkeypatch):
    """调用方提前结束迭代（模拟用户关闭弹窗）时连接也要断开"""
    monkeypatch.setattr(app, "API_KEY", "")
    response = FakeStreamResponse(ndjson({"response": "一"}, {"response": "二"}))
    stream_post.response = response

    chunks = app.translate_stream("hello")
    next(chunks)
    chunks.close()

    assert response.closed is True


def test_response_is_closed_on_http_error(app, stream_post, monkeypatch):
    monkeypatch.setattr(app, "API_KEY", "")
    response = FakeStreamResponse([], error=RuntimeError("500 Server Error"))
    stream_post.response = response

    with pytest.raises(RuntimeError):
        list(app.translate_stream("hello"))

    assert response.closed is True


# ===== 错误传播：与一次性请求不同，流式向上抛由调用方处理 =====


def test_network_error_propagates(app, monkeypatch):
    monkeypatch.setattr(app, "API_KEY", "")

    def boom(*_args, **_kwargs):
        raise ConnectionError("connection refused")

    monkeypatch.setattr(app, "requests", SimpleNamespace(post=boom))

    with pytest.raises(ConnectionError):
        list(app.translate_stream("hello"))


def test_partial_result_survives_mid_stream_error(app, stream_post, monkeypatch):
    """中途断开时，已收到的分块仍然保留在调用方手里"""
    monkeypatch.setattr(app, "API_KEY", "")

    class BrokenResponse(FakeStreamResponse):
        def iter_lines(self):
            yield json.dumps({"response": "你"}).encode("utf-8")
            raise ConnectionError("connection reset")

    stream_post.response = BrokenResponse()

    received = []
    with pytest.raises(ConnectionError):
        for chunk in app.translate_stream("hello"):
            received.append(chunk)

    assert received == ["你"]


# ===== 取消：关闭响应让阻塞中的读立刻返回 =====


def test_cancel_closes_response_and_stops_stream(app, stream_post, monkeypatch):
    """外部取消后连接立即关闭，后续分块不再产出"""
    monkeypatch.setattr(app, "API_KEY", "")
    response = FakeStreamResponse(ndjson({"response": "你"}, {"response": "好"}))
    stream_post.response = response

    handle = app.CancelHandle()
    chunks = app.translate_stream("hello", cancel=handle)
    assert next(chunks) == "你"

    handle.cancel()

    assert response.closed is True
    assert handle.cancelled is True
    assert list(chunks) == []


def test_cancel_before_response_arrives_skips_request(app, stream_post):
    """取消先于建连到达时，连请求都不该发出"""
    handle = app.CancelHandle()
    handle.cancel()

    chunks = app.translate_stream("hello", cancel=handle)

    assert list(chunks) == []
    assert stream_post.calls == []


def test_oneshot_cancel_before_request_skips_request(app, monkeypatch):
    """一次性翻译同样尊重已取消的句柄，且不会发出请求"""
    calls = []

    def fake_post(*_args, **_kwargs):
        calls.append(_args)
        return FakeStreamResponse()

    monkeypatch.setattr(app, "requests", SimpleNamespace(post=fake_post))
    handle = app.CancelHandle()
    handle.cancel()

    assert app.translate_with_llm("hello", cancel=handle) == ""
    assert calls == []


def test_cancelled_oneshot_does_not_pollute_error_snapshot(app, monkeypatch):
    """旧轮被取消后才失败，不能把错误写进新一轮要读的全局快照"""
    handle = app.CancelHandle()

    class FailingResponse:
        status_code = 500
        headers = {}

        def raise_for_status(self):
            handle.cancel()
            raise RuntimeError("连接中断")

        def close(self):
            pass

    monkeypatch.setattr(app, "requests", SimpleNamespace(post=lambda *_a, **_k: FailingResponse()))
    app.api.clear_error()

    assert app.translate_with_llm("hello", cancel=handle) == ""
    assert app.api.last_error() is None


def test_cancelled_stream_does_not_overwrite_usage(app, stream_post, monkeypatch):
    """旧轮取消后迟到的 finally 不能覆盖新一轮的 token 统计"""
    monkeypatch.setattr(app, "API_KEY", "")
    stream_post.response = FakeStreamResponse(ndjson({"response": "你", "eval_count": 3}))

    handle = app.CancelHandle()
    chunks = app.translate_stream("hello", cancel=handle)
    assert next(chunks) == "你"

    # 生成器启动时的重置已做完，此时放哨兵，专门验证取消后的 finally 不覆盖它
    sentinel = app.api.Usage(prompt_tokens=9, completion_tokens=9, total_tokens=9)
    monkeypatch.setattr(app.api, "_last_usage", sentinel)

    handle.cancel()
    list(chunks)

    assert app.api.last_usage() is sentinel
