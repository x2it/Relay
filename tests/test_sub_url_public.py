# -*- coding: utf-8 -*-
"""订阅地址必须对第三方可达。

真实踩过的坑（v3.12.11）：订阅地址按「服务端本机 host + 内部端口」拼，
公网部署时产出的是 http://内网IP:8765 或 http://127.0.0.1:8765。
第三方拿到这样的链接贴到自己机器上必然连不上——订阅发出去等于废链，
而控制台页面上却显示得好好的，看不出任何异常。

判定标准只有一个：生成的链接能不能被「不在服务端那台机器上的人」打开。
所以断言盯的是协议（https）、主机（公网域名）、端口（443/标准端口）
这三件事，而不是「字符串里包含某个域名」。
"""
import os
import sys
from urllib.parse import urlsplit

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

PUBLIC_HOST = "relay.example.net"


@pytest.fixture()
def cloud_env(monkeypatch):
    monkeypatch.setenv("RELAY_CLOUD_PUBLIC_HOST", PUBLIC_HOST)
    monkeypatch.setenv("RELAY_PUBLIC_ACCESS_QUERY", "sharecode=SHARE123")
    monkeypatch.setenv("RELAY_DATA_DIR", "/tmp/relay-sub-url-test")
    yield


def _app():
    from console.api import build_default_app
    app = build_default_app(demo=True)
    app.settings["sub_key"] = "SUBKEY123"
    app.settings["auth_token"] = "AUTHTOKEN123"
    app.settings["local_host"] = "127.0.0.1"
    app.settings["local_port"] = 8765
    return app


def _hdrs():
    return {"host": PUBLIC_HOST, "x-forwarded-proto": "https",
            "x-wb-share-code": "SHARE123"}


def test_share_state_urls_are_public(cloud_env):
    """对外供应的订阅链接必须是公网地址，不是本机回环。

    走真实的 HTTP 路由（/api/sub/share），因为这条逻辑住在 apply() 的闭包里，
    只有路由能触到——测内部函数等于测了个不存在的东西。
    """
    import json
    app = _app()
    try:
        r = app.handle("GET", "/api/sub/share", {}, b"", _hdrs(),
                       peer="203.0.113.9")
        assert r.status == 200, f"HTTP {r.status}：{r.body[:200]}"
        payload = json.loads(r.body)
        assert payload["urls"], "对外供应没有生成任何链接"
        for item in payload["urls"]:
            sp = urlsplit(item["url"])
            assert sp.scheme == "https", f"协议不是 https：{item['url']}"
            assert sp.hostname == PUBLIC_HOST, f"主机不是公网域名：{item['url']}"
            assert sp.port in (None, 443), f"带了内部端口：{item['url']}"
    finally:
        app.dispose()


def test_endpoint_url_is_public(cloud_env):
    """SubsService.endpoint 生成的地址必须第三方可达。"""
    from console.plugins.subscription import SubsService
    app = _app()
    try:
        svc = SubsService(app.pool, lambda: app.settings, app)
        ep = svc.endpoint({"target": "clash"}, PUBLIC_HOST)
        url = ep["url"]
        sp = urlsplit(url)
        assert sp.scheme == "https", f"协议不是 https：{url}"
        assert sp.hostname == PUBLIC_HOST, f"主机不是公网域名：{url}"
        assert sp.port in (None, 443), f"带了内部端口：{url}"
        assert "token=" in url, f"缺订阅钥匙：{url}"
    finally:
        app.dispose()


def test_capability_subscription_url_is_public(cloud_env):
    """relay.subscription 能力返回的地址也必须公网可达。

    能力调用走 /api/v1/call/<id>，这条路以前不把请求头带进 ctx，
    于是拿不到访问者主机，只能退回 127.0.0.1。
    """
    import json
    app = _app()
    try:
        r = app.handle("GET", "/api/v1/call/relay.subscription.export", {}, b"",
                       _hdrs(), peer="203.0.113.9")
        assert r.status != 401, f"鉴权没过：{r.body[:200]}"
        data = json.loads(r.body)
        url = (data.get("data") or {}).get("url") or ""
        assert url, "能力没返回订阅地址"
        sp = urlsplit(url)
        assert sp.scheme == "https", f"协议不是 https：{url}"
        assert sp.hostname == PUBLIC_HOST, f"主机不是公网域名：{url}"
        assert sp.port in (None, 443), f"带了内部端口：{url}"
    finally:
        app.dispose()


def test_local_only_deployment_keeps_local_address():
    """本机自用（没声明公网域名）时，仍要给本机可达地址，不能变空。"""
    import os as _os
    _os.environ.pop("RELAY_CLOUD_PUBLIC_HOST", None)
    from console.plugins.subscription import SubsService
    app = _app()
    try:
        svc = SubsService(app.pool, lambda: app.settings, app)
        url = svc.endpoint({"target": "clash"}, "127.0.0.1")["url"]
        assert url.startswith("http://"), f"本机部署该是 http：{url}"
        assert urlsplit(url).hostname, f"地址里没有主机：{url}"
    finally:
        app.dispose()


def test_non_default_https_port_is_kept_in_link(monkeypatch):
    """反代在 https 8443 时，链接必须带 8443。

    `public_base()` 只保留主机名，端口只在 Host 头里；旧实现统一按 443 算，
    生成的 https://host/sub 打到 443 上必然连接被拒，而面板上没有任何异常征兆。
    """
    import json
    monkeypatch.delenv("RELAY_CLOUD_PUBLIC_HOST", raising=False)
    monkeypatch.setenv("RELAY_DATA_DIR", "/tmp/relay-sub-port-test")
    monkeypatch.setenv("RELAY_PUBLIC_ACCESS_QUERY", "sharecode=SHARE123")
    app = _app()
    try:
        hdrs = {"host": f"{PUBLIC_HOST}:8443", "x-forwarded-proto": "https",
                "x-wb-share-code": "SHARE123"}
        r = app.handle("GET", "/api/sub/share", {}, b"", hdrs, peer="203.0.113.9")
        assert r.status == 200, f"HTTP {r.status}：{r.body[:200]}"
        urls = json.loads(r.body)["urls"]
        assert urls
        for item in urls:
            sp = urlsplit(item["url"])
            assert sp.scheme == "https"
            assert sp.hostname == PUBLIC_HOST
            assert sp.port == 8443, f"端口丢了：{item['url']}"
    finally:
        app.dispose()


def test_endpoint_keeps_non_default_https_port(cloud_env):
    """SubsService.endpoint 也不能把非默认端口砍成 443。"""
    from console.plugins.subscription import SubsService
    app = _app()
    try:
        svc = SubsService(app.pool, lambda: app.settings, app)
        ep = svc.endpoint({"target": "clash"}, f"{PUBLIC_HOST}:8443")
        sp = urlsplit(ep["url"])
        assert sp.scheme == "https", ep
        assert sp.hostname == PUBLIC_HOST, ep
        assert sp.port == 8443, f"端口丢了：{ep['url']}"
        assert ep["port"] == 8443, "回报的端口必须是链接里真正用的端口"
    finally:
        app.dispose()


def test_share_links_stay_loopback_when_bound_to_loopback(monkeypatch):
    """只监听回环时，对外供应的链接不能写成局域网 IP。"""
    import json
    monkeypatch.delenv("RELAY_CLOUD_PUBLIC_HOST", raising=False)
    monkeypatch.setenv("RELAY_DATA_DIR", "/tmp/relay-sub-loop-test")
    from core import netinfo
    # 钉住「机器有局域网 IP」这个前提，否则在没有 LAN 的机器上测不出问题
    monkeypatch.setattr(netinfo, "lan_ip", lambda: "10.9.8.7")
    app = _app()
    try:
        r = app.handle("GET", "/api/sub/share", {}, b"", {}, peer="127.0.0.1")
        assert r.status == 200, f"HTTP {r.status}：{r.body[:200]}"
        payload = json.loads(r.body)
        assert payload["urls"]
        for item in payload["urls"]:
            assert urlsplit(item["url"]).hostname in ("127.0.0.1", "localhost"), item["url"]
    finally:
        app.dispose()
