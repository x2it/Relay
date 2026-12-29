# -*- coding: utf-8 -*-
"""「这次检测测哪些节点」的唯一口径。

用户看到的现象是「点验证只测了一部分，像是抽样」。根因不在抽样，而在
`_on_check_all` 只挑「没测过或过期」的节点，测过的直接跳过，界面上按钮却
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

from typing import Any, Callable, Dict, List, Optional, Tuple

from core import state as runtime_state

SCOPE_PENDING = "pending"      # 只测没测过或已过期的
SCOPE_ALL = "all"              # 全部重测
SCOPE_FILTERED = "filtered"    # 重测当前筛选命中的这一批
SCOPE_FAILED = "failed"        # 重验验过但不行的
SCOPES = (SCOPE_PENDING, SCOPE_ALL, SCOPE_FILTERED, SCOPE_FAILED)

LABELS = {SCOPE_PENDING: "只测待测", SCOPE_ALL: "全部重测",
          SCOPE_FILTERED: "重测当前列表", SCOPE_FAILED: "重验失败"}
# 进度行里的短标签：动作名，不带括号解释
PROGRESS = {SCOPE_PENDING: "待测", SCOPE_ALL: "全部重测",
            SCOPE_FILTERED: "当前列表", SCOPE_FAILED: "重验失败"}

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
    if sc in (SCOPE_ALL, SCOPE_FILTERED):
        # 这两种范围都由调用方先把「这一批」挑好传进来：全部重测传全池，
        # 重测当前列表传筛选命中的行。这里不再二次收窄，否则又叫名字不一致。
        return items, PROGRESS[sc]
    if sc == SCOPE_FAILED:
        from core import store
        if store is None:            # pragma: no cover - 纯防御
            return [], PROGRESS[SCOPE_FAILED]
        bad = [p for p in items if store.verify_state(p) == store.VERIFY_FAILED]
        return bad, PROGRESS[SCOPE_FAILED]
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
    """什么都没在跑时，进度行该说什么，让用户知道下一次点验证会发生什么。"""
    if not total:
        return "就绪"
    if not todo:
        # todo 为 0 表示「没有待测」，也就是都在 10 分钟内测过；说成「都是新的」
        # 正好相反（新的=没测过），用户会以为一次都没测却点不动验证。
        return f"全部 {total} 个都在 10 分钟内测过；要重测请点「全部重测」"
    return f"待测 {todo} / 共 {total}；「全部重测」会忽略新鲜度，一条不留地重测"


ONESHOT_CHECK = "check"     # 验证一批待测节点
ONESHOT_REUSE = "reuse"     # 刚测过且仍有可用节点，不必重验
ONESHOT_EMPTY = "empty"     # 没有自己的订阅节点


def oneshot_plan(owned: List[Dict], settings: Optional[Dict] = None,
                 usable: Optional[Callable[[Dict], bool]] = None) -> Tuple[List[Dict], str]:
    """「快速开始」面对自备订阅节点时，这一轮到底要做什么。

    以前这里不看「检测范围」，每次点快速开始都把几十条订阅节点全部重测一遍，
    等于把最省时间的一条路走成了最慢的一条。现在与验证按钮同一口径：
    只测待测，刚测过且仍有可用节点就直接复用。

    返回 (targets, mode)：mode 为 check 时按 targets 验证；reuse 时跳过验证。
    """
    items = list(owned or [])
    if not items:
        return [], ONESHOT_EMPTY
    targets, _label = plan(items, settings)
    if not targets:
        ok = usable or (lambda p: bool(p.get("alive")))
        if any(ok(p) for p in items):
            return [], ONESHOT_REUSE
        # 全部刚测过、且没有一条可用：这时候必须重来一遍，否则等于放弃
        return items, ONESHOT_CHECK
    return targets, ONESHOT_CHECK
