# -*- coding: utf-8 -*-
"""颜色只从令牌来：写死色值一律拦下。

桌面侧由 `tests/test_ui_consistency.py` 管；这里补 Android 与 Web 两条，
因为这两端的写死色不会在桌面上暴露，却会让同一套视觉分叉：
- Android 里 `Color(0xFF...)` 只允许出现在 `ui/theme/`（令牌生成物）中；
- Web 的 `style.css` 里不允许出现裸十六进制色，配色只来自 `tokens.css` 与生成块。
"""
from __future__ import annotations

import os
import re
import glob

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ANDROID = os.path.join(ROOT, "android", "app", "src", "main", "java", "com", "freeproxy", "app")
HEX = re.compile(r"#[0-9a-fA-F]{3,8}\b")
# 纯黑白不属于调色板：勾选对勾、开关滑钮、二维码底、遮罩渐变这四处必须是纯白/纯黑，
# 换成带色调的令牌反而错。除此之外的色值一律要求走令牌。
NEUTRAL = {"#fff", "#ffffff", "#000", "#000000"}


def test_android_hardcoded_colors_only_in_theme():
    bad = []
    for path in glob.glob(os.path.join(ANDROID, "**", "*.kt"), recursive=True):
        if os.sep + "theme" + os.sep in path:
            continue
        with open(path, encoding="utf-8") as f:
            for i, line in enumerate(f, 1):
                if "Color(0x" in line:
                    bad.append(f"{os.path.relpath(path, ROOT)}:{i}")
    assert not bad, "Android 写死色值应改为主题令牌：" + ", ".join(bad)


def test_web_css_has_no_bare_hex():
    path = os.path.join(ROOT, "console", "web", "style.css")
    with open(path, encoding="utf-8") as f:
        hits = []
        for i, line in enumerate(f, 1):
            for m in HEX.finditer(line):
                if m.group(0).lower() not in NEUTRAL:
                    hits.append(f"style.css:{i}: {line.strip()}")
    assert not hits, "Web 样式里出现裸色值，应改用 var(--token)：" + " | ".join(hits)


def test_home_screen_node_count_is_database_total():
    """首页副标题的节点数必须是全库计数，不能拿受展示上限约束的列表长度充数。"""
    home = open(os.path.join(ANDROID, "ui", "HomeViewModel.kt"), encoding="utf-8").read()
    screen = open(os.path.join(ANDROID, "ui", "screens", "HomeScreen.kt"), encoding="utf-8").read()
    assert "repo.observeCount()" in home
    assert "storedCount = proxies.size" not in home
    assert "库内 $storedCount · 可用 $usableCount" in screen
