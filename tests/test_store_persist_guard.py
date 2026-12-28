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


def test_partial_update_does_not_wipe_pool(db):
    """子集更新不能把整个节点池覆盖掉。

    真实故障：35 个节点被 8 个的子集覆盖成了 8 个，用户看到「节点莫名变少」。
    根因是 save_proxies 靠「盘上比内存新」这个时间戳启发式判断要不要保留，
    而「加载 → 改其中几个 → 保存」这条最常见的路径上两者时间戳相等，
    于是走成「完整列表」，把池子截断了。

    现在有 full 参数明确区分：full=False 是子集更新，其余节点必须保留。
    """
    db.write_text(json.dumps([_node("1.1.1.1"), _node("2.2.2.2"),
                              _node("3.3.3.3")]), encoding="utf-8")
    store.load_proxies()
    # 只更新其中一个节点的状态
    store.save_proxies([{**_node("1.1.1.1"), "https_ok": True}], full=False)
    saved = json.loads(db.read_text(encoding="utf-8"))
    assert {n["ip"] for n in saved} == {"1.1.1.1", "2.2.2.2", "3.3.3.3"}, \
        f"子集更新把池子截断了：{[n['ip'] for n in saved]}"


def test_full_save_still_removes_deleted_nodes(db):
    """full=True 仍然要能删节点（用户明确删除的不能留着）。"""
    db.write_text(json.dumps([_node("1.1.1.1"), _node("2.2.2.2")]), encoding="utf-8")
    store.load_proxies()
    store.save_proxies([_node("1.1.1.1")], full=True)
    saved = json.loads(db.read_text(encoding="utf-8"))
    assert [n["ip"] for n in saved] == ["1.1.1.1"], f"删除没生效：{saved}"
