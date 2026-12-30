# -*- coding: utf-8 -*-
"""关窗必须有一个「回得来」的落点，且落点要说真话。

出现过两类故障：
1. 点右上角关闭，窗口没了、托盘也没有、只能杀进程（`run_detached()` 立刻返回就当成
   托盘成功，随后 `withdraw()` 把窗口藏进虚空）；
2. 后面改condition成一律 `iconify()`，但文案还写「收进托盘」，用户点关闭看到的是
   任务栏按钮，说的和做的不一致。

现在的规矩：托盘**自证可见**才 `withdraw()` 收进通知区；否则退到任务栏。
任何一条分支都必须留下能点回来的入口，文案必须与当次分支一致。
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _read(*parts) -> str:
    return (ROOT.joinpath(*parts)).read_text(encoding="utf-8")


def _close_body() -> str:
    """只取 on_close 的**代码**：docstring 与注释里会提到这些名字，不算调用。"""
    src = _read("ui", "main_window.py")
    body = src.split("def on_close", 1)[1].split("\n    def ", 1)[0]
    body = re.sub(r'"""[\s\S]*?"""', "", body)
    return "\n".join(l for l in body.splitlines() if not l.strip().startswith("#"))


def test_tray_can_prove_it_exists():
    tray = _read("ui", "tray.py")
    assert "def is_up" in tray
    assert "visible" in tray.split("def is_up", 1)[1].split("def ", 1)[0]


def test_withdraw_only_after_tray_proved_visible():
    body = _close_body()
    assert "self._ensure_tray()" in body
    assert body.index("self._ensure_tray()") < body.index("withdraw()"), \
        "必须先建托盘并自证可见，才允许把窗口收进通知区"
    assert "is_up()" in body, "落点选择必须读托盘自证结果，不能假设托盘一定在"


def test_close_always_leaves_a_landing():
    body = _close_body()
    assert "self.root.iconify()" in body, "托盘不可用时只能最小化到任务栏"
    # 键盘唤回：键名只能来自注册成功的那个对象，不许在文案里写死某个组合
    # （写死的组合一旦被占用或用户改键，就成了一句做不到的话）
    assert "self.hotkey_label()" in body, "两条分支都要给出键盘唤回方式"
    assert "唤回" in body and "Ctrl+Alt+R" not in body


def test_close_copy_matches_the_branch_it_took():
    body = _close_body()
    # 收进通知区的分支与退到任务栏的分支各有一句话，不能一句通吃
    assert "已收进通知区" in body and "已最小化到任务栏" in body
    assert "if tray_ok" in body


def test_quit_has_a_visible_entry():
    src = _read("ui", "main_window.py")
    # 顶栏控件装在 top 里那条 bar 上（topbar），名字随布局变，入口本身必须有
    assert re.search(r'RoundedButton\(top\w*,\s*"退出"', src), "顶栏必须有可见的「退出」入口"


def test_global_hotkey_is_honest():
    hk = _read("ui", "hotkey.py")
    assert "RegisterHotKey" in hk
    assert "self._ok.set()" in hk and "self._ok.wait(" in hk
    assert "self.error" in hk, "失败必须留下真实原因，界面才有据可依"
    win = _read("ui", "main_window.py")
    assert "if hk.start():" in win
    assert "self._hotkey_error = hk.error" in win
