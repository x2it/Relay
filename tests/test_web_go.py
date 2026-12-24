# -*- coding: utf-8 -*-
"""/go 的行为：默认让浏览器直连渲染，改写只作"文本模式"兜底。

旧版无条件改写 HTML，现代站点（Hugging Face / OKX / Etherscan）的样式与
脚本全是相对路径，经 /go 打开就是一堆没有样式的裸 HTML —— 用户看到的是
"页面错乱"，而不是"打不开"。
"""
from __future__ import annotations

import pytest

from console.api import build_default_app


@pytest.fixture()
def app():
    a = build_default_app(demo=True)
    yield a
    a.dispose()


def _go(app, query):
    return app.handle("GET", "/go", query, b"", {"host": "127.0.0.1:8888"})


def test_missing_url_is_explained(app):
    r = _go(app, {})
    assert r.status == 502 or r.status == 400
    assert "url" in r.body.decode().lower()


def test_default_mode_does_not_rewrite_html(app):
    """没接通时不返回"改写过的页面"，而是说清楚缺什么。"""
    r = _go(app, {"url": ["https://example.com/"]})
    body = r.body.decode()
    assert r.status == 200
    assert "还没选好出口" in body
    assert "mode=text" in body          # 给一条可用的退路，而不是死胡同


def test_redirect_when_egress_ready(app):
    class _Rot:
        current = {"ip": "1.1.1.1", "port": 443}

    class _Srv:
        _running = True
        rotator = _Rot()

    app.proxy_server = _Srv()
    r = _go(app, {"url": ["https://example.com/"]})
    assert r.status == 302
    assert dict(r.headers)["Location"] == "https://example.com/"
