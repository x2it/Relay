# -*- coding: utf-8 -*-
"""隐私模式：链路能看到什么，用真实抓取来证明，而不是嘴上说。"""
from __future__ import annotations

import socket
import threading
import time

import pytest

from core import privacy


def test_modes_and_aliases():
    assert privacy.normalize("global") == privacy.MODE_ENCRYPT_ALL
    assert privacy.normalize("ENCRYPT_ALL") == privacy.MODE_ENCRYPT_ALL
    assert privacy.normalize("auto") == privacy.MODE_SMART
    assert privacy.normalize("") == privacy.MODE_ENCRYPT_ALL      # 默认加密
    assert privacy.rule_mode("encrypt-all") == "global"
    assert privacy.rule_mode("smart") == "smart"
    assert privacy.rule_mode("direct") == "direct"
    assert len(privacy.catalog()) == 3
    assert "DNS" in privacy.exposure_hint("encrypt-all")


def test_encrypt_all_never_direct_fallback():
    from core.local_proxy import LocalProxyServer, ProxyRotator, RuleEngine
    rot = ProxyRotator(lambda: [])
    srv = LocalProxyServer(rot, "127.0.0.1", 0,
                           rule_engine=RuleEngine(mode="smart",
                                                  direct_domains=["baidu.com"]))
    assert srv.privacy_mode == "encrypt-all"
    assert srv.rule_engine.mode == "global"
    assert srv.rule_engine.decide("www.baidu.com") == "proxy"   # 连国内站也不直连
    srv.set_privacy_mode("smart")
    assert srv.rule_engine.mode == "smart"
    assert srv.rule_engine.decide("www.baidu.com") == "direct"
    srv.set_privacy_mode("direct")
    assert srv.rule_engine.decide("www.youtube.com") == "direct"


# ---------------------------------------------------------------- 真实抓包
class Socks5Recorder:
    """最小 socks5 服务端：只记录客户端请求的目标（域名还是 IP）。"""

    def __init__(self):
        self.seen = []
        self.sock = socket.socket()
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.port = self.sock.getsockname()[1]
        self._stop = False
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while not self._stop:
            try:
                c, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._handle, args=(c,), daemon=True).start()

    def _handle(self, c):
        try:
            c.settimeout(3)
            c.recv(3)                             # VER / NMETHODS / METHODS
            c.sendall(b"\x05\x00")               # 无需认证
            head = c.recv(4)
            atyp = head[3]
            if atyp == 3:
                ln = c.recv(1)[0]
                host = c.recv(ln).decode("latin-1")
            elif atyp == 1:
                host = socket.inet_ntoa(c.recv(4))
            else:
                host = "?"
            port = int.from_bytes(c.recv(2), "big")
            self.seen.append((atyp, host, port))
            c.sendall(b"\x05\x00\x00\x01\x00\x00\x00\x00\x00\x00")
            try:
                c.settimeout(1.5)
                data = c.recv(4096)
                if data:
                    self.seen.append(data.split(b"\r\n")[0].decode("latin-1"))
            except Exception:
                pass
        except Exception:
            pass
        finally:
            try:
                c.close()
            except Exception:
                pass

    def close(self):
        self._stop = True
        try:
            self.sock.close()
        except Exception:
            pass


def test_hostname_is_passed_to_exit_not_resolved_locally():
    """本地代理不该自己解析域名：域名应作为 socks5 目标交给落地侧。"""
    from core.local_proxy import LocalProxyServer, ProxyRotator
    rec = Socks5Recorder()
    node = {"ip": "127.0.0.1", "port": rec.port, "protocol": "socks5",
            "config": {}, "alive": True, "latency_ms": 20}
    srv = LocalProxyServer(ProxyRotator(lambda: [node]), "127.0.0.1", 0)
    srv.start()
    try:
        s = socket.create_connection(("127.0.0.1", srv.port), timeout=3)
        s.sendall(b"GET http://secret.example.invalid/path?q=1 HTTP/1.1\r\n"
                  b"Host: secret.example.invalid\r\n\r\n")
        time.sleep(0.6)
        s.close()
    finally:
        srv.stop()
        rec.close()
    assert rec.seen, "上游没有收到任何请求"
    atyp, host, port = rec.seen[0]
    assert host == "secret.example.invalid", f"竟然在本地解析成了 {host}"
    assert atyp == 3, "应该以域名形式（ATYP=3）交给落地侧解析"
    assert port == 80


def test_plain_http_upstream_exposes_full_url():
    """对照组：明文 HTTP 上游会看到完整 URL —— 这就是为什么默认要加密。"""

    class HttpRecorder:
        def __init__(self):
            self.lines = []
            self.sock = socket.socket()
            self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            self.sock.bind(("127.0.0.1", 0))
            self.sock.listen(4)
            self.port = self.sock.getsockname()[1]
            threading.Thread(target=self._serve, daemon=True).start()

        def _serve(self):
            c, _ = self.sock.accept()
            try:
                c.settimeout(2)
                head = c.recv(4096).split(b"\r\n")[0].decode("latin-1")
                self.lines.append(head)
                if head.upper().startswith("CONNECT"):
                    c.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                    c.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok")
            except Exception:
                pass
            finally:
                try:
                    c.close()
                except Exception:
                    pass

    from core.local_proxy import LocalProxyServer, ProxyRotator
    up = HttpRecorder()
    node = {"ip": "127.0.0.1", "port": up.port, "protocol": "http",
            "config": {}, "alive": True, "latency_ms": 20}
    srv = LocalProxyServer(ProxyRotator(lambda: [node]), "127.0.0.1", 0)
    srv.start()
    try:
        s = socket.create_connection(("127.0.0.1", srv.port), timeout=3)
        s.sendall(b"GET http://secret.example.invalid/path?q=1 HTTP/1.1\r\n"
                  b"Host: secret.example.invalid\r\n\r\n")
        time.sleep(0.4)
        s.close()
    finally:
        srv.stop()
    assert any("secret.example.invalid" in x for x in up.lines), \
        f"明文上游本应看到目标域名/URL（这正是要避免的暴露面）：{up.lines}"


@pytest.mark.skipif(not __import__("core.engine", fromlist=["find_binary"]).find_binary(),
                    reason="未安装 sing-box")
def test_engine_config_sends_dns_through_tunnel():
    """DNS 必须走隧道解析，否则域名会以 DNS 查询形式暴露给本地链路。"""
    from core import engine
    cfg = engine.build_config({"protocol": "ss", "ip": "1.2.3.4", "port": 8388,
                               "config": {"method": "aes-256-gcm", "password": "p"}}, 10809)
    assert cfg["dns"]["final"] == "dns-remote"
    remote = [x for x in cfg["dns"]["servers"] if x["tag"] == "dns-remote"][0]
    assert remote["detour"] == "relay-out", "目标域名必须经节点出站解析"
    # 只有节点服务器域名（和 .cn）用系统解析器 —— 它本来就是代理地址，不存在泄漏面
    local = [x for x in cfg["dns"]["servers"] if x["tag"] == "dns-local"][0]
    assert local["type"] == "local"
    assert cfg["route"]["default_domain_resolver"] == "dns-local"
    ok, err = engine.SingBoxEngine().check_config(cfg)
    assert ok, err


def test_engine_reality_outbound_keeps_verification_strict():
    """REALITY 节点一旦带上 insecure，内核会直接判 reality 校验失败。"""
    from core import engine
    cfg = engine.build_config(
        {"protocol": "vless", "ip": "hk.example.com", "port": 8443,
         "config": {"id": "u", "tls": True, "reality": True,
                    "public_key": "PK", "short_id": "ab12",
                    "sni": "camouflage.example.com", "fingerprint": "chrome"}}, 10809)
    tls = cfg["outbounds"][0]["tls"]
    assert "insecure" not in tls
    assert tls["reality"]["enabled"] is True
    assert tls["reality"]["short_id"] == "ab12"
    assert tls["utls"]["fingerprint"] == "chrome"
