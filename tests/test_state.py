# -*- coding: utf-8 -*-
"""持久化：测过的数据不白测，选过的节点下次还用它。"""
from __future__ import annotations

import datetime
import json

import pytest

from core import state


def _ts(minutes_ago: int) -> str:
    when = datetime.datetime.now() - datetime.timedelta(minutes=minutes_ago)
    return when.strftime("%Y-%m-%d %H:%M:%S")


@pytest.fixture()
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(state, "STATE_FILE", str(tmp_path / "runtime.json"))
    return tmp_path / "runtime.json"


def test_freshness_by_kind(store):
    fresh = {"ip": "1.1.1.1", "port": 80, "latency_ms": 120,
             "speed_kbps": 500, "last_check": _ts(1)}
    old = {"ip": "2.2.2.2", "port": 80, "latency_ms": 300,
           "speed_kbps": 0, "last_check": _ts(60 * 5)}
    never = {"ip": "3.3.3.3", "port": 80}
    assert state.is_fresh(fresh, "latency") is True
    assert state.is_fresh(fresh, "speed") is True
    assert state.is_fresh(old, "alive") is False
    assert state.is_fresh(old, "latency") is False
    assert state.is_fresh(never, "latency") is False
    # 60 分钟前的测速仍在 24 小时有效期内
    assert state.is_fresh({**old, "speed_kbps": 800}, "speed") is True


def test_pending_only_returns_stale(store):
    nodes = [
        {"ip": "1.1.1.1", "port": 80, "last_check": _ts(2), "latency_ms": 90},
        {"ip": "2.2.2.2", "port": 80, "last_check": _ts(120), "latency_ms": 900},
        {"ip": "3.3.3.3", "port": 80},
    ]
    pending = state.pending_for_check(nodes)
    assert [p["ip"] for p in pending] == ["2.2.2.2", "3.3.3.3"]
    assert len(state.pending_for_check(nodes, force=True)) == 3


def test_selection_survives_restart(store):
    node = {"ip": "5.5.5.5", "port": 1080, "protocol": "socks5", "config": {}}
    key = state.node_key(node)
    state.set_selection("locked", key)
    # 模拟重启：只从磁盘读
    assert state.get_selection()["mode"] == "locked"
    assert state.get_selection()["node_id"] == key
    assert state.resolve_target([node]) is node
    assert state.resolve_target([{"ip": "9.9.9.9", "port": 1}]) is None
    saved = json.loads(store.read_text(encoding="utf-8"))
    assert saved["selection"]["node_id"] == key


def test_apply_restores_lock_and_falls_back(store):
    class Rot:
        locked = None

        def lock(self, node):
            self.locked = node

        def unlock(self):
            self.locked = None

    node = {"ip": "6.6.6.6", "port": 443, "protocol": "trojan", "config": {},
            "alive": True, "latency_ms": 80}
    rot = Rot()
    state.set_selection("locked", state.node_key(node))
    info = state.apply(rot, [node])
    assert info["applied"] is True and rot.locked is node

    # 节点被删掉后：如实退回自动，不静默用一个不存在的节点
    info = state.apply(rot, [])
    assert info["mode"] == "auto" and rot.locked is None


def test_fastest_prefers_measured_paid(store):
    free = {"ip": "1.1.1.1", "port": 80, "alive": True, "latency_ms": 50, "tier": "free"}
    paid = {"ip": "8.8.8.8", "port": 80, "alive": True, "latency_ms": 180, "tier": "paid"}
    assert state.resolve_fastest([free, paid]) is paid
    assert state.resolve_fastest([{"ip": "1.1.1.1", "port": 1}]) is None


def test_privacy_mode_persisted(store):
    assert state.get_privacy() == "encrypt-all"
    state.set_privacy("smart")
    assert state.get_privacy() == "smart"
    state.set_privacy("bogus")
    assert state.get_privacy() == "encrypt-all"


def test_ttl_overrides(store):
    state.update(ttls={"latency": 0})
    node = {"ip": "1.1.1.1", "port": 80, "last_check": _ts(0), "latency_ms": 10}
    assert state.is_fresh(node, "latency") is False   # 0 表示永不认为新鲜
    state.update(ttls={"latency": 7200})
    assert state.is_fresh(node, "latency") is True
