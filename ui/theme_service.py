# -*- coding: utf-8 -*-
"""Relay 主题服务：全应用唯一的换肤入口。

为什么需要它
------------
tk 的控件在**构造时**就把 bg/fg 复制进自己的属性，ttk 的 style 也只对之后创建的
控件生效。于是"运行时切主题"很容易只换掉一部分：页面换了、弹出窗口还是深色，
这正是用户反复看到的问题。逐个控件手工改色既漏又散。

做法（三条规则，全应用唯一）
--------------------------
1. **palette registry**：config._THEMES 是唯一色板来源，本模块把它翻译成
   「语义角色 -> hex」；切换时先记住旧色板，用于把控件当前颜色反查回角色。
2. **palette migration**：递归遍历整棵控件树（含所有 Toplevel 弹窗），把每个
   控件身上携带的颜色选项按「旧色板 hex -> 角色 -> 新色板 hex」迁移一次；
   Canvas 的图形项（fill/outline）同样处理。
3. **组件契约**：任何自绘组件只要实现 `apply_theme()`，服务就优先调它，
   让它自己按新 token 重算（圆角按钮、导航项、状态栏都走这条路）。

新增控件时不需要写换肤代码：用 theme.COLOR_* 建控件即可，服务会负责迁移。
自绘组件只需实现 apply_theme()。
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from config import _THEMES, theme

# 控件上可能带颜色的选项（tk 原生控件）
_COLOR_OPTIONS = (
    "background", "foreground",
    "activebackground", "activeforeground",
    "highlightbackground", "highlightcolor",
    "insertbackground", "selectbackground", "selectforeground",
    "troughcolor", "disabledforeground", "readonlybackground",
)

# 同一个 hex 在旧色板里可能对应多个角色（例如 dark 里 BAR 与 BG 都是 #0F1216）。
# 反查时按优先级取第一个命中的角色，顺序即优先级：容器类在前，其次文字，再次点缀。
_ROLE_PRIORITY = (
    "BG", "CARD", "BAR", "HOVER", "ROW_ALT", "ROW_HOVER", "ENTRY_BG", "MENU_BG",
    "BORDER", "TEXT", "TEXT_MUTED", "TEXT_FAINT",
    "PRIMARY", "PRIMARY_HOVER", "PRIMARY_SOFT", "PRIMARY_SOFT_HOVER",
    "PRIMARY_DARK", "ON_PRIMARY",
    "DANGER", "DANGER_HOVER", "DANGER_STRONG", "DANGER_STRONG_HOVER",
    "GOOD", "BAD", "WARN",
)

_current = "dark"


def _palette(mode: str) -> dict:
    """config._THEMES[mode] -> {role: '#RRGGBB'}（role 去掉 COLOR_ 前缀）。"""
    raw = _THEMES.get(mode) or _THEMES["dark"]
    return {k[len("COLOR_"):]: v for k, v in raw.items() if k.startswith("COLOR_")}


def _reverse(pal: dict) -> dict:
    """{hex: role}，冲突时按 _ROLE_PRIORITY 取更靠前的角色。"""
    rev = {}
    for role in _ROLE_PRIORITY:
        hexv = pal.get(role)
        if hexv and hexv.lower() not in rev:
            rev[hexv.lower()] = role
    for role, hexv in pal.items():                 # 兜底：色板里出现优先级表外的键
        rev.setdefault(hexv.lower(), role)
    return rev


def _norm(color) -> str:
    """颜色值归一化：tkinter 有时返回 Tcl_Obj，统一转成小写字符串。"""
    if color is None:
        return ""
    return str(color).strip().lower()


class ThemeService:
    """换肤服务：apply(mode) 是唯一入口。"""

    def __init__(self):
        self._listeners = []      # 额外订阅者（如托盘菜单、独立窗口）
        self._mode = "dark"

    @property
    def mode(self) -> str:
        return self._mode

    # ---------- 订阅 ----------
    def subscribe(self, fn):
        """注册 fn(mode) -> None，切换时按注册顺序回调。"""
        if fn not in self._listeners:
            self._listeners.append(fn)
        return fn

    def unsubscribe(self, fn):
        if fn in self._listeners:
            self._listeners.remove(fn)

    # ---------- 主入口 ----------
    def apply(self, mode: str, root=None, *, restyle: bool = True):
        """切主题并让整棵控件树（含弹窗）跟上。"""
        if mode not in _THEMES:
            mode = "dark"
        old_pal = _palette(self._mode)
        new_pal = _palette(mode)
        rev = _reverse(old_pal)

        theme.set(mode)
        self._mode = mode

        if root is not None:
            if restyle:
                try:
                    from ui.style import apply_style
                    apply_style(root)
                except Exception as exc:           # 样式重建失败不应中断换肤
                    print(f"[theme] apply_style failed: {exc}")
            self._migrate_tree(root, rev, new_pal)

        for fn in list(self._listeners):
            try:
                fn(mode)
            except Exception as exc:
                print(f"[theme] listener failed: {exc}")

    # ---------- palette migration ----------
    def _migrate_tree(self, widget, rev: dict, pal: dict):
        stack = [widget]
        while stack:
            w = stack.pop()
            try:
                stack.extend(w.winfo_children())
            except Exception:
                pass
            self._migrate_widget(w, rev, pal)

    def _migrate_widget(self, w, rev: dict, pal: dict):
        # 顺序很重要：先迁控件自身的颜色选项，再调 apply_theme()。
        # 自绘组件常用 self.cget("bg") / master["bg"] 推导子控件底色，
        # 只有自身已经迁到新色板，推导出来的才是新值。
        self._migrate_options(w, rev, pal)

        fn = getattr(w, "apply_theme", None)
        if callable(fn):
            try:
                fn()
            except Exception as exc:
                print(f"[theme] apply_theme failed on {w.winfo_class()}: {exc}")

    def _migrate_options(self, w, rev: dict, pal: dict):
        # Canvas：迁移图形项
        if isinstance(w, tk.Canvas):
            try:
                for item in w.find_all():
                    for opt in ("fill", "outline"):
                        try:
                            cur = w.itemcget(item, opt)
                        except Exception:
                            continue
                        role = rev.get(_norm(cur))
                        if role and role in pal:
                            w.itemconfigure(item, **{opt: pal[role]})
            except Exception:
                pass
        # Treeview 的行 tag 是实例级颜色，不跟 ttk style 走，必须单独重设，
        # 否则浅色主题下会留下深色斑马纹（黑条白字）。
        if isinstance(w, tk.Text):
            try:
                from ui.style import apply_text_tags
                apply_text_tags(w)
            except Exception as exc:
                print(f"[theme] text tags failed: {exc}")
        if isinstance(w, ttk.Treeview):
            try:
                from ui.style import apply_tree_tags
                apply_tree_tags(w)
            except Exception as exc:
                print(f"[theme] tree tags failed: {exc}")
        # 普通 tk 控件：迁移颜色选项（ttk 控件没有实例颜色选项，由 style 负责）
        if isinstance(w, ttk.Widget):
            return
        updates = {}
        for opt in _COLOR_OPTIONS:
            try:
                cur = w.cget(opt)
            except Exception:
                continue
            key = _norm(cur)
            if key.startswith("system"):            # 未显式着色的 Toplevel/Frame 系统默认底
                role = "BG" if opt in ("background", "bg") else None
            else:
                role = rev.get(key)
            if role and role in pal and _norm(pal[role]) != key:
                updates[opt] = pal[role]
        if updates:
            try:
                w.configure(**updates)
            except Exception:
                pass


service = ThemeService()
apply = service.apply
apply_theme = service.apply
subscribe = service.subscribe


def apply_to_dialog(dialog, mode: str | None = None):
    """让某个独立窗口（Toplevel / messagebox 之外的自绘窗口）单独跟上当前主题。"""
    service.apply(mode or service.mode, root=dialog.winfo_toplevel(), restyle=False)
