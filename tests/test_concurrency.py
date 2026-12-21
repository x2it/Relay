# -*- coding: utf-8 -*-
"""并发与稳定性：配额、缓存、熔断、有界服务、SSE 上限。

这些用例不测"功能对不对"，测的是"压力下会不会崩、会不会无限开线程"。
"""
from __future__ import annotations

import json
import socket
import threading
import time

import pytest

from core.concurrency import (BUDGETS, Budget, BudgetFull, CircuitBreaker,
                              TTLMap, bounded_workers, isolated)


def test_budget_enforces_limit_and_reports_stats():
    b = Budget("t", limit=2, queue_timeout=0.05)
    assert b.acquire()
    assert b.acquire()
    assert not b.acquire(0.05)          # 第三个必须被拒，而不是无限等
    st = b.stats()
    assert st["inflight"] == 2 and st["rejected"] == 1 and st["peak"] == 2
    b.release()
    assert b.acquire(0.2)

    with pytest.raises(BudgetFull):
        with b.slot(0.01):
            pass


def test_budget_double_release_is_safe():
    b = Budget("t2", limit=1, queue_timeout=0.01)
    b.acquire()
    b.release()
    b.release()                          # 重复释放不能抛，也不能把计数弄负
    assert b.stats()["inflight"] == 0


def test_ttl_map_expires_and_evicts():
    m = TTLMap(ttl=0.2, maxsize=2)
    m.set("a", 1)
    assert m.get("a") == 1
    m.set("b", 2)
    m.set("c", 3)                        # 触发 LRU 淘汰最旧的 a
    assert m.get("a") is None
    assert m.get("b") == 2
    time.sleep(0.25)
    assert m.get("b") is None


def test_circuit_breaker_opens_and_recovers():
    cb = CircuitBreaker(threshold=2, cooldown=0.2)
    assert cb.allow("h")
    cb.fail("h")
    assert cb.allow("h")
    cb.fail("h")
    assert not cb.allow("h")             # 连续两次失败后熔断
    assert cb.stats()["open"] == 1
    time.sleep(0.25)
    assert cb.allow("h")                 # 冷却后半开
    cb.ok("h")
    assert cb.stats()["keys"] == 0


def test_isolated_swallows_callback_errors():
    def boom(*_a):
        raise RuntimeError("x")

    assert isinstance(isolated(boom), RuntimeError)
    assert isolated(None) is None
    assert isolated(lambda: 1) is None


def test_bounded_workers_clamps_bad_config():
    assert bounded_workers("0", 10) == 1
    assert bounded_workers(9999, 10) == 128
    assert bounded_workers("abc", 10) == 10


# ---------------------------------------------------------------- 有界 HTTP 服务
@pytest.fixture()
def slow_server():
    from console.api import build_default_app, text_res
    from console.server import serve

    app = build_default_app(demo=True)

    def slow(c):
        time.sleep(0.35)
        return text_res("ok")

    app.router.add("GET", "/api/slow", slow)
    httpd = serve(app, "127.0.0.1", 0, max_workers=4, queue_timeout=0.1)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd, httpd.server_address[1]
    httpd.shutdown()
    httpd.server_close()
    app.dispose()


def _get(port: int, path: str = "/api/slow", timeout: float = 5.0) -> int:
    s = socket.create_connection(("127.0.0.1", port), timeout=timeout)
    try:
        s.sendall(f"GET {path} HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n".encode())
        data = s.recv(12)
        return int(data.split(b" ")[1]) if data.startswith(b"HTTP/") else 0
    finally:
        s.close()


def test_server_refuses_instead_of_unbounded_threads(slow_server):
    httpd, port = slow_server
    before = threading.active_count()
    codes = []

    def hit():
        try:
            codes.append(_get(port))
        except OSError:
            codes.append(0)

    threads = [threading.Thread(target=hit) for _ in range(40)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=8)
    time.sleep(0.2)
    after = threading.active_count()

    assert 200 in codes, "至少要有请求成功"
    assert 503 in codes, "池满时必须明确拒绝，而不是排队或崩"
    assert after - before <= 12, f"线程数不该随连接数线性上涨：{before}→{after}"


def test_sse_limit_returns_429(app):
    from console.api import StreamResponse

    b = BUDGETS("sse")
    old = b.limit
    BUDGETS.reconfigure("sse", 1, 0.0)
    try:
        r1 = app.handle("GET", "/api/v1/events", {"n": ["1"], "interval": ["0.2"]}, b"", {})
        assert isinstance(r1, StreamResponse)
        r2 = app.handle("GET", "/api/v1/events", {"n": ["1"]}, b"", {})
        assert r2.status == 429
        assert json.loads(r2.body)["error"]["code"] == "too_many_streams"
        for _ in r1.chunks:      # 消费完，配额要归还
            pass
        r3 = app.handle("GET", "/api/v1/events", {"n": ["1"], "interval": ["0.2"]}, b"", {})
        assert isinstance(r3, StreamResponse)
        for _ in r3.chunks:
            pass
    finally:
        BUDGETS.reconfigure("sse", old, 0.0)


# ---------------------------------------------------------------- 并发调用
def test_concurrent_capability_calls_are_consistent(app):
    from concurrent.futures import ThreadPoolExecutor

    def one(i):
        r = app.handle("GET", "/api/v1/call/relay.status", {}, b"", {})
        return r.status, json.loads(r.body)["data"]["counts"]["total"]

    with ThreadPoolExecutor(max_workers=24) as ex:
        results = list(ex.map(one, range(120)))
    assert all(s == 200 and t == 48 for s, t in results)
    st = json.loads(app.handle("GET", "/api/v1/capabilities", {}, b"", {}).body)
    assert st["stats"]["relay.status"]["calls"] >= 120


@pytest.fixture()
def app():
    from console.api import build_default_app
    a = build_default_app(demo=True)
    yield a
    a.dispose()
