# -*- coding: utf-8 -*-
"""节点池治理：去重、打分、限额淘汰。

公开源的特点：数量极大、可用率极低（实测 0.3%）。留着一堆死节点的唯一后果
是验证变慢、界面变卡，所以池子必须像缓存一样有准入、有淘汰、有上限。
"""
from typing import Dict, List, Tuple

from config import POOL_CAP

FAIL_LIMIT = 3          # 连续失败这么多次就不再参与验证，直到重新抓取到它
KEY_FIELDS = ("ip", "port", "protocol")


def _key(p: Dict) -> Tuple:
    return (str(p.get("ip") or ""), int(p.get("port") or 0),
            str(p.get("protocol") or "http").lower())


def score(p: Dict) -> float:
    """越大越值得留：活着 > 快 > 新；失败越多越靠后。"""
    s = 0.0
    if p.get("alive"):
        s += 1000.0
    if p.get("https_ok"):
        s += 200.0
    if p.get("cert") == "bad":
        s -= 900.0          # 证书被替换：不进可用，也不该排在活节点前面
    lat = int(p.get("latency_ms") or 0)
    if lat > 0:
        s += max(0.0, 300.0 - min(lat, 3000) / 10.0)
    s += min(int(p.get("ok_streak") or 0), 10) * 10.0
    s -= int(p.get("fail_streak") or 0) * 120.0
    return s


def dedupe(proxies: List[Dict]) -> List[Dict]:
    seen = {}
    for p in proxies:
        k = _key(p)
        cur = seen.get(k)
        if cur is None or score(p) > score(cur):
            seen[k] = p
    return list(seen.values())


def enforce(proxies: List[Dict], cap: int = None) -> Tuple[List[Dict], Dict]:
    """去重 → 剔除连续失败的 → 按分排序取前 cap 个。返回 (保留, 统计)。"""
    cap = POOL_CAP if cap is None else cap
    before = len(proxies)
    items = dedupe(proxies)
    alive_kept = []
    dropped_fail = 0
    for p in items:
        if not p.get("alive") and int(p.get("fail_streak") or 0) >= FAIL_LIMIT:
            dropped_fail += 1
            continue
        alive_kept.append(p)
    alive_kept.sort(key=score, reverse=True)
    kept = alive_kept[:cap] if cap and cap > 0 else alive_kept
    stat = {"before": before, "after": len(kept),
            "dup": before - len(items), "fail_dropped": dropped_fail,
            "over_cap": max(0, len(alive_kept) - len(kept))}
    return kept, stat
