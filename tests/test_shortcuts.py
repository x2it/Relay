# -*- coding: utf-8 -*-
"""快速开始里的快捷站点：顺序、去重、增删改、持久化。

这张清单原来是写死在 `_show_oneshot_menu` 里的四个元组，加站要改代码、
删站没入口。现在它是数据，用户可编辑，所以必须把边界钉死：
不合法的网址进不来、重复的进不来、空的清单不会被"默认值"偷偷覆盖。
"""
from __future__ import annotations

import pytest

from core import shortcuts as sc
from core import store


def test_defaults_order_puts_x_between_facebook_and_github():
    labels = [s["label"] for s in sc.DEFAULT_SITES]
    assert labels == ["Google", "YouTube", "Facebook", "X", "GitHub"]
    i_fb = labels.index("Facebook")
    i_x = labels.index("X")
    i_gh = labels.index("GitHub")
    assert i_fb < i_x < i_gh
    assert sc.DEFAULT_SITES[i_x]["url"] == "https://x.com/"


@pytest.mark.parametrize("raw,expected", [
    ("x.com", "https://x.com"),
    ("  https://x.com/  ", "https://x.com/"),
    ("http://example.com/a", "http://example.com/a"),
])
def test_normalize_accepts_and_fixes_input(raw, expected):
    assert sc.normalize_url(raw) == expected


@pytest.mark.parametrize("raw", ["", "   ", "ftp://x.com", "notaurl", "https://", "https://a b.com"])
def test_normalize_rejects_junk(raw):
    assert sc.normalize_url(raw) is None


def test_label_falls_back_to_host_and_is_truncated():
    items = sc.add([], "", "https://www.threads.net/")
    assert items[0]["label"] == "www.threads.net"
    long_items = sc.add([], "字" * 40, "https://t.co/")
    assert len(long_items[0]["label"]) == sc.MAX_LABEL


def test_add_rejects_duplicate_and_respects_cap():
    with pytest.raises(ValueError):
        sc.add(sc.defaults(), "另一个 X", "https://x.com/")
    full = [{"label": f"s{i}", "url": f"https://s{i}.example.com/"} for i in range(sc.MAX_SITES)]
    with pytest.raises(ValueError):
        sc.add(full, "溢出", "https://overflow.example.com/")


def test_update_move_remove_keep_order_semantics():
    items = sc.defaults()
    moved = sc.move(items, 3, -1)          # X 上移一位，落在 Facebook 之前
    assert [s["label"] for s in moved][2:5] == ["X", "Facebook", "GitHub"]
    assert sc.move(moved, 0, -1) == moved   # 越界不动、不报错

    renamed = sc.update(items, 3, "X（推特）", "https://x.com/")
    assert renamed[3]["label"] == "X（推特）"
    with pytest.raises(ValueError):
        sc.update(items, 3, "撞车", "https://www.google.com/")

    assert len(sc.remove(items, 0)) == len(items) - 1
    with pytest.raises(ValueError):
        sc.remove(items, 99)


def test_clean_dedupes_and_drops_invalid():
    cleaned = sc.clean([
        {"label": "A", "url": "https://a.com/"},
        {"label": "A again", "url": "https://a.com/"},
        {"label": "坏", "url": "javascript:alert(1)"},
        "not-a-dict",
    ])
    assert cleaned == [{"label": "A", "url": "https://a.com/"}]


def test_load_save_roundtrip_and_empty_is_respected(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "SETTINGS_FILE", str(tmp_path / "settings.json"))

    settings = store.load_settings()
    assert sc.load(settings) == sc.defaults(), "没存过就是默认清单"

    saved = sc.save([{"label": "X", "url": "https://x.com/"}], settings)
    assert saved == [{"label": "X", "url": "https://x.com/"}]
    assert sc.load() == saved, "存盘后从磁盘读回来必须一致"

    sc.save([], {})              # 用户清空
    settings_now = store.load_settings()
    assert settings_now["shortcuts"] == []
    assert sc.load(settings_now) == [], "用户清空就是清空，不能回落默认"


def test_oneshot_menu_follows_the_editable_list():
    """菜单不是第二份写死的名单：改清单，菜单跟着变，X 在 Facebook 与 GitHub 之间。"""
    from ui.main_window import oneshot_entries

    labels = [label for label, _url in oneshot_entries({})]
    assert labels == ["打开 Google", "打开 YouTube", "打开 Facebook", "打开 X", "打开 GitHub"]

    custom = {"shortcuts": [{"label": "X", "url": "https://x.com/"},
                            {"label": "Google", "url": "https://www.google.com/"}]}
    assert [l for l, _u in oneshot_entries(custom)] == ["打开 X", "打开 Google"]
    assert oneshot_entries({"shortcuts": []}) == []
