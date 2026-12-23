# -*- coding: utf-8 -*-
"""自备订阅：接入、脱敏、刷新、失败如实报错、自备节点优先。"""
from __future__ import annotations

import base64
import http.server
import socketserver
import threading

import pytest

from core import feeds


LINKS = [
    "ss://YWVzLTI1Ni1nY206cGFzcw==@1.1.1.1:8388#Tokyo-01",
    "trojan://tjpw@2.2.2.2:443?sni=example.com#Osaka-01",
]

CLASH = """
proxies:
  - name: "HK-01"
    type: ss
    server: 3.3.3.3
    port: 8443
    cipher: aes-256-gcm
    password: hkpass
"""


class _Handler(http.server.BaseHTTPRequestHandler):
    mode = "b64"

    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path.startswith("/bad"):
            self.send_response(500)
            self.end_headers()
            self.wfile.write(b"upstream error")
            return
        if self.path.startswith("/clash"):
            body = CLASH.encode()
        else:
            body = base64.b64encode("\n".join(LINKS).encode())
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        # 真实订阅常见的用量头
        self.send_header("subscription-userinfo",
                         "upload=1024; download=2048; total=107374182400; expire=1893456000")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture()
def server(tmp_path, monkeypatch):
    monkeypatch.setattr(feeds, "FEEDS_FILE", str(tmp_path / "feeds.json"))
    httpd = socketserver.TCPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


class Pool:
    def __init__(self):
        self.nodes = []

    def add(self, nodes):
        from core.importer import merge_dedup
        self.nodes, added, dup = merge_dedup(self.nodes, nodes)
        return added, dup

    def all(self):
        return list(self.nodes)


def test_url_is_masked():
    masked = feeds.mask_url("https://sub.example.com/api/v1/client/subscribe?token=abcdef123456")
    assert "abcdef" not in masked
    assert "sub.example.com" in masked


def test_add_requires_http():
    with pytest.raises(ValueError):
        feeds.add("ss://not-a-subscription")


def test_refresh_base64_subscription(server):
    feed = feeds.add(f"{server}/sub?token=secret-token", name="机场A")
    assert feed["id"]
    pool = Pool()
    out = feeds.refresh_one(feed, pool)
    assert out["error"] == "", out["error"]
    assert out["count"] == 2
    assert len(pool.nodes) == 2
    assert all(n["tier"] == "own" for n in pool.nodes)
    assert all(n["source"] == "sub:机场A" for n in pool.nodes)
    # 用量/到期取真实响应头
    ui = out["userinfo"]
    assert ui["total"] == 107374182400
    assert ui["used"] == 3072
    assert ui["expire_at"] == "2030-01-01"
    # 摘要里的 URL 必须脱敏
    text = str(feeds.summary())
    assert "secret-token" not in text


def test_refresh_clash_subscription(server):
    feed = feeds.add(f"{server}/clash.yaml", name="机场B")
    pool = Pool()
    out = feeds.refresh_one(feed, pool)
    assert out["error"] == "", out["error"]
    assert out["format"] == "clash", out["format"]
    assert any(n["protocol"] == "ss" for n in pool.nodes)


def test_refresh_failure_is_reported(server):
    feed = feeds.add(f"{server}/bad", name="坏订阅")
    out = feeds.refresh_one(feed, Pool())
    assert out["error"], "HTTP 500 必须如实报错"
    assert out["added_last"] == 0


def test_own_nodes_rank_before_free():
    from core.local_proxy import ProxyRotator
    free = {"ip": "9.9.9.9", "port": 80, "protocol": "http", "alive": True,
            "latency_ms": 10, "tier": "free"}
    paid = {"ip": "8.8.8.8", "port": 80, "protocol": "http", "alive": True,
            "latency_ms": 200, "tier": "own"}
    rot = ProxyRotator(lambda: [free, paid])
    assert rot.pick() is paid, "自备订阅节点应优先于公开源（即便延迟更高）"


# ---------------- 公开源解析器：必须认得 Clash YAML ----------------

_CLASH_YAML = """proxies:
  - name: "测试-ss"
    type: ss
    server: 1.2.3.4
    port: 8388
    cipher: aes-256-gcm
    password: "pw"
  - name: "测试-vless"
    type: vless
    server: 5.6.7.8
    port: 443
    uuid: "11111111-2222-3333-4444-555555555555"
    tls: true
    servername: example.com
"""

_LINKS = "ss://YWVzLTI1Ni1nY206cHc@9.9.9.9:8388#node\n"


def test_fetcher_auto_parses_clash_yaml():
    """回归：免费加密源一半是 Clash YAML，旧 parser 只认分享链接 → 稳定解析成 0 条。"""
    from core.fetcher import _parse_auto

    nodes = _parse_auto(_CLASH_YAML, "auto", "unit-clash")
    assert len(nodes) == 2, nodes
    assert {n["protocol"] for n in nodes} == {"ss", "vless"}
    assert all(n["source"] == "unit-clash" for n in nodes)


def test_fetcher_auto_parses_share_links():
    from core.fetcher import _parse_auto

    nodes = _parse_auto(_LINKS, "auto", "unit-links")
    assert len(nodes) == 1 and nodes[0]["protocol"] == "ss"


def test_fetcher_auto_falls_back_to_plain_hostport():
    from core.fetcher import _parse_auto

    nodes = _parse_auto("10.0.0.1:8080\n10.0.0.2:3128\n", "http", "unit-plain")
    assert len(nodes) == 2 and nodes[0]["protocol"] == "http"


def test_default_sources_use_auto_parser_for_encrypted_subs():
    """加密订阅源必须走 auto：写死 subscription 会让 clash 格式的源永远抓不到。"""
    from config import DEFAULT_SOURCES

    encrypted = [s for s in DEFAULT_SOURCES if s.get("category") == "E"]
    assert encrypted, "E 类加密订阅源不能为空"
    assert all(s["parser"] == "auto" for s in encrypted), \
        [s["name"] for s in encrypted if s["parser"] != "auto"]
