# -*- coding: utf-8 -*-
"""桌面按钮交叉校验：每个 `command=` 指向的东西必须真的存在。

真实故障形态：工具栏/右键菜单里某个按钮 `command=self._x`，而 `_x` 被改名
或从来没写——tkinter 只在你点它的那一刻抛 AttributeError，界面上「有按钮、点了没反应」。
Tk 在 CI 里起不来（无 X、无显示），所以这里只做源码级结构断言。
"""
from __future__ import annotations

import ast
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
UI = ROOT / "ui"

# 控件基类自带的方法/属性：command=self.destroy 这类是合法的
INHERITED = {
    "destroy", "after", "after_idle", "bind", "focus_set", "update_idletasks",
    "update", "winfo_toplevel", "clipboard_clear", "clipboard_append", "quit",
    "grab_set", "grab_release", "wait_window", "iconify", "deiconify", "geometry",
}


def _defined(node: ast.ClassDef) -> set:
    """类里定义过的方法 + 任何 self.<x> = ... 赋过的属性"""
    out = set()
    for item in node.body:
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out.add(item.name)
    for sub in ast.walk(node):
        targets = []
        if isinstance(sub, ast.Assign):
            targets = sub.targets
        elif isinstance(sub, (ast.AnnAssign, ast.AugAssign)):
            targets = [sub.target]
        for t in targets:
            if isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name) and t.value.id == "self":
                out.add(t.attr)
    return out


def _command_roots(value: ast.AST) -> set:
    """从 command 表达式里取出必须存在的 self 属性根：self.a / self.a.b / lambda: self._x()"""
    roots = set()
    for n in ast.walk(value):
        if isinstance(n, ast.Attribute):
            base = n
            while isinstance(base, ast.Attribute):
                base = base.value
            if isinstance(base, ast.Name) and base.id == "self" and isinstance(n.value, ast.Name):
                roots.add(n.attr)
        elif isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute):
            inner = n.func
            if isinstance(inner.value, ast.Name) and inner.value.id == "self":
                roots.add(inner.attr)
    return roots


def _files():
    return sorted(p for p in UI.rglob("*.py") if p.name != "__init__.py")


def test_every_command_target_exists():
    problems = []
    for path in _files():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        classes = [n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)]
        module_level = set()
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                module_level.add(node.name)
        for cls in classes:
            defined = _defined(cls) | INHERITED | module_level
            for call in ast.walk(cls):
                if not isinstance(call, ast.Call):
                    continue
                for kw in call.keywords:
                    if kw.arg != "command":
                        continue
                    for attr in _command_roots(kw.value):
                        if attr not in defined:
                            problems.append(
                                f"{path.name}:{cls.name} command=self.{attr} 未定义")
    assert not problems, "\n".join(problems)


def test_menu_items_always_carry_command():
    """下拉/右键菜单项：add_command 必须带 command，否则就是一个点了没反应的菜单行"""
    problems = []
    for path in _files():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for call in ast.walk(tree):
            if not isinstance(call, ast.Call):
                continue
            fn = call.func
            name = getattr(fn, "attr", getattr(fn, "id", ""))
            if name != "add_command":
                continue
            if "command" not in {k.arg for k in call.keywords}:
                problems.append(f"{path.name}:{call.lineno} add_command 没有 command")
    assert not problems, "\n".join(problems)
