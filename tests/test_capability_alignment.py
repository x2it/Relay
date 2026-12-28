# -*- coding: utf-8 -*-
"""能力对齐的回归守卫。

审计 v3.12.11 时发现的三处能力对齐缺口，都用断言钉住：

① relay.pac 是唯一「只读 query」能力却没有 ui 面与面板——而 PAC 恰恰是
   第三方接入最实用的能力之一（浏览器自动代理配置）。
② relay.pac 写死 127.0.0.1：PAC 里写着回环地址，浏览器会往自己机器的
   回环发请求，那里什么都没有。别的机器拿到这份 PAC 必然连不上。
③ 订阅统计只有总量与最近一次 UA，看不出「谁在用」——把订阅转发给别人
   之后，最想知道的就是这个。

另外把「出口 IP 要能被看到」也钉住：用户判断「我现在是哪个 IP、
这个 IP 是不是被站点拉黑了、能不能换一个」，都得先知道 IP 是什么。
"""
import inspect
import os
import sys


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def _app():
    from console.api import build_default_app
    app = build_default_app(demo=True)
    app.settings["token"] = "TESTTOKEN"
    app.settings["sub_key"] = "SUBKEY123"
    return app


def _hdr(host="relay.example.net"):
    return {"host": host, "x-forwarded-proto": "https",
            "authorization": "Bearer TESTTOKEN"}


def test_every_query_capability_has_ui_surface():
    """只读 query 能力都必须有 ui 面：面板是能力的可视化出口，缺了等于能力
    只在 API 层存在，Web 控制台上看不到。"""
    from console.api import build_default_app
    app = build_default_app(demo=True)   # 能力在插件 apply 时注册
    try:
        from core import capabilities as caps
        missing = []
        for cap in caps.REGISTRY.list():
            if cap.kind != "query":
                continue
            if "ui" not in (cap.surfaces or ()):
                missing.append(cap.id)
        assert not missing, f"这些只读能力缺 ui 面：{missing}"
    finally:
        app.dispose()


def test_pac_capability_has_ui_panel():
    """relay.pac 必须有面板定义，且面板里的代理地址字段可用。"""
    from console.api import build_default_app
    app = build_default_app(demo=True)   # 加载插件，能力才会注册
    try:
        from core import capabilities as caps
        cap = caps.REGISTRY.get("relay.pac")
        assert cap is not None, "relay.pac 不存在"
        assert "ui" in (cap.surfaces or ()), "relay.pac 缺 ui 面"
        assert cap.ui, "relay.pac 缺面板定义"
        assert any(b.get("type") == "code" for b in cap.ui), \
            "relay.pac 面板应有 code 型（PAC 脚本是长文本）"
    finally:
        app.dispose()
    assert "ui" in (cap.surfaces or ()), "relay.pac 缺 ui 面"
    assert cap.ui, "relay.pac 缺面板定义"
    assert any(b.get("type") == "code" for b in cap.ui), \
        "relay.pac 面板应有 code 型（PAC 脚本是长文本）"


def test_pac_uses_visitor_host_not_loopback():
    """PAC 里的代理地址必须是访问者此刻用的主机，不能写死 127.0.0.1。"""
    app = _app()
    try:
        r = app.handle("GET", "/api/v1/call/relay.pac", {}, b"",
                       _hdr("relay.example.net"), peer="203.0.113.9")
        assert r.status == 200, f"HTTP {r.status}：{r.body[:200]}"
        import json
        data = json.loads(r.body).get("data") or {}
        pac = data.get("pac") or ""
        assert "relay.example.net" in pac, f"PAC 里没有访问者主机：{pac[:120]}"
        assert "127.0.0.1" not in pac, f"PAC 里仍是回环地址：{pac[:120]}"
    finally:
        app.dispose()


def test_pac_keeps_loopback_for_local_access():
    """本机访问时仍给回环地址：PAC 是给本机浏览器用的，写公网域名反而错。"""
    app = _app()
    try:
        r = app.handle("GET", "/api/v1/call/relay.pac", {}, b"",
                       _hdr("127.0.0.1:8765"), peer="127.0.0.1")
        assert r.status == 200
        import json
        data = json.loads(r.body).get("data") or {}
        assert "127.0.0.1" in (data.get("pac") or ""), \
            "本机访问的 PAC 应指向回环地址"
    finally:
        app.dispose()


def test_subscription_stats_have_client_dimension():
    """订阅统计要有「按客户端」维度，否则看不出谁在用这把钥匙。"""
    import core.subserve as ss
    for ua in ("clash-verge/v1.5.0", "Shadowrocket/2.2.30",
               "curl/8.5.0", "python-requests/2.31"):
        ss.record(ua, "clash")
    st = ss.stats()
    assert "by_client" in st, "统计里没有 by_client 维度"
    clients = st["by_client"]
    assert clients, "by_client 是空的"
    labels = set(clients.keys())
    for expect in ("Clash Verge", "Shadowrocket", "curl"):
        assert expect in labels, f"客户端归一化没认出 {expect}：{labels}"


def test_client_label_normalises_versions():
    """同一类客户端的不同版本要归成同一行，不能按 UA 全文裂开。"""
    from core.subserve import client_label
    a = client_label("clash-verge/v1.5.0 (Windows)")
    b = client_label("clash-verge/v1.6.2 (macOS)")
    assert a == b, f"同客户端不同版本没归一：{a} vs {b}"
    assert "1.5.0" not in a and "1.6.2" not in b, f"标签里带了版本号：{a}"


def test_exit_ip_is_reported():
    """出口自检要能报出当前出口的公网 IP。"""
    from core import egress
    assert hasattr(egress, "detect_exit_ip"), "缺 detect_exit_ip"
    src = inspect.getsource(egress.verify)
    assert "detect_exit_ip" in src, "verify 没有调用出口 IP 探测"
    # Report 要带这两个字段
    rep = egress.Report(proxy="")
    assert hasattr(rep, "exit_ip") and hasattr(rep, "exit_ip_error"), \
        "Report 缺 exit_ip / exit_ip_error"
    d = rep.to_dict()
    assert "exit_ip" not in d or isinstance(d.get("exit_ip"), str)


def test_blocked_sites_advise_switching_exit():
    """站点按 IP 拒绝时，建议要指向「换出口」而不是泛泛的「重试」——
    这两件事处置完全不同：换节点 vs 等。"""
    from core import egress
    rep = egress.Report(proxy="http://x")
    rep.items = [egress.SiteResult(site="facebook", url="https://facebook.com/",
                                   status=403, blocked=True)]
    advice = rep.advice()
    assert "出口" in advice, f"建议没提换出口：{advice}"
