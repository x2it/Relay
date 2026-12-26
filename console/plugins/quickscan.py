# -*- coding: utf-8 -*-
"""quickscan：免费池快筛。60 秒内回答「今天这批免费节点有没有戏」。

与桌面「快速开始 · 快筛」、`Relay --quickscan` 同一份实现（core/quickscan.py）。
这里只做一层 HTTP：拿节点池 → 抽样开隧道 → 回结构化结论与一句建议。
"""
from __future__ import annotations

from console.api import error_res, json_res
from core import quickscan as qs


def _int(value, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _float(value, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def apply(ctx, config):
    router = ctx.require("router")
    app = ctx.require("app")

    def run(c):
        nodes = app.pool.all()
        if not nodes:
            return error_res("no_nodes", "节点池为空，没有可快筛的节点",
                             "先抓取公开源，或导入自己的订阅", 409)
        limit = max(1, min(_int(c["query"].get("limit"), qs.SAMPLE_LIMIT), 500))
        budget = max(5.0, min(_float(c["query"].get("budget"), qs.BUDGET_S), 300.0))
        return json_res(qs.scan(nodes, budget_s=budget, limit=limit))

    # 快筛要开几十秒隧道，同样只认 POST
    ctx.effect(lambda: router.add("POST", "/api/v1/quickscan", run), lambda off: off())


PLUGIN = {
    "id": "quickscan",
    "name": "免费池快筛",
    "version": "1.0.0",
    "description": "抽样建隧道，几十秒判断今天这批节点能不能用",
    "inject": ["router", "app"],
    "apply": apply,
}
