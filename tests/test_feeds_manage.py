# -*- coding: utf-8 -*-
"""订阅源的「就地编辑」：改名不动节点，换地址按新来源重算。

用户的问法是「公开源能加能改能删，订阅源呢，能导多个并管理吗」——
能导多个、能刷新/停用/移除，唯独缺「编辑」：机场换域名或 token 重置时
只能删了重加，启用状态与命名都跟着丢。这里把这条路补齐。
"""
from __future__ import annotations

from core import feeds


def _clean(tmp_path, monkeypatch):
    """把持久化路径指到临时目录：绝不能写进真实的 data/feeds.json。"""
    monkeypatch.setattr(feeds, "DATA_DIR", str(tmp_path), raising=False)
    monkeypatch.setattr(feeds, "FEEDS_FILE", str(tmp_path / "feeds.json"), raising=False)


def test_multiple_subscriptions_are_independent(tmp_path, monkeypatch):
    _clean(tmp_path, monkeypatch)
    a = feeds.add("https://a.example.com/sub?token=1")
    b = feeds.add("https://b.example.com/sub?token=2")
    assert a["id"] != b["id"]
    assert len(feeds.load()) == 2
    feeds.set_enabled(b["id"], False)
    assert [f["enabled"] for f in feeds.load() if f["id"] == a["id"]] == [True]


def test_update_renames_without_touching_url_or_nodes(tmp_path, monkeypatch):
    _clean(tmp_path, monkeypatch)
    f = feeds.add("https://a.example.com/sub?token=1")
    up = feeds.update(f["id"], name="机场 A")
    assert up["name"] == "机场 A"
    assert up["url"] == "https://a.example.com/sub?token=1"
    assert up["id"] == f["id"], "只改名不该换 id，否则停用状态与去重关系都会断"


def test_update_url_resets_stale_parse_results(tmp_path, monkeypatch):
    _clean(tmp_path, monkeypatch)
    f = feeds.add("https://a.example.com/sub?token=1")
    rows = feeds.load()
    rows[0].update({"count": 39, "format": "clash", "updated_at": "2026-12-24 10:00",
                    "error": "旧错误"})
    feeds.save(rows)

    up = feeds.update(f["id"], url="https://new.example.com/sub?token=1")
    assert up["url"].endswith("new.example.com/sub?token=1")
    assert up["count"] == 0 and up["format"] == "" and up["error"] == ""
    assert up["updated_at"] == "", "换了地址，旧的刷新结论不再代表这条订阅"
    assert feeds.load()[0]["id"] == up["id"]


def test_update_refuses_duplicate_url_and_bad_scheme(tmp_path, monkeypatch):
    _clean(tmp_path, monkeypatch)
    feeds.add("https://a.example.com/sub")
    b = feeds.add("https://b.example.com/sub")
    try:
        feeds.update(b["id"], url="https://a.example.com/sub")
    except ValueError as exc:
        assert "已经登记" in str(exc)
    else:
        raise AssertionError("两条订阅不该被改成同一个地址")
    try:
        feeds.update(b["id"], url="ftp://x")
    except ValueError as exc:
        assert "http" in str(exc)
    else:
        raise AssertionError("非 http(s) 地址必须拒绝")

    # 拒绝之后数据不能被改坏
    assert [f["url"] for f in feeds.load() if f["id"] == b["id"]] == ["https://b.example.com/sub"]


def test_web_and_desktop_expose_edit():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    web = (root / "console/plugins/feeds.py").read_text(encoding="utf-8")
    ui = (root / "ui/dialogs.py").read_text(encoding="utf-8")
    assert '("PATCH", "/api/feeds", update_route)' in web
    assert 'class FeedEditDialog' in ui
    assert 'RoundedButton(btns, "编辑选中", command=self._edit' in ui
