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
    assert "val CONCURRENCY = 1..64" in prefs, "下限应允许串行探测"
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


def test_probe_concurrency_is_one_number_on_both_ends():
    """安卓 64、桌面 32 这种分叉就是「同一件事两个上限」。

    桌面端此前把探测并发写死在 core/ready 里（16 / 32 两个数），界面上没有入口，
    用户既调不到也看不见。现在上下限与安卓同数，且都从设置读。
    """
    import re
    ready_src = (ROOT / "core/ready.py").read_text(encoding="utf-8")
    assert "MAX_PROBE_WORKERS = 64" in ready_src
    assert not re.search(r"min\((?:int\(workers[^)]*\)|workers), (?:16|32)\)", ready_src), "core/ready 还留着硬编码的并发上限"

    store_src = (ROOT / "core/store.py").read_text(encoding="utf-8")
    assert '"probe_workers": 16' in store_src

    dialogs = (ROOT / "ui/dialogs.py").read_text(encoding="utf-8")
    assert 'self._field(f"同时探测的节点 (1-{ready_mod.MAX_PROBE_WORKERS})"' in dialogs
    assert '"probe_workers": probe' in dialogs

    prefs = (ANDROID / "data/UserPreferences.kt").read_text(encoding="utf-8")
    android_ceiling = re.search(r"val CONCURRENCY = (\d+)\.\.(\d+)", prefs)
    assert android_ceiling and int(android_ceiling.group(2)) == 64


def test_call_sites_pass_the_setting_not_a_literal():
    for rel, needle in (("main.py", 'load_settings().get("probe_workers"'),
                        ("ui/main_window.py", 'load_settings().get("probe_workers"')):
        src = (ROOT / rel).read_text(encoding="utf-8")
        assert needle in src, f"{rel} 仍用写死的并发数"
        assert "workers=24" not in src and "workers=16" not in src


def test_android_fallbacks_match_the_same_defaults():
    """回退值另写一份数，就会出现「设置里 3000、实际按 1500 判」。"""
    vm = _read("ui/ProxyListViewModel.kt")
    for bad in ("readyMaxLatencyMs, 1500", "readyMinKbps, 200", "fetchTotal, 3000",
                "TEST_TIMEOUT_DEFAULT = 5000", "retestIntervalMin, 30"):
        assert bad not in vm, f"还留着与 PrefRange 不一致的字面量：{bad}"
