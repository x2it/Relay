# -*- coding: utf-8 -*-
"""界面上的数字必须能相加对得上。

用户会拿计算器把状态栏那几个数加一遍：请求 / 经代理 / 直连 / 失败 / 控制台。
以前这些数在 30 多个分支里各加一次，同一次请求既进「经代理」又进「失败」，
加总比总数多，整块数字就不可信。这里把「分区恒等」钉成断言。
"""
from __future__ import annotations

import pathlib
import socket
import threading
import time

from core import store
from core.local_proxy import LocalProxyServer, ProxyRotator


def _serve_once():
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(8)
    port = srv.getsockname()[1]

    def loop():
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

    threading.Thread(target=loop, daemon=True).start()
    return srv, port


def _request(proxy_port: int, target: str, host: str) -> bytes:
    c = socket.create_connection(("127.0.0.1", proxy_port), timeout=8)
    c.sendall(f"GET {target} HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n".encode())
    data = b""
    while True:
        chunk = c.recv(4096)
        if not chunk:
            break
        data += chunk
    c.close()
    return data


def _wait(fn, timeout=2.0):
    end = time.time() + timeout
    while time.time() < end:
        if fn():
            return True
        time.sleep(0.03)
    return fn()


def test_traffic_counters_are_a_partition():
    srv, port_srv = _serve_once()
    proxy = LocalProxyServer(ProxyRotator(lambda: [], auto_switch=False),
                             host="127.0.0.1", port=0, privacy_mode="smart")
    proxy.start()
    try:
        # 1) 一次正常的直连请求
        _request(proxy.port, f"http://127.0.0.1:{port_srv}/", f"127.0.0.1:{port_srv}")
        # 2) 一次打到控制台内部接口的请求（不该算进经代理/直连）
        _request(proxy.port, "http://127.0.0.1:%d/api/status" % proxy.port,
                 "127.0.0.1:%d" % proxy.port)
        def _settled():
            x = proxy.stats
            return x["requests"] == (x["proxy"] + x["direct"] + x["fail"] + x["internal"])

        _wait(_settled)          # 结案需要一点时间：允许在途请求存在
        st = proxy.stats
        assert st["requests"] == (st["proxy"] + st["direct"] + st["fail"] + st["internal"]), st
        assert st["direct"] >= 1, st
        assert st["proxy"] == 0, st
        assert st["success"] == st["proxy"] + st["direct"], st
    finally:
        proxy.stop()
        srv.close()


def test_pool_tally_buckets_partition_total():
    """节点池「共 N 个」必须等于各分项之和：任何一条节点只能落进一档。"""
    base = {"ip": "1.1.1.1", "port": 8080, "protocol": "http", "cert": "", "alive": None,
            "https_ok": False, "last_check": 0}
    cases = [
        ({}, 0, 0, 0, 0),                                     # 未检测
        ({"alive": False, "last_check": 1}, 0, 0, 0, 1),      # 不可用
        ({"alive": True, "https_ok": True, "last_check": 1}, 1, 0, 0, 0),   # 可用
        ({"alive": True, "last_check": 1}, 0, 1, 0, 0),        # 仅 HTTP
        ({"alive": True, "https_ok": True, "cert": "bad",
          "last_check": 1}, 0, 0, 1, 0),                       # 证书异常，不算可用
        ({"alive": True, "cert": "bad", "last_check": 1}, 0, 0, 1, 0),      # 证书异常且无隧道
        # 既是证书异常又连不上：只能落一档（证书异常优先），否则分项之和超过总数
        ({"alive": False, "cert": "bad", "last_check": 1}, 0, 0, 1, 0),
    ]
    pool = [dict(base, **patch, ip=f"10.0.0.{i}") for i, (patch, *_rest) in enumerate(cases)]
    c = store.tally(pool)
    assert c["total"] == len(pool)
    assert c["usable"] == sum(1 for _, o, m, u, d in cases if o)
    assert c["http_only"] == sum(1 for _, o, m, u, d in cases if m)
    assert c["unsafe"] == sum(1 for _, o, m, u, d in cases if u)
    assert c["dead"] == sum(1 for _, o, m, u, d in cases if d)
    parts = c["usable"] + c["http_only"] + c["unsafe"] + c["dead"] + c["unknown"]
    assert parts == c["total"], (c, parts)
    # 每一档之间不重叠
    for a, b in (("usable", "http_only"), ("usable", "unsafe"), ("http_only", "unsafe"),
                 ("usable", "dead"), ("http_only", "dead")):
        assert c[a] + c[b] <= c["total"], (a, b, c)


def test_fetch_summary_reports_three_distinct_numbers():
    """抓取结论必须区分「抓回 / 新增 / 池内」，不能只报一个「新增」冒充全部。"""
    src = (pathlib.Path(__file__).resolve().parents[1] / "ui/main_window.py").read_text(encoding="utf-8")
    assert "_fetch_funnel_text" in src
    assert "入池 {kept:,} 条" in src
    assert "池内共 {len(self.proxies):,} 条" in src
