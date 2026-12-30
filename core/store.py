# -*- coding: utf-8 -*-
"""代理列表存储、导入、导出。"""
import csv
import json
import os
import threading
from typing import Dict, List, Optional

from core import fileio
from config import (PROXY_DB, SNAPSHOT_FILE, SNAPSHOT_MAX, SNAPSHOT_TTL,
                    SOURCES_FILE, SETTINGS_FILE, DEFAULT_SOURCES,
                    DIRECT_DOMAINS_CN, PROXY_DOMAINS)


def _now() -> str:
    import datetime
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def new_proxy(ip: str, port: int, protocol: str = "http",
              country: str = "", source: str = "",
              anonymity: str = "", config: Optional[Dict] = None) -> Dict:
    """构造一个统一的代理数据结构。"""
    return {
        "ip": ip.strip(),
        "port": int(port),
        "protocol": protocol.lower(),
        "country": country,
        "source": source,
        "anonymity": anonymity,
        "config": config or {},      # 加密协议专属参数（method/password/id/sni 等）
        "alive": False,
        "latency_ms": 0,
        "speed_kbps": 0.0,
        "last_check": "",
    }


# 上次读盘时文件的状态：用来判断"盘上的节点库有没有被别人改过"
_DISK_STAMP = {"mtime": 0.0, "keys": frozenset()}
# 节点库的读改写要串行：UI 自动保存与后台验证回写同时进来，
# 没有这把锁就会出现「谁后写谁赢」，盘上节点数在两次刷新之间莫名跳变。
_DB_LOCK = threading.RLock()


def _node_key(p: Dict) -> tuple:
    return ((p.get("protocol") or "").lower(), p.get("ip") or "", int(p.get("port") or 0))


def load_proxies() -> List[Dict]:
    if not os.path.exists(PROXY_DB):
        _DISK_STAMP["mtime"] = 0.0
        _DISK_STAMP["keys"] = frozenset()
        return []
    # 用 fileio.read_json：文件损坏时它会把原文件改名留档再返回空，
    # 而不是像裸 open 那样静默返回 []，那会让池子在界面上凭空清零。
    data = fileio.read_json(PROXY_DB, default=[])
    items = data if isinstance(data, list) else []
    try:
        _DISK_STAMP["mtime"] = os.path.getmtime(PROXY_DB)
    except OSError:
        _DISK_STAMP["mtime"] = 0.0
    _DISK_STAMP["keys"] = frozenset(_node_key(p) for p in items if isinstance(p, dict))
    return items


def save_proxies(proxies: List[Dict], full: bool = True) -> None:
    """落盘。

    full=True（默认）：``proxies`` 是**完整**的节点池，盘上多出来的节点
    视为「已被删除」，不保留。

    full=False：``proxies`` 只是**一部分**（例如只更新了某几个节点的状态），
    盘上其余节点必须原样保留。

    为什么要区分：以前靠「盘上比内存新」这个时间戳启发式来决定保不保留，
    结果「加载 → 改其中几个 → 保存」这条极常见的路径会因为两者时间戳
    相等而走成 full=True，把整个池子覆盖成那几个节点——
    实测 35 个节点被 8 个子集覆盖成了 8 个，用户看到的就是「节点莫名变少」。

    并发：整段在 `_DB_LOCK` 里，且用 `fileio` 的唯一临时名原子替换，两个线程
    同时保存不会共用一个 `.tmp` 互相截断。
    """
    if not isinstance(proxies, list):
        return
    with _DB_LOCK:
        try:
            if os.path.exists(PROXY_DB):
                mtime = os.path.getmtime(PROXY_DB)
                # 需要保留盘上节点的情形有两种：
                #   ① 显式声明这是子集更新（full=False）
                #   ② 盘上比内存新（另一个入口刚写过）
                stale_disk = mtime > _DISK_STAMP["mtime"]
                if not full or stale_disk:
                    disk = fileio.read_json(PROXY_DB, [])
                    if isinstance(disk, list) and disk:
                        mine = {_node_key(p) for p in proxies if isinstance(p, dict)}
                        kept = [p for p in disk
                                if isinstance(p, dict) and _node_key(p) not in mine]
                        if kept:
                            proxies = list(proxies) + kept
        except Exception:
            pass
        fileio.atomic_write_json(PROXY_DB, proxies)
        try:
            _DISK_STAMP["mtime"] = os.path.getmtime(PROXY_DB)
            _DISK_STAMP["keys"] = frozenset(_node_key(p) for p in proxies if isinstance(p, dict))
        except OSError:
            pass


def merge_proxies(existing: List[Dict], new_items: List[Dict]) -> tuple:
    """合并去重，返回 (合并后列表, 新增数量)。

    加密协议按 (ip, port, protocol, config) 去重，避免同主机不同密钥被误并。
    """
    def key_of(p):
        if p.get("protocol") in ("ss", "vmess", "vless", "trojan"):
            return (p["ip"], p["port"], p["protocol"],
                    json.dumps(p.get("config") or {}, sort_keys=True, ensure_ascii=False))
        return (p["ip"], p["port"], p["protocol"])

    seen = {key_of(p): i for i, p in enumerate(existing)}
    added = 0
    for item in new_items:
        key = key_of(item)
        if key not in seen:
            existing.append(item)
            seen[key] = len(existing) - 1
            added += 1
        elif str(item.get("tier") or "").lower() == "own":
            existing[seen[key]]["tier"] = "own"   # 同一节点既是公开源又来自自备订阅时，按自备订阅对待
    return existing, added


def update_proxy_status(proxy: Dict, alive: bool, latency_ms: int,
                        speed_kbps: float) -> Dict:
    proxy["alive"] = alive
    proxy["latency_ms"] = latency_ms
    proxy["speed_kbps"] = round(speed_kbps, 1)
    proxy["last_check"] = _now()
    # 验证三态跟着结论走：面板要能区分「没测过」「测过能用」「测过不行」，
    # 只给一个 alive 布尔值的话，「首验失败就永久沉底」的节点
    # 和「刚导入还没来得及测」的节点看起来一模一样。
    proxy["verify_state"] = "verified" if alive else "failed"
    return proxy


# 节点的三态（面板与 API 共用同一份口径）
VERIFY_UNTESTED = "untested"     # 从没验过
VERIFY_VERIFIED = "verified"     # 验过，可用
VERIFY_FAILED = "failed"         # 验过，不可用


def verify_state(proxy: Dict) -> str:
    """这个节点属于「未验证 / 已验证可用 / 验证失败」哪一档。"""
    if proxy.get("verify_state") in (VERIFY_UNTESTED, VERIFY_VERIFIED,
                                     VERIFY_FAILED):
        return proxy["verify_state"]
    if not proxy.get("last_check"):
        return VERIFY_UNTESTED
    return VERIFY_VERIFIED if proxy.get("alive") else VERIFY_FAILED


def _merge_default_sources(items: List[Dict]) -> List[Dict]:
    """把出厂默认源合并进用户清单：**按 url 对齐**，只增不覆盖。

    历史行为是「sources.json 存在就直接返回」，于是老用户永远拿不到新增源，
    也拿不到默认源修正过的 parser（例如 E 类加密源从 subscription 改 auto 之后，
    老用户的 Clash 格式源会一直抓成 0 条，看起来像"源坏了"）。
    用户自己改过的 enabled / 顺序 / 自定义源一律保留，只补缺失与修正默认源的 parser。
    """
    by_url = {str(s.get("url") or ""): s for s in items}
    changed = False
    for default in DEFAULT_SOURCES:
        cur = by_url.get(default["url"])
        if cur is None:
            items.append(dict(default))
            changed = True
            continue
        if default.get("parser") and cur.get("parser") != default["parser"]:
            cur["parser"] = default["parser"]
            changed = True
        if not cur.get("mirrors") and default.get("mirrors"):
            cur["mirrors"] = list(default["mirrors"])
            changed = True
    if changed:
        try:
            save_sources(items)
        except Exception:
            pass
    return items


def source_stats(items: List[Dict]) -> Dict[str, int]:
    """公开源四态统计：正常 / 失败 / 结构异常 / 未测 四档相加恒等于总数。

    桌面「公开源管理」、Web 控制台、Agent 能力卡都从这里取数，避免三处各算一遍
    之后互相打脸（历史问题是只报正常与失败，两个数加起来比总数少）。
    """
    ok = err = suspect = 0
    for s in items:
        st = s.get("last_status") or "N"
        if st == "OK":
            ok += 1
        elif st == "ERR":
            err += 1
        elif st == "SUSPECT":
            suspect += 1
    total = len(items)
    return {
        "total": total,
        "enabled": sum(1 for s in items if s.get("enabled", True)),
        "ok": ok,
        "err": err,
        # 结构异常（如单主机上千个端口）：源通了，但内容不该进池子。
        # 与「失败」分开报，否则用户会去重试一个永远不该要的源。
        "suspect": suspect,
        "untested": total - ok - err - suspect,
    }


def is_default_source(url: str) -> bool:
    """这条地址是否属于出厂内置源。内置源只可停用、不可删除：
    删除后会被 load_sources 按 url 补回来，那个「删除」就是假动作。"""
    return any((d.get("url") or "") == url for d in DEFAULT_SOURCES)


def load_sources() -> List[Dict]:
    if not os.path.exists(SOURCES_FILE):
        save_sources(DEFAULT_SOURCES)
        return list(DEFAULT_SOURCES)
    try:
        with open(SOURCES_FILE, "r", encoding="utf-8") as f:
            items = json.load(f)
    except Exception:
        return list(DEFAULT_SOURCES)
    if not isinstance(items, list):
        return list(DEFAULT_SOURCES)
    return _merge_default_sources(items)


def save_sources(sources: List[Dict]) -> None:
    fileio.atomic_write_json(SOURCES_FILE, sources)


def load_settings() -> Dict:
    default = {
        "local_host": "127.0.0.1",
        "local_port": 8888,
        "auth_token": "",          # 非空时本地代理需带 Token 鉴权
        "auto_switch": True,       # 当前代理失效时自动切换
        "max_latency_ms": 3000,
        "min_speed_kbps": 0,
        "mode": "smart",           # global / smart / direct
        # 检测范围：pending 只测没测过或过期（可用性 10 分钟）的；all 全部重测。
        # 口径与措辞的唯一真源在 core/detection.py。
        "check_scope": "pending",
        # 快筛样本上限（个）；0 = 不限，全量快筛
        "quick_sample": 160,
        # 抓取三限量：并发源数 / 单源上限 / 本次总量。
        # 出厂值与 core/fetcher.py 的常量一致，界面改了就按界面的来。
        # 同时探测的节点：与安卓「同时探测的节点」同一口径，上限见 core/ready.MAX_PROBE_WORKERS
        "probe_workers": 16,
        "fetch_workers": 6,
        "fetch_per_source": 500,
        "fetch_total": 3000,
        "direct_domains": list(DIRECT_DOMAINS_CN),   # 直连域名清单
        "proxy_domains": list(PROXY_DOMAINS),         # 强制代理清单
        # 全局唤回快捷键：写法与窗口内键一致（Ctrl+Alt+R）。空串 = 不注册。
        "hotkey": "Ctrl+Alt+R",
        # 启动就进通知区，不显示窗口（BOOL）
        "start_hidden": False,
        # 窗口在任务栏不留按钮（BOOL）；托盘不可用时不生效，界面会说明
        "hide_taskbar": False,
    }
    if not os.path.exists(SETTINGS_FILE):
        return default
    try:
        with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
            default.update(d)
            return _migrate_keymap(default)
    except Exception:
        return default


KEYMAP_KEY = "keymap"


def _migrate_keymap(settings: Dict) -> Dict:
    """老版本把键位表（dict）误写进 "shortcuts"（那里本该是站点清单 list）。

    就地改名为 "keymap"：站点清单读回时拿到的是 list，键位表拿到的是 dict，
    两者不再互相覆盖。改完由调用方落盘。
    """
    legacy = settings.get(KEYMAP_KEY)
    mixed = settings.get("shortcuts")
    if isinstance(mixed, dict):
        if not isinstance(legacy, dict):
            settings[KEYMAP_KEY] = mixed
        settings.pop("shortcuts", None)
        try:
            save_settings({k: v for k, v in settings.items()})
        except Exception:
            pass
    return settings


def save_settings(s: Dict) -> None:
    fileio.atomic_write_json(SETTINGS_FILE, s)


# ---------- 导入 / 导出 ----------

def export_json(proxies: List[Dict], path: str) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(proxies, f, ensure_ascii=False, indent=2)


def export_csv(proxies: List[Dict], path: str) -> None:
    cols = ["ip", "port", "protocol", "country", "anonymity", "source",
            "alive", "https_ok", "latency_ms", "speed_kbps", "last_check"]
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for p in proxies:
            w.writerow([p.get(c, "") for c in cols])


def export_txt(proxies: List[Dict], path: str) -> None:
    """按协议分块导出。普通代理为 ip:port；加密代理导出分享链接。"""
    from core.protocols.links import to_share_link
    lines = []
    for proto in ["http", "https", "socks4", "socks5", "ss", "vmess", "vless", "trojan"]:
        items = [p for p in proxies if p["protocol"] == proto]
        if items:
            lines.append(f"# {proto}")
            for p in items:
                if proto in ("ss", "vmess", "vless", "trojan"):
                    link = to_share_link(p)
                    lines.append(link or f"{p['ip']}:{p['port']}")
                else:
                    lines.append(f"{p['ip']}:{p['port']}")
            lines.append("")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


def cert_bad(p: Dict) -> bool:
    """证书被替换过（自签 / 签发者不明 / 域名不符 / 过期）。

    免费池里这类节点很常见：隧道能建、字节也有，但中间人换掉了证书。
    浏览器打开就是「你的连接不是专用连接」。它不是慢、不是仅 HTTP，
    而是**不安全**，单独成一类，既不进可用，也不该被当成「仅 HTTP」。
    """
    return p.get("cert") == "bad"


def usable(p: Dict) -> bool:
    """浏览器可用 = 能建 HTTPS 隧道 **且** 证书可信。

    公开源的 HTTP 代理里有一大类「TCP 通、http:// 也通、但 CONNECT 被拒」的节点
    （实测一批 3000 条里 261 条 alive、0 条 https_ok）。它们只能代理明文 http，
    浏览器打开 Google 必然失败。所以「可用」只认 https_ok，alive 只作为内部
    中间态，不能拿来对用户宣称可用（docs/05 §5 判定标准）。

    证书一项单列：以前只测「隧道通不通」，不校验证书，于是把换过证书的节点
    也标成可用，用户点开只看到一屏告警。现在 `cert == "bad"` 一律不算可用。
    """
    return bool(p.get("https_ok")) and not cert_bad(p)


def http_only(p: Dict) -> bool:
    """能连上、能代理 http，但建不了 HTTPS 隧道，浏览器用不了，单独计数。

    证书被换掉的节点不算「仅 HTTP」：它连隧道都建起来了，问题在证书。
    """
    return bool(p.get("alive")) and not p.get("https_ok") and not cert_bad(p)


def tally(proxies: List[Dict]) -> Dict[str, int]:
    """节点池计数：可用（HTTPS）/ 仅 HTTP / 不可用 / 未检测。

    三端统计口径统一在这里定义，界面只做展示，禁止各写一份 sum(alive)。
    """
    total = len(proxies)
    ok = mid = unsafe = dead = 0
    for p in proxies:
        # 按优先级落一个档：一条节点只进一档，保证各界面的「共 N 个」与分项加总恒等。
        # 以前四个判定各数一遍，一个「证书异常且连不上」的节点会同时进 unsafe 与 dead，
        # 分项之和超过总数，unknown 被 max(0, ...) 夹成 0 把矛盾藏了起来。
        if usable(p):
            ok += 1
        elif http_only(p):
            mid += 1
        elif cert_bad(p):
            unsafe += 1
        elif p.get("alive") is False and p.get("last_check"):
            dead += 1
    return {
        "total": total,
        "usable": ok,
        "http_only": mid,
        "unsafe": unsafe,
        "dead": dead,
        "unknown": total - ok - mid - unsafe - dead,
    }


def alive_proxies(proxies: List[Dict]) -> List[Dict]:
    """仅存活的代理（用于导出可用集）。"""
    return [p for p in proxies if p.get("alive")]


def import_file(path: str) -> List[Dict]:
    """自动识别 json/csv/txt 导入。txt 支持 ip:port 与 ss://vmess:// 等分享链接。"""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".json":
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        items = []
        for d in data:
            if "ip" in d and "port" in d:
                p = new_proxy(
                    d["ip"], d["port"],
                    d.get("protocol", "http"),
                    d.get("country", ""),
                    d.get("source", "import"),
                    d.get("anonymity", ""),
                    d.get("config"),
                )
                # 保留验证字段
                p["alive"] = d.get("alive", False)
                p["https_ok"] = d.get("https_ok", False)
                p["latency_ms"] = d.get("latency_ms", 0)
                p["speed_kbps"] = d.get("speed_kbps", 0)
                p["last_check"] = d.get("last_check", "")
                items.append(p)
        return items
    if ext == ".csv":
        items = []
        with open(path, "r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            for row in reader:
                try:
                    p = new_proxy(
                        row.get("ip", ""),
                        int(row.get("port", 0)),
                        row.get("protocol", "http"),
                        row.get("country", ""),
                        "import",
                        row.get("anonymity", ""),
                    )
                    # 保留验证字段
                    p["alive"] = str(row.get("alive", "")).lower() in ("true", "1", "yes")
                    p["https_ok"] = str(row.get("https_ok", "")).lower() in ("true", "1", "yes")
                    try: p["latency_ms"] = int(row.get("latency_ms", 0) or 0)
                    except: pass
                    try: p["speed_kbps"] = float(row.get("speed_kbps", 0) or 0)
                    except: pass
                    p["last_check"] = row.get("last_check", "")
                    items.append(p)
                except Exception:
                    continue
        return items
    # 当作 txt: 每行 ip:port 或分享链接，可选协议前缀
    from core.protocols.links import parse_link
    items = []
    cur_proto = "http"
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            if line.startswith("#"):
                tag = line[1:].strip().lower()
                if tag in ("http", "https", "socks4", "socks5",
                           "ss", "vmess", "vless", "trojan"):
                    cur_proto = tag
                continue
            if "://" in line:
                node = parse_link(line)
                if node:
                    items.append(node)
                    continue
                proto, rest = line.split("://", 1)
                cur_proto = proto.lower()
                line = rest
            if ":" not in line:
                continue
            ip, port = line.rsplit(":", 1)
            try:
                items.append(new_proxy(ip, int(port), cur_proto, source="import"))
            except Exception:
                continue
    return items


def save_snapshot(proxies: List[Dict], max_nodes: int = SNAPSHOT_MAX) -> Dict:
    """把本次验证可用的节点落为快照，供下次快速开始 / Web 直接复用。"""
    import time
    good = [p for p in proxies if usable(p)]
    if not good:
        return snapshot_info()  # 没有可用节点时不覆盖既有快照
    good.sort(key=lambda p: (-(p.get("score") or 0), p.get("latency_ms") or 10 ** 6))
    good = good[:max_nodes]
    payload = {"saved_at": int(time.time()), "count": len(good), "nodes": good}
    try:
        fileio.atomic_write_json(SNAPSHOT_FILE, payload)
    except OSError:
        pass
    return payload


def snapshot_info(max_age: int = SNAPSHOT_TTL) -> Dict:
    """快照元信息（用于 UI 提示是否可复用）；过期或无快照返回 count=0。"""
    import time
    try:
        if not os.path.exists(SNAPSHOT_FILE):
            return {"saved_at": 0, "count": 0, "fresh": False}
        with open(SNAPSHOT_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
        saved_at = int(d.get("saved_at") or 0)
        fresh = bool(saved_at) and (time.time() - saved_at) <= max_age
        return {"saved_at": saved_at, "count": int(d.get("count") or 0) if fresh else 0,
                "fresh": fresh}
    except (OSError, ValueError, TypeError):
        return {"saved_at": 0, "count": 0, "fresh": False}


def load_snapshot(max_age: int = SNAPSHOT_TTL) -> List[Dict]:
    """读取有效期内的可用节点快照；过期、损坏或无快照返回空列表。"""
    import time
    try:
        if not os.path.exists(SNAPSHOT_FILE):
            return []
        with open(SNAPSHOT_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
        saved_at = int(d.get("saved_at") or 0)
        if not saved_at or (time.time() - saved_at) > max_age:
            return []
        nodes = d.get("nodes") or []
        return [p for p in nodes if isinstance(p, dict) and usable(p)]
    except (OSError, ValueError, TypeError):
        return []
