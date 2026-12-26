# -*- coding: utf-8 -*-
"""「手动选的节点启用不了」的根因回归。

历史行为：`lock_to` 先直连探测节点、失败就直接拒绝锁定。可有些节点经内核转发
能打开网站、直连探测却过不去（协议握手差异 / 探测目标被节点侧限速），于是出现
「快速开始打开 Google 正常，手动选这个节点却说建不起隧道」。

现在的口径：判据只有一条——从本地代理端口能不能打开网站。直连探测降级为
「解释失败原因」用，不参与准入。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import selection  # noqa: E402

NODE = {"ip": "10.0.0.9", "port": 8388, "protocol": "ss",
        "latency_ms": 80, "last_check": "2026-12-26 10:00:00", "check_ok": True}


class _Rotator:
    def __init__(self, locked=None):
        self._locked = locked

    def lock(self, node):
        self._locked = node

    def unlock(self):
        self._locked = None

    def locked_proxy(self):
        return self._locked


class _Server:
    def __init__(self, running=True, rotator=None):
        self._running = running
        self.host = "127.0.0.1"
        self.port = 8888
        self.rotator = rotator or _Rotator()
        self._engine = None

    def is_running(self):
        return self._running

    def set_engine(self, v):
        self._engine = v

    def engine_alive(self):
        return True


def test_direct_probe_failure_no_longer_blocks(monkeypatch, tmp_path):
    monkeypatch.setenv("RELAY_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(selection.tunnel_check, "probe_node",
                        lambda *a, **k: (False, "直连探测失败"))
    monkeypatch.setattr(selection.tunnel_check, "probe_via_local_proxy",
                        lambda *a, **k: (True, "TLS 握手成功"))
    monkeypatch.setattr(selection, "_engine_apply", lambda s, n, timeout=6.0: (True, "内核已切"))
    srv = _Server()
    ok, msg = selection.lock_to(srv, NODE)
    assert ok, msg
    assert srv.rotator.locked_proxy() is NODE


def test_browser_path_failure_rolls_back(monkeypatch, tmp_path):
    monkeypatch.setenv("RELAY_DATA_DIR", str(tmp_path))
    prev = {"ip": "10.0.0.1", "port": 1080, "protocol": "http"}
    monkeypatch.setattr(selection.tunnel_check, "probe_via_local_proxy",
                        lambda *a, **k: (False, "自检超时"))
    monkeypatch.setattr(selection.tunnel_check, "probe_node",
                        lambda *a, **k: (True, "隧道可用"))
    monkeypatch.setattr(selection, "_engine_apply", lambda s, n, timeout=6.0: (True, "内核已切"))
    srv = _Server(rotator=_Rotator(prev))
    ok, msg = selection.lock_to(srv, NODE)
    assert not ok
    assert srv.rotator.locked_proxy() == prev, "失败必须回到上一个出口，不留半截"
    assert "直连是通的" in msg, "要给用户区分：节点能用，是本地链路没过"


def test_lock_when_proxy_down_does_not_need_probe(monkeypatch, tmp_path):
    monkeypatch.setenv("RELAY_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(selection.tunnel_check, "probe_node",
                        lambda *a, **k: (False, "没起代理"))
    srv = _Server(running=False)
    ok, msg = selection.lock_to(srv, NODE)
    assert ok and "启动后即走该节点" in msg
