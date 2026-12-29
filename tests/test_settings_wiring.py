# -*- coding: utf-8 -*-
"""参数必须「有定义、有界面、有消费方」三件齐全。

3.14 之前 Android 有四个参数只被读、没有界面：并发验证、重测间隔、自动探测层级、
自动挑最快候选数。用户看得到「一键找可用」很快，却不知道它按几条、隔多久、测几层。
这里把这些参数钉住：要么有界面可改，要么说明它不该存在。
"""
from __future__ import annotations

import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ANDROID = os.path.join(ROOT, "android", "app", "src", "main", "java", "com", "freeproxy", "app")

# 参数键 -> 设置页上该出现的痕迹（控件标签或含义词）
KNOBS = {
    "validationConcurrency": ("同时探测的节点", "validationConcurrency"),
    "retestIntervalMin": ("重测间隔", "retestIntervalMin"),
    "autoTestLevels": ("自动探测层级", "autoTestLevels"),
    "autoPickTopN": ("候选节点数", "autoPickTopN"),
}


def test_every_consumed_knob_has_a_control():
    prefs = open(os.path.join(ANDROID, "data", "UserPreferences.kt"), encoding="utf-8").read()
    vm = open(os.path.join(ANDROID, "ui", "SettingsViewModel.kt"), encoding="utf-8").read()
    screen = open(os.path.join(ANDROID, "ui", "screens", "SettingsScreen.kt"), encoding="utf-8").read()
    for key, (label, ident) in KNOBS.items():
        assert f"val {key}: Flow" in prefs, f"UserPreferences 缺少 {key}"
        assert f"suspend fun set{key[0].upper()}{key[1:]}" in prefs, f"UserPreferences 缺少 {key} 的写入"
        assert f"val {key}: Flow" in vm, f"SettingsViewModel 没有暴露 {key}"
        assert ident in screen, f"设置页没有 {key} 的控件"
        assert label in screen, f"设置页缺少 {label} 的标签"


def test_autotest_levels_can_be_toggled_from_ui():
    screen = open(os.path.join(ANDROID, "ui", "screens", "SettingsScreen.kt"), encoding="utf-8").read()
    for level in ("L1_TCP", "L2_HTTP", "L3_HTTPS_GOOGLE"):
        assert level in screen, f"层级 {level} 无法在界面上开关"
    assert "setAutoTestLevels" in screen


def test_fetch_limits_are_read_at_call_time():
    """抓取三限量必须在点「抓取」时读设置，不能写死在调用里。"""
    vm = open(os.path.join(ANDROID, "ui", "ProxyListViewModel.kt"), encoding="utf-8").read()
    assert "readOnce(prefs.fetchWorkers" in vm
    assert "readOnce(prefs.fetchPerSource" in vm
    assert "readOnce(prefs.fetchTotal" in vm
    discoverer = open(os.path.join(ANDROID, "discover", "ProxyDiscoverer.kt"), encoding="utf-8").read()
    assert "workers: Int = MAX_CONCURRENCY" in discoverer
    assert "perSource: Int = MAX_PER_SOURCE" in discoverer
    assert "totalCap: Int = MAX_DISCOVER_RESULTS" in discoverer


def test_discover_reports_per_source_outcome():
    """抓完要说清几家成功、几家失败，否则「抓不全」无从解释。"""
    discoverer = open(os.path.join(ANDROID, "discover", "ProxyDiscoverer.kt"), encoding="utf-8").read()
    assert "SrcOutcome" in discoverer
    assert "家成功" in discoverer and "家失败" in discoverer
