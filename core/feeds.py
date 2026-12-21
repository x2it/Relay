# -*- coding: utf-8 -*-
"""订阅源（Feeds）：把用户自备的订阅接进来，按来源管理、可刷新、优先级更高。

设计约束（与产品定位一致）：
- **不售卖、不代购**订阅；只做"订阅的接入与调度"。用户手里已有的 Clash / V2Ray /
  sing-box / Surge / Quantumult X 订阅，直接填 URL 或粘贴内容即可。
- 订阅 URL 里通常带 token，属于凭据：本地保存，展示时脱敏，不写进日志与接口回显。
- 节点带 `tier`：`own`（自备订阅）优先于 `free`（公开源）被选路；
  历史数据里的 `paid` 按 `own` 处理（迁移层会改写），对外不再使用该措辞，
  这样"免费的不够用时自动落到自己的节点上"。
- 抓取失败、格式不认识、返回空，都必须如实报错，不造成功。
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import threading
import urllib.request
from typing import Any, Dict, List, Optional

from config import DATA_DIR
from core import importer as core_importer

FEEDS_FILE = os.path.join(DATA_DIR, "feeds.json")

# 选路优先级只有两档：自备订阅（own）> 公开源（free）。
# 历史数据里的 "paid" 是同一语义的旧写法，读取时统一归一化。
TIER_OWN = "own"
TIER_FREE = "free"
_LEGACY_TIER = {"paid": TIER_OWN, "sub": TIER_OWN, "own": TIER_OWN, "free": TIER_FREE}


def normalize_tier(value: Any) -> str:
    return _LEGACY_TIER.get(str(value or "").strip().lower(), TIER_FREE)
UA = ("ClashForWindows/0.20.39 "
      "Relay/3.0 (+https://github.com/x2it/Relay)")
TIMEOUT = 20

_lock = threading.RLock()


# ------------------------------------------------------------------ 持久化
def _now() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def load() -> List[Dict[str, Any]]:
    try:
        with open(FEEDS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return [x for x in data if isinstance(x, dict) and x.get("url")]
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return []


def save(feeds: List[Dict[str, Any]]) -> None:
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = FEEDS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(feeds, f, ensure_ascii=False, indent=2)
    os.replace(tmp, FEEDS_FILE)


def feed_id(url: str) -> str:
    return hashlib.sha1(url.strip().encode("utf-8")).hexdigest()[:10]


def mask_url(url: str) -> str:
    """展示用：只留协议、主机与末 4 位，token 一律隐去。"""
    try:
        from urllib.parse import urlsplit
        u = urlsplit(url)
        host = u.hostname or ""
        port = f":{u.port}" if u.port else ""
        tail = (u.path or "").rstrip("/").split("/")[-1]
        tail = tail[-4:] if len(tail) > 4 else ""
        return f"{u.scheme}://{host}{port}/…{('/' + tail) if tail else ''}"
    except Exception:
        return "…"


# ------------------------------------------------------------------ 抓取
def fetch(url: str, timeout: int = TIMEOUT) -> str:
    """按订阅客户端的方式取回文本；不跟随异常跳转之外的魔法，失败即抛错。"""
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept": "*/*",
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        userinfo = resp.headers.get("subscription-userinfo") or ""
        charset = resp.headers.get_content_charset() or "utf-8"
    if userinfo:
        fetch.last_userinfo = userinfo  # noqa: B010 - 简单旁路，供 meta 读取
    return raw.decode(charset, "ignore")


def parse_userinfo(text: str) -> Dict[str, Any]:
    """解析 subscription-userinfo: upload=..; download=..; total=..; expire=.."""
    out: Dict[str, Any] = {}
    for part in (text or "").split(";"):
        k, _, v = part.strip().partition("=")
        if not k or not v:
            continue
        try:
            out[k.strip()] = int(float(v))
        except ValueError:
            continue
    if "expire" in out and out["expire"] > 0:
        out["expire_at"] = datetime.datetime.fromtimestamp(
            out["expire"]).strftime("%Y-%m-%d")
    used = int(out.get("upload", 0)) + int(out.get("download", 0))
    if out.get("total"):
        out["used"] = used
        out["percent"] = round(used * 100.0 / out["total"], 1)
    return out


# ------------------------------------------------------------------ 增删改
def add(url: str, name: str = "", tier: str = TIER_OWN) -> Dict[str, Any]:
    url = (url or "").strip()
    if not url.startswith(("http://", "https://")):
        raise ValueError("订阅地址需以 http:// 或 https:// 开头")
    with _lock:
        feeds = load()
        fid = feed_id(url)
        for f in feeds:
            if f.get("id") == fid:
                f["name"] = name or f.get("name") or mask_url(url)
                f["tier"] = normalize_tier(tier or f.get("tier", TIER_OWN))
                save(feeds)
                return f
        feed = {
            "id": fid, "url": url,
            "name": name or mask_url(url),
            "tier": normalize_tier(tier or TIER_OWN),
            "enabled": True,
            "created_at": _now(),
            "updated_at": "",
            "count": 0, "format": "", "error": "",
            "userinfo": {},
        }
        feeds.append(feed)
        save(feeds)
        return feed


def remove(fid: str) -> bool:
    with _lock:
        feeds = load()
        keep = [f for f in feeds if f.get("id") != fid]
        if len(keep) == len(feeds):
            return False
        save(keep)
        return True


def set_enabled(fid: str, enabled: bool) -> bool:
    with _lock:
        feeds = load()
        for f in feeds:
            if f.get("id") == fid:
                f["enabled"] = bool(enabled)
                save(feeds)
                return True
        return False


# ------------------------------------------------------------------ 刷新
def refresh_one(feed: Dict[str, Any], pool) -> Dict[str, Any]:
    """抓取单个订阅并把节点并入池；返回更新后的 feed（含 error 字段的实情）。"""
    fetch.last_userinfo = ""
    try:
        text = fetch(feed["url"])
        userinfo = parse_userinfo(getattr(fetch, "last_userinfo", "") or "")
        res = core_importer.parse(text, source=f"sub:{feed['name']}")
        if not res.count:
            raise ValueError(res.notes[0] if res.notes else "订阅内容里没有可识别节点")
        nodes = []
        for p in res.proxies:
            q = dict(p)
            q["source"] = f"sub:{feed['name']}"
            q["tier"] = normalize_tier(feed.get("tier", TIER_OWN))
            q["feed_id"] = feed["id"]
            nodes.append(q)
        for p in nodes:                      # 同步更新已在池中的同款节点
            p["tier"] = normalize_tier(feed.get("tier", TIER_OWN))
        added, dup = pool.add(nodes)
        feed.update({
            "updated_at": _now(), "count": res.count, "format": res.format,
            "error": "", "userinfo": userinfo,
            "added_last": added, "dup_last": dup,
        })
    except Exception as exc:                 # 如实记录，不伪造成功
        feed.update({"updated_at": _now(), "error": f"{type(exc).__name__}: {exc}",
                     "added_last": 0, "dup_last": 0})
    with _lock:
        feeds = load()
        for i, f in enumerate(feeds):
            if f.get("id") == feed.get("id"):
                feeds[i] = {**f, **feed}
                break
        else:
            feeds.append(feed)
        save(feeds)
    return feed


def refresh_all(pool, only_enabled: bool = True) -> List[Dict[str, Any]]:
    out = []
    for f in load():
        if only_enabled and not f.get("enabled", True):
            continue
        out.append(refresh_one(f, pool))
    return out


def summary(feeds: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    feeds = load() if feeds is None else feeds
    own = [f for f in feeds if normalize_tier(f.get("tier")) == TIER_OWN]
    return {
        "total": len(feeds),
        "own": len(own),
        "ok": len([f for f in feeds if f.get("count") and not f.get("error")]),
        "failed": len([f for f in feeds if f.get("error")]),
        "nodes": sum(int(f.get("count") or 0) for f in feeds),
        "feeds": [
            {**{k: v for k, v in f.items() if k != "url"},
             "url": mask_url(f.get("url", ""))}
            for f in feeds
        ],
    }


def public_feed(feed: Dict[str, Any]) -> Dict[str, Any]:
    return {**{k: v for k, v in feed.items() if k != "url"},
            "url": mask_url(feed.get("url", ""))}
