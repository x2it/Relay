# -*- coding: utf-8 -*-
"""免费池快筛：60 秒内回答「今天这批免费节点到底有没有戏」。

为什么需要
----------
实测把公开源全量抓下来是 ~4.8 万条、抓取 3 分钟，全量验证要 40 分钟以上，
而结果是 HTTPS 可用 0 个。让用户为了一个「没有」等 40 分钟，是产品缺陷，
不是耐心测试。

快筛只做一件小事：**分层抽样 + 直接开 CONNECT 隧道**，用 60 秒预算给出
一个可复核的判断，然后由调用方决定要不要继续全量验证。

口径与验证器一致
----------------
- 只有「能建 HTTPS 隧道并真的收到 TLS 数据」才算可用（`https_ok`），
  这与 `core.checker` / `store.usable()` 的判定完全相同；
- 只通 TCP 或只通明文 HTTP 的节点**不算**可用，会单独计入 `alive`，
  并在结论里说清「浏览器打不开」；
- 加密协议（ss/vmess/vless/trojan）需要内核逐条起隧道，单条成本高，
  不在快筛范围内 —— 这点必须如实写进结论，不能假装测了。
"""
from __future__ import annotations

import random
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Dict, List, Optional

# 快筛只碰「能直连探测」的协议；加密协议交给内核，见模块说明
QUICK_PROTOCOLS = ("http", "https", "socks5", "socks4")

BUDGET_S = 60.0          # 总预算：超了就用手上的结果给结论，不无限等
SAMPLE_LIMIT = 160       # 抽样上限：160 个 × 4 秒 ÷ 32 并发 ≈ 20 秒
CONCURRENCY = 32
PROBE_TIMEOUT = 4.0

VERDICT_OK = "ok"                # 抽到了能开 HTTPS 的
VERDICT_HTTP_ONLY = "http_only"  # 只过明文 HTTP，浏览器用不了
VERDICT_NONE = "none"            # 全军覆没
VERDICT_EMPTY = "empty"          # 没有可快筛的节点

_VERDICT_LABEL = {
    VERDICT_OK: "快筛通过",
    VERDICT_HTTP_ONLY: "只通明文 HTTP",
    VERDICT_NONE: "全部连不上",
    VERDICT_EMPTY: "无节点可快筛",
}


# ------------------------------------------------------------------ 抽样
def sample(nodes: List[Dict], limit: int = SAMPLE_LIMIT,
           rng: Optional[random.Random] = None) -> List[Dict]:
    """分层抽样：按协议轮转取样，避免池子里某一种协议把样本吃光。

    同一 ip:port 只取一次：公开源大量重复，重复样本会虚高「成功率」。
    加密协议不进样本（快筛无法在不启动内核的情况下判断它们）。
    """
    rng = rng or random.Random(0)
    buckets: Dict[str, List[Dict]] = {}
    seen = set()
    for node in nodes or []:
        proto = str(node.get("protocol") or "").lower()
        if proto not in QUICK_PROTOCOLS:
            continue
        key = (node.get("ip"), node.get("port"), proto)
        if key in seen:
            continue
        seen.add(key)
        buckets.setdefault(proto, []).append(node)

    for items in buckets.values():
        rng.shuffle(items)

    picked: List[Dict] = []
    order = sorted(buckets, key=lambda p: -len(buckets[p]))
    if limit is not None and limit <= 0:      # 0 = 不限，全量快筛
        limit = sum(len(v) for v in buckets.values()) or 1
    while len(picked) < limit and any(buckets[p] for p in order):
        for proto in order:
            if buckets[proto] and len(picked) < limit:
                picked.append(buckets[proto].pop())
    return picked


def encrypted_count(nodes: List[Dict]) -> int:
    return sum(1 for n in (nodes or [])
               if str(n.get("protocol") or "").lower() not in QUICK_PROTOCOLS)


# ------------------------------------------------------------------ 探测
def _default_probe(node: Dict, timeout: float = PROBE_TIMEOUT) -> bool:
    """直接开 CONNECT 隧道并读 TLS 数据 —— 与浏览器要的东西一致。

    证书被中间人换掉的节点在这里也要判否：快筛的结论必须与「验证」同口径，
    否则快筛说「有戏」、点开浏览器一片红色告警。
    """
    from core import checker
    try:
        ok, _latency, cert, _detail = checker._test_connect_tunnel(
            node, "www.google.com", 443, timeout=timeout)
        return bool(ok) and cert != checker.CERT_BAD
    except Exception:
        return False


def scan(nodes: List[Dict], budget_s: float = BUDGET_S,
         limit: int = SAMPLE_LIMIT, concurrency: int = CONCURRENCY,
         probe: Optional[Callable[[Dict], bool]] = None,
         timeout: float = PROBE_TIMEOUT) -> Dict:
    """跑一次快筛，返回可直接展示的结构化结论。

    `probe` 可注入（测试/离线演示），默认实现就是真的开隧道。
    """
    probe = probe or (lambda n: _default_probe(n, timeout=timeout))
    probe_able = sum(1 for n in (nodes or [])
                     if str(n.get("protocol") or "").lower() in QUICK_PROTOCOLS)
    picked = sample(nodes, limit=limit)
    # 「抽样」与「全量」是在说事实：抽到的就是这个池子里所有能直连探测的节点时，
    # 再说「抽样」会让人以为还有没测的。
    sampled_all = bool(picked) and len(picked) >= probe_able
    started = time.time()
    result: Dict = {
        "verdict": VERDICT_EMPTY,
        "label": _VERDICT_LABEL[VERDICT_EMPTY],
        "sampled": len(picked),
        "probed": 0,
        "alive": 0,
        "https_ok": 0,
        "encrypted_skipped": encrypted_count(nodes),
        "pool_total": len(nodes or []),
        "elapsed_s": 0.0,
        "budget_s": float(budget_s),
        "partial": False,
        "sampled_all": sampled_all,
        "advice": "",
    }
    if not picked:
        result["advice"] = advice_for(VERDICT_EMPTY, result)
        result["elapsed_s"] = round(time.time() - started, 2)
        return result

    probed = alive = https_ok = 0
    partial = False
    pool = ThreadPoolExecutor(max_workers=max(1, int(concurrency)))
    try:
        futures = [pool.submit(probe, node) for node in picked]
        deadline = started + max(1.0, float(budget_s))
        for fut in futures:
            left = deadline - time.time()
            if left <= 0:
                partial = True
                break
            try:
                ok = bool(fut.result(timeout=left))
            except Exception:          # 超时/异常都算"这条没通过"
                partial = True
                ok = False
            probed += 1
            if ok:
                alive += 1
                https_ok += 1
    finally:
        # 别在退出时挂住：没跑完的直接放弃，它们自己有 socket 超时
        pool.shutdown(wait=False, cancel_futures=True)

    if https_ok:
        verdict = VERDICT_OK
    elif alive:
        verdict = VERDICT_HTTP_ONLY
    elif probed:
        verdict = VERDICT_NONE
    else:
        verdict = VERDICT_EMPTY

    result.update({
        "verdict": verdict,
        "label": _VERDICT_LABEL[verdict],
        "probed": probed,
        "alive": alive,
        "https_ok": https_ok,
        "partial": partial,
        "elapsed_s": round(time.time() - started, 2),
    })
    result["advice"] = advice_for(verdict, result)
    return result


# ------------------------------------------------------------------ 结论文案
def advice_for(verdict: str, info: Optional[Dict] = None) -> str:
    """一句可执行的话。四端共用，禁止各写一套措辞。"""
    info = info or {}
    probed = info.get("probed", 0)
    https_ok = info.get("https_ok", 0)
    skipped = info.get("encrypted_skipped", 0)
    partial = "（预算到点，样本未跑完）" if info.get("partial") else ""
    scope = "全量" if info.get("sampled_all") else "抽样"
    if verdict == VERDICT_OK:
        return (f"{scope} {probed} 个有 {https_ok} 个能开 HTTPS{partial}；"
                f"可以继续全量验证，或直接用已通过的节点")
    if verdict == VERDICT_HTTP_ONLY:
        return (f"{scope} {probed} 个只通明文 HTTP、开不了 HTTPS{partial}；"
                f"这批节点打不开 Google，建议导入自己的订阅")
    if verdict == VERDICT_NONE:
        tail = f"，另有 {skipped} 个加密节点未快筛" if skipped else ""
        return (f"{scope} {probed} 个全部连不上{tail}{partial}；"
                f"今天免费池没戏，别再等全量验证，导入订阅更快")
    if verdict == VERDICT_EMPTY:
        if skipped:
            return (f"没有可直接探测的节点（{skipped} 个加密节点需内核逐条验证）；"
                    f"先在「节点」页对加密节点验证，或导入订阅")
        return "池子里没有节点：先抓取，或导入自己的订阅"
    return "快筛没有得出结论，先抓取或导入自己的订阅"


def summary_text(result: Dict) -> str:
    """一行摘要，进度条/命令行/网页共用。"""
    word = "全量" if result.get("sampled_all") else "抽样"
    return (f"{result.get('label', '')} · {word} {result.get('probed', 0)}"
            f" · 可用 {result.get('https_ok', 0)}"
            f" · {result.get('elapsed_s', 0)}s")
