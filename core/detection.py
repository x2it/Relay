# -*- coding: utf-8 -*-
"""「这次检测测哪些节点」的唯一口径。

为什么要单独一层
----------------
用户看到的现象是「点验证只测了一部分，像是抽样」。根因不在抽样，而在
`_on_check_all` 只挑「没测过或过期」的节点 —— 测过的直接跳过，界面上按钮却
写着「验证全部」。名字承诺了全部，行为只做了增量，这是文案与行为不一致。

这里把三件事定死，桌面 / 网页 / 命令行读同一份：

1. **范围**：`只测待测`（默认，省时间）与 `全部重测`（无视新鲜度，一条不留）。
2. **新鲜度**：判「待测」用的是**可用性**有效期（`alive`，默认 10 分钟），
   不是延迟有效期（30 分钟）。用户在意的「这个节点现在还能不能用」，
   拿半小时前的结论回答是不诚实的。
3. **措辞**：范围标签只在这一个文件里定义，避免一端叫「全部重测」、
   另一端叫「全量检测」、界面上再冒出第三种说法。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from core import state as runtime_state

SCOPE_PENDING = "pending"      # 只测没测过或已过期的
SCOPE_ALL = "all"              # 全部重测
SCOPES = (SCOPE_PENDING, SCOPE_ALL)

LABELS = {SCOPE_PENDING: "只测待测", SCOPE_ALL: "全部重测"}
# 进度行里的短标签：动作名，不带括号解释
PROGRESS = {SCOPE_PENDING: "待测", SCOPE_ALL: "全部重测"}

SAMPLE_DEFAULT = 160           # 快筛样本上限（个）；0 = 不限，全量快筛
SAMPLE_MAX = 5000


def normalize_scope(value: Any) -> str:
    """未知值一律回落默认，不让脏配置把验证按钮变成无行为。"""
    text = str(value or "").strip().lower()
    return text if text in SCOPES else SCOPE_PENDING


def scope_of(settings: Optional[Dict]) -> str:
    return normalize_scope((settings or {}).get("check_scope"))


def normalize_sample(value: Any, default: int = SAMPLE_DEFAULT) -> int:
    """快筛样本上限：0 表示不限；其余夹在 1..SAMPLE_MAX。"""
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default
    if n <= 0:
        return 0
    return min(n, SAMPLE_MAX)


def sample_of(settings: Optional[Dict]) -> int:
    return normalize_sample((settings or {}).get("quick_sample"), SAMPLE_DEFAULT)


def pending(proxies: List[Dict]) -> List[Dict]:
    """真正需要重测的节点：按**可用性**有效期判断，而不是延迟有效期。"""
    return runtime_state.pending_for_check(proxies or [], kind="alive")


def plan(proxies: List[Dict], settings: Optional[Dict] = None,
         scope: Optional[str] = None) -> Tuple[List[Dict], str]:
    """给出这次要测的节点与范围标签。

    返回的标签用于进度行与完成后的一句话，保证「说了测什么就真测了什么」。
    """
    items = list(proxies or [])
    sc = normalize_scope(scope if scope is not None else scope_of(settings))
    if sc == SCOPE_ALL:
        return items, PROGRESS[SCOPE_ALL]
    todo = pending(items)
    if len(todo) == len(items):
        # 全都待测时，增量和全量是同一批：说「全部」比说「待测 N 个」更直白
        return items, "全部"
    return todo, PROGRESS[SCOPE_PENDING]


def counts(proxies: List[Dict]) -> Dict[str, int]:
    """池子里有多少待测 / 共多少，供按钮与提示使用。"""
    items = list(proxies or [])
    return {"pending": len(pending(items)), "total": len(items)}


def button_label(scope: Any) -> str:
    """首页「验证」按钮的文字：跟着设置走，不承诺做不到的事。"""
    return "验证全部" if normalize_scope(scope) == SCOPE_ALL else "验证待测"


def idle_hint(todo: int, total: int) -> str:
    """什么都没在跑时，进度行该说什么 —— 让用户知道下一次点验证会发生什么。"""
    if not total:
        return "就绪"
    if not todo:
        return f"全部 {total} 个都是新的（10 分钟内测过）；要重测请点「全部重测」"
    return f"待测 {todo} / 共 {total}；「全部重测」会忽略新鲜度，一条不留地重测"
