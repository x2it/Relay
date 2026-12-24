# -*- coding: utf-8 -*-
"""落盘保护：内存里的旧状态不能把盘上更新的节点抹掉（真实丢数据的场景）。"""
import json
import os

import pytest

from core import store


@pytest.fixture()
def db(tmp_path, monkeypatch):
    path = tmp_path / "proxies.json"
    monkeypatch.setattr(store, "PROXY_DB", str(path))
    store._DISK_STAMP["mtime"] = 0.0
    store._DISK_STAMP["keys"] = frozenset()
    return path


def _node(ip, port=443, proto="ss"):
    return {"ip": ip, "port": port, "protocol": proto}


def test_stale_memory_does_not_wipe_newer_disk_data(db):
    db.write_text(json.dumps([_node("1.1.1.1")]), encoding="utf-8")
    store.load_proxies()          # 内存里只有 1 个
    # 另一个入口写进来 2 个（含新的），文件因此变新
    db.write_text(json.dumps([_node("1.1.1.1"), _node("2.2.2.2")]), encoding="utf-8")
    os.utime(db, (0, 9e9))

    store.save_proxies([_node("1.1.1.1")])   # 界面带着旧状态保存

    saved = json.loads(db.read_text(encoding="utf-8"))
    assert {n["ip"] for n in saved} == {"1.1.1.1", "2.2.2.2"}


def test_memory_state_wins_for_same_node(db):
    db.write_text(json.dumps([_node("1.1.1.1", 443, "ss")]), encoding="utf-8")
    store.load_proxies()
    store.save_proxies([{**_node("1.1.1.1", 443, "ss"), "https_ok": True, "latency_ms": 120}])
    saved = json.loads(db.read_text(encoding="utf-8"))
    assert len(saved) == 1 and saved[0]["https_ok"] is True


def test_normal_save_rewrites_removed_nodes(db):
    db.write_text(json.dumps([_node("1.1.1.1"), _node("2.2.2.2")]), encoding="utf-8")
    store.load_proxies()
    store.save_proxies([_node("1.1.1.1")])   # 用户删除了节点：这条要真的删掉
    saved = json.loads(db.read_text(encoding="utf-8"))
    assert [n["ip"] for n in saved] == ["1.1.1.1"]
