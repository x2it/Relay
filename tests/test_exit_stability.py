# -*- coding: utf-8 -*-
"""出口稳定性与参数对齐的回归守卫。

这一批断言覆盖三件事：

① 节点健康记忆（sticky）与同入口端口漂移（siblings）：
   出口侧随机 RST 时，「刚成功过的节点优先复用」与「同入口换端口重试」
   是把成功率拉回可用水平的两个手段，它们的判定口径必须稳定。

② 出口控制参数（node / strict / drift）在四端口径一致：
   HTTP 接口、CLI、MCP 都要能表达「固定出口」「锁死不换端口」
   「允许同入口漂移」这三种语义，参数名与语义都不能各写一套。

③ 订阅参数（mode / domains / all / limit / controller）在 HTTP、CLI、MCP
   三处同名同义，且 selective 模式确实按白名单分流。
"""
from __future__ import annotations

import inspect
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


# ---------------- sticky：最近成功过的节点优先复用 ----------------

def test_recently_good_reflects_success_and_failure():
    from core import node_tunnel

    node_tunnel.reset_health()
    node = {"id": "n1", "ip": "1.2.3.4", "port": 443, "protocol": "ss"}
    assert not node_tunnel.recently_good(node)
    node_tunnel.note_success(node)
    assert node_tunnel.recently_good(node)
    # 一旦失败就撤掉 sticky：刚炸过的节点不能继续被顶到最前面
    node_tunnel.note_failure(node)
    assert not node_tunnel.recently_good(node)


def test_sticky_survives_for_other_nodes():
    from core import node_tunnel

    node_tunnel.reset_health()
    a = {"id": "a", "ip": "1.1.1.1", "port": 1}
    b = {"id": "b", "ip": "2.2.2.2", "port": 2}
    node_tunnel.note_success(a)
    node_tunnel.note_failure(b)
    assert node_tunnel.recently_good(a)
    assert not node_tunnel.recently_good(b)
    node_tunnel.reset_health()


# ---------------- siblings：同入口同凭据的其他端口 ----------------

def _n(port, alive=True, latency=100, password="pw"):
    return {"id": f"id{port}", "ip": "9.9.9.9", "port": port,
            "protocol": "ss", "alive": alive, "latency_ms": latency,
            "config": {"method": "aes-256-gcm", "password": password}}


def test_siblings_only_same_entry_and_same_credential():
    from core import node_tunnel

    node_tunnel.reset_health()
    pool = [_n(100), _n(101), _n(102, password="other"),
            {"id": "x", "ip": "8.8.8.8", "port": 200, "protocol": "ss",
             "alive": True, "config": {"method": "aes-256-gcm",
                                       "password": "pw"}}]
    out = node_tunnel.siblings_for(_n(100), lambda: pool, limit=8)
    ports = sorted(p["port"] for p in out)
    assert ports == [101], "同入口同凭据且未死的其它端口才算兄弟节点"
    node_tunnel.reset_health()


def test_siblings_exclude_dead_nodes_and_self():
    from core import node_tunnel

    node_tunnel.reset_health()
    pool = [_n(100), _n(101, alive=False), _n(102)]
    out = node_tunnel.siblings_for(_n(100), lambda: pool, limit=8)
    assert [p["port"] for p in out] == [102]
    node_tunnel.reset_health()


def test_siblings_respect_limit():
    from core import node_tunnel

    node_tunnel.reset_health()
    pool = [_n(100)] + [_n(200 + i) for i in range(5)]
    out = node_tunnel.siblings_for(_n(100), lambda: pool, limit=2)
    assert len(out) == 2
    node_tunnel.reset_health()


def test_siblings_survive_broken_pool_getter():
    from core import node_tunnel

    def boom():
        raise RuntimeError("pool 不可用")

    assert node_tunnel.siblings_for(_n(100), boom, limit=2) == []


# ---------------- 出口控制参数：HTTP / CLI / MCP 口径一致 ----------------

def _web_source():
    import console.plugins.web as web
    return inspect.getsource(web)


def test_http_fetch_accepts_node_strict_and_drift():
    src = _web_source()
    for token in ("strict_exit", "drift_sibling", "node=chosen_exit"):
        assert token in src, f"HTTP 取数接口应支持 {token}"


def test_drift_is_a_three_state_parameter():
    """drift 必须是三态：不给=按默认，1=强制允许，0=强制禁止。

    两态会把「未指定」和「显式禁止」混为一谈，调用方无法表达
    「这条线只走原端口」——而这正是对端口有要求的场景。
    """
    import inspect
    import console.plugins.web as web

    src = inspect.getsource(web)
    assert "drift_sibling = None" in src, "drift 应能表达「未指定」"
    assert 'in ("1", "true", "yes", "on")' in src
    assert 'in ("0", "false", "no", "off")' in src


def test_webproxy_drift_parameter_defaults_to_none():
    from core import webproxy

    sig = inspect.signature(webproxy.WebProxy.fetch)
    assert sig.parameters["drift_sibling"].default is None
    sig2 = inspect.signature(webproxy.WebProxy._fetch_via_node)
    assert sig2.parameters["drift_sibling"].default is None


def test_strict_exit_forbids_sibling_drift_even_if_requested():
    """strict_exit=1 时即便显式要求漂移也不能漂移。"""
    import inspect
    from core import webproxy

    src = inspect.getsource(webproxy.WebProxy._fetch_via_node)
    assert "and not strict_exit" in src, "strict_exit 必须能压住漂移"


def test_fixed_exit_candidates_include_siblings():
    """锁定出口时，候选梯队必须包含同入口兄弟端口。"""
    import inspect
    from core import webproxy

    src = inspect.getsource(webproxy.WebProxy._fetch_via_node)
    assert "siblings_for" in src
    assert "candidates = ([primary] + siblings)" in src, \
        "候选序列应包含原地与兄弟端口"


def test_cli_fetch_exposes_node_strict_drift():
    from relayctl import __main__ as cli

    src = inspect.getsource(cli.cmd_fetch)
    for token in ("node", "strict_exit", "drift"):
        assert token in src, f"CLI 取数应支持 {token}"


def test_cli_sub_exposes_subscription_params():
    from relayctl import __main__ as cli

    src = inspect.getsource(cli.cmd_sub)
    for token in ("mode", "domains", "all", "limit", "controller"):
        assert token in src, f"CLI 订阅应支持 {token}"


def test_mcp_fetch_schema_exposes_node_strict_drift():
    from relayctl import mcp

    tool = next(t for t in mcp.TOOLS if t["name"] == "relay_fetch")
    props = tool["inputSchema"]["properties"]
    for key in ("url", "node", "strict", "drift"):
        assert key in props, f"MCP relay_fetch 应声明 {key}"


def test_mcp_fetch_passes_exit_controls_to_api():
    from relayctl import mcp

    src = inspect.getsource(mcp.call_tool)
    for token in ("strict_exit", "drift"):
        assert token in src, f"MCP 取数应把 {token} 传给后端"


def test_mcp_subscription_schema_exposes_params():
    from relayctl import mcp

    tool = next(t for t in mcp.TOOLS if t["name"] == "relay_subscription_export")
    props = tool["inputSchema"]["properties"]
    for key in ("target", "mode", "domains", "all", "limit", "controller"):
        assert key in props, f"MCP 订阅应声明 {key}"


def test_mcp_fetch_prefers_body_channel_to_dodge_gateway_check():
    """公网部署时网关只校验 query 里的 url 参数，MCP 必须优先走请求体。"""
    from relayctl import mcp

    src = inspect.getsource(mcp._fetch_via_api)
    assert "post(" in src, "MCP 取数应优先用 POST 请求体通道"


# ---------------- 订阅参数：HTTP 侧语义 ----------------

def _call(app, method, path, query=None, body=b"", headers=None):
    return app.handle(method, path, query or {}, body, headers or {})


def test_sub_params_parse_mode_domains_all_limit_controller():
    from console.plugins.subscription import _params

    p = _params({"query": {"mode": "selective",
                           "domains": "okx.com,binance.com",
                           "all": "1", "limit": "24",
                           "controller": "127.0.0.1:9090"},
                 "body": b"", "headers": {}})
    assert p["mode"] == "selective"
    assert p["proxy_domains"] == "okx.com,binance.com"
    assert p["all"] is True
    assert p["external_controller"] == "127.0.0.1:9090"
    assert p["max_latency_ms"] == 0 and p["min_speed_kbps"] == 0.0, \
        "显式 all/limit 时不应再按默认门槛裁剪"


def test_sub_params_default_mode_is_all():
    from console.plugins.subscription import _params

    p = _params({"query": {}, "body": b"", "headers": {}})
    assert p["mode"] == "all"


def test_sub_params_reject_unknown_mode():
    from console.plugins.subscription import _params

    p = _params({"query": {"mode": "bogus"}, "body": b"", "headers": {}})
    assert p["mode"] == "all"


def test_sub_params_limit_relaxes_quality_threshold():
    from console.plugins.subscription import _params

    p = _params({"query": {"limit": "24"}, "body": b"", "headers": {}})
    assert p["top"] == 24
    assert p["max_latency_ms"] == 0 and p["min_speed_kbps"] == 0.0


def test_sub_params_explicit_quality_keeps_threshold():
    from console.plugins.subscription import _params

    p = _params({"query": {"limit": "24", "max_latency": "800"},
                 "body": b"", "headers": {}})
    assert p["top"] == 24
    assert p["max_latency_ms"] == 800, "显式给了质量门槛时不应被 limit 覆盖"


def test_sub_preview_accepts_mode_domains():
    from console.api import build_default_app

    app = build_default_app(demo=True)
    try:
        r = _call(app, "GET", "/api/sub/preview",
                  {"target": ["clash"], "mode": ["selective"],
                   "domains": ["okx.com"]})
        assert r.status == 200
        d = json.loads(r.body)
        assert d.get("url"), "预览应给出订阅地址"
    finally:
        app.dispose()


# ---------------- 节点探测：test_url 按业务口径 ----------------

def test_check_batch_accepts_test_url():
    from core import checker

    sig = inspect.signature(checker.check_batch)
    assert "test_url" in sig.parameters
    sig2 = inspect.signature(checker.check_one)
    assert "test_url" in sig2.parameters


def test_nodes_check_api_rejects_bad_test_url():
    from console.api import build_default_app

    app = build_default_app(demo=True)
    try:
        r = _call(app, "POST", "/api/nodes/check",
                  {}, b'{"scope": "alive", "test_url": "not-a-url"}',
                  {"content-type": "application/json"})
        assert r.status == 400
        assert b"bad_test_url" in r.body
    finally:
        app.dispose()


def test_nodes_check_api_accepts_valid_test_url():
    from console.api import build_default_app

    app = build_default_app(demo=True)
    try:
        r = _call(app, "POST", "/api/nodes/check",
                  {}, b'{"scope": "alive", '
                     b'"test_url": "https://www.okx.com/api/v5/public/time"}',
                  {"content-type": "application/json"})
        # 请求被受理即可（真正探测会走网络，这里只看参数校验是否放行）
        assert r.status in (200, 400, 409, 429, 503), f"意外状态 {r.status}"
        assert b"bad_test_url" not in r.body
    finally:
        app.dispose()


# ---------------- 出口自检：每个目标独立选路 ----------------

def test_egress_verifies_each_site_independently():
    """7 个目标不能全压在一个节点上：节点抖一下就报成出口全挂。

    自检报告的是「我现在能不能上网」，它应当反映节点池的实际可用面，
    所以每个目标各自选路，允许落在不同节点上。
    """
    import inspect
    import console.plugins.egress as eg

    src = inspect.getsource(eg)
    assert "items = [one(site, url) for site, url in targets]" in src, \
        "自检应逐目标独立执行"
    assert "candidates = [node]" not in src, \
        "不应再把所有目标压在一个节点的候选序列上"


def test_egress_uses_the_shared_web_service():
    """自检要复用取数链路的选路与重试能力，而不是另写一套。"""
    import inspect
    import console.plugins.egress as eg

    src = inspect.getsource(eg)
    assert 'ctx.get("web")' in src, "自检应复用 web 服务"
    assert "web.fetch(" in src


def test_egress_report_records_per_site_exit_node():
    """每个目标要带上自己走的出口节点，便于核对结果来源。"""
    import inspect
    import console.plugins.egress as eg

    src = inspect.getsource(eg)
    assert '"exit_node"' in src


# ---------------- 引擎 DNS 口径：DNS 必须走隧道 ----------------

def _engine_cfg():
    from core import engine

    return engine.build_config({"protocol": "ss", "ip": "7.7.7.7", "port": 9000,
                                 "config": {"method": "aes-128-gcm",
                                            "password": "x"}}, 19999)


def test_engine_dns_queries_go_through_tunnel():
    cfg = _engine_cfg()
    dns = cfg.get("dns") or {}
    servers = dns.get("servers") or []
    remote = [s for s in servers if s.get("type") == "https"]
    assert remote, "应有 DoH 服务器"
    for s in remote:
        assert s.get("detour") == "relay-out", "DoH 必须经隧道，否则 DNS 仍被本地污染"


def test_engine_route_final_goes_through_tunnel():
    cfg = _engine_cfg()
    route = cfg.get("route") or {}
    assert route.get("final") == "relay-out"
