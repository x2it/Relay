# -*- coding: utf-8 -*-
"""智能分流的方向：默认直连，只有境外才出国；两条路互为兜底。

钉住三件事：
1. 国内域名（含长尾、政务、小程序接口）在 smart 模式下判直连，不能出国。
2. 境外高频站点判代理。
3. 端到端：smart 模式且**没有任何上游节点**时，访问本机 HTTP 服务依然成功。
   这正是「开着智能、国内却像断网」的反面：国内流量不依赖节点。
"""
import socket
import threading
import time

import pytest

from core import routes
from core.local_proxy import LocalProxyServer, ProxyRotator, RuleEngine


@pytest.mark.parametrize("host", [
    "www.qq.com", "baidu.com", "www.gov.cn", "api.weixin.qq.com",
    "map.baidu.com", "cdn.jd.com", "passport.189.cn", "localhost",
    "127.0.0.1", "192.168.1.1", "cn.bing.com", "www.taobao.com",
])
def test_domestic_hosts_go_direct(host):
    assert RuleEngine(mode="smart").decide(host) == "direct"


@pytest.mark.parametrize("host", [
    "www.google.com", "github.com", "www.youtube.com", "x.com",
    "api.openai.com", "discord.com", "www.naver.com", "example.jp",
    "chatgpt.com", "huggingface.co",
])
def test_overseas_hosts_go_proxy(host):
    assert RuleEngine(mode="smart").decide(host) == "proxy"


def test_user_lists_win_over_builtin():
    """用户显式写进直连清单的域名，即使内置判定是境外，也必须直连。"""
    e = RuleEngine(mode="smart", direct_domains=["github.com"])
    assert e.decide("github.com") == "direct"
    assert e.decide("api.github.com") == "direct"      # 子域跟随
    # 不是子域的同厂域名不受影响：清单按「等于或以 .清单项 结尾」匹配
    assert e.decide("raw.githubusercontent.com") == "proxy"


def test_unknown_domain_defaults_direct():
    """未收录的域名默认直连，国内长尾无穷，默认出国必然把国内站送出去。"""
    assert routes.is_overseas("some-random-site-2026.example") is False
    assert RuleEngine(mode="smart").decide("some-random-site-2026.example") == "direct"


def test_global_mode_still_sends_everything_out():
    """全局加密模式不受影响：国内域名也走节点（用户明确要的语义）。"""
    assert RuleEngine(mode="global").decide("www.qq.com") == "proxy"


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def test_smart_direct_works_without_any_upstream():
    """smart 模式 + 零可用节点：访问本机 HTTP 服务必须通（不依赖节点）。"""
    port_srv = _free_port()
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", port_srv))
    srv.listen(8)

    def serve():
        while True:
            try:
                c, _ = srv.accept()
            except OSError:
                return
            try:
                c.recv(4096)
                c.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n"
                          b"Connection: close\r\n\r\nok")
            except OSError:
                pass
            finally:
                c.close()

    threading.Thread(target=serve, daemon=True).start()

    rot = ProxyRotator(lambda: [], auto_switch=False)  # 故意空池
    proxy = LocalProxyServer(rot, host="127.0.0.1", port=0, privacy_mode="smart")
    proxy.start()
    try:
        cli = socket.create_connection(("127.0.0.1", proxy.port), timeout=8)
        cli.sendall(f"GET http://127.0.0.1:{port_srv}/ HTTP/1.1\r\n"
                    f"Host: 127.0.0.1:{port_srv}\r\nConnection: close\r\n\r\n".encode())
        data = b""
        while True:
            chunk = cli.recv(4096)
            if not chunk:
                break
            data += chunk
        cli.close()
        assert b"200 OK" in data and data.rstrip().endswith(b"ok"), data[:200]
        # 计数在处理线程的 finally 里记一次（单一记账点），读端可能先看到 EOF，
        # 所以给记账一点时间，而不是假定它比 socket 关闭先完成。
        for _ in range(40):
            if proxy.stats["direct"] >= 1:
                break
            time.sleep(0.05)
        assert proxy.stats["direct"] >= 1, proxy.stats
    finally:
        proxy.stop()
        srv.close()
