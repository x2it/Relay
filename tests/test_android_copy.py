# -*- coding: utf-8 -*-
"""安卓端文案与状态的三件事：层次讲清楚、空态说真话、叫法与桌面一致。

真实故障（用户反馈）：设置页写着「建议直连应用 20 个」，点开却是空的；
「直连应用 / 智能模式 / 断开连接」三者什么关系没讲；「本地代理」在电脑端叫别的名字。
"""
from __future__ import annotations

import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
K = ROOT / "android/app/src/main/java/com/freeproxy/app"
SCREEN = (K / "ui/screens/SettingsScreen.kt").read_text(encoding="utf-8")
VM = (K / "ui/SettingsViewModel.kt").read_text(encoding="utf-8")


def test_three_layers_explained():
    assert "不进隧道" in SCREEN
    assert "隧道整个关掉" in SCREEN


def test_suggested_count_never_claims_effective():
    """「内置建议 20 项」只能描述清单，不能说成已生效。"""
    assert '本机装了' in SCREEN
    assert '正在读本机应用' in SCREEN
    assert '本机一个都没装' in SCREEN
    # 不许再出现「20 个已生效」这类把清单长度当生效数的话
    assert not re.search(r"20\s*个已生效", SCREEN)


def test_empty_state_is_honest_and_actionable():
    assert '没读到应用列表' in SCREEN
    assert '不是运行时权限' in SCREEN
    assert '应用信息' in SCREEN          # 去系统页看被谁拦了
    assert '重试' in SCREEN
    assert '_appListError' in VM         # 原因不能只写「权限不足」四个字
    assert 'CrashLog' in VM              # 读失败不许冒泡成闪退


def test_only_launchable_apps_listed():
    assert "getLaunchIntentForPackage" in VM


def test_local_proxy_naming_matches_desktop():
    """桌面叫「本地代理」，安卓同名字；副标说明它是给别的 App 手填的地址。"""
    assert "本地代理" in SCREEN
    assert "127.0.0.1" in SCREEN
