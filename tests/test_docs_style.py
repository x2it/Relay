# -*- coding: utf-8 -*-
"""文档文风守卫：README / docs / CHANGELOG 只写工程记录。

判据来自可观察的形态，而不是口味：

- 破折号长句（「，」）在一行里承担解释、转折、补充三种作用时，句子会变得难以翻译和检索，
  技术文档里用冒号、分号或断句即可；
- 「不是……而是……」这类对偶句式把事实写成修辞，去掉后信息量不变；
- 「完全、优雅、真正、本质、一句话、白话」是评价词，读者无法据此验证任何东西；
- 第二人称会把面向所有读者的文档写成对某一个人的说明；
- emoji 与装饰符号在等宽字体、纯文本客户端里渲染不一致。
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGETS = [ROOT / "README.md", ROOT / "CHANGELOG.md"] + sorted((ROOT / "docs").glob("*.md"))

BANNED_WORDS = [
    "完全", "优雅", "真实的", "本质", "换句话说", "值得注意的是",
    "综上", "总之", "让我们", "打磨", "闭环", "抓手", "赋能",
    "极速", "秒开", "永久免费", "企业级", "白话", "一句话",
]

# 「不是 A，而是 B」：整句改成直陈即可
RHETORIC = re.compile(r"不是[^。\n]{0,24}?而是")
# 第二人称；代码块内的命令与 URL 不参与
SECOND_PERSON = re.compile(r"你(?!们)")
EMOJI = re.compile("[\U0001F300-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF]")

# 允许的行：字形政策与禁词清单本身要写出这些字符，才算把规则说清楚
ALLOW_LINE = re.compile(r"角色字符|禁用词|不使用商业化措辞|不要出现")
# docs/03 的字形政策允许的 9 个角色字符
ROLE_CHARS = set("●○✓›‹▾↑↓·©")


def _files():
    for f in TARGETS:
        if f.exists():
            yield f


def _prose_lines(text: str):
    """跳过围栏代码块，只检查叙述行。"""
    fenced = False
    for i, line in enumerate(text.splitlines(), 1):
        if line.strip().startswith("```"):
            fenced = not fenced
            continue
        if not fenced:
            yield i, line


def test_no_long_dash_chains():
    hits = []
    for f in _files():
        for lineno, line in _prose_lines(f.read_text(encoding="utf-8")):
            if "\u2014\u2014" in line:
                hits.append(f"{f.name}:{lineno}")
    assert not hits, "文档里不要用破折号串句，改为冒号或断句：" + "，".join(hits)


def test_no_rhetorical_either_or():
    hits = []
    for f in _files():
        for lineno, line in _prose_lines(f.read_text(encoding="utf-8")):
            if RHETORIC.search(line):
                hits.append(f"{f.name}:{lineno}: {line.strip()[:40]}")
    assert not hits, "「不是……而是……」句式请改成直陈：\n" + "\n".join(hits)


def test_no_evaluative_words():
    hits = []
    for f in _files():
        for lineno, line in _prose_lines(f.read_text(encoding="utf-8")):
            if ALLOW_LINE.search(line):
                continue
            if "```" in line or line.strip().startswith("|") and "禁用" in line:
                continue
            for word in BANNED_WORDS:
                if word in line:
                    hits.append(f"{f.name}:{lineno}: {word}")
    assert not hits, "文档里出现评价词而非事实：" + "；".join(hits)


def test_no_second_person():
    hits = []
    for f in _files():
        for lineno, line in _prose_lines(f.read_text(encoding="utf-8")):
            if line.lstrip().startswith(">"):
                continue        # 引用块常是免责声明，允许对使用者说话
            if SECOND_PERSON.search(line):
                hits.append(f"{f.name}:{lineno}: {line.strip()[:40]}")
    assert not hits, "文档面向所有读者，不要用第二人称：\n" + "\n".join(hits)


def test_no_emoji():
    """表情与装饰符号不许出现；docs/03 的 9 个角色字符例外。"""
    hits = []
    for f in _files():
        for lineno, line in _prose_lines(f.read_text(encoding="utf-8")):
            if ALLOW_LINE.search(line):
                continue
            for ch in line:
                if ch in ROLE_CHARS:
                    continue
                if EMOJI.match(ch):
                    hits.append(f"{f.name}:{lineno}: {ch}")
    assert not hits, f"文档里出现表情或装饰符号：{hits}"


def test_docs_have_sections():
    """每篇文档都要有二级标题，避免退化成一段长文。"""
    for f in sorted((ROOT / "docs").glob("0*.md")):
        text = f.read_text(encoding="utf-8")
        assert "\n## " in text, f"{f.name} 缺少二级标题"
        assert len(text.splitlines()) < 400, f"{f.name} 过长，考虑合并重复段落"
