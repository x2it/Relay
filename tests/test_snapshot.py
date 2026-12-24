# -*- coding: utf-8 -*-
"""可用节点快照：保存、复用、过期与不覆盖保护。"""
import json
import time

from core import store


def test_snapshot_roundtrip(monkeypatch, tmp_path):
    snap_file = tmp_path / "snapshot.json"
    monkeypatch.setattr(store, "SNAPSHOT_FILE", str(snap_file))
    good = store.new_proxy("1.2.3.4", 8080, "http")
    good.update({"alive": True, "https_ok": True, "last_check": "2026-12-23 19:00:00",
                 "latency_ms": 120, "score": 88})
    bad = store.new_proxy("5.6.7.8", 8080, "http")
    bad.update({"alive": False, "last_check": "2026-12-23 19:00:00"})

    payload = store.save_snapshot([good, bad])
    assert payload["count"] == 1
    assert store.snapshot_info()["fresh"] is True
    loaded = store.load_snapshot()
    assert len(loaded) == 1 and loaded[0]["ip"] == "1.2.3.4"


def test_snapshot_expired_returns_empty(monkeypatch, tmp_path):
    snap_file = tmp_path / "snapshot.json"
    monkeypatch.setattr(store, "SNAPSHOT_FILE", str(snap_file))
    good = store.new_proxy("1.2.3.4", 8080, "http")
    good.update({"alive": True, "https_ok": True, "last_check": "2026-12-23 19:00:00"})
    store.save_snapshot([good])
    snap_file.write_text(json.dumps({
        "saved_at": int(time.time()) - 7200, "count": 1, "nodes": [good],
    }), encoding="utf-8")
    assert store.snapshot_info()["count"] == 0
    assert store.load_snapshot() == []


def test_empty_save_keeps_previous_snapshot(monkeypatch, tmp_path):
    snap_file = tmp_path / "snapshot.json"
    monkeypatch.setattr(store, "SNAPSHOT_FILE", str(snap_file))
    good = store.new_proxy("1.2.3.4", 8080, "http")
    good.update({"alive": True, "https_ok": True, "last_check": "2026-12-23 19:00:00"})
    store.save_snapshot([good])
    store.save_snapshot([store.new_proxy("9.9.9.9", 8080)])
    assert len(store.load_snapshot()) == 1
    assert store.load_snapshot()[0]["ip"] == "1.2.3.4"
