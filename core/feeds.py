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
import re
import threading
import urllib.request
from typing import Tuple, Any, Dict, List, Optional

from core import fileio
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
    fileio.atomic_write_json(FEEDS_FILE, feeds)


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
def candidate_urls(url: str) -> List[str]:
    """同一份订阅的等价地址：换协议、去显式端口、补默认端口。

    很多订阅端只在其中一个入口上活着（例如面板监听 80 而用户抄到的是 `https://host:1000`），
    客户端该做的是按候选逐个试，而不是把"地址无效"丢给用户。
    """
    from urllib.parse import urlsplit

    raw = (url or "").strip()
    u = urlsplit(raw)
    if u.scheme not in ("http", "https") or not u.hostname:
        return [raw]
    userinfo = ""
    if "@" in u.netloc:
        userinfo = u.netloc.rsplit("@", 1)[0] + "@"
    seen, out = set(), []

    def push(scheme: str, port: Optional[int]) -> None:
        netloc = f"{userinfo}{u.hostname}" + (f":{port}" if port else "")
        from urllib.parse import urlunsplit
        cand = urlunsplit((scheme, netloc, u.path, u.query, u.fragment))
        if cand not in seen:
            seen.add(cand)
            out.append(cand)

    push(u.scheme, u.port)                      # 原样
    for scheme in (u.scheme, "http" if u.scheme == "https" else "https"):
        push(scheme, None)                      # 去掉显式端口
        push(scheme, 443 if scheme == "https" else 80)
    return out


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


def fetch_any(url: str, timeout: int = TIMEOUT) -> tuple:
    """按候选地址依次尝试；返回 (正文, 实际生效的地址)。

    全部失败时抛出最后一次的异常，附带每个候选的失败原因，便于界面如实说明。
    """
    last: Optional[Exception] = None
    tried: List[str] = []
    for cand in candidate_urls(url):
        try:
            text = fetch(cand, timeout=timeout)
            if text and text.strip():
                return text, cand
            last = ValueError("响应为空")
        except Exception as exc:                 # HTTPError / URLError / 超时
            last = exc
        tried.append(f"{mask_url(cand)} → {type(last).__name__}: {last}")
    raise RuntimeError("订阅地址不可用（已尝试 %d 个候选）：%s" % (len(tried), "; ".join(tried)))



def parse_userinfo(text: str) -> Dict[str, Any]:
    """解析订阅服务端回的 `subscription-userinfo` 头。

    常见形态：`upload=123; download=456; total=102400; expire=1735660800`
    - `total=0` 表示不限量（多数面板的约定），不是"0 字节可用"；
    - `expire=0` 表示不过期；
    - 没有这个头的订阅（直接用公开链接的）就什么都不填，界面不显示这一行，
      绝不拿"已用 0 / 共 0"这种编出来的数字充数。
    """
    out: Dict[str, Any] = {}
    for part in (text or "").split(";"):
        k, _, v = part.strip().partition("=")
        if not k or not v:
            continue
        try:
            out[k.strip().lower()] = int(float(v))
        except ValueError:
            continue
    if not out:
        return out
    upload = int(out.get("upload", 0) or 0)
    download = int(out.get("download", 0) or 0)
    total = int(out.get("total", 0) or 0)
    expire = int(out.get("expire", 0) or 0)
    out["used"] = upload + download
    out["total"] = total
    out["expire"] = expire
    if total > 0:
        out["percent"] = round(out["used"] * 100.0 / total, 1)
        out["remaining"] = max(total - out["used"], 0)
    if expire > 0:
        out["expire_at"] = datetime.datetime.fromtimestamp(expire).strftime("%Y-%m-%d")
        out["remaining_days"] = (datetime.date.fromtimestamp(expire)
                                 - datetime.date.today()).days
    out["parsed_at"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    return out


# 订阅正文里的账号信息：到期与流量重置是两件事，头里通常只有到期。
_META_EXPIRE = re.compile(r"(?:套餐到期|到期时间|过期时间)\s*[:：]?\s*(\d{4}-\d{2}-\d{2})")
_META_RESET = re.compile(r"(?:流量重置|重置时间)\s*[:：]?\s*([^\n'\"};]{1,32})")
_META_RESET_LEFT = re.compile(r"距离下次重置剩余\s*[:：]?\s*(\d+)\s*天")


def parse_feed_meta(text: str) -> Dict[str, Any]:
    """从订阅正文提取到期与流量重置。

    为什么不在响应头里找：`subscription-userinfo` 只约定 upload / download / total / expire，
    没有「下次重置」这一项。机场的实际做法是把这两句写成注释，或做成伪装成节点的信息条目
    （`# 套餐到期：2027-06-16`、`# 流量重置：每月 1 日`、`name: '套餐到期：…'`）。
    这里只做提取，不做推断：正文没写就留空，界面不显示这一行。
    """
    out: Dict[str, Any] = {"expire_at": "", "reset": ""}
    if not (text or "").strip():
        return out
    m = _META_EXPIRE.search(text)
    if m:
        out["expire_at"] = m.group(1)
        try:
            out["expire"] = int(datetime.datetime.strptime(m.group(1), "%Y-%m-%d").timestamp())
        except ValueError:
            pass
    m = _META_RESET.search(text)
    tail = (m.group(1).strip().rstrip("，,。") if m else "")
    if tail and "剩" not in tail:
        out["reset"] = tail
    else:
        m2 = _META_RESET_LEFT.search(text)
        if m2:
            out["reset"] = f"{m2.group(1)} 天后重置"
    return out


def format_reset(text: str) -> str:
    """把「每月1日00:00」这类说法规整成一句人话；空串返回空串。"""
    t = (text or "").strip()
    if not t:
        return ""
    t = re.sub(r"\s+", " ", t)
    t = re.sub(r"^每月\s*", "每月 ", t)
    if "重置" not in t:
        t = t + " 重置"
    return t


def fmt_bytes(n: float) -> str:
    """字节转人读：按 1024 进位，单位写清是 GiB 而不是 GB（差 7%，不糊弄）。"""
    n = float(n or 0)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if n < 1024 or unit == "TiB":
            if unit == "B":
                return f"{int(n)} B"
            return f"{n:.1f} {unit}"
        n /= 1024.0
    return f"{n:.1f} TiB"


def userinfo_lines(u: Optional[Dict[str, Any]]) -> List[str]:
    """把 userinfo 变成给人看的短句（可能为空列表：没有数据就什么都不说）。

    顺序固定：先流量、后到期。流量有总量就说"已用 / 总量"，不限量就说"已用 · 不限量"，
    到期按剩余天数说"剩 N 天 / 今天到期 / 已过期 N 天"。
    """
    if not u:
        return []
    out: List[str] = []
    total = int(u.get("total") or 0)
    used = int(u.get("used") or 0)
    if total > 0:
        pct = u.get("percent")
        tail = f"{pct:g}%" if isinstance(pct, (int, float)) else ""
        out.append(f"{fmt_bytes(used)} / {fmt_bytes(total)}" + (f"（{tail}）" if tail else ""))
    elif used > 0:
        out.append(f"已用 {fmt_bytes(used)} · 不限量")
    days = u.get("remaining_days")
    if isinstance(days, int):
        # 说清是哪天到期：只写「剩 N 天」的话，续费、对账都无从下手
        day = u.get("expire_at")
        if not day:
            exp = int(u.get("expire") or 0)
            day = datetime.datetime.fromtimestamp(exp).strftime("%Y-%m-%d") if exp > 0 else ""
        pre = f"{day} 到期" if day else "到期"
        if days > 1:
            out.append(f"{pre}（剩 {days} 天）")
        elif days == 1:
            out.append(f"{pre}（明天）")
        elif days == 0:
            out.append(f"{pre}（今天）")
        else:
            out.append(f"{day or ''} 已过期 {(-days)} 天".strip())
    elif u.get("expire") == 0 and u.get("parsed_at"):
        out.append("不过期")
    return out


def userinfo_split(u: Optional[Dict[str, Any]]) -> Tuple[str, str]:
    """把用量与到期拆成两格：流量一列、到期一列。

    合成一句在表格里会挤到只剩省略号，被砍掉的恰好是日期；拆开后两列都放得下，
    到期还能按「已过期」单独标色。没有数据的两格都是空串，界面写「-」，不编数字。
    """
    lines = userinfo_lines(u)
    if not lines:
        return "", ""
    traffic, expiry = lines[0], " · ".join(lines[1:])
    # 「不过期」不是流量，属于到期那一格
    if traffic == "不过期":
        return "", traffic
    return traffic, expiry


def userinfo_line(u: Optional[Dict[str, Any]]) -> str:
    return " · ".join(userinfo_lines(u))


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
                f["url"] = url                     # 永远保留真实地址，刷新时才能用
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


def update(fid: str, *, name: Optional[str] = None,
           url: Optional[str] = None) -> Dict[str, Any]:
    """改一条已登记订阅的名称/地址。

    为什么要有它：登记之后订阅地址会变（机场换域名、token 重置），
    以前只能「移除再添加」，节点会按新来源重算，用户的启用状态和命名全丢。
    这里就地改：id 跟着新地址重算，且拒绝把两条订阅改成同一个地址。
    """
    with _lock:
        feeds = load()
        cur = next((f for f in feeds if f.get("id") == fid), None)
        if cur is None:
            raise KeyError(f"没有这条订阅：{fid}")
        new_url = (url or "").strip() or cur.get("url", "")
        if not new_url.startswith(("http://", "https://")):
            raise ValueError("订阅地址需以 http:// 或 https:// 开头")
        new_id = feed_id(new_url)
        if new_id != fid and any(f.get("id") == new_id for f in feeds):
            raise ValueError("这个地址已经登记过了，不要重复添加")
        changed_url = new_url != cur.get("url")
        cur["url"] = new_url
        cur["id"] = new_id
        if name is not None:
            cur["name"] = (name or "").strip() or mask_url(new_url)
        elif changed_url and cur.get("name") in ("", None, mask_url(fid)):
            cur["name"] = mask_url(new_url)
        if changed_url:
            # 换地址等于换了内容：旧的解析结果不再代表这条订阅
            cur["count"] = 0
            cur["format"] = ""
            cur["error"] = ""
            cur["updated_at"] = ""
            cur["userinfo"] = {}
        save(feeds)
        return cur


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
def _pull(url: str) -> tuple:
    """抓取 + 解析，按候选地址逐个试；返回 (解析结果, 生效地址, 正文账号信息)。"""
    errors: List[str] = []
    for cand in candidate_urls(url):
        try:
            text = fetch(cand)
        except Exception as exc:
            errors.append(f"{mask_url(cand)} → {type(exc).__name__}")
            continue
        res = core_importer.parse(text, source="feed")
        if res.count:
            return res, cand, parse_feed_meta(text)
        why = res.notes[0] if res.notes else f"{res.format or '未知格式'}，没有可识别节点"
        errors.append(f"{mask_url(cand)} → {why}")
    raise RuntimeError("订阅抓取失败，已尝试 %d 个候选：%s" % (len(errors), "；".join(errors)))


def _tag(items: List[Dict[str, Any]], tier: str, feed: Optional[Dict[str, Any]] = None
         ) -> List[Dict[str, Any]]:
    """给刚解析出的节点打上来源与层级，选路时才能"自备订阅优先"。

    同一份订阅里常有同主机同端口的重复条目（不同地区名），这里按"协议 + 主机 + 端口 + 配置"
    先去一次重，避免池子里一堆重复节点。
    """
    out, seen = [], set()
    for p in items:
        key = (p.get("protocol"), p.get("ip"), p.get("port"),
               json.dumps(p.get("config") or {}, sort_keys=True, ensure_ascii=False))
        if key in seen:
            continue
        seen.add(key)
        q = dict(p)
        q["tier"] = normalize_tier(tier or TIER_OWN)
        q["source"] = f"sub:{feed.get('name')}" if feed else "import"
        if feed:
            q["feed_id"] = feed.get("id", "")
        out.append(q)
    return out


def ingest(url: str = "", text: str = "", tier: str = TIER_OWN) -> Dict[str, Any]:
    """一次性导入：优先用粘贴内容，其次按候选地址抓取。

    四个入口（桌面 / Web / CLI / MCP）共用这一份逻辑，返回结构化诊断而不是"地址无效"。
    """
    out: Dict[str, Any] = {"items": [], "count": 0, "format": "", "error": "",
                           "url_used": "", "feed": None}
    if (text or "").strip():
        res = core_importer.parse(text, source="paste")
        out.update(count=res.count, format=res.format)
        if not res.count:
            out["error"] = res.notes[0] if res.notes else "内容里没有可识别的节点"
            return out
        out["items"] = _tag(list(res.proxies), tier)
    elif (url or "").strip():
        feed = add(url, tier=tier)          # 先登记，导入成功后即可在订阅源里刷新
        out["feed"] = public_feed(feed)
        try:
            res, used, meta = _pull(url)
        except Exception as exc:
            out["error"] = f"{type(exc).__name__}: {exc}"
            feed.update({"updated_at": _now(), "error": out["error"], "count": 0})
            with _lock:
                feeds = [f if f.get("id") != feed["id"] else feed for f in load()]
                save(feeds)
            return out
        out.update(count=res.count, format=res.format, url_used=used,
                   items=_tag(list(res.proxies), feed.get("tier", tier), feed))
        feed.update({"updated_at": _now(), "count": res.count, "format": res.format,
                     "error": "", "resolved": used, "meta": meta})
        with _lock:
            feeds = [f if f.get("id") != feed["id"] else feed for f in load()]
            save(feeds)
        out["feed"] = public_feed(feed)
    else:
        out["error"] = "没有订阅地址，也没有粘贴内容"
    return out


def refresh_one(feed: Dict[str, Any], pool) -> Dict[str, Any]:
    """抓取单个订阅并把节点并入池；返回更新后的 feed（含 error 字段的实情）。"""
    fetch.last_userinfo = ""
    try:
        res, used, meta = _pull(feed["url"])
        feed["resolved"] = used
        userinfo = parse_userinfo(getattr(fetch, "last_userinfo", "") or "")
        # 头里只有到期，没有「下次重置」；正文注释里的两句补进来，缺哪项就补哪项
        if not userinfo.get("expire_at") and meta.get("expire_at"):
            userinfo["expire_at"] = meta["expire_at"]
            if meta.get("expire"):
                userinfo["expire"] = meta["expire"]
                userinfo["remaining_days"] = (datetime.date.fromtimestamp(meta["expire"])
                                              - datetime.date.today()).days
        feed["meta"] = meta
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
        "feeds": [_public(f) for f in feeds],
    }


_MASK_KEYS = ("url", "url_used", "resolved")     # 任何出现过订阅地址的字段


def _public(feed: Dict[str, Any]) -> Dict[str, Any]:
    """对外输出：所有可能含订阅地址的字段一律脱敏（token 不出进程）。

    另带一个 `usage` 短语：桌面 / Web / CLI / Android 四端说同一句话，
    免得各自格式化出「12.4GB」和「12.4 GiB」两种数字。
    """
    out = {k: v for k, v in feed.items() if k not in _MASK_KEYS}
    for k in _MASK_KEYS:
        if feed.get(k):
            out[k] = mask_url(str(feed.get(k)))
    out["usage"] = userinfo_line(feed.get("userinfo"))
    # 重置与到期分开给：到期决定还能不能用，重置决定这一周期用量何时清零
    out["reset"] = format_reset((feed.get("meta") or {}).get("reset", ""))
    return out


def public_feed(feed: Dict[str, Any]) -> Dict[str, Any]:
    return _public(feed)
