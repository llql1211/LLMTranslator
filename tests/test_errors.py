"""错误分类与快照：状态栏取简略原因，控制台取完整信息。"""

from __future__ import annotations

import pytest
import requests

import api


@pytest.fixture(autouse=True)
def clean_errors():
    api.clear_error()
    yield
    api.clear_error()


def http_error(code: int) -> requests.HTTPError:
    response = requests.Response()
    response.status_code = code
    return requests.HTTPError(f"HTTP {code}", response=response)


@pytest.mark.parametrize(
    ("exc", "kind"),
    [
        (requests.Timeout("timeout"), "请求超时"),
        (requests.ConnectTimeout("connect timeout"), "请求超时"),
        (requests.ConnectionError("refused"), "连接失败"),
        (http_error(401), "鉴权失败"),
        (http_error(403), "鉴权失败"),
        (http_error(404), "模型不存在"),
        (http_error(503), "服务错误"),
        (http_error(400), "请求失败"),
        (ValueError("bad json"), "响应异常"),
        (KeyError("choices"), "响应异常"),
        (RuntimeError("boom"), "未知错误"),
    ],
)
def test_error_kind(exc, kind):
    assert api._error_kind(exc) == kind


def test_record_error_updates_snapshot_and_brief():
    api.record_error(requests.ConnectionError("refused"), "翻译请求失败")

    snapshot = api.last_error()
    assert snapshot is not None
    assert snapshot.kind == "连接失败"
    assert "翻译请求失败" in snapshot.detail
    assert api.brief_error() == "翻译失败：连接失败"


def test_clear_error_restores_default_brief():
    api.record_error_message("空响应", "模型返回了空内容")
    assert api.brief_error() == "翻译失败：空响应"

    api.clear_error()

    assert api.last_error() is None
    assert api.brief_error() == "翻译失败"
