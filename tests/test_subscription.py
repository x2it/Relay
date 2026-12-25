# -*- coding: utf-8 -*-
"""订阅导出测试：结构合法性 + 各客户端语法 + 质量门槛。"""
import base64
import json

import pytest

from core import subscription as sub


@pytest.fixture()
def pool():
    return [
        {"ip": "1.1.1.1", "port": 8388, "protocol": "ss", "country": "HK",
         "alive": True, "https_ok": True, "latency_ms": 120, "speed_kbps": 300.0,
         "config": {"method": "aes-256-gcm", "password": "p@ss:wor d"}},
        {"ip": "2.2.2.2", "port": 443, "protocol": "vmess", "country": "JP",
         "alive": True, "https_ok": True, "latency_ms": 260, "speed_kbps": 120.0,
         "config": {"id": "11111111-2222-3333-4444-555555555555", "tls": True,
                    "sni": "cdn.example.com", "net": "ws",
                    "path": "/ws", "host": "cdn.example.com"}},
        {"ip": "3.3.3.3", "port": 443, "protocol": "vless", "country": "US",
         "alive": True, "https_ok": True, "latency_ms": 310, "speed_kbps": 80.0,
         "config": {"id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", "tls": True,
                    "reality": True, "sni": "www.apple.com",
                    "public_key": "PUBKEY", "short_id": "ab12",
                    "flow": "xtls-rprx-vision", "net": "tcp"}},
        {"ip": "4.4.4.4", "port": 443, "protocol": "trojan", "country": "SG",
         "alive": True, "https_ok": True, "latency_ms": 200, "speed_kbps": 200.0,
         "config": {"password": "tpass", "sni": "t.example.com"}},
        {"ip": "5.5.5.5", "port": 8080, "protocol": "http", "country": "CN",
         "alive": True, "https_ok": False, "latency_ms": 90, "speed_kbps": 50.0,
         "config": {}},
        {"ip": "6.6.6.6", "port": 1080, "protocol": "socks5", "country": "KR",
         "alive": True, "https_ok": True, "latency_ms": 400, "speed_kbps": 30.0,
         "config": {}},
        {"ip": "7.7.7.7", "port": 1080, "protocol": "socks4", "country": "KR",
         "alive": True, "https_ok": True, "latency_ms": 500, "speed_kbps": 10.0,
         "config": {}},
        {"ip": "8.8.8.8", "port": 8388, "protocol": "ss", "country": "DE",
         "alive": False, "https_ok": False, "latency_ms": 0, "speed_kbps": 0.0,
         "config": {"method": "aes-128-gcm", "password": "dead"}},
    ]


# ---------------- 筛选与排序 ----------------

def test_select_nodes_filters_dead_and_unsupported(pool):
    nodes, notes = sub.select_nodes(pool, target="clash")
    protos = {n["protocol"] for n in nodes}
    assert "socks4" not in protos          # mihomo 不支持 socks4
    assert all(n["alive"] for n in nodes)  # 死节点被过滤
    assert any("SOCKS4" in n for n in notes)


def test_select_nodes_sorted_by_score(pool):
    nodes, _ = sub.select_nodes(pool, target="clash")
    # 排序：https_ok 优先，然后延迟升序
    lats = [n["latency_ms"] for n in nodes if n["https_ok"]]
    assert lats == sorted(lats)


def test_top_and_latency_gate(pool):
    nodes, notes = sub.select_nodes(pool, target="clash", max_latency_ms=300)
    assert all(n["latency_ms"] <= 300 for n in nodes)
    nodes2, notes2 = sub.select_nodes(pool, target="clash", top=2)
    assert len(nodes2) == 2
    assert any("前 2 个" in n for n in notes2)


# ---------------- Clash ----------------

def test_clash_yaml_is_parseable(pool):
    body, ctype, notes = sub.build("clash", pool, max_latency_ms=0, min_speed_kbps=0)
    assert "yaml" in ctype
    yaml = pytest.importorskip("yaml")
    cfg = yaml.safe_load(body)
    assert cfg["mixed-port"] == 7890
    assert len(cfg["proxies"]) == 6  # 8 个池子 - socks4 - 死 ss
    names = [p["name"] for p in cfg["proxies"]]
    assert all(n.startswith("Relay ") for n in names)
    # 每组引用的节点名必须都存在
    for g in cfg["proxy-groups"]:
        for ref in g["proxies"]:
            assert ref in names or ref in ("DIRECT", sub.GROUP_AUTO, sub.GROUP_DIRECT)


def test_clash_ws_and_reality_fields(pool):
    body, _, _ = sub.build("clash", pool, max_latency_ms=0, min_speed_kbps=0)
    yaml = pytest.importorskip("yaml")
    cfg = yaml.safe_load(body)
    by_proto = {p["type"]: p for p in cfg["proxies"]}
    assert by_proto["vmess"]["network"] == "ws"
    assert by_proto["vmess"]["ws-opts"]["path"] == "/ws"
    assert by_proto["vmess"]["ws-opts"]["headers"]["Host"] == "cdn.example.com"
    assert by_proto["vless"]["reality-opts"]["public-key"] == "PUBKEY"
    assert by_proto["vless"]["flow"] == "xtls-rprx-vision"
    assert by_proto["ss"]["cipher"] == "aes-256-gcm"


# ---------------- Surge / Surfboard / QX ----------------

def test_surge_skips_vless_and_keeps_sections(pool):
    body, _, notes = sub.build("surge", pool, max_latency_ms=0, min_speed_kbps=0)
    assert "[Proxy]" in body and "[Proxy Group]" in body and "[Rule]" in body
    assert "= vmess," in body and "= trojan," in body
    assert "= vless," not in body           # Surge 不支持 VLESS
    assert any("VLESS" in n for n in notes)  # 跳过原因要能回传到 UI


def test_quantumultx_server_local(pool):
    body, _, _ = sub.build("quantumultx", pool, max_latency_ms=0, min_speed_kbps=0)
    assert "[server_local]" in body
    assert "shadowsocks=1.1.1.1:8388" in body
    assert "vmess=2.2.2.2:443" in body and "obfs=wss" in body
    assert "trojan=4.4.4.4:443" in body
    assert "vless=" not in body
    assert body.strip().splitlines()[-1].startswith("final,")


def test_surfboard_has_proxy_and_rule_sections(pool):
    body, _, notes = sub.build("surfboard", pool, max_latency_ms=0, min_speed_kbps=0)
    assert "[Proxy]" in body and "[Rule]" in body
    assert "= ss," in body
    assert "= vless," not in body
    assert any("VLESS" in n for n in notes)


# ---------------- 链接类 ----------------

def test_base64_links_roundtrip(pool):
    body, _, _ = sub.build("shadowrocket", pool, max_latency_ms=0, min_speed_kbps=0)
    decoded = base64.b64decode(body).decode()
    lines = decoded.splitlines()
    assert len(lines) == 4  # 只有 ss/vmess/vless/trojan 能表达成 URI
    assert any(l.startswith("ss://") for l in lines)
    assert any(l.startswith("vmess://") for l in lines)
    assert any(l.startswith("vless://") for l in lines)
    # vmess 必须是合法 base64 json
    vm = [l for l in lines if l.startswith("vmess://")][0][8:]
    data = json.loads(base64.b64decode(vm))
    assert data["net"] == "ws" and data["tls"] == "tls"
    # vless 必须带 reality 参数
    vl = [l for l in lines if l.startswith("vless://")][0]
    assert "security=reality" in vl and "pbk=PUBKEY" in vl


def test_links_text_contains_names(pool):
    body, _, _ = sub.build("links", pool, max_latency_ms=0, min_speed_kbps=0)
    assert "Relay%2001" in body  # 节点名做了 URL 编码


# ---------------- sing-box / Hiddify ----------------

def test_singbox_json_structure(pool):
    body, ctype, _ = sub.build("hiddify", pool, mixed_port=2080, max_latency_ms=0, min_speed_kbps=0)
    assert "json" in ctype
    cfg = json.loads(body)
    tags = [o["tag"] for o in cfg["outbounds"]]
    assert "proxy" in tags and "auto" in tags and "direct" in tags
    assert len([t for t in tags if t.startswith("Relay ")]) == 6
    # selector 引用的出站都要存在
    sel = next(o for o in cfg["outbounds"] if o["tag"] == "proxy")
    for ref in sel["outbounds"]:
        assert ref in tags
    # 分流规则保留了国内直连
    assert any(r.get("geoip") == ["cn"] for r in cfg["route"]["rules"])


def test_invalid_target_raises(pool):
    with pytest.raises(ValueError):
        sub.build("mellow", pool)


def test_empty_pool_gives_hint():
    body, _, notes = sub.build("clash", [])
    assert "没有满足条件的节点" in " ".join(notes)


def test_subscription_url():
    url = sub.subscription_url("127.0.0.1", 8888, "clash", token="abc", top=20)
    assert url == "http://127.0.0.1:8888/sub?target=clash&token=abc&top=20"


# ---------------- 默认质量门槛（回归锁死） ----------------

def test_default_thresholds_are_presets_not_zero():
    """导出默认门槛必须与「够用标准」同口径，不能留空为 0。

    留空会把「能连通但极慢」甚至「从未测速」的节点导给第三方客户端，
    用户在 Clash Verge / Shadowrocket 里看到一堆测速为 0 的节点，
    会以为导出功能坏了。
    """
    assert sub.DEFAULT_EXPORT_MAX_LATENCY_MS > 0
    assert sub.DEFAULT_EXPORT_MIN_KBPS > 0


def test_build_default_excludes_untested_speed_nodes(pool):
    """从未测速的节点（speed_kbps=0）默认不得导出。"""
    untested = dict(pool[0], ip="9.9.9.9", speed_kbps=0.0)
    body, _, notes = sub.build("clash", pool + [untested])
    assert "9.9.9.9" not in body, "未测速节点不应导出"
    assert any("尚未测速" in n for n in notes), "必须说明为何跳过"


def test_build_default_excludes_slow_nodes(pool):
    """低于默认速度门槛的节点默认不得导出，并说明原因。"""
    slow = dict(pool[0], ip="10.10.10.10", speed_kbps=10.0)
    body, _, notes = sub.build("clash", pool + [slow])
    assert "10.10.10.10" not in body, "慢节点不应导出"
    assert any("速度低于" in n for n in notes), "必须说明为何跳过"


def test_build_default_excludes_high_latency_nodes(pool):
    slow = dict(pool[0], ip="11.11.11.11", latency_ms=9000, speed_kbps=5000.0)
    body, _, _ = sub.build("clash", pool + [slow])
    assert "11.11.11.11" not in body, "高延迟节点不应导出"


def test_build_keeps_qualified_nodes_by_default(pool):
    """达标节点必须正常导出，不能被门槛误杀。"""
    good = dict(pool[0], ip="12.12.12.12", latency_ms=200, speed_kbps=5000.0)
    body, _, _ = sub.build("clash", pool + [good])
    assert "12.12.12.12" in body, "达标节点必须导出"


def test_explicit_zero_still_disables_threshold(pool):
    """显式传 0 表示不设限，用于排查；这条能力不能被默认值破坏。"""
    untested = dict(pool[0], ip="13.13.13.13", speed_kbps=0.0)
    body, _, _ = sub.build("clash", pool + [untested],
                           max_latency_ms=0, min_speed_kbps=0)
    assert "13.13.13.13" in body, "显式 0 时应放行"


def test_console_params_keep_default_export_thresholds():
    """/sub、/api/sub/preview、/api/export 的 _params 不得把导出门槛清零。

    回归守卫：曾经 _params 把 max_latency_ms / min_speed_kbps 默认置 0，
    静默绕过了 core.subscription.build 的「够用标准」默认门槛，
    导致对外供应把未测速 / 低速 / 高延迟节点也吐给第三方客户端。
    """
    from console.plugins.subscription import _params

    p = _params({"query": {}, "body": b"", "headers": {}})
    assert p["max_latency_ms"] == sub.DEFAULT_EXPORT_MAX_LATENCY_MS
    assert p["min_speed_kbps"] == sub.DEFAULT_EXPORT_MIN_KBPS

    # 显式传 0 仍可关闭门槛（排查/特殊需求）
    p0 = _params({"query": {"max_latency": "0", "min_speed": "0"},
                  "body": b"", "headers": {}})
    assert p0["max_latency_ms"] == 0
    assert p0["min_speed_kbps"] == 0.0
