# -*- coding: utf-8 -*-
"""运行态持久化：测过的数据不白测，选过的节点下次还用它。

三个概念分开存，互不覆盖：

1. **测量结果**（延迟/速度/可用）：跟着节点记录走（`data/proxies.json` 的
   `last_check` / `latency_ms` / `speed_kbps`）。这里只判断"还算不算新鲜"，
   不重复测量、也不因为重启就清空。
2. **选路方式**：`auto`（按评分自动挑）、`fastest`（固定用延迟最低的）、
   `locked`（死锁在某个节点 id）。持久化到 `data/runtime.json`。
3. **隐私模式**：同样在 `runtime.json`，重启后沿用。

新鲜度按测量类型分开计时，取"够用就好"而非"每次重测"：

| 测量 | 默认有效期 | 理由 |
|---|---|---|
| 可用性 | 10 分钟 | 免费节点掉线快，超过就重新确认 |
| 延迟 | 30 分钟 | 用于排序，半小时内足够稳定 |
| 速度 | 24 小时 | 测速耗流量，一天一次合理 |

有效期可改（`ttls`），`force=True` 时无视新鲜度，用户主动重测永远优先。
"""
from __future__ import annotations

import datetime
import json
import os
import threading
from typing import Any, Dict, List, Optional

from core import fileio
from config import DATA_DIR

STATE_FILE = os.path.join(DATA_DIR, "runtime.json")
_lock = threading.RLock()

DEFAULT_TTLS = {"alive": 600, "latency": 1800, "speed": 86400}
MODES = ("auto", "fastest", "locked")


def _now() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _parse(ts: str) -> Optional[datetime.datetime]:
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.datetime.strptime(ts, fmt)
        except (TypeError, ValueError):
            continue
    return None


def load() -> Dict[str, Any]:
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}


def save(state: Dict[str, Any]) -> None:
    fileio.atomic_write_json(STATE_FILE, state)


def update(**kw) -> Dict[str, Any]:
    with _lock:
        st = load()
        st.update(kw)
        st["updated_at"] = _now()
        save(st)
        return st


# ------------------------------------------------------------------ 选路
def get_selection() -> Dict[str, Any]:
    st = load()
    sel = st.get("selection") or {}
    mode = sel.get("mode") if sel.get("mode") in MODES else "auto"
    return {"mode": mode, "node_id": sel.get("node_id") or "",
            "updated_at": sel.get("updated_at") or ""}


def set_selection(mode: str = "auto", node_id: str = "") -> Dict[str, Any]:
    mode = (mode or "auto").lower()
    if mode not in MODES:
        raise ValueError(f"mode 必须是 {MODES}")
    sel = {"mode": mode, "node_id": node_id if mode == "locked" else "",
           "updated_at": _now()}
    update(selection=sel)
    return sel


def get_privacy() -> str:
    from core import privacy
    return privacy.normalize(load().get("privacy_mode", privacy.MODE_ENCRYPT_ALL))


def set_privacy(mode: str) -> str:
    from core import privacy
    m = privacy.normalize(mode)
    update(privacy_mode=m)
    return m


def get_open_system_proxy() -> bool:
    """点「快速开始 → 打开某站」时是否顺手把系统代理打开。

    默认**关**：改全机网络设置是用户的事，不该由一次「打开网站」偷偷做掉。
    打开就在状态栏说清楚「浏览器走直连」，需要全机生效时由用户自己点
    「一键配置（开系统代理，全机生效）」——显式动作、显式结果。
    """
    return bool(load().get("open_system_proxy", False))


def set_open_system_proxy(on: bool) -> bool:
    update(open_system_proxy=bool(on))
    return bool(on)


def get_ttls() -> Dict[str, int]:
    ttls = dict(DEFAULT_TTLS)
    ttls.update({k: int(v) for k, v in (load().get("ttls") or {}).items()
                 if isinstance(v, (int, float)) and v >= 0})
    return ttls


# ------------------------------------------------------------------ 新鲜度
def age_seconds(proxy: Dict[str, Any], kind: str = "latency") -> Optional[float]:
    ts = proxy.get("last_check") or ""
    when = _parse(ts)
    if when is None:
        return None
    return max(0.0, (datetime.datetime.now() - when).total_seconds())


def is_fresh(proxy: Dict[str, Any], kind: str = "latency",
             ttls: Optional[Dict[str, int]] = None) -> bool:
    """kind: alive / latency / speed。没有测量记录 = 不新鲜（需要测）。"""
    ttls = ttls or get_ttls()
    ttl = int(ttls.get(kind, 0))
    if ttl <= 0:
        return False
    if not proxy.get("last_check"):
        return False
    if kind == "speed" and not proxy.get("speed_kbps"):
        return False
    age = age_seconds(proxy, kind)
    return age is not None and age <= ttl


def annotate(proxies: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """给每个节点标上新鲜度（只读派生字段，不改原始测量值）。"""
    ttls = get_ttls()
    for p in proxies:
        p["fresh_alive"] = is_fresh(p, "alive", ttls)
        p["fresh_latency"] = is_fresh(p, "latency", ttls)
        p["fresh_speed"] = is_fresh(p, "speed", ttls)
        age = age_seconds(p)
        p["age_s"] = int(age) if age is not None else None
    return proxies


def pending_for_check(proxies: List[Dict[str, Any]], kind: str = "latency",
                      force: bool = False) -> List[Dict[str, Any]]:
    """挑出真正需要测的节点：默认只测没测过或已过期的。"""
    if force:
        return list(proxies)
    ttls = get_ttls()
    return [p for p in proxies if not is_fresh(p, kind, ttls)]


# ------------------------------------------------------------------ 应用
def node_key(p: Dict[str, Any]) -> str:
    cfg = p.get("config") or {}
    return f"{p.get('ip')}:{p.get('port')}:{p.get('protocol')}:{cfg.get('method', '')}"


def resolve_target(proxies: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """按持久化的选路方式给出该用哪个节点（找不到就退回 None）。"""
    sel = get_selection()
    if sel["mode"] != "locked" or not sel["node_id"]:
        return None
    for p in proxies:
        if node_key(p) == sel["node_id"] or p.get("id") == sel["node_id"]:
            return p
    return None


def _tier_rank(proxy: Dict) -> int:
    """选路优先级：0 = 自备订阅，1 = 公开源。旧数据里的 "paid" 等同自备。"""
    from core.feeds import normalize_tier, TIER_OWN
    return 0 if normalize_tier(proxy.get("tier")) == TIER_OWN else 1


def resolve_fastest(proxies: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    live = [p for p in proxies
            if p.get("alive") and (p.get("latency_ms") or 0) > 0]
    if not live:
        return None
    return min(live, key=lambda p: (0 if _tier_rank(p) == 0 else 1,
                                    p.get("latency_ms") or 99999))


def apply(rotator, proxies: List[Dict[str, Any]], logger=None) -> Dict[str, Any]:
    """进程启动时恢复：锁定节点、最快节点或保持自动。返回实际生效的说明。"""
    sel = get_selection()
    if sel["mode"] == "locked":
        node = resolve_target(proxies)
        if node is None:
            if logger:
                logger("锁定节点已不在池中，退回自动选路")
            rotator.unlock()
            set_selection("auto")          # 自愈：别让失效的锁一直挂着
            return {"mode": "auto", "applied": False, "reason": "locked node missing"}
        rotator.lock(node)
        return {"mode": "locked", "applied": True,
                "node": f"{node.get('ip')}:{node.get('port')}"}
    if sel["mode"] == "fastest":
        node = resolve_fastest(proxies)
        if node:
            rotator.lock(node)
            return {"mode": "fastest", "applied": True,
                    "node": f"{node.get('ip')}:{node.get('port')}"}
        return {"mode": "auto", "applied": False, "reason": "no measured node"}
    rotator.unlock()
    return {"mode": "auto", "applied": True}


def summary(proxies: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    sel = get_selection()
    out: Dict[str, Any] = {
        "selection": sel,
        "privacy_mode": get_privacy(),
        "ttls": get_ttls(),
        "state_file": STATE_FILE,
    }
    if proxies is not None:
        annotate(proxies)
        out.update({
            "total": len(proxies),
            "fresh_latency": len([p for p in proxies if p.get("fresh_latency")]),
            "fresh_speed": len([p for p in proxies if p.get("fresh_speed")]),
            "pending": len(pending_for_check(proxies)),
        })
    return out
