# -*- coding: utf-8 -*-
"""首页的两个数：库内条数与可用条数，都必须是全库口径。"""
from __future__ import annotations

import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ANDROID = os.path.join(ROOT, "android", "app", "src", "main", "java", "com", "freeproxy", "app")


def test_home_shows_stored_and_usable_from_sql():
    vm = open(os.path.join(ANDROID, "ui", "HomeViewModel.kt"), encoding="utf-8").read()
    screen = open(os.path.join(ANDROID, "ui", "screens", "HomeScreen.kt"), encoding="utf-8").read()
    assert "repo.observeCount()" in vm
    assert "repo.observeUsableCount()" in vm
    assert "库内 $storedCount · 可用 $usableCount" in screen


def test_node_list_title_is_single_line_full_library():
    """节点页标题只放两个全库数；屏幕内口径（仅HTTP / 达标 / 列表上限）放底部统计。"""
    screen = open(os.path.join(ANDROID, "ui", "screens", "ProxyListScreen.kt"), encoding="utf-8").read()
    title = screen.split("库内 ${state.dbCount} 条 · 可用 ${state.usableAll}", 1)[0][-320:]
    assert "maxLines = 1" in screen.split("库内 ${state.dbCount} 条 · 可用 ${state.usableAll}", 1)[1][:400]
    assert title  # 存在即可，避免空断言
    bottom = screen.split("if (state.dbCount > com.freeproxy.app.data.ProxyRepository.UI_LIST_LIMIT)", 1)[1][:400]
    assert "列表载入前" in bottom
