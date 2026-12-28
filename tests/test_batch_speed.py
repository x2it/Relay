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
    """批量验证成功后必须真的测速。

    v3.12.12 起批量路径不再「只问延迟」：改用 BatchProber.verify，
    每个节点一个内核 socks 口，真把目标站打开、拿到正文、量出速率。
    这样「可用」与「速度」出自同一次访问，不会再出现
    「面板说不可用、面板又报了个漂亮速度」这种自相矛盾。
    """
    from core import checker
    src = inspect.getsource(checker.check_batch)
    assert "prober.verify" in src, \
        "check_batch 走批量路径后没有做真实验证：延迟与可用性会各说各话"
    from core import batch_probe
    vsrc = inspect.getsource(batch_probe.BatchProber.verify)
    assert "measure_via_socks" in vsrc, \
        "批量真实验证里没有测速：订阅导出会因速度恒 0 而全空"
    assert "curlprobe.probe" in vsrc, \
        "批量真实验证里没有真的取正文：可用性又退回了「只探延迟」"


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

    def _fake_save(proxies, full=True):
        # 现在 save_proxies 有 full 参数：子集更新必须传 full=False，
        # 否则会把整个池子覆盖成这个子集（实测 35 → 8）
        saved["n"] = len(proxies)
        saved["full"] = full

    import core.speedtest as st
    import core.store as store_mod
    monkeypatch.setattr(st, "measure", _fake_measure)
    monkeypatch.setattr(store_mod, "save_proxies", _fake_save)

    checker._measure_batch_speeds([node])

    assert captured.get("called"), "没有调用 speedtest.measure"
    assert node["speed_kbps"] == 512.0, f"速度没写回节点：{node.get('speed_kbps')}"
    assert saved.get("n") == 1, "没有落盘"
    assert saved.get("full") is False, \
        f"子集更新必须用 full=False，否则整个池子会被覆盖（实际 full={saved.get('full')}）"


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


def test_port_span_is_contiguous_and_bindable():
    """批量验证要一段连续可绑端口。

    只取一个随机端口再往后数，可能在 65530 附近越过 65535，也可能撞上别的进程；
    撞上时内核起不来，整批节点会得到同一个假失败。
    """
    import socket

    from core.batch_probe import _free_port_span

    base = _free_port_span(8)
    assert 1 <= base <= 65535
    assert base + 8 <= 65535, f"端口段越过上界：{base}+8"
    held = []
    try:
        for i in range(1, 9):
            s = socket.socket()
            s.bind(("127.0.0.1", base + i))
            held.append(s)
    finally:
        for s in held:
            s.close()
