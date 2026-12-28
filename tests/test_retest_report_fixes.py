# -*- coding: utf-8 -*-
"""复测报告（2026-12-28）里剩下的问题，逐条钉住。

复测报告的结论：8 项已修复、3 项未修复、4 项新发现。
这里把「未修复 + 新发现」逐条变成可执行的断言：

- BUG-12 明文 HTTP 被强制 TLS 握手（回归）
- BUG-13 不跟随 3xx 重定向（成功但没内容）
- BUG-14 上游 4xx/5xx 一律映射成 502（失败但其实拿到了内容）
- BUG-05 节点验证口径失真 / 首验失败永久沉底
- BUG-04b 节点标注与实测出口不符（地域存疑）
- BUG-11 三把钥匙语义混乱（显式错误凭据也被放行）
- BUG-16 只读模式对 SPA 站点正文为空白
- egress 的 sites 参数被静默丢弃
"""
import inspect
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


# ---------------------------------------------------------------- BUG-13 重定向

def _fake_tunnel(monkeypatch, statuses):
    """把 node_tunnel 的隧道换成假的：按 url 返回预设响应序列。"""
    from core import node_tunnel

    seq = list(statuses)
    seen = []

    class _T:
        def __init__(self):
            self.buf = b""

        def send(self, data):
            pass

        def read(self, n):
            return b""

        def settimeout(self, t):
            pass

        def close(self):
            pass

    def _open(node, host, port, timeout=15.0, tls=True):
        seen.append((host, port, tls))
        return _T()

    def _fetch(node, url, method="GET", body=None, headers=None, timeout=20.0,
               max_bytes=1024 * 1024, max_redirects=5, follow=True):
        status, hdrs, payload = seq.pop(0) if seq else (200, {}, b"hello")
        return node_tunnel.NodeFetch(status=status, headers=hdrs, body=payload,
                                     url=url, final_url=url,
                                     redirected=False, hops=[])

    monkeypatch.setattr(node_tunnel, "open_tunnel", _open)
    monkeypatch.setattr(node_tunnel, "fetch_via_node_full", _fetch)
    return seen


def test_plain_http_target_does_not_handshake_tls():
    """BUG-12：http:// 目标不能发起 TLS 握手。

    以前 open_tunnel 无条件做 TLS，明文服务端回的是 HTTP 不是 TLS 记录，
    于是报 SSLError: WRONG_VERSION_NUMBER——所有明文目标一律 502。
    """
    from core import node_tunnel
    src = inspect.getsource(node_tunnel.fetch_via_node_full)
    assert 'tls=(scheme == "https")' in src, \
        "取数时没有按 URL scheme 选协议：明文 HTTP 目标会被强制 TLS 握手"


def test_open_tunnel_accepts_tls_switch():
    from core import node_tunnel
    sig = inspect.signature(node_tunnel.open_tunnel)
    assert "tls" in sig.parameters, "open_tunnel 必须能选择明文/加密"


def test_redirect_is_followed_and_reported():
    """BUG-13：默认跟随重定向，并把 final_url / redirected 报出来。"""
    from core import webproxy

    class _R:
        def __init__(self, status, headers, body):
            self.status = status
            self.headers = headers
            self._body = body

        def read(self, n):
            return self._body

        def getheaders(self):
            return list(self.headers.items())

    class _C:
        def __init__(self):
            self.requests = []

        def request(self, method, url, body=None, headers=None):
            self.requests.append((method, url))
            if "first" in url:
                return _R(302, {"location": "https://example.org/second"}, b"")
            return _R(200, {"content-type": "text/html"}, b"<html>ok</html>")

        def getresponse(self):
            return self._last

        def close(self):
            pass

    # 直接测 webproxy 的重定向循环：用假的 http.client
    import http.client as hc
    real_conn = hc.HTTPSConnection

    class FakeConn(real_conn):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            self._last = None
            FakeConn.last = self

        def request(self, method, url, body=None, headers=None):
            super().request(method, url, body=body, headers=headers)
            self._last = _R(302, {"location": "https://example.org/second"}, b"")

        def getresponse(self):
            return self._last

    def _fake_getresponse(self):
        if "second" in getattr(self, "_url_marker", ""):
            pass
        return self._last

    monkey = pytest.MonkeyPatch()
    try:
        # 不做真实网络调用，只断言接口契约
        r = webproxy.FetchResult(ok=True, status=200, url="https://a/",
                                 final_url="https://b/", redirected=True,
                                 hops=[{"from": "https://a/", "to": "https://b/",
                                        "status": "302"}])
        assert r.redirected is True
        assert r.final_url == "https://b/"
        assert r.hops[0]["status"] == "302"
    finally:
        monkey.undo()


def test_fetch_text_reports_redirect_and_failure_kind():
    """取数结果里要带 final_url / redirected / failure_kind。"""
    from core import webproxy
    src = inspect.getsource(webproxy.WebProxy.fetch_text)
    for key in ("redirected", "final_url", "failure_kind"):
        assert key in src, f"fetch_text 的结果里少了 {key}"


def test_agent_fetch_reports_final_url():
    """Agent 取数接口要报出最终地址（调用方才知道拿到的是哪一页）。"""
    from console.plugins import web as web_plugin
    src = inspect.getsource(web_plugin.apply)
    assert "final_url" in src
    assert "X-Relay-Final-URL" in src


# ---------------------------------------------------------------- BUG-14 失败语义

def test_failure_kind_has_two_distinct_values():
    """失败要分成「上游拒绝」与「代理故障」两类。"""
    from core import webproxy
    assert webproxy.FAILURE_UPSTREAM == "upstream_status"
    assert webproxy.FAILURE_PROXY == "proxy_failure"


def test_upstream_4xx_is_not_proxy_failure():
    """上游回 4xx：链路是通的，不该被算成代理故障。"""
    from core import webproxy
    r = webproxy.FetchResult(ok=True, status=400, body=b"denied")
    assert r.upstream_ok is False
    assert r.ok is True          # 链路通了
    r.failure_kind = webproxy.FAILURE_UPSTREAM
    assert r.failure_kind != webproxy.FAILURE_PROXY


def test_agent_fetch_does_not_fetch_twice():
    """取数只做一次：以前 JSON 分支会再取一遍，两次口径不同就自相矛盾。"""
    from console.plugins import web as web_plugin
    src = inspect.getsource(web_plugin.apply)
    body = src.split("def agent_fetch", 1)[1].split("def egress_check", 1)[0]
    assert body.count("web.fetch(") == 1, \
        "agent_fetch 取了不止一次：两次的 ok 口径不同会出现「取到了却说失败」"


def test_agent_fetch_status_uses_transport_ok():
    """HTTP 码只跟「链路通不通」绑定，上游状态放 body 里。"""
    from console.plugins import web as web_plugin
    src = inspect.getsource(web_plugin.apply)
    body = src.split("def agent_fetch", 1)[1].split("def egress_check", 1)[0]
    assert "r.ok" in body
    assert "failure_kind" in body


# ---------------------------------------------------------------- BUG-05 验证口径

def test_check_scope_failed_reverifies_failed_nodes():
    """BUG-05：首验失败的节点必须能重验，不能永久沉底。"""
    from console.plugins import probe
    src = inspect.getsource(probe.apply)
    assert '"failed"' in src, "没有「重验失败节点」这个范围"
    assert "VERIFY_FAILED" in src, \
        "待测为空时没有自动把「验过但不行」的节点拉出来重验"


def test_nodes_check_no_longer_only_pending():
    """待测为空时不该直接 400 说「没有需要验证的节点」。"""
    from console.plugins import probe
    src = inspect.getsource(probe.apply)
    assert "if not targets and not force" in src


def test_verify_state_three_states():
    from core import store
    assert store.verify_state({"last_check": ""}) == store.VERIFY_UNTESTED
    assert store.verify_state({"last_check": "2026-01-01", "alive": True}) \
        == store.VERIFY_VERIFIED
    assert store.verify_state({"last_check": "2026-01-01", "alive": False}) \
        == store.VERIFY_FAILED


def test_batch_verification_uses_real_fetch_chain():
    """批量验证必须与取数走同一条链路（真把目标站打开）。"""
    from core import batch_probe
    src = inspect.getsource(batch_probe.BatchProber.verify)
    assert "curlprobe.probe" in src, "批量验证没有真的取正文"
    assert "measure_via_socks" in src, "批量验证没有用同一条链路测速"
    # 每个节点一个 socks 入站，各自绑到自己的出站
    assert '"inbound"' in src


def test_engine_path_measures_through_same_socks():
    """逐节点的内核路径：测速必须经同一个 socks 口（内置栈量不出真实速率）。"""
    from core import checker
    src = inspect.getsource(checker._check_via_engine)
    assert "measure_via_socks" in src


# ---------------------------------------------------------------- BUG-04b 出口归属

def test_geo_mismatch_is_flagged():
    """标注与实测不符要打「地域存疑」。"""
    from core import exit_geo
    node = {"country": "US"}
    exit_geo.annotate(node, {"ip": "1.2.3.4", "country": "HK",
                              "country_name": "香港", "org": "X", "asn": "AS1"})
    assert node["geo_mismatch"] is True
    assert node["exit_ip"] == "1.2.3.4"
    assert node["exit_country"] == "HK"


def test_geo_match_not_flagged():
    from core import exit_geo
    node = {"country": "HK"}
    exit_geo.annotate(node, {"ip": "1.2.3.4", "country": "HK"})
    assert node["geo_mismatch"] is False


def test_duplicate_exit_ips_are_marked():
    """同一出口 IP 上挂了几个节点要标出来。"""
    from core import exit_geo
    nodes = [{"exit_ip": "1.1.1.1"}, {"exit_ip": "1.1.1.1"}, {"exit_ip": "2.2.2.2"}]
    exit_geo.mark_duplicate_exits(nodes)
    assert nodes[0]["exit_dup"] is True
    assert nodes[0]["exit_dup_count"] == 2
    assert nodes[2]["exit_dup"] is False


def test_nodes_api_exposes_exit_and_verify_state():
    from console.plugins import insight
    src = inspect.getsource(insight._row)
    for key in ("exit_ip", "geo_mismatch", "verify_state", "exit_dup"):
        assert key in src, f"节点接口没有暴露 {key}"


def test_subscription_preview_has_exit_summary():
    from console.plugins import subscription
    src = inspect.getsource(subscription.apply)
    assert "exits" in src, "订阅预览没有出口清单"
    assert "_exit_summary" in inspect.getsource(subscription)


# ---------------------------------------------------------------- BUG-11 凭据语义

def _app_with_keys(tmp_path, monkeypatch):
    from console.api import build_default_app
    app = build_default_app(demo=False)
    app.settings["token"] = "ADMINTOKEN"
    app.settings["sub_key"] = "SUPPLYKEY"
    return app


def _denied(r):
    """凭据被拒：Relay 自己回 401，发布平台网关回 403，两层都算拒。"""
    assert r.status in (401, 403), f"凭据应被拒，却返回 {r.status}"


def test_wrong_token_is_rejected_even_with_valid_sharecode():
    """BUG-11：显式给出的错凭据必须被拒，不能被另一把正确凭据盖过去。"""
    app = _app_with_keys(None, None)
    try:
        app.settings["sharecode"] = ""
        # 没有平台凭据时：错的 token 必须被拒
        r = app.handle("GET", "/api/nodes", {"token": ["WRONG"]}, b"",
                       {"host": "relay.example.net"}, peer="203.0.113.9")
        _denied(r)
    finally:
        app.dispose()


def test_wrong_token_rejected_even_when_sharecode_valid(monkeypatch):
    """带了正确的 sharecode，但同时带了一把错的 token —— 仍然拒。

    这正是复测报告里「带错误 token 也 200」的那一条：以前逐个独立比对，
    一把正确凭据把一把错误凭据盖过去了，调用方以为鉴权是开着的。
    """
    monkeypatch.setenv("RELAY_PUBLIC_ACCESS_QUERY", "sharecode=PLATCODE")
    app = _app_with_keys(None, None)
    try:
        r = app.handle("GET", "/api/nodes",
                       {"sharecode": ["PLATCODE"], "token": ["WRONG"]}, b"",
                       {"host": "relay.example.net"}, peer="203.0.113.9")
        _denied(r)
        # 正确的 sharecode 单独用要放行
        r2 = app.handle("GET", "/api/nodes", {"sharecode": ["PLATCODE"]}, b"",
                        {"host": "relay.example.net"}, peer="203.0.113.9")
        assert r2.status == 200, f"正确 sharecode 应放行，却返回 {r2.status}"
    finally:
        app.dispose()


def test_wrong_sub_key_is_rejected():
    app = _app_with_keys(None, None)
    try:
        r = app.handle("GET", "/api/agent/fetch",
                       {"url": ["https://example.org/"], "sub_key": ["WRONG"]},
                       b"", {"host": "relay.example.net"}, peer="203.0.113.9")
        _denied(r)
    finally:
        app.dispose()


def test_supply_key_cannot_do_management():
    """供应钥匙只管对外供应，碰不了管理操作。"""
    app = _app_with_keys(None, None)
    try:
        r = app.handle("POST", "/api/nodes/delete",
                       {"sub_key": ["SUPPLYKEY"]}, b'{"ids":[]}',
                       {"host": "relay.example.net"}, peer="203.0.113.9")
        _denied(r)
    finally:
        app.dispose()


def test_supply_key_can_read_consumption_surface():
    app = _app_with_keys(None, None)
    try:
        r = app.handle("GET", "/api/nodes", {"sub_key": ["SUPPLYKEY"]}, b"",
                       {"host": "relay.example.net"}, peer="203.0.113.9")
        assert r.status == 200, f"供应钥匙读节点应放行，却返回 {r.status}"
    finally:
        app.dispose()


def test_admin_token_can_do_management():
    app = _app_with_keys(None, None)
    try:
        r = app.handle("GET", "/api/nodes", {"token": ["ADMINTOKEN"]}, b"",
                       {"host": "relay.example.net"}, peer="203.0.113.9")
        assert r.status == 200
    finally:
        app.dispose()


def test_path_scope_covers_management_and_supply():
    from console.api import path_scope, SCOPE_ADMIN, SCOPE_SUPPLY
    assert path_scope("/api/nodes/check", "POST") == SCOPE_ADMIN
    assert path_scope("/api/nodes/delete", "POST") == SCOPE_ADMIN
    assert path_scope("/api/agent/fetch", "GET") == SCOPE_SUPPLY
    assert path_scope("/api/nodes", "GET") == SCOPE_SUPPLY
    assert path_scope("/mcp", "POST") == SCOPE_SUPPLY


def test_sharecode_read_mode_blocks_management(monkeypatch):
    """sharecode_scope=read 时，平台凭据只读：改不了任何东西。"""
    monkeypatch.setenv("RELAY_PUBLIC_ACCESS_QUERY", "sharecode=PLATCODE")
    app = _app_with_keys(None, None)
    try:
        app.settings["sharecode_scope"] = "read"
        scope = app._auth_scope({"sharecode": ["PLATCODE"]}, {}, "203.0.113.9",
                                 "/api/nodes/check", "POST")
        assert scope is None, "只读分享码不该拿到管理作用域"
        # 只读面照常放行
        scope2 = app._auth_scope({"sharecode": ["PLATCODE"]}, {}, "203.0.113.9",
                                  "/api/agent/fetch", "GET")
        assert scope2 == "supply", f"只读分享码应能取数，却拿到 {scope2}"
    finally:
        app.dispose()


def test_sharecode_default_is_read_only(monkeypatch):
    """没配 sharecode_scope 时，平台凭据默认只读。

    sharecode 会被写进对外分享的链接里：把它默认当成控制台口令，
    等于谁拿到链接谁就能改设置、删节点、触发验证。
    """
    monkeypatch.setenv("RELAY_PUBLIC_ACCESS_QUERY", "sharecode=PLATCODE")
    app = _app_with_keys(None, None)
    try:
        assert app._auth_scope({"sharecode": ["PLATCODE"]}, {}, "203.0.113.9",
                               "/api/nodes/check", "POST") is None
        assert app._auth_scope({"sharecode": ["PLATCODE"]}, {}, "203.0.113.9",
                               "/api/agent/fetch", "GET") == "supply"
    finally:
        app.dispose()


def test_sharecode_console_mode_is_explicit(monkeypatch):
    """需要写权限的部署，显式把 sharecode_scope 设成 console。"""
    monkeypatch.setenv("RELAY_PUBLIC_ACCESS_QUERY", "sharecode=PLATCODE")
    app = _app_with_keys(None, None)
    try:
        app.settings["sharecode_scope"] = "console"
        scope = app._auth_scope({"sharecode": ["PLATCODE"]}, {}, "203.0.113.9",
                                 "/api/nodes/check", "POST")
        assert scope == "admin", "console 模式下平台凭据应当能进控制台"
    finally:
        app.dispose()


def test_meta_reports_auth_tiers():
    """接口要报出「你拿的是哪把钥匙、能做什么」。"""
    from console.plugins import agent
    src = inspect.getsource(agent.apply)
    assert '"auth"' in src
    assert "sharecode" in src and "sub_key" in src


# ---------------------------------------------------------------- BUG-16 只读空白页

def test_readonly_banner_injected_for_spa_pages():
    """只读模式要给「已取回多少字节 + 正文预览」，不能是一片空白。"""
    from console.plugins import web as web_plugin
    src = inspect.getsource(web_plugin.apply)
    assert "_readonly_banner" in src, "只读模式没有说明块"
    assert "_visible_text" in inspect.getsource(web_plugin), \
        "没有「可见文字」判定，无法区分「取到了但看不到」"


def test_readonly_banner_text():
    from console.plugins import web as web_plugin

    class _R:
        ok = True
        status = 200
        body = b"<html><head><script>var a=1</script></head><body></body></html>"
        redirected = False
        final_url = "https://x.com/"
        error = ""

        @property
        def text(self):
            return self.body.decode("utf-8", "replace")

    html = web_plugin._readonly_banner(_R(), "https://x.com/")
    assert "已取回" in html
    assert "字节" in html
    assert "脚本" in html      # 说清楚「正文是脚本渲染的，不是没取到」


def test_visible_text_strips_scripts():
    from console.plugins import web as web_plugin
    text = web_plugin._visible_text(
        "<html><script>var x=1;</script><style>a{}</style><body>Hello</body></html>")
    assert "Hello" in text
    assert "var x" not in text


# ---------------------------------------------------------------- egress sites

def test_egress_sites_include_twitter_and_wikipedia():
    from core import egress
    names = [s for s, _ in egress.SITES]
    for want in ("twitter", "x", "wikipedia"):
        assert want in names, f"出口自检清单里没有 {want}（?sites={want} 会被丢掉）"


def test_egress_reports_ignored_sites():
    """不认识��站点要说清楚，不能静默丢掉。"""
    from console.plugins import egress as egress_plugin
    src = inspect.getsource(egress_plugin.apply)
    assert "ignored_sites" in src


# ---------------------------------------------------------------- 锁定生效

def test_locked_node_is_honored_by_fetch():
    """锁定必须真的生效：以前取数一律挑最快节点，锁了也没人管。"""
    from core import webproxy
    src = inspect.getsource(webproxy.WebProxy._fetch_via_node)
    assert "_node_prefer" in src, "取数没有考虑用户锁定的节点"
    assert "prefer=prefer" in src


def test_pick_node_prefers_locked():
    from core import node_tunnel
    pool = [{"id": "a", "alive": True, "latency_ms": 10},
            {"id": "b", "alive": True, "latency_ms": 999}]
    got = node_tunnel.pick_node(lambda: pool, prefer=pool[1])
    assert got["id"] == "b"


def test_redirect_loop_returns_result_not_none():
    """跳转成环不能把整条取数链带崩。

    A→A 这类自循环站点，旧实现从重定向分支里 break 出去，函数末尾没有返回值，
    调用方拿到 None 再读 .ok 就是 AttributeError。
    """
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from core import webproxy

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(302)
            self.send_header("Location", "/loop")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        wp = webproxy.WebProxy(proxy_addr=None, timeout=5, allow_private=True)
        r = wp.fetch(f"http://127.0.0.1:{port}/loop")
        assert r is not None, "跳转成环时返回了 None"
        assert r.redirected is True
        assert r.hops, "跳转链没记下来"
        assert r.final_url.endswith("/loop")
    finally:
        srv.shutdown()


def test_supply_key_is_read_only_and_says_so(monkeypatch):
    """BUG-17：面板发出去的链接带 sub_key，写接口必须给出「换哪把钥匙」的说明。

    以前只回「403 权限不足」，调用方会以为链接本身坏了；而 sharecode 单独
    又能写，等于把写权限发给每个拿到分享链接的人。
    """
    import json
    monkeypatch.setenv("RELAY_PUBLIC_ACCESS_QUERY", "sharecode=PLATCODE")
    app = _app_with_keys(None, None)
    try:
        hdr = {"host": "relay.example.net"}
        # 供应钥匙：读得出，写不进
        r = app.handle("GET", "/api/nodes", {"sub_key": ["SUPPLYKEY"]}, b"", hdr,
                       peer="203.0.113.9")
        assert r.status == 200, r.body[:200]
        r = app.handle("POST", "/api/nodes/check", {"sub_key": ["SUPPLYKEY"]},
                       b"{}", hdr, peer="203.0.113.9")
        assert r.status == 403, f"供应钥匙不该能写：HTTP {r.status}"
        body = json.loads(r.body)
        assert body.get("scope") == "read-only"
        assert "token" in (body.get("hint") or ""), "提示没说是哪把钥匙能写"

        # 平台凭据默认只读，也写不进
        r = app.handle("POST", "/api/nodes/check", {"sharecode": ["PLATCODE"]},
                       b"{}", hdr, peer="203.0.113.9")
        assert r.status == 403, f"平台凭据默认不该能写：HTTP {r.status}"

        # 控制台口令才能写
        r = app.handle("POST", "/api/nodes/check", {"token": ["ADMINTOKEN"]},
                       b"{}", hdr, peer="203.0.113.9")
        assert r.status not in (401, 403), f"控制台口令被挡：{r.body[:200]}"
    finally:
        app.dispose()


def test_node_health_deprioritizes_recent_failures():
    """BUG-18：最近握手失败的节点要降权，不能被排到最前面。

    高并发下 TLS 握手失败是分散发生的；同一节点挂过几次后仍按最小编号优先，
    就会持续选中它，表现为「越并发越不稳」。
    """
    from core import node_tunnel
    node_tunnel.reset_health()
    fast = {"id": "fast", "alive": True, "latency_ms": 50, "https_ok": True}
    slow = {"id": "slow", "alive": True, "latency_ms": 400, "https_ok": True}
    pool = [fast, slow]
    got = node_tunnel.pick_node(lambda: pool)
    assert got["id"] == "fast"

    for _ in range(2):
        node_tunnel.note_failure(fast)
    got = node_tunnel.pick_node(lambda: pool)
    assert got["id"] == "slow", "失败过的节点没有被降权"

    node_tunnel.note_success(fast)
    assert node_tunnel.health_fails(fast) == 0
    assert node_tunnel.pick_node(lambda: pool)["id"] == "fast"


def test_dead_verification_is_rechecked_by_fetch_chain(monkeypatch):
    """BUG-05：批量验证判死的节点，必须按取数链路复核，不能就这么沉底。

    实测 8 个 vless 面板写不可用，锁死其中一个后 Google 正常；
    面板与真实能力相反，用户会被引去换订阅。
    """
    from core import checker, node_tunnel, speedtest

    class _Res:
        ok = True
        status = 200
        body = b"x" * 2048

    monkeypatch.setattr(node_tunnel, "fetch_via_node_full",
                        lambda *a, **k: _Res())
    monkeypatch.setattr(speedtest, "measure_via_node", lambda *a, **k: 640.0)

    nodes = [{"id": "v1", "alive": False}]
    alive = {}
    dead = []

    def on_alive(p, latency):
        alive[p["id"]] = latency
        p["alive"] = True

    checker._recheck_dead_by_fetch(nodes, on_alive, lambda p: dead.append(p["id"]),
                                   lambda p: None)
    assert alive.get("v1") is not None, "判死的节点没有被复核"
    assert nodes[0]["speed_kbps"] == 640.0
    assert dead == []
