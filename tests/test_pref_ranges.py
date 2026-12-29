# -*- coding: utf-8 -*-
"""数值设置的上下限必须只有一处定义，而且不设「看着顺眼」的小上限。

真实反馈：列表 39 条，而「同时探测的节点」最多只能调到 24，一次测不完；
更糟的是该项在「找可用」里根本没被读，调大调小都不影响结果。
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANDROID = ROOT / "android/app/src/main/java/com/freeproxy/app"


def _read(rel: str) -> str:
    return (ANDROID / rel).read_text(encoding="utf-8")


def test_steppers_take_ranges_from_one_table():
    screen = _read("ui/screens/SettingsScreen.kt")
    literals = re.findall(r"range = (\d+\.\.\d+)", screen)
    assert not literals, f"设置页还有写死的区间：{literals}"
    assert "range = PrefRange." in screen


def test_concurrency_ceiling_matches_kernel_fleet():
    prefs = _read("data/UserPreferences.kt")
    vpn = _read("vpn/SingBoxManager.kt")
    assert "val CONCURRENCY = 2..64" in prefs
    assert "const val MAX_FLEET_NODES = 64" in vpn
    # 上限是内核能同时挂的节点数，两者不一致就会出现「能设但设了没用」
    assert "MAX_FLEET_NODES" in prefs or "64" in prefs


def test_no_narrow_clamp_left_behind():
    for rel in ("ui/ProxyListViewModel.kt", "data/UserPreferences.kt"):
        src = _read(rel)
        assert "coerceIn(2, 24)" not in src, f"{rel} 还留着 24 的死上限"
        assert "coerceIn(1, 32)" not in src, f"{rel} 还在把并发另按 32 收"


def test_probe_concurrency_is_actually_used():
    finder = _read("net/ReadyFinder.kt")
    assert "runCatching" in finder
    assert "gate.withPermit" in finder, "找可用没有用上「同时探测的节点」，设置是死的"


def test_ready_bar_shares_the_same_ranges():
    criteria = _read("net/ReadyCriteria.kt")
    for key in ("READY_LATENCY", "READY_MIN_KBPS", "READY_NEED", "MAX_FAIL"):
        assert f"PrefRange.{key}" in criteria, f"归一化没有引用 PrefRange.{key}，又成了一套数"


def test_ui_initials_come_from_the_same_defaults():
    screen = _read("ui/screens/SettingsScreen.kt")
    literals = re.findall(r"collectAsState\(initial = \d+\)", screen)
    assert not literals, f"界面初值又写成字面量：{literals}（1500 与 3000 打架就是这么来的）"
