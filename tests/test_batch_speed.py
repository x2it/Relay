# -*- coding: utf-8 -*-
"""批量验证路径必须补测速。

真实踩过的坑（v3.12.11）：加密节点走 BatchProber 批量探测，那条路径只问延迟、
不下载测速；而订阅导出按「延迟 ≤ 门槛 且 速度 ≥ 门槛」双条件筛节点。
速度值恒为 0 → 全部节点被滤掉 → 第三方拉到的订阅是空的，
而界面上节点明明显示「可用」。用户侧只能理解成「订阅坏了」。

这两条断言把「批量路径要测速」和「测速结果要落盘」钉住：
前者是能力，后者是持久化——少任何一个，订阅仍然是空的。
"""
import inspect
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def test_batch_path_calls_speed_measurement():
    """批量验证成功后必须调用测速补测函数。"""
    from core import checker
    src = inspect.getsource(checker.check_batch)
    assert "_measure_batch_speeds" in src, \
        "check_batch 走批量路径后没有补测速：订阅导出会因速度恒 0 而全空"


def test_batch_speed_helper_exists_and_saves():
    """补测函数必须存在，且测完要把结果落盘。"""
    from core import checker
    assert hasattr(checker, "_measure_batch_speeds"), "缺 _measure_batch_speeds"
    src = inspect.getsource(checker._measure_batch_speeds)
    assert "speedtest.measure" in src, "补测函数没有真正测速"
    assert "save_proxies" in src, \
        "补测函数没有落盘：update_proxy_status 只改内存，磁盘上的速度仍是 0"


def test_speed_measurement_writes_value(tmp_path, monkeypatch):
    """端到端：补测后节点的速度字段必须是真实数值，而不是 0。"""
    from core import checker

    node = {
        "ip": "example.test", "port": 443, "protocol": "ss",
        "alive": True, "https_ok": True, "latency_ms": 120,
        "config": {"method": "aes-256-gcm", "password": "x"},
    }
    captured = {}

    def _fake_measure(proxy, want_bytes=None, timeout=None):
        captured["called"] = True
        return 512.0

    saved = {}

    def _fake_save(proxies):
        saved["n"] = len(proxies)

    import core.speedtest as st
    import core.store as store_mod
    monkeypatch.setattr(st, "measure", _fake_measure)
    monkeypatch.setattr(store_mod, "save_proxies", _fake_save)

    checker._measure_batch_speeds([node])

    assert captured.get("called"), "没有调用 speedtest.measure"
    assert node["speed_kbps"] == 512.0, f"速度没写回节点：{node.get('speed_kbps')}"
    assert saved.get("n") == 1, "没有落盘"


def test_failed_speed_does_not_kill_node():
    """测速失败只表示「没测得」，不能把节点判死。"""
    from core import checker

    node = {
        "ip": "example.test", "port": 443, "protocol": "ss",
        "alive": True, "https_ok": True, "latency_ms": 120,
        "config": {"method": "aes-256-gcm", "password": "x"},
    }

    def _boom(proxy, want_bytes=None, timeout=None):
        raise OSError("source unreachable")

    import core.speedtest as st
    import core.store as store_mod
    import pytest as _pytest
    monkey = _pytest.MonkeyPatch()
    monkey.setattr(st, "measure", _boom)
    monkey.setattr(store_mod, "save_proxies", lambda ps: None)
    try:
        checker._measure_batch_speeds([node])
    finally:
        monkey.undo()

    assert node.get("alive") is True, "测速失败把节点判死了"
    assert float(node.get("speed_kbps") or 0) == 0.0


def test_dead_nodes_are_not_measured():
    """已死节点不该浪费带宽去测速。"""
    from core import checker

    called = []

    def _fake_measure(proxy, want_bytes=None, timeout=None):
        called.append(proxy.get("ip"))
        return 100.0

    import core.speedtest as st
    import core.store as store_mod
    import pytest as _pytest
    monkey = _pytest.MonkeyPatch()
    monkey.setattr(st, "measure", _fake_measure)
    monkey.setattr(store_mod, "save_proxies", lambda ps: None)
    try:
        checker._measure_batch_speeds([
            {"ip": "dead.test", "port": 1, "protocol": "ss",
             "alive": False, "https_ok": False},
        ])
    finally:
        monkey.undo()

    assert not called, f"给已死节点测速了：{called}"
