# -*- coding: utf-8 -*-
"""节点列表的筛选条件，只有这一份实现。

网页的节点表、网页的「重测当前列表」、命令行与 MCP 的排查都要用同一套判据。
以前这套判据只写在 `console/plugins/insight.py` 里，`probe.py` 想按同样的
条件重测就够不着，于是「重测当前列表」只能退化成「全部重测」——按钮写着筛选，
测的却是全池。把谓词抽到这里，谁都能按同一把尺子取子集。
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List


def filter_items(items: Iterable[Dict[str, Any]], q: str = "", proto: str = "",
                 alive: str = "", https: str = "", country: str = "",
                 cert: str = "") -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    q = (q or "").lower()
    for p in items:
        if proto and p.get("protocol") != proto:
            continue
        if alive in ("1", "true") and not p.get("alive"):
            continue
        if alive in ("0", "false") and p.get("alive"):
            continue
        if https in ("1", "true") and not p.get("https_ok"):
            continue
        # 证书异常是独立一档：它能建隧道、也能收到字节，但浏览器会拦下来
        if cert == "bad" and p.get("cert") != "bad":
            continue
        if cert == "ok" and p.get("cert") != "ok":
            continue
        if country and (p.get("country") or "") != country:
            continue
        if q:
            hay = (f"{p.get('ip')}:{p.get('port')} {p.get('protocol')} "
                   f"{p.get('country')} {p.get('source')}").lower()
            if q not in hay:
                continue
        out.append(p)
    return out


def active(filters: Dict[str, Any]) -> bool:
    """这组条件是否真的收窄了范围（只有排序或全空不算筛选）。"""
    keys = ("q", "proto", "alive", "https", "country", "cert")
    return any(str((filters or {}).get(k) or "").strip() for k in keys)
