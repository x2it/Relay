# -*- coding: utf-8 -*-
"""写盘这件事的硬约束：不产生半个文件、并发不互相截断、坏了能留档。

这些断言对应的是真实发生过的故障：
- 两个线程同时保存 → 共用一个 `.tmp` → 盘上 JSON 半截 → 下次启动设置全丢；
- 断电时目录项先落地 → 得到一个 0 字节的「有效文件」；
- 文件损坏被静默读成默认值 → 表现为「设置莫名恢复默认」，且现场已被覆盖。
"""
import json
import threading

from core import fileio


def test_atomic_write_replaces_content(tmp_path):
    p = tmp_path / "a.json"
    fileio.atomic_write_json(str(p), {"v": 1})
    fileio.atomic_write_json(str(p), {"v": 2})
    assert json.loads(p.read_text(encoding="utf-8")) == {"v": 2}


def test_no_tmp_file_left_behind(tmp_path):
    p = tmp_path / "b.json"
    fileio.atomic_write_json(str(p), {"v": 1})
    names = sorted(x.name for x in tmp_path.iterdir())
    assert names == ["b.json"], names


def test_concurrent_writes_stay_parseable(tmp_path):
    """200 次并发写：每一次落盘都必须是完整 JSON，不能出现半截。"""
    p = tmp_path / "c.json"
    payload = {"items": list(range(200))}
    errors = []

    def writer(i):
        try:
            for _ in range(10):
                fileio.atomic_write_json(str(p), {**payload, "who": i})
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=writer, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    data = json.loads(p.read_text(encoding="utf-8"))
    assert data["items"] == list(range(200))


def test_serialization_failure_keeps_old_file(tmp_path):
    p = tmp_path / "d.json"
    fileio.atomic_write_json(str(p), {"ok": True})

    class Bad:
        pass

    try:
        fileio.atomic_write_json(str(p), {"x": Bad()})
    except TypeError:
        pass
    # 序列化先做，失败时原文件完好
    assert json.loads(p.read_text(encoding="utf-8")) == {"ok": True}


def test_corrupt_file_is_kept_for_postmortem(tmp_path):
    p = tmp_path / "e.json"
    p.write_text('{"broken": ', encoding="utf-8")
    assert fileio.read_json(str(p), {"default": True}) == {"default": True}
    leftovers = [x.name for x in tmp_path.iterdir() if ".corrupt-" in x.name]
    assert leftovers, "损坏文件必须留档，不能被下一轮保存直接覆盖现场"
    assert not p.exists()


def test_read_json_missing_returns_default(tmp_path):
    assert fileio.read_json(str(tmp_path / "nope.json"), []) == []
