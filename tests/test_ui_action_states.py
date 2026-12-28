# -*- coding: utf-8 -*-
"""按钮状态判定表：宁可少亮一个，也不要亮着点不动。"""
import re
from pathlib import Path

from ui.actions import ACTIONS, action_states

ROOT = Path(__file__).resolve().parents[1]


def _empty(**kw):
    base = dict(busy=False, fetching=False, checking=False, total=0, pending=0,
                dead=0, selected=0, server_running=False, system_proxy_on=False)
    base.update(kw)
    return action_states(**base)


def test_every_action_is_answered():
    st = _empty()
    assert set(st) == set(ACTIONS)
    for name, (enabled, why) in st.items():
        assert isinstance(enabled, bool), name
        # 不可点必须带原因，可点不该带原因，否则气泡会给出误导
        assert (why == "") == enabled, name


def test_empty_pool_only_fetch_is_clickable():
    st = _empty()
    assert st["fetch"][0] is True
    for name in ("check", "recheck", "oneshot", "toggle", "export",
                 "clear_dead", "delete", "sys_proxy", "recover"):
        assert st[name][0] is False, name


def test_recover_needs_something_to_restore():
    """这正是截图里那块红「恢复」：直连时它没有任何作用。"""
    assert _empty()["recover"] == (False, "当前是直连，系统代理没被接管，没有需要还原的设置")
    assert _empty(system_proxy_on=True)["recover"][0] is True
    assert _empty(server_running=True)["recover"][0] is True


def test_check_follows_pending_count():
    assert _empty(total=40, pending=0)["check"][0] is False
    assert "全部重测" in _empty(total=40, pending=0)["check"][1]
    assert _empty(total=40, pending=7)["check"][0] is True
    # 检测中这颗按钮是「停止检测」，始终可点
    assert _empty(total=40, pending=7, busy=True, checking=True)["check"][0] is True
    # 抓取中它变成「停止抓取」也由 _set_busy 负责，判定表给的是禁用
    assert _empty(total=40, busy=True, fetching=True)["check"][0] is False


def test_pool_dependent_actions():
    assert _empty(total=3, selected=0)["delete"][0] is False
    assert _empty(total=3, selected=2)["delete"][0] is True
    assert _empty(total=3, dead=0)["clear_dead"][0] is False
    assert _empty(total=3, dead=1)["clear_dead"][0] is True
    assert _empty(total=3)["export"][0] is True


def test_sys_proxy_needs_listener():
    assert _empty(total=5)["sys_proxy"][0] is False
    assert "启动本地代理" in _empty(total=5)["sys_proxy"][1]
    assert _empty(total=5, server_running=True)["sys_proxy"][0] is True


def test_busy_blocks_start_but_not_stop():
    assert _empty(total=5, busy=True, fetching=True)["fetch"][0] is False
    assert _empty(total=5, busy=True, checking=True)["oneshot"][0] is False
    # 在跑的服务永远能停，忙不等于不能收手
    assert _empty(total=5, busy=True, checking=True, server_running=True)["toggle"][0] is True


def test_main_window_wires_every_action():
    """界面必须真的把判定表接到按钮上，只写表不接线等于没改。"""
    src = (ROOT / "ui" / "main_window.py").read_text(encoding="utf-8")
    assert "from ui.actions import action_states" in src
    body = src.split("def _sync_action_states", 1)[1].split("def ", 1)[0]
    for name in ACTIONS:
        assert f'"{name}"' in body, name
    # 恢复按钮用还原语义，不用危险红
    assert 'kind="recover"' in src
    assert re.search(r'btn_recover', src)


def test_button_has_distinct_disabled_and_pressed_visuals():
    """可点/不可点/按下必须是三种画法，不能只换文字。"""
    src = (ROOT / "ui" / "style.py").read_text(encoding="utf-8")
    body = src.split("def _render", 1)[1].split("def _on_enter", 1)[0]
    assert "if not self._enabled:" in body
    assert "outline=" in body and "_DISABLED" in body   # 不可点：透明底 + 描边
    assert 'pal["press"]' in body                     # 按下：比悬停更深
    assert "self._pressed" in body
