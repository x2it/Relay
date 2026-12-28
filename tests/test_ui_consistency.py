# -*- coding: utf-8 -*-
"""桌面端一致性守卫：颜色、状态、文案、进度、菜单不许各写一套。"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "ui"


def _read(name):
    return (UI / name).read_text(encoding="utf-8")


def test_no_hardcoded_colors_outside_tokens():
    """界面色值只认 theme token：写死十六进制就会在浅色主题里变成另一种语言。"""
    allow = {
        "tokens.py",                       # 生成文件，本身就是色值
    }
    hits = []
    for f in UI.glob("*.py"):
        if f.name in allow:
            continue
        for lineno, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if line.lstrip().startswith("#"):
                continue
            if re.search(r'["\']#[0-9A-Fa-f]{6}["\']', line):
                hits.append(f"{f.name}:{lineno}: {line.strip()[:60]}")
    # style.py 里只允许给 _shade 的兜底色留一处 getattr 默认值
    hits = [h for h in hits if not h.startswith("style.py") or "getattr(theme" not in h]
    assert not hits, "界面里写死色值：" + "；".join(hits)


def test_selection_buttons_in_dialogs_are_state_bound():
    """弹窗里对选中项操作的按钮必须接选中态，不许点了才提示「请先选中」。"""
    src = _read("dialogs.py")
    assert src.count("bind_selection_tools(") >= 3, "至少 数据源、订阅源、快捷站点 三处要接"

    # 「选中」类按钮的变量名必须出现在 bind_selection_tools 的参数里
    bound = set()
    for block in re.findall(r"bind_selection_tools\((.*?)\]\s*\)", src, re.S):
        bound.update(re.findall(r"\(\s*(btn_\w+)", block))
    made = set(re.findall(r"^\s*(btn_\w+)\s*=\s*RoundedButton\(\w+,\s*\"([^\"]*选中[^\"]*)\"", src, re.M))
    missing = {name for name, _label in made if name not in bound}
    assert not missing, f"这些「选中」按钮没接状态：{missing}"


def test_dialog_copy_uses_one_word_for_delete():
    """同一个动作全端一个词：删除就是删除，不许一半叫「移除」。"""
    for name in ("dialogs.py", "main_window.py"):
        src = _read(name)
        assert "移除选中" not in src, f"{name} 里还有「移除选中」"
        assert '"移除"' not in src, f"{name} 里还有单独的「移除」按钮"


def test_progress_has_four_semantic_states():
    src = _read("style.py")
    body = src.split("def set_progress_state", 1)[1].split("def ", 1)[0]
    for state in ("running", "done", "error", "idle"):
        assert f'"{state}"' in body, state
    win = _read("main_window.py")
    assert win.count('self._progress("running")') >= 2      # 抓取与验证都要
    assert 'self._progress("done")' in win
    assert 'self._progress("error")' in win


def test_paging_buttons_disable_at_edges():
    src = _read("main_window.py")
    assert "btn_prev.set_enabled(" in src
    assert "btn_next.set_enabled(" in src
    assert "已经是最后一页" in src and "已经是第一页" in src


def test_menu_disabled_items_are_muted():
    src = _read("main_window.py")
    body = src.split("def _style_menu", 1)[1].split("def ", 1)[0]
    assert "disabledforeground=theme.COLOR_TEXT_FAINT" in body
