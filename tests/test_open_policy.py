# -*- coding: utf-8 -*-
"""「打开站点」不许偷偷改全机网络设置。

历史行为：点「快速开始 → 打开 Google」时若系统代理没开，会自动调
`SystemProxyManager.enable()` 把整机代理指到本地端口——用户看到的是
「我只是想打开一个网页，怎么全机代理被改了？」。现在默认不改，
要改得用户自己显式打开这个开关。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import state  # noqa: E402


def test_default_is_off(tmp_path, monkeypatch):
    monkeypatch.setenv("RELAY_DATA_DIR", str(tmp_path))
    assert state.get_open_system_proxy() is False


def test_toggle_persists(tmp_path, monkeypatch):
    monkeypatch.setenv("RELAY_DATA_DIR", str(tmp_path))
    state.set_open_system_proxy(True)
    assert state.get_open_system_proxy() is True
    state.set_open_system_proxy(False)
    assert state.get_open_system_proxy() is False


def test_open_path_guarded_by_setting():
    src = (ROOT / "ui" / "main_window.py").read_text(encoding="utf-8")
    body = src.split("def _finish_open(", 1)[1].split("def _finish_open_worker", 1)[0]
    assert "get_open_system_proxy()" in body, "开站路径必须先读设置"
    assert body.index("get_open_system_proxy()") < body.index("_on_toggle_system_proxy()"), \
        "设置关时不得调用开系统代理"
    assert "系统代理未开，浏览器走直连" in body, "不改设置就要在状态栏说清楚走哪条路"


def test_menu_exposes_the_switch():
    src = (ROOT / "ui" / "main_window.py").read_text(encoding="utf-8")
    assert "打开站点时顺带开系统代理" in src
    assert "add_checkbutton(" in src
