# -*- coding: utf-8 -*-
"""关窗必须有一个「回得来」的落点。

用户报过：点右上角关闭，窗口没了、托盘也没有、只能杀进程。根因是
`run_detached()` 立刻返回就当成托盘成功，随后 `withdraw()` 把窗口藏进虚空。
这里把两条约束钉住：托盘要能自证存在；托盘没起来时窗口只能最小化到任务栏。
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _read(*parts) -> str:
    return (ROOT.joinpath(*parts)).read_text(encoding="utf-8")


def test_tray_can_prove_it_exists():
    tray = _read("ui", "tray.py")
    assert "def is_up" in tray
    # 判据必须是图标真实可见，而不是「线程起来了」
    assert "visible" in tray.split("def is_up", 1)[1].split("def ", 1)[0]


def test_close_falls_back_to_taskbar_without_tray():
    src = _read("ui", "main_window.py")
    body = src.split("def on_close", 1)[1].split("\n    def ", 1)[0]
    assert "is_up()" in body
    # withdraw 必须在「托盘确认可用」之后，且还有 iconify 兜底
    assert body.index("is_up()") < body.index("withdraw()")
    assert "iconify()" in body
    # 托盘不可用时不向用户宣称「按 Ctrl+Q」——窗口收起来后那个键收不到
    assert "Ctrl+Q 可彻底退出" not in body


def test_quit_has_a_visible_entry():
    src = _read("ui", "main_window.py")
    assert re.search(r'RoundedButton\(top,\s*"退出"', src), "顶栏必须有可见的「退出」入口"


def test_global_hotkey_is_honest():
    hk = _read("ui", "hotkey.py")
    assert "RegisterHotKey" in hk
    # 注册失败必须返回 False，界面据此不写这个键
    assert "return self._ok.is_set()" in hk
    win = _read("ui", "main_window.py")
    assert "if hk.start():" in win
