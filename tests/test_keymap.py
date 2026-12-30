# -*- coding: utf-8 -*-
"""键盘快捷键：表、校验、冲突、接线。

用户问的是「常用快捷键以及是否可以设置」，所以这三件事都要被钉住：
表里列出的每个动作都真的绑了处理函数、换键不会绑出两个冲突项、
界面上的写法（F5 / Ctrl+Enter）与 Tk 序列一一对应。
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from ui import keymap as KM

ROOT = Path(__file__).resolve().parents[1]


def test_defaults_are_valid_and_unique():
    aids = [s.aid for s in KM.DEFAULTS]
    assert len(aids) == len(set(aids))
    keys = [KM.canon(s.keys) for s in KM.DEFAULTS]
    assert len(keys) == len(set(keys)), "出厂组合不许重复"
    for s in KM.DEFAULTS:
        assert KM.validate(s.keys), f"{s.aid} 的默认键不合法：{s.keys}"


def test_single_letter_needs_modifier():
    assert not KM.validate("f")
    assert not KM.validate("<f>"), "裸字母会抢走正常输入"
    assert KM.validate("<Control-f>")
    assert KM.validate("<F5>"), "功能键可以单独用"
    assert not KM.validate("<Control-Shift-f-g>"), "只允许一个键的组合"
    assert not KM.validate("<Control-f><Control-s>")


@pytest.mark.parametrize("seq,text", [
    ("<F5>", "F5"),
    ("<Control-r>", "Ctrl+R"),
    ("<Control-Return>", "Ctrl+Enter"),
    ("<Control-Key-1>", "Ctrl+1"),
    ("<Control-Shift-F5>", "Ctrl+Shift+F5"),
])
def test_display_is_short_form(seq, text):
    assert KM.display(seq) == text


def test_canon_orders_modifiers():
    assert KM.canon("<Shift-Control-r>") == KM.canon("<Control-Shift-r>")
    assert KM.canon("<Control-R>") == KM.canon("<Control-r>")


def test_resolve_ignores_junk_and_keeps_defaults():
    m = KM.resolve({"recheck_filtered": "<Control-F7>", "nope": "<F9>",
                    "find_search": "f"})
    assert m["recheck_filtered"] == "<Control-F7>"
    assert m["find_search"] == "<Control-f>", "非法值回落到默认，不留一个按不响的键"
    assert "nope" not in m


def test_conflicts_found():
    m = KM.resolve({"refetch": "<F5>"})
    pairs = KM.conflicts(m)
    assert pairs and {p for pair in pairs for p in pair} >= {"recheck_filtered", "refetch"}


def test_with_override_rejects_clash_and_names_the_other():
    m = KM.resolve({})
    new, err = KM.with_override(m, "refetch", "<F5>")
    assert new is None
    assert "重测当前列表" in err, "冲突提示要说出对方是哪个动作，不能只说「冲突」"


def test_with_override_accepts_free_key():
    m = KM.resolve({})
    new, err = KM.with_override(m, "refetch", "<Control-Shift-r>")
    assert err == "" and new["refetch"] == "<Control-Shift-r>"
    assert KM.conflicts(new) == []


def test_help_section_lists_every_action():
    lines = KM.section_lines()
    for s in KM.DEFAULTS:
        assert any(s.label in ln for ln in lines)
    assert len(lines) == len(KM.DEFAULTS)


def test_event_to_sequence_round_trips():
    class E:
        state = 0x0004
        keysym = "f"

    class Bare:
        state = 0
        keysym = "f"

    class F5:
        state = 0
        keysym = "F5"

    assert KM.tk_sequence_from_event(E()) == "<Control-f>"
    assert KM.tk_sequence_from_event(Bare()) == ""
    assert KM.tk_sequence_from_event(F5()) == "<F5>"


def test_main_window_binds_every_action():
    src = (ROOT / "ui" / "main_window.py").read_text(encoding="utf-8")
    assert "keymap.load(self.settings)" in src
    assert "self._bind_shortcuts()" in src
    block = src.split("def _shortcut_handlers", 1)[1].split("def _focus_search", 1)[0]
    mapped = set(re.findall(r'"(\w+)":', block))
    missing = {s.aid for s in KM.DEFAULTS} - mapped
    assert not missing, f"这些动作有键但没有处理函数：{sorted(missing)}"


def test_dialog_reads_keys_from_the_table():
    src = (ROOT / "ui" / "dialogs.py").read_text(encoding="utf-8")
    assert ".DEFAULTS" in src, "快捷键对话框的清单必须来自 keymap 表"
    assert "section_lines(" in src, "帮助页的键位说明必须来自同一张表"


def test_quit_is_in_the_table_not_hardwired():
    """Ctrl+Q 以前写死在 __init__，帮助页写着它，一览里却没有，改键也改不到。

    现在它是表里的一项：能被列出、能被改、冲突能被判。
    """
    from ui import keymap
    aids = [s.aid for s in keymap.DEFAULTS]
    assert "quit" in aids
    quit_sc = next(s for s in keymap.DEFAULTS if s.aid == "quit")
    assert keymap.canon(quit_sc.keys) == keymap.canon("<Control-q>")
    # 接线处必须从表里拿，不许再有第二处硬绑定
    src = (ROOT / "ui/main_window.py").read_text(encoding="utf-8")
    assert 'root.bind("<Control-q>"' not in src and 'root.bind("<Control-Q>"' not in src
    assert '"quit":' in src, "动作 id 必须有处理函数，否则一览里写着而按了没反应"
    assert '"quit": self.quit_app' in src or '"quit": lambda: self.quit_app()' in src
