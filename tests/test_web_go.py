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


def test_default_mode_degrades_honestly(app):
    """没接通时只有两种结果，且都必须自报家门。

    ① 服务端经出口真取到了 → 200 + `rewrite-readonly`，页面顶部有「只读模式」横幅；
    ② 取不到 → 502，写明缺出口，不再把用户送回控制台首页。

    以前是第三种：直接吐一页「回控制台」，用户以为链接写错了。
    """
    r = _go(app, {"url": ["https://example.com/"]})
    body = r.body.decode()
    if r.status == 200:
        assert dict(r.headers).get("X-Relay-Webproxy") == "rewrite-readonly"
        assert "只读模式" in body
    else:
        assert r.status == 502
        assert "没取回来" in body
        # 必须给出真实的下一步，而不是只留一句"去控制台"
        assert "节点" in body or "接通" in body
        assert "回控制台" in body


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
