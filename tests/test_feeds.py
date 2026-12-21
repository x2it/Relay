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
