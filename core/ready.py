# -*- coding: utf-8 -*-
"""够用即停（satisficing）：按目标站点找到「能用的」节点，达标就停。

用户的真实需求是「我要访问某个网站」，不是「把几万个代理全测一遍」。
所以这里的口径是：

1. **复用优先**：池子里已有达标节点 → 直接返回，零探测；
2. **达标即停**：探测过程中一旦达标数量满足需要，立即停止，不跑完整轮次；
3. **维持**：拿到节点后由调用方周期复测，失效时换下一个（见 core/keepalive.py）。

与 Android 端 `net/ReadyCriteria.kt` + `net/ReadyFinder.kt` 同口径，
保证多端对「什么叫够用」的理解一致（docs/05 §10）。
"""
from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

from . import checker, store

# 同时探测的节点上限。桌面端没有内核 fleet 那么个硬边界，真正的约束是
# 线程与套接字数量：64 路各有一次 TLS 握手，已经足够把一条家宽打满；
# 再高只是排队，不会更快。上下限与安卓 PrefRange.CONCURRENCY 同数，两端同一个口径。
MAX_PROBE_WORKERS = 64

# 目标站点 → 真实探测用的主机名（走 CONNECT 隧道，判定「能不能到这个站」）
SITES: Dict[str, str] = {
    "google": "www.google.com",
    "github": "github.com",
    "facebook": "www.facebook.com",
}
CUSTOM_SITE = "custom"

DEFAULT_SITE = "google"

# 默认门槛：为「能正常访问 Google」预设，用户不需要填任何参数。
# 延迟上限 1500ms，网页首屏可接受；超过即视为不可用。
DEFAULT_MAX_LATENCY_MS = 1500
# 速度下限 200 KB/s，打开 Google 搜索结果与图片的最低流畅线。
# 之所以默认不为 0：连通但极慢的节点在实际使用中等于不可用，
# 让它通过只会让用户以为「软件不行」，不如直接判为不达标并继续找。
# 实测自备订阅节点普遍在 1000~6800 KB/s，200 KB/s 不会误杀正常节点。
DEFAULT_MIN_KBPS = 200.0
# 需要几个达标节点：默认 2 个，留一个冗余，失效时可直接切换不必重新搜寻。
DEFAULT_NEED = 2
# 起步样本：一键找可用先测这么多条，达标即停；找不到就翻倍扩样，直到候选全量。
FIRST_SAMPLE = 480
# 扩样倍率：窗口不够就翻倍，避免一轮加几十条地磨。
SAMPLE_GROWTH = 2


@dataclass
class ReadyBar:
    """够用标准：达到即视为可用。url 非空时表示用户自定义目标网址。"""

    site: str = DEFAULT_SITE
    max_latency_ms: int = DEFAULT_MAX_LATENCY_MS
    min_kbps: float = DEFAULT_MIN_KBPS
    need: int = DEFAULT_NEED
    url: str = ""

    @property
    def target_key(self) -> str:
        host = _site_host(self)
        return f"custom:{host}" if self.site == CUSTOM_SITE or self.url else self.site

    def normalized(self) -> "ReadyBar":
        site = self.site if (self.site in SITES or self.site == CUSTOM_SITE) else DEFAULT_SITE
        return ReadyBar(
            site=site,
            max_latency_ms=max(100, min(int(self.max_latency_ms), 30000)),
            # 速度下限不允许被「归一化」成 0：0 会被误当成「不限」而放行慢节点
            min_kbps=max(1.0, float(self.min_kbps)),
            need=max(1, min(int(self.need), 20)),
            url=self.url.strip(),
        )

    def describe(self) -> str:
        target = self.url if (self.site == CUSTOM_SITE or self.url) else self.site
        parts = [f"目标 {target}",
                 f"延迟 ≤ {self.max_latency_ms}ms",
                 f"速度 ≥ {self.min_kbps:g} KB/s",
                 f"需要 {self.need} 个"]
        return " · ".join(parts)


def _site_host(bar: ReadyBar) -> str:
    if bar.url:
        from urllib.parse import urlparse
        parsed = urlparse(bar.url if "://" in bar.url else "https://" + bar.url)
        if parsed.hostname:
            return parsed.hostname.lower()
    return SITES.get(bar.site, SITES[DEFAULT_SITE])


def ready_score(p: Dict) -> float:
    """就绪评分：稳定性 > 延迟 > 吞吐 > 隐私（与 Android readyScore 同权重）。"""
    work = int(p.get("work_count") or 0)
    fail = int(p.get("fail_streak") or 0)
    total = work + fail
    rate = (work / total) if total else 0.0
    confidence = min(total, 10) / 10.0
    stability = rate * confidence + 0.5 * (1 - confidence)
    lat = int(p.get("latency_ms") or 0)
    lat_score = max(0.0, min(1.0, (2000.0 - lat) / 2000.0)) if lat > 0 else 0.0
    kbps = float(p.get("speed_kbps") or 0.0)
    import math

    sp = max(0.0, min(1.0, math.log2(max(kbps, 1.0)) / 12.0))
    privacy = 0.6 if (p.get("anonymity") or "").lower() in ("elite", "high") else 0.0
    if (p.get("protocol") or "").lower() in ("vmess", "vless", "trojan", "shadowsocks", "ss"):
        privacy += 0.4
    return stability * 0.55 + lat_score * 0.25 + sp * 0.15 + privacy * 0.05


def meets_bar(p: Dict, bar: ReadyBar) -> bool:
    """是否达到够用标准：必须真实可达目标站点 + 延迟/速度达标。"""
    if not p.get("alive"):
        return False
    if not p.get("https_ok"):
        return False
    if (p.get("site_ok") or "") != bar.target_key:
        return False
    lat = int(p.get("latency_ms") or 0)
    if lat <= 0 or lat > bar.max_latency_ms:
        return False
    if bar.min_kbps > 0 and float(p.get("speed_kbps") or 0.0) < bar.min_kbps:
        return False
    return True


def ready_from_pool(proxies: List[Dict], bar: ReadyBar,
                    exclude_ip: str = "") -> List[Dict]:
    """池中已达标节点（零探测）。"""
    out = [p for p in proxies
           if meets_bar(p, bar) and (not exclude_ip or p.get("ip") != exclude_ip)]
    out.sort(key=ready_score, reverse=True)
    return out


_ENCRYPTED = ("ss", "vmess", "vless", "trojan", "shadowsocks")


def _probe_one(p: Dict, bar: ReadyBar, timeout: int, measure_speed: bool = True) -> Dict:
    """真实探测一个节点：可达性 + 延迟 + 真实吞吐，三项都要有真值。

    分协议处理：
    - 明文代理（http/https/socks）：CONNECT 隧道握手 → 判定可达并量延迟；
    - 加密节点（ss/vmess/vless/trojan）：必须走真实加密隧道完成 TLS 握手，
      不能用裸 TCP 直连去试探，那样只会连上端口却完全没验证隧道，
      这正是「免费池里明明端口通却一个都用不了」的原因之一。
    可达之后再实测吞吐：速度不达标的节点对用户没有价值，不能算「可用」。

    measure_speed=False 时只判可达与延迟，供批量初筛阶段使用。
    """
    host = _site_host(bar)
    proto = (p.get("protocol") or "http").lower()
    try:
        if proto in _ENCRYPTED:
            ok, latency = _probe_encrypted(p, host, timeout)
        else:
            ok, latency = checker._test_connect_tunnel(p, host, 443, timeout=timeout)
    except Exception as exc:
        # 不静默吞异常：把原因落到节点上，UI 才能说清「为什么这个节点不行」。
        # 静默 except 会让 NameError / ImportError 这类自身 bug 伪装成「节点不可用」，
        # 导致整个池子被误判为空。
        p["fail_reason"] = f"{type(exc).__name__}: {exc}"
        ok, latency = False, 0
    if not ok:
        p["alive"] = False
        p["https_ok"] = False
        p["site_ok"] = ""
        p["speed_kbps"] = 0.0
        store.update_proxy_status(p, False, 0, 0.0)
        p["fail_streak"] = int(p.get("fail_streak") or 0) + 1
        return p

    # 可达 → 实测吞吐。速度是硬门槛，必须拿真值而不是沿用历史值。
    speed = 0.0
    if measure_speed:
        speed = _measure_speed(p, timeout)
    p["alive"] = True
    p["https_ok"] = True
    p["site_ok"] = bar.target_key
    p["speed_kbps"] = speed
    p.pop("fail_reason", None)
    store.update_proxy_status(p, True, int(latency), speed)
    p["fail_streak"] = 0
    p["work_count"] = int(p.get("work_count") or 0) + 1
    return p


def _probe_encrypted(p: Dict, host: str, timeout: int):
    """经加密隧道与目标站点完成 TLS 握手，返回 (ok, latency_ms)。"""
    from core.protocols import connect_proxy, tls_over_stream
    t0 = time.time()
    stream = None
    try:
        stream = connect_proxy(p, host, 443, timeout=timeout)
        tls = tls_over_stream(stream, host, timeout=timeout)
        tls.sendall(f"HEAD / HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n"
                    .encode("latin-1"))
        tls.settimeout(timeout)
        data = b""
        try:
            while len(data) < 512:
                chunk = tls.recv(4096)
                if not chunk:
                    break
                data += chunk
                if b"\r\n" in data:
                    break
        except Exception:
            pass
        if not data.startswith(b"HTTP/"):
            return False, 0
        return True, int((time.time() - t0) * 1000)
    finally:
        if stream is not None:
            try:
                stream.close()
            except Exception:
                pass


def _measure_speed(p: Dict, timeout: int) -> float:
    """实测吞吐（KB/s）。加密与明文共用一份实现：真下载数据，多源轮换。

    以前明文代理走的是 204 探针页（响应体为空），永远得 0，
    于是「达标」里带速度门槛的判定对明文代理形同虚设。
    """
    from core import speedtest
    try:
        return speedtest.measure(p, timeout=max(timeout, 8.0))
    except Exception:
        return 0.0


def _verify_reuse(items: List[Dict], bar: ReadyBar, workers: int = 16,
                  timeout: int = 5) -> List[Dict]:
    """复用前先真测：记录里的 https_ok 可能是几小时前的结论。

    「导入订阅后仍打不开 Google」的根因之一就是这里，池子里标着可用的节点
    早就死了，界面却直接把它锁定为当前出口。所以复用不是"信记录"，是"再测一次"。
    """
    if not items:
        return []
    batch = max(1, min(int(workers or 1), MAX_PROBE_WORKERS))
    passed: List[Dict] = []

    def one(p: Dict) -> Optional[Dict]:
        keep_kbps = float(p.get("speed_kbps") or 0.0)
        try:
            # 复用只复测"能不能连上"，不做下载测速：几十个节点各下 5MB 会把
            # 快速开始拖成几分钟，而吞吐上次已经量过，保留它即可。
            _probe_one(p, bar, max(2, min(int(timeout), 8)), False)
        except Exception:
            p["https_ok"] = False
        if float(p.get("speed_kbps") or 0.0) <= 0 and keep_kbps > 0:
            p["speed_kbps"] = keep_kbps
        return p if meets_bar(p, bar) else None

    with ThreadPoolExecutor(max_workers=batch) as ex:
        for r in ex.map(one, items):
            if r is not None:
                passed.append(r)
    passed.sort(key=ready_score, reverse=True)
    return passed


def find_ready(bar_in: ReadyBar,
               proxies: Optional[List[Dict]] = None,
               workers: int = 16,
               timeout: int = 5,
               max_probe: int = FIRST_SAMPLE,
               escalate: bool = True,
               speed_workers: int = 2,
               on_progress: Optional[Callable[[str, int, int], None]] = None,
               cancel_event: Optional[threading.Event] = None,
               verify_reuse: bool = True) -> Dict:
    """一键找可用：复用优先，达标即停。

    返回 dict：ready / probed / reused / stopped_early / message / bar
    """
    bar = bar_in.normalized()
    from_store = proxies is None
    pool = store.load_proxies() if from_store else proxies

    # 1) 复用：已有达标节点先用，但先真测一遍，不信任旧结论
    reused = ready_from_pool(pool, bar)
    head = reused[:max(bar.need, 4)]
    fresh = _verify_reuse(head, bar, workers, timeout) if verify_reuse else list(head)
    if len(fresh) >= bar.need:
        picked = fresh[:bar.need]
        msg = (f"池中 {len(reused)} 个可用节点，实测 {len(fresh)} 个仍可用"
               f"（{bar.describe()}），直接复用")
        if on_progress:
            on_progress(msg, 100, len(picked))
        return {"ready": picked, "probed": len(head), "reused": len(picked),
                "stopped_early": True, "message": msg, "bar": bar}

    # 2) 探测：优先「更可能可用」的候选（刚测过的失效节点不再重复浪费）
    tested = {(p.get("ip"), p.get("port")) for p in head}
    candidates = [p for p in pool if not meets_bar(p, bar)
                  and (p.get("ip"), p.get("port")) not in tested]
    candidates.sort(key=lambda p: (
        0 if p.get("tier") == "own" else 1,
        0 if p.get("alive") else 1,
        int(p.get("latency_ms") or 99999),
    ))
    # 不截断：候选全量留在手里，覆盖范围由「起步样本 → 扩样 → 全量」推进。
    # 截断到 480 会让用户把「本次总量」调到 3000 却只测 480，
    # 然后被告知「没有可用节点」，这是错误结论。

    if not candidates:
        msg = ("没有可探测的候选节点，请先抓取或导入节点"
               if not reused else
               f"池中 {len(reused)} 个节点标着可用，但实测只有 {len(fresh)} 个"
               f"仍可用（需要 {bar.need} 个），且已无更多候选；"
               "建议重新抓取或导入自己的订阅")
        return {"ready": list(fresh), "probed": len(head), "reused": len(fresh),
                "stopped_early": False, "message": msg, "bar": bar}

    ready: List[Dict] = list(fresh)
    probed = 0
    total = len(candidates)
    stopped = False

    def _cancelled() -> bool:
        return cancel_event is not None and cancel_event.is_set()

    # 起步样本：先测这么多条，够用就停；不够就翻倍扩样，直到候选全量。
    batch = max(1, min(workers, MAX_PROBE_WORKERS))
    # 测速并发上限：吞吐是「抢占式」指标，多路同时下载会互相拉低，
    # 让本可达标的节点被误判为速度不达标。实测 6 路并发会把 5MB/s 的节点
    # 压到不足 200KB/s，所以测速阶段必须限流。
    speed_workers = max(1, min(speed_workers, 4))

    window = min(max(1, int(max_probe or FIRST_SAMPLE)), total)
    rounds = 1
    cursor = 0
    while cursor < total:
        if _cancelled():
            break
        if cursor >= window:
            if not escalate or window >= total:
                break
            window = min(total, max(window * SAMPLE_GROWTH, cursor + batch))
            rounds += 1
            if on_progress:
                on_progress(
                    f"起步 {max_probe} 条没找到够用的，扩样到 {window} 条（候选 {total}）",
                    int(cursor * 100 / max(total, 1)), len(ready))
            continue
        chunk = candidates[cursor:min(window, cursor + batch)]
        cursor += len(chunk)

        # 阶段一：并发判可达 + 量延迟（不测速，避免带宽互抢）
        with ThreadPoolExecutor(max_workers=batch) as ex:
            list(ex.map(lambda q: _probe_one(q, bar, timeout, False), chunk))
        probed += len(chunk)

        # 阶段二：只对「延迟已达标」的候选测速，串行限流
        need_speed = [q for q in chunk
                      if q.get("alive") and int(q.get("latency_ms") or 0) <= bar.max_latency_ms]
        if need_speed:
            with ThreadPoolExecutor(max_workers=speed_workers) as ex:
                speeds = list(ex.map(lambda q: _measure_speed(q, timeout), need_speed))
            for q, sp in zip(need_speed, speeds):
                q["speed_kbps"] = float(sp or 0.0)
                try:
                    store.update_proxy_status(
                        q, True, int(q.get("latency_ms") or 0), q["speed_kbps"])
                except Exception:
                    pass

        for p in chunk:
            # 去重按「地址+端口+协议」而不是只看地址：机场订阅常把同一入口域名的
            # 多个端口都作为独立节点（不同线路），只看地址会把它们误判为重复，
            # 结果明明有十几个达标节点却只留下一个。
            if not meets_bar(p, bar):
                continue
            key = (p.get("ip"), p.get("port"), (p.get("protocol") or "").lower())
            if all((x.get("ip"), x.get("port"), (x.get("protocol") or "").lower()) != key
                   for x in ready):
                ready.append(p)
        if on_progress:
            on_progress(
                f"探测中 {probed}/{window}（候选 {total}，第 {rounds} 轮）· "
                f"可用 {len(ready)}/{bar.need}（{bar.site}）",
                int(cursor * 100 / max(total, 1)), len(ready))
        if len(ready) >= bar.need:
            stopped = True
            break

    ready.sort(key=ready_score, reverse=True)
    if from_store:
        # 探测结果落盘，下次直接复用（TTL 内不必重测）
        try:
            store.save_proxies(pool)
        except Exception:
            pass
    picked = ready[:bar.need] if ready else []
    if picked and stopped:
        msg = (f"已找到 {len(picked)} 个可访问 {bar.site} 的节点"
               f"（探测 {probed} 条即够用，停止搜寻）")
    elif picked:
        msg = f"找到 {len(picked)} 个可用节点（不足 {bar.need} 个），已全部保留"
    else:
        covered = (f"候选 {total} 条已全部测完（{rounds} 轮）"
                   if probed >= total else
                   f"已测 {probed} 条（候选 {total} 条，共 {rounds} 轮）后停止")
        msg = (f"{covered}，仍无节点满足「{bar.describe()}」；"
               "可放宽延迟/速度门槛或更换目标站点")
    return {"ready": picked, "probed": probed, "reused": len(reused),
            "stopped_early": stopped, "message": msg, "bar": bar}


def verify_still_ready(p: Dict, bar_in: ReadyBar, timeout: int = 5) -> Tuple[bool, Dict]:
    """维持用：真实复测单个节点是否仍达标。"""
    bar = bar_in.normalized()
    _probe_one(p, bar, timeout)
    return meets_bar(p, bar), p
