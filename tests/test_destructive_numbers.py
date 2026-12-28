# -*- coding: utf-8 -*-
"""删除类操作的条数必须说全库，不能沿用屏幕上那份被截断的列表。

真实故障：节点页标题「库内 2998 条」，点「清空全部」的确认框写「将删除 1500 条」。
1500 是列表展示上限，删除动作删的却是整张表。用户看到的数与真发生的事对不上，
既能吓到人，也会让人以为「只删了一半」。同类问题还包括把筛选后的条数当全库报。
"""
from __future__ import annotations

import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ANDROID = os.path.join(ROOT, "android", "app", "src", "main", "java", "com", "freeproxy", "app")


def test_android_clear_confirm_reports_whole_table():
    screen = open(os.path.join(ANDROID, "ui", "screens", "ProxyListScreen.kt"), encoding="utf-8").read()
    start = screen.index("清空全部节点？")
    block = screen[start:start + 900]
    assert "state.dbCount" in block, "确认框要用全库条数"
    assert "${state.total}" not in block, "确认框不许用筛选后/列表长度冒充全库"
    assert "UI_LIST_LIMIT" in block, "要说清列表只载入了一部分"

    dao = open(os.path.join(ANDROID, "data", "db", "ProxyDao.kt"), encoding="utf-8").read()
    assert '@Query("DELETE FROM proxies")' in dao, "清空必须清整张表，与文案一致"


def test_android_footer_separates_three_denominators():
    screen = open(os.path.join(ANDROID, "ui", "screens", "ProxyListScreen.kt"), encoding="utf-8").read()
    assert "已载入 ${state.loadedCount} 条 · 库内 ${state.dbCount} 条" in screen
    vm = open(os.path.join(ANDROID, "ui", "ProxyListViewModel.kt"), encoding="utf-8").read()
    assert "loadedCount = all.size" in vm


def test_desktop_clear_dead_confirms_with_real_counts():
    src = open(os.path.join(ROOT, "ui", "main_window.py"), encoding="utf-8").read()
    start = src.index("def _on_clear_dead")
    block = src[start:start + 1500]
    assert "messagebox.askyesno" in block, "删除前要确认"
    assert "len(victims)" in block and "剩 " in block, "确认与结果都要报条数"
    assert "not p.get(\"last_check\")" in block, "未检测过的节点不删"
    assert "locked_key" in block, "已锁定的节点不删，否则出口会被顺手解开"
