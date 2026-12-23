# -*- coding: utf-8 -*-
"""ProxyRotator 锁定行为测试：lock/is_locked/unlock + 锁定时不被轮换。"""
import threading

from core.local_proxy import ProxyRotator


def _make_rotator():
    """固定一份候选池（闭包持有同一批 dict 对象，便于身份断言）。"""
    pool = [
        {"ip": "1.1.1.1", "port": 8080, "protocol": "http",
         "alive": True, "latency_ms": 100},
        {"ip": "2.2.2.2", "port": 8080, "protocol": "http",
         "alive": True, "latency_ms": 200},
    ]
    return ProxyRotator(lambda: pool), pool


def test_not_locked_initially():
    r, _ = _make_rotator()
    assert r.is_locked() is False
    assert r.locked_proxy() is None


def test_lock_marks_and_returns_proxy():
    r, pool = _make_rotator()
    p = pool[0]
    r.lock(p)
    assert r.is_locked() is True
    assert r.locked_proxy() is p
    assert r.pick() is p
    assert r.current() is p


def test_locked_proxy_not_rotated():
    r, pool = _make_rotator()
    p = pool[0]
    r.lock(p)
    # rotate / report_fail / pick_https 都不能把锁定代理换掉
    assert r.rotate() is p
    r.report_fail(p)
    assert r.pick() is p
    assert r.pick_https() is p


def test_unlock_restores_auto_switch():
    r, pool = _make_rotator()
    p = pool[0]
    r.lock(p)
    r.unlock()
    assert r.is_locked() is False
    assert r.locked_proxy() is None
    # 解锁后 rotate 能切到第二个候选（恢复自动轮换）
    assert r.rotate() is pool[1]


def test_lock_none_alias_for_unlock():
    r, pool = _make_rotator()
    r.lock(pool[0])
    r.lock(None)
    assert r.is_locked() is False


def test_lock_thread_smoke():
    r, pool = _make_rotator()
    p = pool[0]
    errors = []

    def worker():
        try:
            for _ in range(200):
                r.lock(p)
                r.is_locked()
                r.unlock()
        except Exception as e:  # pragma: no cover - 线程安全冒烟
            errors.append(e)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []


def test_untested_alive_node_is_selectable():
    """刚导入订阅、还没测速的节点（latency_ms 缺失/0）必须可选。

    回归：旧实现按 `p.get("latency_ms", 99999)` 判门槛，未测速一律被当成 99999ms，
    导致「导完订阅刚点启动就 502 No Available Upstream」。
    """
    pool = [{"ip": "3.3.3.3", "port": 8080, "protocol": "http",
             "alive": True, "https_ok": True}]
    r = ProxyRotator(lambda: pool)
    assert r.pick_https() is pool[0]
    assert pool[0] in r._candidates()
    pool[0]["latency_ms"] = 0
    assert r.pick_https() is pool[0]


def test_measured_slow_node_still_filtered():
    """真测出延迟且超上限的节点仍要被剔除，门槛不能形同虚设。"""
    pool = [{"ip": "4.4.4.4", "port": 8080, "protocol": "http",
             "alive": True, "https_ok": True, "latency_ms": 9000}]
    r = ProxyRotator(lambda: pool, max_latency_ms=3000)
    assert r._candidates() == []
