# -*- coding: utf-8 -*-
"""隧道自检与锁定闸门的回归测试。

背景（真实事故）：订阅里 8 条 VLESS-Reality 节点 TCP 通、延迟 438ms，
代理也回 `200 Connection Established`，但隧道另一头没连上目标，
浏览器拿到非 TLS 字节 → ERR_SSL_PROTOCOL_ERROR。旧逻辑只认 alive/延迟，
于是把它们锁成出口，用户点「打开 Google」必然打不开。

这两个测试分别守住：
1. 自检必须能识别「200 之后不是 TLS」这种情况；
2. 自动换出口只能在 HTTPS 候选里挑，不会切到其它假可用节点。
"""
import socket
import threading

import pytest

from core import local_proxy, tunnel_check


def _fake_proxy(mode: str):
    """起一个假代理：mode=refuse 直接 502；mode=close 回 200 后立刻断开。"""
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(4)

    def loop():
        while True:
            try:
                conn, _ = srv.accept()
            except OSError:
                return
            try:
                buf = b""
                while b"\r\n\r\n" not in buf:
                    chunk = conn.recv(1024)
                    if not chunk:
                        break
                    buf += chunk
                if mode == "refuse":
                    conn.sendall(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
                else:
                    conn.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                    conn.close()
                    continue
            finally:
                try:
                    conn.close()
                except OSError:
                    pass

    threading.Thread(target=loop, daemon=True).start()
    return srv


def test_selfcheck_rejects_proxy_that_closes_after_200():
    """VLESS 事故复现：200 之后立刻断开，自检必须判失败（而不是「能用」）。"""
    srv = _fake_proxy("close")
    port = srv.getsockname()[1]
    try:
        ok, detail = tunnel_check.probe_via_local_proxy("127.0.0.1", port,
                                                        target_host="www.google.com",
                                                        timeout=2.0)
        assert ok is False
        assert "TLS" in detail
    finally:
        srv.close()


def test_selfcheck_rejects_proxy_that_refuses_connect():
    srv = _fake_proxy("refuse")
    port = srv.getsockname()[1]
    try:
        ok, detail = tunnel_check.probe_via_local_proxy("127.0.0.1", port,
                                                        target_host="www.google.com",
                                                        timeout=2.0)
        assert ok is False
        assert "502" in detail
    finally:
        srv.close()


def test_selfcheck_reports_connection_error_when_port_closed():
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    dead_port = probe.getsockname()[1]
    probe.close()
    ok, detail = tunnel_check.probe_via_local_proxy("127.0.0.1", dead_port, timeout=1.0)
    assert ok is False
    assert "连接失败" in detail or "断开" in detail


def test_lock_best_https_skips_excluded_and_unusable():
    """自动换出口只在 HTTPS 可用候选里挑，且跳过已试过的节点。"""
    good = {"ip": "10.0.0.1", "port": 1, "alive": True, "https_ok": True, "latency_ms": 300}
    bad = {"ip": "10.0.0.2", "port": 2, "alive": True, "https_ok": False, "latency_ms": 100}
    rot = local_proxy.ProxyRotator(get_proxies=lambda: [bad, good])
    picked = rot.lock_best_https()
    assert picked is good, "不能把 TCP 通但建不了隧道的节点锁定成出口"

    rot2 = local_proxy.ProxyRotator(get_proxies=lambda: [bad, good])
    assert rot2.lock_best_https({("10.0.0.1", 1)}) is None
    assert rot2.is_locked() is False


@pytest.mark.parametrize("node", [
    {"ip": "10.0.0.9", "port": 9, "protocol": "vless", "alive": True, "https_ok": False},
])
def test_probe_node_fails_fast_for_dead_node(node):
    ok, detail = tunnel_check.probe_node(node, timeout=1.5)
    assert ok is False
    assert detail
