# -*- coding: utf-8 -*-
"""按 IP 归属地补全国家：订阅只给 ip:port 时，国家这一列不该是空白。

只做一件事：把 IP 换成 ISO 两位国家码。查不到就保持未知，绝不猜。
两段式：先问 Cloudflare 的 country.is（HTTPS、无 key、单 IP 单次），
不通再退 ip-api；并发有上限——免费接口都限速，打太快会被整段拒绝，
结果是一个都查不到，还不如慢一点查全。
"""
from __future__ import annotations

import json
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, List, Optional

TIMEOUT = 6.0
WORKERS = 6
# 一次最多查这么多个：3000 个 IP 全查既慢又必被限速，分批点几次更实在
MAX_PER_RUN = 400

_cache: Dict[str, str] = {}


def _get_json(url: str) -> Optional[dict]:
    req = urllib.request.Request(
        url, headers={"User-Agent": "Relay", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        return json.loads(resp.read(65536).decode("utf-8", "replace"))


def _from_country_is(data) -> str:
    return str((data or {}).get("country") or "")


def _from_ip_api(data) -> str:
    data = data or {}
    if data.get("status") != "success":
        return ""
    return str(data.get("countryCode") or "")


_SOURCES = (
    ("https://api.country.is/{ip}", _from_country_is),
    ("http://ip-api.com/json/{ip}?fields=status,countryCode", _from_ip_api),
)


def lookup(ip: str) -> str:
    """返回 ISO 两位国家码；查不到返回空串（调用方据此保持「未知」）。"""
    ip = (ip or "").strip()
    if not ip:
        return ""
    if ip in _cache:
        return _cache[ip]
    for tpl, pick in _SOURCES:
        try:
            code = str(pick(_get_json(tpl.format(ip=ip))) or "").strip().upper()
        except Exception:  # noqa: BLE001 - 单个源失败就换下一个
            code = ""
        if len(code) == 2 and code.isalpha():
            _cache[ip] = code
            return code
    return ""


def missing(proxies: List[Dict]) -> List[Dict]:
    """还没有国家的节点（已有国家的不动：订阅给的归属比反查更可信）。"""
    return [p for p in proxies if p.get("ip") and not (p.get("country") or "").strip()]


def fill(proxies: List[Dict], limit: int = MAX_PER_RUN, workers: int = WORKERS,
         progress=None) -> int:
    """给缺国家的节点补国家码，返回真正补上的个数。

    progress(done, total) 每查完一个回调一次，调用方据此报进度。
    """
    todo = missing(proxies)[: max(0, limit)]
    if not todo:
        return 0
    done = 0
    filled = 0

    def one(p: Dict) -> None:
        nonlocal done, filled
        code = lookup(p.get("ip", ""))
        if code:
            p["country"] = code
            filled += 1
        done += 1
        if progress:
            try:
                progress(done, len(todo))
            except Exception:  # noqa: BLE001 - 进度回调不该拖垮主流程
                pass

    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        list(ex.map(one, todo))
    return filled
