# -*- coding: utf-8 -*-
"""开源文档不写「与某人的对话」：只记事实与判据，不记需求来源。

理由：更新日志与文档是给所有读者看的工程记录。把对话原话、抱怨、复述搬进来，
既无助于理解为什么这样实现，也会把无关的个人上下文留在仓库里。
这里禁掉的是**叙事口径**，不是技术内容。
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

TARGETS = [ROOT / "CHANGELOG.md", ROOT / "README.md"] + sorted((ROOT / "docs").glob("*.md"))

BANNED = [
    "用户报", "用户原话", "用户指出", "用户说", "用户反馈",
    "我跟你", "我们的对话", "回答一句用户问题", "顺着你说的",
]


def test_no_conversation_voice_in_docs():
    hits = []
    for f in TARGETS:
        text = f.read_text(encoding="utf-8")
        for word in BANNED:
            if word in text:
                hits.append(f"{f.name}: {word}")
    assert not hits, "开源文档里出现了对话口径：" + "；".join(hits)


def test_changelog_records_why_not_who():
    """每条更新日志都要能被「不知道上下文的人」读懂：写现象、根因、判据。"""
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "**根因**" in text or "根因" in text
    assert "断言" in text or "测试" in text
