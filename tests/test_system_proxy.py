# -*- coding: utf-8 -*-
"""系统代理的崩溃自愈（core.local_proxy.SystemProxyManager）。

真实故障：进程被强杀（任务管理器结束、断电、蓝屏）时 atexit 不跑，
注册表里留着 `127.0.0.1:8888`，而那个端口已经没人监听 —— 浏览器报
「代理服务器拒绝连接」，用户以为整台机器断网，却找不到是谁改的。

这里锁住三件事：
1. 有接管标记时能认出来并恢复，且返回一句人话；
2. 没有标记时什么都不做（不能把用户自己的代理设置改掉）；
3. 非 Windows 上探测「是否还指着本机」必须安全返回 False，不能抛。
"""
import json

import pytest

from core.local_proxy import SystemProxyManager


@pytest.fixture
def manager(tmp_path, monkeypatch):
    m = SystemProxyManager()
    monkeypatch.setattr(SystemProxyManager, "STATE_FILE", str(tmp_path / "system_proxy.json"))
    return m


def test_no_marker_does_nothing(manager):
    assert manager.recover_leftover() is None
    assert manager._backup is None


def test_marker_triggers_restore(manager):
    with open(SystemProxyManager.STATE_FILE, "w", encoding="utf-8") as f:
        json.dump({"applied": True,
                   "proxy": "http=127.0.0.1:8888;https=127.0.0.1:8888",
                   "backup": {"ProxyEnable": 0, "ProxyServer": None,
                              "ProxyOverride": None, "AutoConfigURL": None}}, f)
    called = []
    manager.restore = lambda: called.append(1)
    manager.is_proxy_broken = lambda: False
    msg = manager.recover_leftover()
    assert called == [1]
    assert msg and "自动恢复" in msg


def test_marker_with_failed_restore_tells_user_to_click(manager):
    with open(SystemProxyManager.STATE_FILE, "w", encoding="utf-8") as f:
        json.dump({"applied": True, "backup": {}}, f)
    manager.restore = lambda: None
    manager.is_proxy_broken = lambda: True
    msg = manager.recover_leftover()
    assert msg and "恢复失败" in msg


def test_broken_json_marker_is_ignored(manager):
    with open(SystemProxyManager.STATE_FILE, "w", encoding="utf-8") as f:
        f.write("{not json")
    assert manager.recover_leftover() is None


def test_is_proxy_broken_is_safe_off_windows(manager):
    # 非 Windows：import winreg 抛 ImportError，必须安全返回 False 而不是炸掉启动
    assert manager.is_proxy_broken() is False
