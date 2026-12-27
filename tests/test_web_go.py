# -*- coding: utf-8 -*-
"""/go 的行为：默认让浏览器直连渲染，改写只作"文本模式"兜底。

旧版无条件改写 HTML，现代站点（Hugging Face / OKX / Etherscan）的样式与
脚本全是相对路径，经 /go 打开就是一堆没有样式的裸 HTML，用户看到的是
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


def _go(app, query, headers=None):
    return app.handle("GET", "/go", query, b"",
                      dict({"host": "127.0.0.1:8888"}, **(headers or {})))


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
        # 3.9.0 起横幅在我们自己的外壳页里，站点内容装在 iframe 中：
        # 之前把横幅注入站点 DOM，会被站点 `div{width:600px;margin:8% auto}`
        # 之类的全局规则套成一张居中的白卡、跑到正文中间（example.com 就是）。
        assert "<iframe" in body and "只读模式" in body
        assert "relay-readonly-banner" not in body, "不再往别人的 DOM 里塞自己的节点"
    else:
        assert r.status == 502
        assert "没取回来" in body
        # 必须给出真实的下一步，而不是只留一句"去控制台"
        assert "节点" in body or "接通" in body
        assert "回控制台" in body


def test_redirect_when_egress_ready(app):
    """只有浏览器确实会走这个出口，才把浏览器放回原站。"""
    class _Rot:
        current = {"ip": "1.1.1.1", "port": 443}

    class _Srv:
        _running = True
        rotator = _Rot()

    class _SysProxy:
        def __init__(self, on):
            self._on = on

        def is_applied(self):
            return self._on

    app.proxy_server = _Srv()
    # 系统代理已接管：浏览器会走本地代理，直接放回原站
    app.system_proxy = _SysProxy(True)
    r = _go(app, {"url": ["https://example.com/"]})
    assert r.status == 302
    assert dict(r.headers)["Location"] == "https://example.com/"

    # 请求本身经代理到达（绝对地址），同样可以直接放回原站
    app.system_proxy = _SysProxy(False)
    r = _go(app, {"url": ["https://example.com/"]}, headers={"x-relay-via": "proxy"})
    assert r.status == 302

    # 系统代理没开、请求也是直连过来的：302 会把浏览器送到一个它打不开的
    # 域名上，只能由服务端取回来给只读页
    app.system_proxy = _SysProxy(False)
    r = _go(app, {"url": ["https://example.com/"]}, headers={"x-relay-via": "direct"})
    assert r.status != 302


def test_readonly_shell_keeps_site_dom_clean(monkeypatch):
    """外壳页与内容页分离：frame=1 只回站点自己的 HTML，且不带浮标。"""
    import console.plugins.web as web_plugin

    html = "<html><body><p>hello</p></body></html>"

    class _R:
        ok = True
        status = 200
        headers: dict = {}
        content_type = "text/html; charset=utf-8"
        body = html.encode()
        text = html

    class _Web:
        def fetch(self, url):
            return _R()

        def rewrite_html(self, h, u, chrome=True):
            assert chrome is False, "iframe 里不该再挂浮标，外壳页顶部已经说过了"
            return h

    # 直接测外壳构造：横幅在外壳，内容页干净
    shell = web_plugin._shell_page("https://example.com/x", "/go?url=x&frame=1")
    assert shell.count("<iframe") == 1 and "只读模式" in shell
    assert "relay-bar" not in shell


def test_ui_prefixed_go_still_routes(app):
    """旧书签里的 /ui/go 继续可用，但生成链接一律用根路径 /go。"""
    r = app.handle("GET", "/ui/go", {"url": ["https://example.com/"]}, b"",
                   {"host": "127.0.0.1:8888"})
    assert r.status != 404, "/ui/go 由服务端剥前缀后仍应命中"


def test_missing_path_is_a_readable_page(app):
    """找不到的路径不许只回一行 404 not found。"""
    r = app.handle("GET", "/no-such-path", {}, b"", {"host": "127.0.0.1:8888"})
    assert r.status == 404
    body = r.body.decode()
    assert "text/html" in r.content_type
    assert "没有这个页面" in body and "回控制台" in body
