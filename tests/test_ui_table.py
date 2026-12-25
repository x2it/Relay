# -*- coding: utf-8 -*-
"""节点列表的交互约定（源码级断言）。

这些是「用起来能感觉到、但没有窗口就测不到」的东西，所以直接钉在实现上：
1. 双击要按区域分流——行上锁节点、表头排序、分隔线自适应列宽；
   混成一个动作时，双击表头会弹「请先选中要锁定的节点」。
2. 表头与单元格必须用同一份对齐表，排序重建表头也要带回对齐，
   否则「有的居中、有的左对齐」还会回来。
3. 筛选必须覆盖国家与来源，且选项来自池子而不是写死清单。
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _src(*parts) -> str:
    return (ROOT.joinpath(*parts)).read_text(encoding="utf-8")


def _seg(src, start, end):
    i = src.index(start)
    j = src.index(end, i)
    return src[i:j]


def test_double_click_dispatch_by_region():
    src = _src("ui", "main_window.py")
    seg = _seg(src, "def _on_double_click", "def _col_at")
    assert "identify_region" in seg
    assert "separator" in seg
    assert "heading" in seg
    # 锁节点只能在「点到行」之后：heading 分支必须先 return 出去
    assert seg.index('"heading"') < seg.index("_lock_selected()")


def test_header_and_cell_share_anchor_table():
    src = _src("ui", "main_window.py")
    assert "COL_ANCHOR" in src
    build = _seg(src, "def _build_view_list", "def _fit_columns")
    assert "COL_ANCHOR.get(c" in build
    # 表头与单元格两处都取同一份表
    assert build.count("COL_ANCHOR.get(c") >= 2
    # 排序重建表头时不能丢对齐
    sort = _seg(src, "def _on_sort", "def _filter")
    assert "anchor=COL_ANCHOR.get(c" in sort


def test_every_column_is_sortable_or_explicitly_not():
    src = _src("ui", "main_window.py")
    assert "SORTABLE" in src
    build = _seg(src, "def _build_view_list", "def _fit_columns")
    assert "sortable = set(SORTABLE)" in build
    # 表头与排序逻辑用同一集合，避免「一处能点一处不能」
    sort = _seg(src, "def _on_sort", "def _filter")
    assert "for c in SORTABLE" in sort


def test_filter_covers_country_and_source():
    src = _src("ui", "main_window.py")
    filt = _seg(src, "def _filter", "def _refresh_table")
    assert 'self.country_var.get()' in filt
    assert 'self.source_var.get()' in filt
    # 选项随池子枚举，不写死
    sync = _seg(src, "def _sync_filter_choices", "def _update_count")
    assert "_country_text(p) for p in self.proxies" in sync
    assert "_source_text(p) for p in self.proxies" in sync


def test_country_never_left_blank():
    src = _src("ui", "main_window.py")
    seg = _seg(src, "def _country_text", "def _speed_text")
    assert '"未知"' in seg


def test_fill_countries_is_wired_to_geoip():
    src = _src("ui", "main_window.py")
    seg = _seg(src, "def _fill_countries", "def _sync_filter_choices")
    assert "geoip.missing" in seg and "geoip.fill" in seg
    assert "threading.Thread" in seg          # 不能在 UI 线程里阻塞
    assert "self.root.after(0" in seg         # 结果回主线程再刷界面
