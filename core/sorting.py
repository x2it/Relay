# -*- coding: utf-8 -*-
"""节点排序：一个纯函数，三端共用。

真实故障：控制台的排序下拉有 5 个选项，后端 `_rows()` 却**完全忽略** sort 参数，
永远按评分排；桌面端表头点「延迟/速度」只按升/降一种方向排（`reverse` 被写死）。
用户看到的是「点了排序，列表纹丝不动」——这就是假功能。

这里把排序规则收成一份，谁要排序就调它，参数一律 (key, desc)：
- 可用优先：不可用的节点永远排在后面，任何 key 下都成立；
- 没有该维度数据的排在同组末尾，但彼此保持稳定（不假装 0 延迟）；
- 同值时用 (protocol, host, port) 兜底，保证结果可复现。

`SORT_KEYS` 是唯一的键清单：控制台 schema、CLI、桌面表头都从这里取，
新增/删除键只改这一处。
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Tuple

#: 键 → (显示名, 数据字段, 默认降序?)
SORT_KEYS: Dict[str, Tuple[str, str, bool]] = {
    "score": ("综合评分", "score", True),
    "latency": ("延迟最低", "latency_ms", False),
    "speed": ("速度最快", "speed_kbps", True),
    "alive": ("可用优先", "alive", True),
    "proto": ("按协议", "protocol", False),
    "country": ("按国家", "country", False),
    "source": ("按来源", "source", False),
    "name": ("按地址", "host", False),
}

DEFAULT_SORT = "score"


def normalize_key(key: Optional[str]) -> str:
    key = (key or "").strip().lower()
    return key if key in SORT_KEYS else DEFAULT_SORT


def default_desc(key: str) -> bool:
    return SORT_KEYS.get(normalize_key(key), SORT_KEYS[DEFAULT_SORT])[2]


def _value(node: Dict[str, Any], field: str) -> Any:
    if field == "alive":
        return bool(node.get("alive"))
    if field == "score":
        try:
            return float(node.get("score") or 0.0)
        except (TypeError, ValueError):
            return 0.0
    if field == "latency_ms":
        v = node.get("latency_ms")
        return int(v) if isinstance(v, (int, float)) and v > 0 else None
    if field == "speed_kbps":
        v = node.get("speed_kbps")
        return float(v) if isinstance(v, (int, float)) and v > 0 else None
    return str(node.get(field) or "").lower()


def sort_nodes(nodes: Iterable[Dict[str, Any]], key: str = DEFAULT_SORT,
               desc: Optional[bool] = None) -> List[Dict[str, Any]]:
    """按 key 排序；desc=None 时用该键的默认方向。"""
    key = normalize_key(key)
    desc = default_desc(key) if desc is None else bool(desc)
    items = list(nodes)
    field = SORT_KEYS[key][1]

    def tie(n: Dict[str, Any]) -> Tuple[str, str, int]:
        try:
            port = int(n.get("port") or 0)
        except (TypeError, ValueError):
            port = 0
        return (str(n.get("protocol") or ""), str(n.get("host") or ""), port)

    usable = [n for n in items if n.get("alive")]
    rest = [n for n in items if not n.get("alive")]

    def sort_group(group: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        if not group:
            return group
        # 缺数据的一律垫底，且不参与方向翻转（否则「降序」会把没测过的顶到最前）
        missing = [n for n in group if _value(n, field) is None]
        have = [n for n in group if _value(n, field) is not None]
        have.sort(key=lambda n: (_value(n, field), tie(n)), reverse=desc)
        missing.sort(key=tie)
        return have + missing

    return sort_group(usable) + sort_group(rest)
