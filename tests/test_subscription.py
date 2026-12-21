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
    body, ctype, notes = sub.build("clash", pool)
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
    body, _, _ = sub.build("clash", pool)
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
    body, _, notes = sub.build("surge", pool)
    assert "[Proxy]" in body and "[Proxy Group]" in body and "[Rule]" in body
    assert "= vmess," in body and "= trojan," in body
    assert "= vless," not in body           # Surge 不支持 VLESS
    assert any("VLESS" in n for n in notes)  # 跳过原因要能回传到 UI


def test_quantumultx_server_local(pool):
    body, _, _ = sub.build("quantumultx", pool)
    assert "[server_local]" in body
    assert "shadowsocks=1.1.1.1:8388" in body
    assert "vmess=2.2.2.2:443" in body and "obfs=wss" in body
    assert "trojan=4.4.4.4:443" in body
    assert "vless=" not in body
    assert body.strip().splitlines()[-1].startswith("final,")


def test_surfboard_has_proxy_and_rule_sections(pool):
    body, _, notes = sub.build("surfboard", pool)
    assert "[Proxy]" in body and "[Rule]" in body
    assert "= ss," in body
    assert "= vless," not in body
    assert any("VLESS" in n for n in notes)


# ---------------- 链接类 ----------------

def test_base64_links_roundtrip(pool):
    body, _, _ = sub.build("shadowrocket", pool)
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
    body, _, _ = sub.build("links", pool)
    assert "Relay%2001" in body  # 节点名做了 URL 编码


# ---------------- sing-box / Hiddify ----------------

def test_singbox_json_structure(pool):
    body, ctype, _ = sub.build("hiddify", pool, mixed_port=2080)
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
