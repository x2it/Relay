# -*- coding: utf-8 -*-
"""数据源卫生：把「能抓回来」与「该进池子」分成两件事。

公开免费源有个结构性问题：源本身在线，但内容可能是

- 保留地址（10/8、192.168/16、127/8、100.64/10 这类）——抓回来连不通，
  更糟的是它把用户的本机网络当成探测目标，等于让客户端去扫内网；
- 一台主机几百上千个端口——这不是节点集合，是端口扫描的产物，
  照单全收会让客户端向同一台机器发起成千上万次连接（被当作攻击源）；
- 长期不更新、连续失败——内容早已失效，留在列表里只会拖慢每次抓取。

这里只放**可机器判定**的规则，不做主观的「可信度打分」：
地址是否全球可路由、单主机端口数、源最近是否连续失败、内容是否长期未变。
每条规则都给得出具体条数与原因，界面照实显示，不写形容词。
"""
from __future__ import annotations

import ipaddress
import time
from typing import Dict, List, Tuple

# 单台主机在一次抓取里最多允许出现多少个端口。
# 正常公开代理站里，同一台机器开 2~8 个端口是常见做法；上百个端口只可能来自扫描。
MAX_PORTS_PER_HOST = 64

# 连续失败多少次把源标成「已停用（自动）」。抓取超时、404、解析 0 条都算失败。
MAX_CONSECUTIVE_ERRORS = 3

# 内容多久没变化算「长期未更新」。免费池的内容本来就是每日刷新，
# 两周没有变化基本等于这个源停更了。
STALE_DAYS = 14

_NON_PUBLIC_NETS = [
    ipaddress.ip_network(n) for n in (
        "0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8",
        "169.254.0.0/16", "172.16.0.0/12", "192.0.0.0/24", "192.0.2.0/24",
        "192.168.0.0/16", "198.18.0.0/15", "198.51.100.0/24",
        "203.0.113.0/24", "224.0.0.0/4", "240.0.0.0/4",
    )
]


def is_public_ip(ip: str) -> bool:
    """这个地址是否全球可路由。域名（订阅里的 server 可能是域名）一律放行。"""
    try:
        addr = ipaddress.ip_address((ip or "").strip())
    except ValueError:
        return True          # 域名/主机名，交给后续解析判定
    if addr.version == 6:
        return not (addr.is_private or addr.is_loopback or addr.is_link_local
                    or addr.is_multicast or addr.is_reserved or addr.is_unspecified)
    for net in _NON_PUBLIC_NETS:
        if addr in net:
            return False
    return True


def screen(items: List[Dict]) -> Tuple[List[Dict], List[str], Dict[str, int]]:
    """按地址与端口特征过一遍。

    返回（留下的、人类可读的原因、计数）。原因只写事实：
    「保留地址 12 条」「端口越界 1 条」「单主机端口过多 1 台（含 3963 条）」。
    """
    reasons: List[str] = []
    counts: Dict[str, int] = {"reserved": 0, "bad_port": 0, "fanout": 0}
    kept: List[Dict] = []
    per_host: Dict[str, int] = {}

    for it in items:
        ip = str(it.get("ip") or "")
        try:
            port = int(it.get("port") or 0)
        except (TypeError, ValueError):
            port = 0
        if not is_public_ip(ip):
            counts["reserved"] += 1
            continue
        if not (1 <= port <= 65535):
            counts["bad_port"] += 1
            continue
        kept.append(it)
        per_host[ip] = per_host.get(ip, 0) + 1

    # 单主机端口爆炸：整台机器的条目一起丢掉，不做「留前 N 个」这种半吊子处理，
    # 半留会让客户端仍然对同一台主机连上百次。
    noisy = {h for h, n in per_host.items() if n > MAX_PORTS_PER_HOST}
    if noisy:
        dropped = sum(n for h, n in per_host.items() if h in noisy)
        counts["fanout"] = len(noisy)
        reasons.append(
            f"单主机端口过多 {len(noisy)} 台（{dropped} 条，上限 {MAX_PORTS_PER_HOST} 个端口）")
        kept = [it for it in kept if str(it.get("ip") or "") not in noisy]

    if counts["reserved"]:
        reasons.append(f"保留地址 {counts['reserved']} 条")
    if counts["bad_port"]:
        reasons.append(f"端口越界 {counts['bad_port']} 条")
    return kept, reasons, counts


def source_state(src: Dict, now: float | None = None) -> str:
    """源的三态：ok / stale / quarantined。

    quarantined：连续失败达到上限，或最近一次是「单主机端口过多」这种结构性异常。
    stale：内容 hash 连续 STALE_DAYS 天没变，或最近一次成功已超过 STALE_DAYS。
    """
    now = time.time() if now is None else now
    errs = int(src.get("err_streak") or 0)
    if errs >= MAX_CONSECUTIVE_ERRORS:
        return "quarantined"
    if src.get("last_status") == "SUSPECT":
        return "quarantined"
    changed = src.get("content_changed_at")
    last_ok = src.get("last_ok_at")
    if changed and now - float(changed) > STALE_DAYS * 86400:
        return "stale"
    if last_ok and now - float(last_ok) > STALE_DAYS * 86400:
        return "stale"
    return "ok"


STATE_LABELS = {
    "ok": "正常",
    "stale": "长期未更新",
    "quarantined": "已停用",
}
