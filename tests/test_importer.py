# -*- coding: utf-8 -*-
"""一键导入解析测试：8 种格式 + 识别 + 去重。"""
import base64
import json

from core import importer as imp

CLASH = """
mixed-port: 7890
proxies:
  - name: "🇭🇰 香港 01"
    type: ss
    server: 1.1.1.1
    port: 8388
    cipher: aes-256-gcm
    password: "p@ss"
    udp: true
  - name: "日本 02"
    type: vmess
    server: 2.2.2.2
    port: 443
    uuid: 11111111-2222-3333-4444-555555555555
    alterId: 0
    cipher: auto
    tls: true
    servername: cdn.example.com
    network: ws
    ws-opts:
      path: /ws
      headers:
        Host: cdn.example.com
  - name: "US-Reality"
    type: vless
    server: 3.3.3.3
    port: 443
    uuid: aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee
    tls: true
    flow: xtls-rprx-vision
    servername: www.apple.com
    network: tcp
    reality-opts:
      public-key: PUBKEY
      short-id: ab12
proxy-groups:
  - name: PROXY
    type: select
    proxies: [香港, 日本]
"""

SINGBOX = json.dumps({
    "outbounds": [
        {"type": "selector", "tag": "proxy", "outbounds": ["hk"]},
        {"type": "shadowsocks", "tag": "hk", "server": "1.1.1.1", "server_port": 8388,
         "method": "aes-256-gcm", "password": "pw"},
        {"type": "vless", "tag": "jp", "server": "2.2.2.2", "server_port": 443,
         "uuid": "uu", "flow": "xtls-rprx-vision",
         "tls": {"enabled": True, "server_name": "a.com",
                 "reality": {"enabled": True, "public_key": "PK", "short_id": "01"},
                 "utls": {"enabled": True, "fingerprint": "chrome"}}},
        {"type": "direct", "tag": "direct"},
    ]
}, ensure_ascii=False)

SURGE = """
[General]
loglevel = notify

[Proxy]
HK-01 = ss, 1.1.1.1, 8388, encrypt-method=aes-128-gcm, password=pw, udp-relay=true
JP-WS = vmess, 2.2.2.2, 443, username=uuid-x, ws=true, ws-path=/ws, ws-headers=Host:cdn.x.com, tls=true, sni=cdn.x.com
SG = trojan, 4.4.4.4, 443, password=tpw, sni=t.x.com

[Proxy Group]
PROXY = select, HK-01
"""

QUANX = """
[server_local]
shadowsocks=1.1.1.1:8388, method=aes-256-gcm, password=pw, fast-open=false, udp-relay=true, tag=香港01
vmess=2.2.2.2:443, method=none, password=uuid-y, obfs=wss, obfs-uri=/ws, obfs-host=cdn.x.com, tls-verification=false, tag=日本

[filter_local]
final, PROXY
"""

LINKS = """ss://YWVzLTI1Ni1nY206cHc@1.1.1.1:8388#HK
trojan://tpass@4.4.4.4:443?sni=t.x.com#SG
"""


def test_detect_formats():
    assert imp.detect(CLASH) == "clash"
    assert imp.detect(SINGBOX) == "singbox"
    assert imp.detect(SURGE) == "surge"
    assert imp.detect(QUANX) == "quanx"
    assert imp.detect(LINKS) == "links"
    assert imp.detect("1.1.1.1:8080") == "plain"
    assert imp.detect("ip,port,protocol\n1.1.1.1,8080,http\n") == "csv"
    assert imp.detect(json.dumps([{"ip": "1.1.1.1", "port": 80}])) == "relayjson"
    assert imp.detect("hello world, nothing here") == "unknown"
    assert imp.detect("   ") == "empty"


def test_parse_clash_without_pyyaml():
    items = imp._parse_clash_blocks(CLASH)
    assert len(items) == 3
    res = imp.parse_clash(CLASH)
    assert res.count == 3
    ss, vm, vl = res.proxies
    assert ss["protocol"] == "ss" and ss["config"]["method"] == "aes-256-gcm"
    assert ss["country"] == "HK"
    assert vm["config"]["net"] == "ws" and vm["config"]["path"] == "/ws"
    assert vm["config"]["host"] == "cdn.example.com"
    assert vm["config"]["tls"] is True
    assert vl["config"]["reality"] is True
    assert vl["config"]["public_key"] == "PUBKEY"
    assert vl["config"]["flow"] == "xtls-rprx-vision"
    assert vl["country"] == "US"


def test_parse_singbox():
    res = imp.parse(SINGBOX)
    assert res.format == "singbox"
    assert res.count == 2                      # selector/direct 不算节点
    by_proto = {p["protocol"]: p for p in res.proxies}
    assert by_proto["vless"]["config"]["reality"] is True
    assert by_proto["vless"]["config"]["fingerprint"] == "chrome"
    assert by_proto["ss"]["port"] == 8388


def test_parse_surge():
    res = imp.parse(SURGE)
    assert res.format == "surge"
    assert res.count == 3
    vm = next(p for p in res.proxies if p["protocol"] == "vmess")
    assert vm["config"]["net"] == "ws" and vm["config"]["path"] == "/ws"
    assert vm["config"]["host"] == "cdn.x.com"
    assert vm["country"] == "JP"


def test_parse_quanx():
    res = imp.parse(QUANX)
    assert res.format == "quanx"
    assert res.count == 2
    vm = next(p for p in res.proxies if p["protocol"] == "vmess")
    assert vm["config"]["net"] == "ws"
    assert vm["config"]["path"] == "/ws"
    assert vm["config"]["host"] == "cdn.x.com"


def test_parse_links_and_base64():
    res = imp.parse(LINKS)
    assert res.format == "links" and res.count == 2
    b64 = base64.b64encode(LINKS.encode()).decode()
    res2 = imp.parse(b64)
    assert res2.format.startswith("base64") and res2.count == 2


def test_parse_plain_and_csv():
    res = imp.parse("1.1.1.1:8080\n2.2.2.2:1080 socks5\n# comment\nbad-line")
    assert res.format == "plain" and res.count == 2
    assert {p["protocol"] for p in res.proxies} == {"http", "socks5"}
    csv_text = "ip,port,protocol,country\n1.1.1.1,80,http,US\n2.2.2.2,443,https,JP\n"
    res2 = imp.parse(csv_text)
    assert res2.format == "csv" and res2.count == 2


def test_parse_relay_json_keeps_status():
    data = json.dumps([{"ip": "1.1.1.1", "port": 80, "protocol": "http",
                        "alive": True, "latency_ms": 120, "https_ok": True}])
    res = imp.parse(data)
    assert res.format == "relayjson"
    assert res.proxies[0]["alive"] is True and res.proxies[0]["latency_ms"] == 120


def test_unknown_returns_helpful_note():
    res = imp.parse("随便一段文字，不是任何格式")
    assert res.format == "unknown" and res.count == 0
    assert "无法识别" in res.notes[0]


def test_merge_dedup():
    a = [{"ip": "1.1.1.1", "port": 80, "protocol": "http", "config": {}}]
    b = [{"ip": "1.1.1.1", "port": 80, "protocol": "http", "config": {}},
         {"ip": "2.2.2.2", "port": 80, "protocol": "http", "config": {}}]
    merged, added, dup = imp.merge_dedup(a, b)
    assert (len(merged), added, dup) == (2, 1, 1)


def test_invalid_port_skipped():
    res = imp.parse("1.1.1.1:99999")
    assert res.count == 0
