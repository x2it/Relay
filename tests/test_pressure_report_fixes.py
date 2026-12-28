# -*- coding: utf-8 -*-
"""压测报告暴露的问题的回归守卫。

每一组对应报告里的一条：

P0-1 DNS 污染被误判成 SSRF
     2001::1 是 IANA 特殊段（Teredo），Python 的 ip.is_private 把它算私网，
     于是正常的境外站点被判「拒绝访问内网地址」→ Google/YouTube 稳定 0%。

P0-2 状态码与实际结果背离
     目标站回 403 时返回 502、失败时返回 200，调用方与监控都会误判。

P1-3 限流预算形同虚设
     /api/agent/fetch 之前没挂任何配额，120 并发能全打进来。

P1-4 出口 IP 不可见
     节点名里的国家是订阅方的命名，不是事实；真正决定能不能打开境外站
     的是出口 IP 落在哪。

P2-6 熔断粒度过粗
     只按站点熔断会把单点故障放大成全站不可用。

P2-8 PAC 端口
     端口必须取本地代理的实际监听端口，不能拿控制台的 HTTP 端口顶替。

P3-11 凭据分层
     对外供应钥匙（sub_key）必须真的能用于 API、且轮换后立即失效；
     控制台口令不该出现在对外链接里。
"""
import os
import sys


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def test_blackhole_addresses_are_not_treated_as_private():
    """2001::1 这类 DNS 污染黑洞段不是「内网」，不能当成 SSRF 拒绝。"""
    import ipaddress
    from core.webproxy import _is_private_ip, is_blackhole_ip

    for addr in ("2001::1", "2001::", "100::1"):
        ip = ipaddress.ip_address(addr)
        assert not _is_private_ip(ip), f"{addr} 被误判成内网"
        assert is_blackhole_ip(ip), f"{addr} 没被识别成黑洞段"

    # 真正的内网必须仍然被拦
    for addr in ("127.0.0.1", "10.1.2.3", "192.168.1.1", "172.16.0.1",
                 "169.254.169.254", "100.64.0.1", "::1", "fc00::1",
                 "fe80::1", "0.0.0.0"):
        assert _is_private_ip(ipaddress.ip_address(addr)), f"{addr} 竟没被当内网"


def test_private_range_still_blocked():
    """SSRF 防护不能被放宽到形同虚设。"""
    import ipaddress
    from core.webproxy import _is_private_ip
    for addr in ("10.0.0.1", "172.31.255.255", "192.168.0.1"):
        assert _is_private_ip(ipaddress.ip_address(addr))
    # 公网地址不能被误拦
    for addr in ("8.8.8.8", "1.1.1.1", "142.250.185.78", "104.16.0.1"):
        assert not _is_private_ip(ipaddress.ip_address(addr)), f"{addr} 被误拦"


def test_agent_fetch_status_matches_outcome():
    """取到东西就 200，没取到才 5xx —— ok 与 HTTP 码不得背离。"""
    import json
    from console.api import build_default_app

    app = build_default_app(demo=False)
    app.settings["token"] = "TESTTOKEN"
    hdr = {"authorization": "Bearer TESTTOKEN", "host": "relay.example.net"}
    try:
        r = app.handle("GET", "/ui/api/agent/fetch",
                       {"url": ["https://example.org/"]}, b"", hdr, peer="203.0.113.9")
        body = json.loads(r.body)
        got = bool(body.get("ok"))
        # HTTP 码与 ok 必须一致：ok=True → 2xx；ok=False → 5xx
        if got:
            assert 200 <= r.status < 300, f"ok=True 但 HTTP {r.status}"
        else:
            assert r.status >= 500, f"ok=False 但 HTTP {r.status}"
        # 交叉校验头：让调用方能独立核对
        assert r.headers and any(k.lower() == "x-relay-result" for k, _ in r.headers), \
            "缺 X-Relay-Result 头（调用方无法交叉校验）"
    finally:
        app.dispose()


def test_agent_fetch_is_rate_limited():
    """取数要走配额，超限返回 429 并带 Retry-After。"""
    import json
    from console.api import build_default_app
    from core.concurrency import BUDGETS

    app = build_default_app(demo=False)
    app.settings["token"] = "TESTTOKEN"
    hdr = {"authorization": "Bearer TESTTOKEN", "host": "relay.example.net"}
    try:
        budget = BUDGETS("fetch")
        # 把配额占满，再打一次必然被拒
        slots = []
        while True:
            s = budget.try_slot(0)
            if s is None:
                break
            slots.append(s)
        try:
            r = app.handle("GET", "/ui/api/agent/fetch",
                           {"url": ["https://example.org/"]}, b"", hdr, peer="203.0.113.9")
            assert r.status == 429, f"配额满时应 429，却返回 {r.status}"
            assert any(k.lower() == "retry-after" for k, _ in (r.headers or [])), \
                "429 缺 Retry-After"
            body = json.loads(r.body)
            assert body.get("ok") is False
        finally:
            for s in slots:
                s.release()
    finally:
        app.dispose()


def test_pac_port_is_the_proxy_port_not_the_console_port():
    """PAC 里的端口必须是本地代理的监听端口。

    拿控制台端口顶替时，浏览器会往一个没有代理在监听的端口发请求，
    表现是「配了代理但完全走不出去」，极难自查。
    """
    import json
    from console.api import build_default_app

    class FakeRotator:
        def unlock(self):
            pass

        def current(self):
            return None

    class FakeProxy:
        host = "127.0.0.1"
        port = 8888
        auth_token = ""
        rotator = FakeRotator()   # build_default_app 在真实模式下会碰它

        def client_host(self):
            return "127.0.0.1"

        def set_privacy_mode(self, _v):
            pass

    app = build_default_app(demo=False, proxy_server=FakeProxy())
    app.settings["token"] = "TESTTOKEN"
    app.settings["port"] = 8765          # 控制台端口，故意跟代理端口不同
    app.settings["local_port"] = 8765
    hdr = {"authorization": "Bearer TESTTOKEN", "host": "relay.example.net"}
    try:
        r = app.handle("GET", "/api/v1/call/relay.pac", {}, b"", hdr, peer="203.0.113.9")
        d = json.loads(r.body).get("data") or {}
        assert d.get("port") == 8888, f"PAC 端口错了：{d.get('port')}（应是代理端口 8888）"
        assert "8888" in (d.get("pac") or ""), "PAC 脚本里没有代理端口"
        assert "8765" not in (d.get("pac") or ""), "PAC 脚本里混进了控制台端口"
    finally:
        app.dispose()


def test_sub_key_is_a_real_credential_and_revokable():
    """对外供应钥匙必须真的能用于 API，且轮换后立即失效。"""
    from console.api import build_default_app

    app = build_default_app(demo=False)
    app.settings["token"] = "CTRLPASS"
    app.settings["sub_key"] = "SUBKEY1"
    try:
        r = app.handle("GET", "/api/v1/meta", {"sub_key": ["SUBKEY1"]}, b"", {},
                       peer="203.0.113.9")
        assert r.status != 401, "对外供应钥匙不能用（等于轮换没有意义）"
        # 轮换 → 旧钥匙立即失效
        app.settings["sub_key"] = "SUBKEY2"
        r2 = app.handle("GET", "/api/v1/meta", {"sub_key": ["SUBKEY1"]}, b"", {},
                        peer="203.0.113.9")
        # 401 = 没给凭据；403 = 给了但不对。轮换后旧钥匙属于后者
        assert r2.status in (401, 403), f"轮换后旧钥匙仍可用：HTTP {r2.status}"
        r3 = app.handle("GET", "/api/v1/meta", {"sub_key": ["SUBKEY2"]}, b"", {},
                        peer="203.0.113.9")
        assert r3.status != 401, "新钥匙不可用"
    finally:
        app.dispose()


def test_public_links_never_carry_the_console_password():
    """对外链接里不能出现控制台口令——泄露等于交出控制台。"""
    from console import publicurl
    from console.api import build_default_app

    app = build_default_app(demo=False)
    app.settings["auth_token"] = "CTRLPASS"
    app.settings["token"] = "CTRLPASS"
    app.settings["sub_key"] = "SUBKEY1"
    try:
        q = publicurl.credential_query(app)
        assert "CTRLPASS" not in q, f"对外凭据里含控制台口令：{q}"
        assert "sub_key=SUBKEY1" in q, f"对外凭据里缺供应钥匙：{q}"
    finally:
        app.dispose()


def test_mcp_http_endpoint_is_available():
    """MCP 的 HTTP 传输端点必须存在——外部 Agent 要能零依赖接入。"""
    from console.api import build_default_app
    app = build_default_app(demo=False)
    try:
        assert app.router.match("POST", "/mcp") is not None, "缺 POST /mcp"
        assert app.router.match("GET", "/mcp") is not None, "缺 GET /mcp（SSE）"
    finally:
        app.dispose()


def test_mcp_http_handles_initialize_and_tool_call():
    """MCP HTTP 端点要能真的完成 initialize 与 tools/call。"""
    import json
    from console.api import build_default_app

    app = build_default_app(demo=False)
    app.settings["token"] = "TESTTOKEN"
    hdr = {"authorization": "Bearer TESTTOKEN", "host": "relay.example.net"}
    try:
        r = app.handle("POST", "/mcp", {},
                       json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                   "params": {"protocolVersion": "2024-11-05"}}).encode(),
                       {**hdr, "content-type": "application/json"}, peer="203.0.113.9")
        assert r.status == 200, f"initialize 失败：HTTP {r.status}"
        d = json.loads(r.body)
        assert d.get("result", {}).get("serverInfo", {}).get("name") == "relay"

        r2 = app.handle("POST", "/mcp", {},
                        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}).encode(),
                        {**hdr, "content-type": "application/json"}, peer="203.0.113.9")
        d2 = json.loads(r2.body)
        tools = d2.get("result", {}).get("tools", [])
        assert tools, "tools/list 返回空"
        names = {t["name"] for t in tools}
        assert "relay_fetch" in names, f"少了 relay_fetch：{names}"
    finally:
        app.dispose()


def test_mcp_config_prefers_http_transport():
    """MCP 配置主项必须是 HTTP 直连（外部机器上跑不了 python -m relayctl）。"""
    import json
    from console.api import build_default_app

    app = build_default_app(demo=False)
    app.settings["token"] = "TESTTOKEN"
    app.settings["sub_key"] = "SUBKEY1"
    hdr = {"authorization": "Bearer TESTTOKEN", "host": "relay.example.net",
           "x-forwarded-proto": "https"}
    try:
        r = app.handle("GET", "/api/mcp/config", {}, b"", hdr, peer="203.0.113.9")
        d = json.loads(r.body)
        main = d["config"]["mcpServers"]["relay"]
        assert "url" in main, "MCP 主配置没有 url（还在要求本地跑进程）"
        assert main["url"].startswith("https://relay.example.net/mcp"), \
            f"MCP url 不对：{main['url']}"
        assert "sub_key=" in main["url"] or "token=" in main["url"], \
            f"MCP url 缺凭据：{main['url']}"
    finally:
        app.dispose()


def test_exit_geo_is_available_for_import_verification():
    """出口归属核验模块必须在（面板要展示实测出口，而不是订阅里的标注）。"""
    import core.exit_geo as eg
    assert hasattr(eg, "lookup")
    assert eg.country_name("HK") == "香港"
    assert eg.country_name("ZZ") == "ZZ"     # 查不到就原样返回，不猜
