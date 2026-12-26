# -*- coding: utf-8 -*-
"""桌面端图标：由 tools/gen_tokens.py 生成，请勿手改。

图标源：assets/icons/*.svg（24 网格 / 1.75 描边 / 圆角端点）。
桌面端把同一批 svg 渲染成 PNG 缓存（16/20/24 三档），Web 用 sprite，
Android 用 VectorDrawable——四端共用一套图形（docs/04 §3.2）。

用法：
    from ui.icons import icon
    btn = ttk.Button(bar, image=icon("check"), compound="left", text="验证")
"""
from __future__ import annotations

import os
import subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ICON_SRC = os.path.join(ROOT, "assets", "icons")
CACHE = os.path.join(ROOT, "ui", "_icons")

SIZES = (16, 20, 24)
_cache: dict = {}


def _render(svg_path: str, size: int) -> str:
    """用 rsvg/cairosvg/inkscape 任一可用后端把 svg 转 png；都没有则返回空。"""
    os.makedirs(CACHE, exist_ok=True)
    name = os.path.splitext(os.path.basename(svg_path))[0]
    out = os.path.join(CACHE, f"{name}@{size}.png")
    if os.path.isfile(out):
        return out
    for cmd in (
        ["rsvg-convert", "-w", str(size), "-h", str(size), svg_path, "-o", out],
        ["inkscape", svg_path, "--export-type=png", f"--export-filename={out}",
         f"--export-width={size}", f"--export-height={size}"],
    ):
        try:
            # 必须走 core.proc：Windows 上直接 subprocess 会弹黑色命令行窗口。
            from core import proc as _proc
            if _proc.run(cmd, capture_output=True, timeout=20).returncode == 0 and os.path.isfile(out):
                return out
        except (OSError, subprocess.SubprocessError):
            continue
    try:
        import cairosvg  # type: ignore
        cairosvg.svg2png(url=svg_path, write_to=out, output_width=size, output_height=size)
        return out
    except Exception:
        return ""


def icon_path(name: str, size: int = 20) -> str:
    """返回图标 PNG 路径；找不到或无渲染后端时返回空串。"""
    src = os.path.join(ICON_SRC, f"{name}.svg")
    if not os.path.isfile(src):
        return ""
    key = (name, size)
    if key not in _cache:
        _cache[key] = _render(src, size)
    return _cache[key]


def icon(name: str, size: int = 20):
    """返回 PhotoImage（需 Tk 已初始化）；失败返回 None，调用方应回退到文字。"""
    path = icon_path(name, size)
    if not path:
        return None
    try:
        from tkinter import PhotoImage
        return PhotoImage(file=path)
    except Exception:
        return None


ICON_NAMES = ['activity', 'block', 'bot', 'check', 'chevron-down', 'chevron-right', 'close', 'compass', 'copy', 'discover', 'dot-bad', 'dot-ok', 'download', 'edit', 'export', 'file', 'file-json', 'filter', 'globe', 'grid', 'help', 'import', 'info', 'layers', 'link', 'lock', 'moon', 'more-vert', 'notification', 'play', 'plus', 'power', 'puzzle', 'qr', 'refresh', 'save', 'search', 'send', 'settings', 'share', 'shield', 'signal', 'speed', 'stop', 'sun', 'tab-home', 'tab-proxies', 'tab-settings', 'timer', 'trash', 'unlock', 'upload', 'warning']
