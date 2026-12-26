# -*- coding: utf-8 -*-
"""打开站点与系统代理：不做「关掉的开关」，只做「说清楚 + 能还原」。

为什么不做开关：浏览器只有在系统代理指向 127.0.0.1:8888 时才会走 Relay。
把这一步做成可关掉，等于允许把产品配置成「点了打开、但一定打不开」的状态——
那是坏配置，不是自由度。用户真正的痛点是「被悄悄改了全机设置、不知道怎么回去」，
所以这一版给的是透明与撤销，不是关掉的选项：

1. 打开站点前确保系统代理已指向本机（否则这条链路根本没生效）；
2. 状态栏写明「已把系统代理指向本机 …（用完点「一键恢复」还原）」；
3. 停止本地代理、退出、崩溃兜底都会把系统代理还原（不打补丁也能自愈）。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _main_window() -> str:
    return (ROOT / "ui" / "main_window.py").read_text(encoding="utf-8")


def test_open_site_goes_through_system_proxy():
    src = _main_window()
    body = src.split("def _finish_open(", 1)[1].split("def _finish_open_worker", 1)[0]
    assert "_on_toggle_system_proxy()" in body, "浏览器要经过本地端口，就必须先接上系统代理"
    assert "一键恢复" in body, "改了全机设置就要在同一处给出还原出口"


def test_no_preference_that_breaks_the_path():
    """不许再有「打开站点时不开系统代理」这类偏好：它会造出必然失败的配置。"""
    src = _main_window()
    assert "add_checkbutton(" not in src.split("def _show_oneshot_menu", 1)[1].split("def ", 1)[0]
    from core import state
    assert not hasattr(state, "get_open_system_proxy")
    assert "系统代理未开，浏览器走直连" not in src


def test_stop_and_quit_restore_system_proxy():
    src = _main_window()
    stop = src.split("def _stop_server(", 1)[1].split("def ", 1)[0]
    assert "emergency_restore()" in stop, "停止本地代理要把系统代理还回去，否则全机断网"
    # 退出流程拆成了「步骤表 + 执行器」：还原系统代理是步骤表里的第一件事，
    # 因为它必须发生在本地端口关闭之前。
    quit_path = src.split("def _shutdown_steps(", 1)[1].split("def restore_window", 1)[0]
    assert "emergency_restore()" in quit_path, "退出要还原系统代理，否则全机流量指着死端口"
    assert quit_path.index("emergency_restore()") < quit_path.index("_engine()"), \
        "系统代理必须先还原，再停内核/本地端口"
