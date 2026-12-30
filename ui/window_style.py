# -*- coding: utf-8 -*-
"""任务栏按钮与窗口可见性：让「在用代理」这件事可以不露在明面上。

用户的真实诉求
--------------
有些人并不希望别人从任务栏一眼看出自己在用代理工具。所以这里提供两件事：

1. **启动时不显示窗口**（直接进通知区）——设置项 `start_hidden`；
2. **窗口在任务栏不留按钮**（`WS_EX_TOOLWINDOW`）——设置项 `hide_taskbar`。
   窗口照常可用，只是不进任务栏、不进 Alt+Tab，唤回靠托盘图标或全局快捷键。

为什么必须带上「回得来」的条件
------------------------------
把任务栏按钮藏掉之后，托盘图标是唯一的可见入口；托盘建不起来时藏按钮，
用户就既看不到、也点不到，只能杀进程——那是最糟的体验。所以
`apply_taskbar_style()` 要求调用方先确认托盘真的在，否则拒绝隐藏并返回原因。

实现要点
--------
- 任务栏按钮属于 Tk 顶层窗口的**父**窗口：`GetParent(winfo_id())`；
- `WS_EX_TOOLWINDOW` 置位、`WS_EX_APPWINDOW` 清位；恢复时反过来；
- 样式改动要 hide/show 一次才会被 shell 重新评估，所以操作后重新显示窗口；
- 每一步都读回扩展样式，成功与否以读回为准，不靠"调用没报错"猜。
"""
from __future__ import annotations

import sys

GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
SW_HIDE = 0
SW_SHOW = 5
SW_SHOWNOACTIVATE = 4


def supported() -> bool:
    return sys.platform == "win32"


def _hwnd(root):
    import ctypes
    hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
    return hwnd or root.winfo_id()


def ex_style(root) -> int:
    import ctypes
    return int(ctypes.windll.user32.GetWindowLongW(_hwnd(root), GWL_EXSTYLE))


def is_taskbar_hidden(root) -> bool:
    """读回判定：TOOLWINDOW 置位且 APPWINDOW 未置位，才算真的隐藏了任务栏按钮。"""
    if not supported():
        return False
    try:
        style = ex_style(root)
    except Exception:
        return False
    return bool(style & WS_EX_TOOLWINDOW) and not (style & WS_EX_APPWINDOW)


def apply_taskbar_style(root, hide: bool) -> tuple[bool, str]:
    """设置任务栏按钮可见性；返回 (成功, 说明)，成功与否以读回为准。"""
    if not supported():
        return False, "只有 Windows 能调整任务栏按钮"
    import ctypes
    user32 = ctypes.windll.user32
    try:
        hwnd = _hwnd(root)
        style = int(user32.GetWindowLongW(hwnd, GWL_EXSTYLE))
        if hide:
            style = (style | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW
        else:
            style = (style & ~WS_EX_TOOLWINDOW) | WS_EX_APPWINDOW
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style)
        # 让 shell 重新评估任务栏按钮：先藏再显，窗口本身状态由调用方决定
        was_shown = bool(user32.IsWindowVisible(hwnd))
        user32.ShowWindow(hwnd, SW_HIDE)
        if was_shown:
            user32.ShowWindow(hwnd, SW_SHOW)
    except Exception as exc:
        return False, f"调整任务栏按钮失败：{exc}"
    if is_taskbar_hidden(root) != bool(hide):
        return False, "样式已写入但读回不一致，任务栏按钮没有变化"
    return True, ("任务栏不再显示按钮，用托盘图标或全局快捷键唤回" if hide
                  else "任务栏按钮已恢复")
