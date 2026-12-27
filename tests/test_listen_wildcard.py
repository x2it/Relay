# -*- coding: utf-8 -*-
"""「局域网监听」不该打断本机网络的回归测试。

真实事故（v3.12.1 真机）：在 Web 控制台打开「局域网访问」后，监听从 127.0.0.1
换成 0.0.0.0 并自动生成了访问口令。此后：
1. 本机浏览器走系统代理时不带 Proxy-Authorization，被回 407，
   所有网页打不开，界面只说「出口不通」；
2. 自检与看门狗直接拿 server.host（0.0.0.0）去 connect，Windows 抛
   WinError 10049（该请求的地址无效），于是「节点都在、出口不通」；
3. 系统代理被写成 0.0.0.0:8888，接管本身就等于断网。

三条都是「监听地址」与「连接地址」混用造成的。这里把它们钉死：
监听地址可以是对外的通配地址，凡是从本机发起的连接一律先换成 127.0.0.1；
并且本机来源（含只监听回环的情况）免口令。
"""
from core import egress, netinfo
from core.local_proxy import LocalProxyServer, ProxyRotator


def _server(host: str, token: str = "") -> LocalProxyServer:
    return LocalProxyServer(ProxyRotator(get_proxies=lambda: []), host=host,
                            port=0, auth_token=token)


def test_wildcard_is_replaced_for_local_connections():
    for wild in ("0.0.0.0", "::", "*", "", "  "):
        assert netinfo.connect_host(wild) == "127.0.0.1"
    assert netinfo.connect_host("192.168.1.7") == "192.168.1.7"


def test_wildcard_listener_never_uses_its_bind_address_as_target():
    srv = _server("0.0.0.0", token="tok")
    assert srv.client_host() == "127.0.0.1"
    assert netinfo.connect_host(srv.host) == "127.0.0.1"


def test_local_callers_are_not_asked_for_token():
    """0.0.0.0 + 口令时，本机来源免口令；外部来源仍必须带口令。"""
    srv = _server("0.0.0.0", token="tok")
    assert srv._check_auth(b"", "127.0.0.1") is True
    assert srv._check_auth(b"", "::1") is True
    assert srv._check_auth(b"", "192.168.1.9") is False
    assert srv._check_auth(b"Proxy-Authorization: Bearer tok\r\n", "192.168.1.9") is True


def test_loopback_listener_ignores_stale_token():
    """只监听回环时，口令没有来源可挡，不能让残留口令把本机浏览器判 407。"""
    srv = _server("127.0.0.1", token="leftover")
    assert srv._check_auth(b"", "127.0.0.1") is True


def test_egress_proxy_url_uses_reachable_address():
    assert egress.proxy_url("0.0.0.0", 8888) == "http://127.0.0.1:8888"
    assert egress.proxy_url("127.0.0.1", 8888, "tok") == "http://tok@127.0.0.1:8888"
