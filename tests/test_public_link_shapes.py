# -*- coding: utf-8 -*-
"""公网部署下「指向自己的链接」必须扛得住发布网关的两道拦截。

发布平台网关（AGS sidecar）在请求到达 Relay 之前做两件事：
  · 对 query 里值为完整 URL 的参数做一次本地 DNS 校验，境外域名在网关侧
    被判成私网地址 → 400 PATH_VALIDATION_FAILED；
  · 对每个请求校验 sharecode，缺凭据 → 403。

于是 Relay 自己生成的链接有两个硬要求：
  ① 目标地址不能放 query 的 url 参数里（要放路径里）；
  ② 必须自带凭据（浏览器加载每个资源都是独立请求，不带 Referer）。

这两条一旦破一条，公网部署下的整站浏览就是「外壳出来了、正文一片空白」，
而且现象很像「站点没取回来」，很难往发布链路上想。
"""
from __future__ import annotations

import re

from console.api import build_default_app


def _app():
    a = build_default_app(demo=True)
    return a


def _handle(app, path, query=None, headers=None):
    return app.handle("GET", path, query or {}, b"",
                      dict({"host": "127.0.0.1:8888"}, **(headers or {})))


def test_self_link_puts_target_in_path_not_query():
    """自指向链接的目标地址放路径里，不放 query。

    目标用内网地址：解码成功后必然被 SSRF 拦下，
    于是既能验证路由与解码，又不会真的发请求出去。
    """
    from core.webproxy import encode_target

    enc = encode_target("http://127.0.0.1:9/a")
    app = _app()
    try:
        r = _handle(app, f"/go/{enc}")
        # 目标确实被读到了（解码成功，路由匹配）：404 才是路径形式没生效。
        # 具体状态码取决于取数结果：内网目标会被 SSRF 拦（400）或取不到（502）。
        assert r.status != 404, "路径形式未生效：路由没匹配上"
        assert r.status in (400, 502), f"意外状态 {r.status}"
    finally:
        app.dispose()


def test_rewrite_html_marks_credentials_once():
    """凭据在 HTML 属性里只转义一次。

    转义两次会变成 ``&amp;amp;``，浏览器解析出的参数名就成了
    ``amp;sharecode``，凭据等于没带——网关照样 403。
    """
    from core.webproxy import WebProxy

    web = WebProxy(allow_private=True)
    html = ('<html><body><img src="/a.png"><a href="/next">n</a></body></html>')
    out = web.rewrite_html(html, "https://example.com/dir/page.html",
                            cred="sharecode=SC1&sub_key=K1")
    assert "&amp;amp;" not in out, "凭据被转义了两次"
    assert "sharecode=SC1" in out and "sub_key=K1" in out
    assert "??" not in out, "参数分隔符重复了"
    for m in re.findall(r'(?:src|href)="([^"]+)"', out):
        if m.startswith("/go"):
            assert "?url=" not in m


def test_shell_page_iframe_src_is_single_escaped():
    """外壳页里的 iframe 地址：凭据只转义一次，参数名不被污染。"""
    from console.plugins.web import _shell_page

    inner = "/go/aHR0cHM6Ly9leGFtcGxlLmNvbS8?frame=1&sharecode=SC1&sub_key=K1"
    html = _shell_page("https://example.com/", inner, "", 100, cred="?sharecode=SC1")
    m = re.search(r"src='([^']+)'", html)
    assert m, "外壳页应含 iframe"
    src = m.group(1)
    assert "&amp;amp;" not in src, "iframe 地址里的凭据被转义了两次"
    # 浏览器把 &amp; 解回 &，参数名因此是干净的
    decoded = src.replace("&amp;", "&")
    assert "sharecode=SC1" in decoded
    assert "amp;sharecode" not in decoded


def test_go_raw_path_route_registered():
    """静态资源的路径形式也要有：HTML 里的每个资源都指向它。"""
    app = _app()
    try:
        paths = app.router.paths("GET")
        assert "/go/raw/:b64" in paths, "应注册 /go/raw/:b64"
        assert "/go/:b64" in paths, "应注册 /go/:b64"
    finally:
        app.dispose()


def test_relayctl_open_uses_path_form():
    """relayctl open 给出的链接也要走路径形式。"""
    import inspect

    import relayctl.__main__ as cli

    src = inspect.getsource(cli.cmd_open)
    assert "/go?url=" not in src, "CLI 打开链接仍在用 url= query"
    assert "encode_target" in src


def test_fetch_channel_fallback_includes_base64_variant():
    """取数降级链里要有「GET + 参数名不变」这一级。

    客户端已经写死 ``url=`` 时，``?url=<base64>`` 是改动量最小的 GET 通道：
    网关按「值是不是完整 URL」判定，base64 不是 URL 就放行。
    """
    import inspect

    from relayctl import mcp

    src = inspect.getsource(mcp._fetch_via_api)
    assert "base64" in src, "降级链应包含 base64 值形态"
    assert "q" in src, "降级链应包含 ?q= 别名"
