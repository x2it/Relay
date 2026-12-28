# -*- coding: utf-8 -*-
"""术语守卫：同一概念只许一个叫法，禁词出现即失败。

职责
改文案时谁也不会回头读它，于是同一件事在桌面叫「本机代理」、Android 叫
「本地代理」，状态栏叫「上游」、帮助里叫「出口」。「模式」更是被三个不同
开关共用（分流 / 隐私 / 选路），用户看着顶栏的「模式 [智能]」根本不知道
是哪一层的意思。

这里把口径变成断言：改代码的人只要写了禁词，跑测试就红。规则只有两条，
禁词不许出现在**用户可见字符串**里；规范词必须在文档里写明。
"""
from __future__ import annotations

import io
import os
import re
import tokenize

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 用户可见字符串的扫描范围：桌面 UI、控制台（含 Web 前端）、CLI 外壳
SURFACES = [
    "ui",
    "console",
    "relayctl",
    "config.py",
    "main.py",
    "android/app/src/main/java",
]

# 禁词 → 该写成什么
BANNED = {
    "本机代理": "本地代理",
    # 接管 Windows 的系统代理设置这件事，功能名就叫「系统代理」：它就是系统里
    # 那个开关，用户不必先学一个自造词。安卓上的等价物是 VPN 服务，叫「全局」
    # 的是分流三档之一（另一层），两个词不能互相顶替。
    "全机代理": "系统代理",
    "整机代理": "系统代理",
    "全局代理": "系统代理",
    "本机端口": "本地端口",
    "代理池": "节点池",
    "抓取源": "公开源",
    # 3.16：「数据源」是公开源的旧叫法，安卓曾整页用它，桌面与 Web 早已统一
    "数据源": "公开源",
    "锁定上游": "锁定出口",
    "上游节点": "出口节点",
    "当前上游": "当前出口",
    # 三个开关（分流 / 隐私 / 选路）都曾被叫「模式」，顶栏那个现在叫「分流」。
    # 短语级禁掉，避免又把它们混成一句「三种模式」。
    "顶栏模式": "顶栏「分流」",
    "三种模式": "分流三档",
}

# 例外：这些位置说禁词是**对的**（解释句、DNS 概念、注释本身）
ALLOW_PATTERNS = [
    re.compile(r"Windows\s*系统代理"),      # 解释句允许点到具体系统对象
    re.compile(r"DNS\s*上游|DoH\s*上游|上游解析|上游服务器（DNS"),  # DNS 概念是另一个词
]


def _iter_files():
    for rel in SURFACES:
        p = os.path.join(ROOT, rel)
        if os.path.isfile(p):
            yield p
            continue
        for dirpath, dirnames, filenames in os.walk(p):
            dirnames[:] = [d for d in dirnames
                           if d not in {"__pycache__", "build", "node_modules", ".gradle"}]
            for fn in filenames:
                if fn.endswith((".py", ".kt", ".js", ".html", ".css")):
                    yield os.path.join(dirpath, fn)


def _python_strings(src: str):
    """只取字符串字面量，跳过注释：注释里写历史原因不算用户可见文案。"""
    out = []
    try:
        for tok in tokenize.generate_tokens(io.StringIO(src).readline):
            if tok.type == tokenize.STRING:
                out.append((tok.start[0], tok.string))
    except (tokenize.TokenError, IndentationError, SyntaxError):
        pass
    return out


def _text_lines(path: str):
    with open(path, encoding="utf-8", errors="ignore") as f:
        raw = f.read()
    if path.endswith(".py"):
        return _python_strings(raw)
    out = []
    for i, line in enumerate(raw.splitlines(), 1):
        s = line.strip()
        if s.startswith(("//", "*", "/*", "#")):     # Kotlin/JS/CSS 注释
            continue
        out.append((i, line))
    return out


def test_banned_terms_not_in_user_visible_strings():
    hits = []
    for path in _iter_files():
        rel = os.path.relpath(path, ROOT)
        for lineno, text in _text_lines(path):
            if any(p.search(text) for p in ALLOW_PATTERNS):
                continue
            for bad, good in BANNED.items():
                if bad in text:
                    hits.append(f"{rel}:{lineno} 「{bad}」→ 应写「{good}」")
    assert not hits, "术语不一致：\n" + "\n".join(hits)


def test_no_bare_mode_label_in_desktop_topbar():
    """顶栏标签只能是「分流」：三个开关都叫「模式」，用户分不清是哪一层。"""
    src = open(os.path.join(ROOT, "ui/main_window.py"), encoding="utf-8").read()
    assert 'text="分流"' in src
    assert 'text="模式"' not in src


def test_glossary_doc_lists_canonical_terms():
    doc = open(os.path.join(ROOT, "docs/03-视觉与文案.md"), encoding="utf-8").read()
    for term in ["本地代理", "系统代理", "出口", "节点池", "选路方式",
                 "分流", "隐私", "公开源", "订阅源", "可用"]:
        assert f"**{term}" in doc or f"| **{term}" in doc, f"术语表缺「{term}」"


def test_same_action_same_verb_across_surfaces():
    """锁定/解除锁定三端同一动词，不许一端叫「用此节点上网」另一端叫「固定」。"""
    desk = open(os.path.join(ROOT, "ui/main_window.py"), encoding="utf-8").read()
    android = open(os.path.join(
        ROOT, "android/app/src/main/java/com/freeproxy/app/ui/screens/ProxyListScreen.kt"),
        encoding="utf-8").read()
    web = open(os.path.join(ROOT, "console/web/app.js"), encoding="utf-8").read()
    # 动作名只有两个字：锁定 / 解锁，四端一字不差
    assert 'SheetAction("锁定"' in android
    assert 'SheetAction("解锁"' in android
    assert "锁定" in web and "解锁" in web
    assert 'label="锁定"' in desk


def test_split_mode_has_four_surface_entry():
    """分流模式原本只有桌面顶栏有，CLI/Web/MCP 无从设置，能力面必须补齐。"""
    src = open(os.path.join(ROOT, "console/plugins/settings.py"), encoding="utf-8").read()
    assert 'id="relay.route"' in src
    assert 'id="relay.route.set"' in src
    assert 'surfaces=("http", "cli", "mcp", "ui")' in src
