# -*- coding: utf-8 -*-
"""subserve：把本机节点池当作订阅对外供应。

和「导入别人的订阅」是同一件事的两端：Relay 能读订阅，也能当订阅源。
`/sub` 早就能按 Clash / Surge / v2rayN 等格式吐节点，缺的是「对外」这件事的
三样东西，一把与控制台口令分开的钥匙、一份能看的用量、一个能就地轮换的入口。
口令是给自己用的，给出去的钥匙泄露了只需要换钥匙，不必改口令。

设计上刻意做小：
- 钥匙存在 settings.json 的 `sub_key`，与 `auth_token` 互不复用；
- 用量只在内存里累计并定期落盘，订阅请求属于低频动作，不做数据库；
- 没有任何「套餐」「额度」概念，这不是计费系统，只是一个共享入口的开关。
"""
from __future__ import annotations

import json
import os
import secrets
import threading
import time

from core import fileio
from config import DATA_DIR
from core import store

STATS_FILE = os.path.join(DATA_DIR, "subserve.json")
_KEY_LEN = 24
_lock = threading.RLock()


def _load_stats() -> dict:
    try:
        with open(STATS_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _save_stats(d: dict) -> None:
    try:
        fileio.atomic_write_json(STATS_FILE, d)
    except OSError:
        pass


def new_key() -> str:
    return secrets.token_urlsafe(_KEY_LEN)[:_KEY_LEN]


def get_key() -> str:
    """当前对外钥匙；没有就生成一把（第一次打开开关时才有意义）。"""
    with _lock:
        s = store.load_settings()
        key = str(s.get("sub_key") or "")
        if key:
            return key
        key = new_key()
        s["sub_key"] = key
        store.save_settings(s)
        return key


def get_key_or_empty() -> str:
    """只读：没设过就返回空，不生成。用于判断「对外供应」是否已经开启过。"""
    return str(store.load_settings().get("sub_key") or "")


def rotate() -> str:
    """换钥匙：旧链接立刻失效，口令不受影响。"""
    with _lock:
        s = store.load_settings()
        s["sub_key"] = new_key()
        store.save_settings(s)
        st = _load_stats()
        st["rotated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        _save_stats(st)
        return s["sub_key"]


def enabled() -> bool:
    return bool(store.load_settings().get("sub_share", True))


def set_enabled(on: bool) -> bool:
    """开关对外供应；打开时顺手备好钥匙，不留「开着但没钥匙」的半成品状态。"""
    with _lock:
        s = store.load_settings()
        s["sub_share"] = bool(on)
        store.save_settings(s)
        return bool(on)


def check(token: str) -> bool:
    """对外钥匙校验。开关关掉时一律不放行。"""
    if not token or not enabled():
        return False
    key = str(store.load_settings().get("sub_key") or "")
    return bool(key) and secrets.compare_digest(token, key)


def client_label(user_agent: str) -> str:
    """把 UA 归一化成「哪个客户端」的短标签。

    目的：把订阅转发给别人用时，要能看出「现在有谁在取」——光看总量和
    最近一次 UA 没用（最后一次可能是你自己刷新了一下）。

    归一化只取产品名与主版本，不留完整 UA：
    完整 UA 里带操作系统版本、构建号，既冗余又会随客户端升级漂移，
    让同一类客户端在统计里裂成好几行。
    """
    ua = (user_agent or "").strip()
    if not ua:
        return "未知客户端"
    low = ua.lower()
    # 常见客户端的关键词 → 稳定标签
    table = (
        ("clash-verge", "Clash Verge"),
        ("clash-meta", "Clash Meta"),
        ("mihomo", "Mihomo"),
        ("clash", "Clash"),
        ("shadowrocket", "Shadowrocket"),
        ("surge", "Surge"),
        ("quantumult", "Quantumult X"),
        ("sing-box", "sing-box"),
        ("v2ray", "v2rayN"),
        ("nekoray", "NekoRay"),
        ("hiddify", "Hiddify"),
        ("loon", "Loon"),
        ("stash", "Stash"),
        ("sub-store", "Sub-Store"),
        ("curl", "curl"),
        ("wget", "wget"),
        ("python", "Python 脚本"),
        ("node", "Node 脚本"),
        ("go-http", "Go 客户端"),
        ("okhttp", "OkHttp"),
    )
    for key, label in table:
        if key in low:
            return label
    if "mozilla" in low:
        return "浏览器"
    return ua.split()[0][:24] if ua.split() else "未知客户端"


def record(user_agent: str, target: str) -> dict:
    """记一次取用。

    三个维度：
      · 总量 hits      —— 一共被取过几次
      · by_target      —— 按订阅格式分（Clash/Surge/…）
      · by_client      —— 按客户端分（谁在用）

    只留客户端标签与时间，不留 IP：IP 属于个人信息，而「哪个客户端在用」
    才是转发订阅时真正要看的。
    """
    with _lock:
        st = _load_stats()
        st["hits"] = int(st.get("hits") or 0) + 1
        st["last_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        st["last_client"] = (user_agent or "")[:120]
        by = st.get("by_target")
        by = by if isinstance(by, dict) else {}
        by[target or "clash"] = int(by.get(target or "clash") or 0) + 1
        st["by_target"] = by

        label = client_label(user_agent)
        clients = st.get("by_client")
        clients = clients if isinstance(clients, dict) else {}
        row = clients.get(label)
        row = row if isinstance(row, dict) else {"hits": 0, "last_at": ""}
        row["hits"] = int(row.get("hits") or 0) + 1
        row["last_at"] = st["last_at"]
        clients[label] = row
        # 只留取用最多的若干个，避免统计文件无限膨胀
        if len(clients) > 20:
            clients = dict(sorted(clients.items(),
                                  key=lambda kv: -int(kv[1].get("hits") or 0))[:20])
        st["by_client"] = clients

        _save_stats(st)
        return st


def stats() -> dict:
    st = _load_stats()
    clients = st.get("by_client")
    clients = clients if isinstance(clients, dict) else {}
    return {
        "hits": int(st.get("hits") or 0),
        "last_at": st.get("last_at") or "",
        "last_client": st.get("last_client") or "",
        "rotated_at": st.get("rotated_at") or "",
        "by_target": st.get("by_target") or {},
        "by_client": clients,
    }
