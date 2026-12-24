# -*- coding: utf-8 -*-
"""提示不叠加：长任务里同一个错连报几次，也不该弹出一串窗口让用户挨个点掉。"""
from __future__ import annotations

from ui import notify as ui_notify


def test_nested_popup_is_suppressed(monkeypatch):
    shown = []

    def fake_showinfo(title, message, parent=None):
        shown.append((title, message))
        # 模拟"提示还没关掉，回调里又报了一次"
        again = ui_notify.info("验证异常", "第二个窗口")
        assert again is False, "已经有一个在显示时，不该再叠一个"

    monkeypatch.setattr(ui_notify.messagebox, "showinfo", fake_showinfo)
    monkeypatch.setattr(ui_notify, "_open", None, raising=False)
    assert ui_notify.info("处理出错", "第一个窗口") is True
    assert shown == [("处理出错", "第一个窗口")]


def test_same_key_is_deduped_but_reported_to_status_line(monkeypatch):
    calls = []
    monkeypatch.setattr(ui_notify.messagebox, "showerror",
                        lambda t, m, parent=None: calls.append((t, m)))
    monkeypatch.setattr(ui_notify, "_open", None, raising=False)
    ui_notify._seen.clear()
    fallback = []
    assert ui_notify.error("验证异常", "同一个错", key="check") is True
    assert ui_notify.error("验证异常", "同一个错", key="check",
                           fallback=fallback.append) is False
    assert len(calls) == 1, "同一个 key 在去重窗口内只弹一次"
    assert fallback and fallback[0].startswith("验证异常")


def test_validation_cannot_start_twice():
    """连点「验证」会起两个线程、两条进度、两串错误弹窗——直接在入口挡住。"""
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "ui/main_window.py").read_text(encoding="utf-8")
    assert "_check_running = True" in src
    assert src.count("正在验证，等这一轮结束或点「取消」") >= 2, \
        "选中验证与全量验证两个入口都要挡住重入"
