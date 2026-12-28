# -*- coding: utf-8 -*-
"""能力命名与术语文档的守卫。

能力 id 是公开接口：HTTP `/api/v1/call/<id>`、CLI 子命令、MCP 工具名都由它派生。
命名乱了，用户在三处会看到三个名字。规则只有三条：

1. 一律 `relay.<名词>`，动词只允许出现在末段，且取自白名单；
2. 同一名词下的一组能力，末段要能读出区别（导出 / 对外供应）；
3. 术语表里写明的唯一叫法，代码里不许再出现旧词。
"""
from __future__ import annotations

import json
import os

import pytest

from console.api import build_default_app

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VERBS = {"set", "start", "stop", "refresh", "check", "import", "export", "serve", "reset", "apply"}


@pytest.fixture()
def ids():
    a = build_default_app(demo=True)
    try:
        d = json.loads(a.handle("GET", "/api/v1/capabilities", {}, b"", {}).body)
    finally:
        a.dispose()
    return {c["id"] for c in d["items"]}


def test_ids_are_layered_and_verbs_are_whitelisted(ids):
    for cid in ids:
        assert cid.startswith("relay."), cid
        parts = cid.split(".")
        assert all(p and p == p.lower() for p in parts), cid
        if parts[-1] in VERBS:
            assert len(parts) >= 3, f"{cid}：动词要挂在名词之后"


def test_subscription_family_reads_as_two_distinct_things(ids):
    assert "relay.subscription.export" in ids, "给客户端导入的订阅"
    assert "relay.subscription.serve" in ids, "把池对外供应"
    assert "relay.subscription.serve.set" in ids
    assert not any("subshare" in i for i in ids), "subshare 不是词，已并入 subscription.serve"


def test_old_words_are_gone_from_code():
    hits = []
    for base, _, files in os.walk(ROOT):
        if any(x in base for x in (".git", "__pycache__", "build", "_dist")):
            continue
        for f in files:
            if not f.endswith((".py", ".md", ".js", ".kt")):
                continue
            if f == "CHANGELOG.md":
                continue      # 更新日志要如实记录旧名，不参与禁词检查
            p = os.path.join(base, f)
            try:
                s = open(p, encoding="utf-8").read()
            except Exception:
                continue
            if "subshare" in s and "/tests/" not in ("/" + os.path.relpath(p, ROOT) + "/"):
                hits.append(os.path.relpath(p, ROOT))
    assert not hits, "旧名还在：" + ", ".join(hits[:5])
