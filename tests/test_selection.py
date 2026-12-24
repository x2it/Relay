# -*- coding: utf-8 -*-
"""选路落地与测速的回归测试（全离线，不碰真实网络）。

对应两条用户报的「看起来像假能力」：
1. 右键锁定节点跟「直接应用这个 IP」不是一回事——锁了却打不开 Google，
   而一键流程反而能打开；
2. 「速度」列永远空着，被当成假功能。
"""
from __future__ import annotations

import pytest

from core import selection, speedtest
from core.local_proxy import ProxyRotator


class _FakeServer:
    def __init__(self, running=True):
        self.rotator = ProxyRotator([])
        self._running = running
        self.engine = "unset"
        self.host = "127.0.0.1"
        self.port = 8888

    def is_running(self):
        return self._running

    def set_engine(self, addr):
        self.engine = addr

    def engine_alive(self, timeout=0.6):
        return bool(self.engine)


GOOD = {"ip": "1.1.1.1", "port": 443, "protocol": "vless", "https_ok": True,
        "alive": True, "latency_ms": 120}


@pytest.fixture(autouse=True)
def _no_state_io(monkeypatch):
    """选路状态落盘在真实用户目录，测试里换成内存记录。"""
    seen = {}
    monkeypatch.setattr(selection.runtime_state, "set_selection",
                        lambda mode, key="": seen.setdefault("sel", (mode, key)))
    return seen


def _patch_engine(monkeypatch, ok=True):
    class _St:
        running = ok
        socks = "127.0.0.1:1080"
        last_error = "" if ok else "boom"

    class _Engine:
        binary = "/bin/true"

        def start(self, node):
            return _St()

    import core.engine as engine_mod
    monkeypatch.setattr(engine_mod, "ENGINE", _Engine(), raising=False)


def test_lock_refuses_node_that_cannot_build_tunnel(monkeypatch):
    """隧道建不起来的节点不许锁：锁了浏览器必然打不开，正是用户的现场。"""
    monkeypatch.setattr(selection.tunnel_check, "probe_node",
                        lambda *a, **k: (False, "建隧道失败：ConnectionResetError"))
    srv = _FakeServer()
    ok, detail = selection.lock_to(srv, GOOD)
    assert not ok
    assert "建不起 HTTPS 隧道" in detail
    assert srv.rotator.locked_proxy() is None, "失败时不能留下半截锁定状态"


def test_lock_applies_engine_and_confirms_local_path(monkeypatch):
    monkeypatch.setattr(selection.tunnel_check, "probe_node", lambda *a, **k: (True, "ok"))
    monkeypatch.setattr(selection.tunnel_check, "probe_via_local_proxy",
                        lambda *a, **k: (True, "ok"))
    _patch_engine(monkeypatch)
    srv = _FakeServer()
    ok, detail = selection.lock_to(srv, GOOD)
    assert ok, detail
    assert srv.rotator.locked_proxy() is GOOD
    assert srv.engine == ("127.0.0.1", 1080), "锁了还要真把内核切过去，不然走的是上一个节点"
    assert "自检通过" in detail


def test_lock_rolls_back_when_local_probe_fails(monkeypatch):
    """节点本身能握手，但经本地代理打不开：说明内核没跟上，必须回滚。"""
    monkeypatch.setattr(selection.tunnel_check, "probe_node", lambda *a, **k: (True, "ok"))
    monkeypatch.setattr(selection.tunnel_check, "probe_via_local_proxy",
                        lambda *a, **k: (False, "隧道没到目标"))
    _patch_engine(monkeypatch)
    srv = _FakeServer()
    ok, detail = selection.lock_to(srv, GOOD)
    assert not ok and "已恢复到上一个出口" in detail
    assert srv.rotator.locked_proxy() is None
    assert srv.engine is None, "回滚时内核要放下，不能继续指着失败节点"


def test_engine_without_binary_still_locks_and_uses_builtin_stack(monkeypatch):
    """没装内核不是失败：内置协议栈一样能把流量带出去，只是慢一点。"""
    monkeypatch.setattr(selection.tunnel_check, "probe_node", lambda *a, **k: (True, "ok"))
    monkeypatch.setattr(selection.tunnel_check, "probe_via_local_proxy",
                        lambda *a, **k: (True, "ok"))
    monkeypatch.setattr(selection, "_engine_apply", lambda s, n, timeout=6.0: (False, "未装内核，已用内置协议栈"))
    srv = _FakeServer()
    ok, detail = selection.lock_to(srv, GOOD)
    assert ok and "内置协议栈" in detail


def test_unlock_clears_lock_and_engine(monkeypatch):
    srv = _FakeServer()
    srv.rotator.lock(GOOD)
    srv.set_engine(("127.0.0.1", 1080))
    selection.unlock(srv)
    assert srv.rotator.locked_proxy() is None
    assert srv.engine is None


def test_adopt_existing_lock_drops_dead_node(monkeypatch):
    dead = dict(GOOD, https_ok=False)
    srv = _FakeServer()
    srv.rotator.lock(dead)
    ok, detail = selection.adopt_existing_lock(srv)
    assert not ok and "已失效" in detail
    assert srv.rotator.locked_proxy() is None


def test_desktop_and_console_share_one_lock_implementation():
    """口径只有一份：任何入口自己拼 rotator.lock 都会重新长出「锁了不走它」。"""
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    ui = (root / "ui/main_window.py").read_text(encoding="utf-8")
    web = (root / "console/plugins/capabilities.py").read_text(encoding="utf-8")
    assert "selection.lock_to" in ui
    assert "selection.lock_to" in web
    assert '"设为当前上游"' not in ui, "语义重复的第二个锁定入口已经合并掉了"


# ---------------- 测速 ----------------

class _FakeTLS:
    def __init__(self, body: bytes):
        self._buf = b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n" % len(body) + body
        self.closed = False

    def sendall(self, _data):
        pass

    def recv(self, _n):
        chunk, self._buf = self._buf[:65536], self._buf[65536:]
        return chunk

    def close(self):
        self.closed = True


def test_speed_measured_from_real_body(monkeypatch):
    import core.protocols as protocols
    body = b"x" * (256 * 1024)
    monkeypatch.setattr(protocols, "connect_proxy", lambda *a, **k: _FakeTLS(body))
    monkeypatch.setattr(protocols, "tls_over_stream", lambda stream, host, timeout=None: stream)
    kbps = speedtest.measure(GOOD, timeout=6.0)
    assert kbps > 0, "读到 256KB 必须得出一个速率，而不是 0"


def test_speed_falls_back_to_next_source(monkeypatch):
    """第一个下载源建不起隧道时换下一个，而不是直接判「没有速度」。"""
    import core.protocols as protocols
    calls = []

    def fake_connect(proxy, host, port, timeout=None):
        calls.append(host)
        if len(calls) == 1:
            raise OSError("blocked")
        return _FakeTLS(b"y" * 8192)

    monkeypatch.setattr(protocols, "connect_proxy", fake_connect)
    monkeypatch.setattr(protocols, "tls_over_stream", lambda stream, host, timeout=None: stream)
    kbps = speedtest.measure(GOOD, timeout=6.0)
    assert len(calls) >= 2, "应当尝试备选下载源"
    assert kbps > 0


def test_speed_zero_means_untested_not_fake(monkeypatch):
    import core.protocols as protocols
    monkeypatch.setattr(protocols, "connect_proxy",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("dead")))
    assert speedtest.measure(GOOD, timeout=2.0) == 0.0


def test_speed_text_distinguishes_untested_from_unmeasured():
    from ui.main_window import _speed_text
    assert _speed_text({"alive": False}) == "—"
    assert _speed_text({"alive": True, "last_check": "t", "speed_kbps": 0}) == "未测得"
    assert _speed_text({"alive": True, "last_check": "t", "speed_kbps": 512}) == "512 KB/s"
