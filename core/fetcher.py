# -*- coding: utf-8 -*-
"""代理抓取模块：并发抓取多源 + 失败重试 + 镜像回退 + 状态回显。"""
import hashlib
import re
import time
from typing import List, Dict, Callable, Optional
from concurrent.futures import ThreadPoolExecutor, as_completed

# 抑制 InsecureRequestWarning（部分源站点证书不全）
try:
    import urllib3
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
except Exception:
    pass

from core import sourceguard, store
from config import FETCH_TIMEOUT, FETCH_WORKERS, FETCH_RETRIES

# 抓取限量：个别镜像池单源可产出上万条，若不设上限会挤占池子并拖慢后续验证。
# 与 Android ProxyDiscoverer.MAX_DISCOVER_RESULTS / MAX_PER_SOURCE 保持同一口径。
MAX_PER_SOURCE = 500
MAX_FETCH_RESULTS = 3000

# 简单的 ip:port 正则
_IP_PORT_RE = re.compile(r"(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}):(\d{2,5})")

# 部分订阅服务会按 UA 拦截浏览器标识（返回 404 HTML），用中性 UA 保证订阅可取
UA = "curl/7.81.0"


# 免费节点清单站点的证书质量参差，但"默认关掉校验"等于给中间人开门：
# 篡改回来的 IP 会直接进节点池、成为用户的出口。所以默认校验；
# 只有证书本身不可信（SSLError）时才降级一次，并把降级事实记下来给诊断用。
INSECURE_FALLBACKS: "set[str]" = set()


def _host_of(url: str) -> str:
    try:
        from urllib.parse import urlsplit
        return urlsplit(url).hostname or url
    except Exception:
        return url


def _get(url: str, timeout: int = FETCH_TIMEOUT) -> str:
    import requests as _rq

    last_err = None
    for attempt in range(FETCH_RETRIES + 1):
        try:
            r = _rq.get(url, headers={"User-Agent": UA}, timeout=timeout, verify=True)
            return r.text
        except _rq.exceptions.SSLError:
            # 证书链本身坏了：降级重试，但留痕，前端诊断能看到是哪一家
            INSECURE_FALLBACKS.add(_host_of(url))
            r = _rq.get(url, headers={"User-Agent": UA}, timeout=timeout, verify=False)
            return r.text
        except Exception as e:
            last_err = e
            if attempt < FETCH_RETRIES:
                time.sleep(0.6)
    raise last_err if last_err else RuntimeError("fetch failed")


def _parse_plain(text: str, protocol: str, source_name: str) -> List[Dict]:
    items = []
    for m in _IP_PORT_RE.finditer(text):
        ip, port = m.group(1), m.group(2)
        if 1 <= int(port) <= 65535:
            items.append(store.new_proxy(ip, int(port), protocol,
                                         source=source_name))
    return items


def _parse_html_table(text: str, protocol: str, source_name: str) -> List[Dict]:
    """适配 free-proxy-list.net 的表格结构。"""
    items = []
    try:
        from bs4 import BeautifulSoup
    except Exception:
        return _parse_plain(text, protocol, source_name)

    soup = BeautifulSoup(text, "html.parser")
    table = soup.find("table")
    if not table:
        return _parse_plain(text, protocol, source_name)

    for row in table.select("tbody tr"):
        cols = row.find_all("td")
        if len(cols) < 2:
            continue
        ip = cols[0].get_text(strip=True)
        port_str = cols[1].get_text(strip=True)
        if not _IP_PORT_RE.match(f"{ip}:{port_str}"):
            continue
        country = cols[3].get_text(strip=True) if len(cols) > 3 else ""
        anonymity = cols[4].get_text(strip=True).lower() if len(cols) > 4 else ""
        https_flag = cols[6].get_text(strip=True).lower() if len(cols) > 6 else "no"
        proto = "https" if https_flag == "yes" else "http"
        items.append(store.new_proxy(ip, int(port_str), proto,
                                     country=country, source=source_name,
                                     anonymity=anonymity))
    return items


def _parse_geonode_json(text: str, protocol: str, source_name: str) -> List[Dict]:
    items = []
    try:
        import json
        data = json.loads(text)
        rows = data.get("data") or data.get("proxies") or []
    except Exception:
        return items
    for r in rows:
        ip = r.get("ip")
        port = r.get("port")
        if not ip or not port:
            continue
        protos = r.get("protocols") or [protocol]
        proto = protos[0] if isinstance(protos, list) else r.get("protocol", protocol)
        items.append(store.new_proxy(
            ip, int(port), str(proto).lower(),
            country=r.get("country", ""),
            source=source_name,
            anonymity=r.get("anonymityLevel", ""),
        ))
    return items


def _parse_subscription(text: str, protocol: str, source_name: str) -> List[Dict]:
    """订阅源解析：Base64 整体解码 + ss/vmess/vless/trojan 分享链接逐行识别。"""
    from core.protocols.links import parse_subscription as _ps
    nodes = _ps(text)
    for node in nodes:
        node["source"] = source_name
        node.setdefault("country", "")
    return nodes


def _parse_auto(text: str, protocol: str, source_name: str) -> List[Dict]:
    """自适应解析：分享链接 / Clash YAML / sing-box JSON / Base64 订阅 / 明文列表。

    为什么需要它：公开的免费加密源里，一半是 `proxies:` 的 Clash YAML，一半是
    Base64 分享链接。历史上这里只有 `subscription`（只认分享链接），于是
    `sub.yaml` / `clash.yaml` 一类源被稳定解析成 0 条，用户看到的是
    「源还在、就是抓不到节点」，而真相是解析器不认这种格式。
    现在按 `importer.detect` 的判定分流，一个源不管哪种写法都能进池。
    """
    from core import importer as _imp

    fmt = _imp.detect(text)
    nodes: List[Dict] = []
    if fmt == "clash":
        nodes = list(_imp.parse_clash(text).proxies)
    elif fmt == "singbox":
        nodes = list(_imp.parse_singbox(text).proxies)
    elif fmt == "base64":
        nodes = _parse_subscription(text, protocol, source_name)
    else:
        nodes = _parse_subscription(text, protocol, source_name)
        if not nodes:
            nodes = _parse_plain(text, protocol, source_name)
    for node in nodes:
        node["source"] = source_name
        node.setdefault("country", "")
    return nodes


_PARSERS = {
    "plain": _parse_plain,
    "html_table": _parse_html_table,
    "geonode_json": _parse_geonode_json,
    "subscription": _parse_subscription,
    "auto": _parse_auto,
}


def fetch_source(source: Dict) -> List[Dict]:
    """抓取单个源。返回代理列表，失败返回空列表（已回写状态）。"""
    name = source.get("name", source.get("url", ""))
    url = source["url"]
    parser = source.get("parser", "plain")
    protocol = source.get("protocol", "http")
    # 源级 timeout 以毫秒存储（UI 也是毫秒）；config.FETCH_TIMEOUT 是秒。
    # 历史 bug：缺省时 `or FETCH_TIMEOUT` 把 60 秒当成 60 毫秒 → 0.06s 必然超时，
    # 于是没写 timeout 的源「永远抓不到」，看起来像源死了。统一在这里换算。
    raw = source.get("timeout")
    timeout_ms = int(raw) if raw else int(FETCH_TIMEOUT * 1000)
    timeout = max(1.0, timeout_ms / 1000.0)
    # 主 URL + 镜像依次尝试
    urls = [url] + list(source.get("mirrors") or [])
    last_err = None
    text = None
    for u in urls:
        try:
            text = _get(u, timeout=timeout)
            break
        except Exception as e:
            last_err = e
    if text is None:
        _write_status(source, "ERR", 0, _err_text(last_err))
        raise last_err if last_err else RuntimeError(f"{name} 抓取失败")
    fn = _PARSERS.get(parser, _parse_plain)
    try:
        items = fn(text, protocol, name)
    except Exception as e:
        _write_status(source, "ERR", 0, f"解析异常：{type(e).__name__}")
        raise e
    if not items:
        # 抓到了内容却解析不出节点：这不是「成功 0 条」，要如实算失败并说明原因，
        # 否则界面上这个源永远显示「正常 · 0 条」，用户抓不到节点也不知道怪谁。
        _write_status(source, "ERR", 0, "解析 0 条")
        return []
    kept, reasons, counts = sourceguard.screen(items)
    digest = hashlib.sha1(text.encode("utf-8", "ignore")).hexdigest()
    if counts["fanout"]:
        # 单主机上千个端口：这不是节点集合，是端口扫描的产物。整源不收，
        # 并标成结构性异常，避免下次仍然把它几百条一起灌进池子。
        _write_status(source, "SUSPECT", 0, "；".join(reasons), digest=digest)
        return []
    if not kept:
        _write_status(source, "ERR", 0, "；".join(reasons) or "解析 0 条", digest=digest)
        return []
    _write_status(source, "OK", len(kept), skipped="；".join(reasons), digest=digest)
    return kept


def _err_text(exc) -> str:
    """异常转成中文原因，界面不出现英文异常类名。"""
    if exc is None:
        return "抓取失败"
    msg = str(exc).lower()
    name = type(exc).__name__
    if "timed out" in msg or "timeout" in msg or name in ("timeout", "TimeoutError"):
        return "超时"
    if "getaddrinfo" in msg or "name or service not known" in msg or "nodename" in msg:
        return "域名解析失败"
    if "certificate" in msg or "ssl" in msg:
        return "TLS 握手失败"
    if "connection refused" in msg:
        return "连接被拒绝"
    if "404" in msg:
        return "HTTP 404"
    return "连不上"


def _write_status(source: Dict, status: str, count: int, error: str = "",
                  skipped: str = "", digest: str = ""):
    """回写单源抓取状态（供 UI 回显）。count 是源内解析条数（全局限量前）。

    同时维护两件事，供 sourceguard 判定这个源还值不值得抓：
    - 连续失败次数（成功清零）：超上限自动停用，不再每次白等一个超时；
    - 内容指纹与「指纹上次变化的时间」：两周不变说明源已停更。
    """
    now = int(time.time())
    ok = status in ("OK", "SUSPECT")
    source["last_status"] = status
    source["last_count"] = count
    source["last_error"] = "" if ok else (error or "原因未知")
    source["last_skipped"] = skipped
    source["last_fetched_at"] = now
    if ok:
        source["last_ok_at"] = now
        source["err_streak"] = 0
    else:
        source["err_streak"] = int(source.get("err_streak") or 0) + 1
    if digest:
        if source.get("content_sha1") != digest:
            source["content_sha1"] = digest
            source["content_changed_at"] = now
        elif not source.get("content_changed_at"):
            source["content_changed_at"] = now


def _dedup(items: List[Dict]) -> List[Dict]:
    seen = set()
    uniq = []
    for it in items:
        k = (it["ip"], it["port"], it["protocol"])
        if k not in seen:
            seen.add(k)
            uniq.append(it)
    return uniq


def fetch_all(sources: List[Dict],
              on_progress: Optional[Callable] = None,
              cancel_event=None,
              workers: Optional[int] = None,
              per_source: Optional[int] = None,
              total: Optional[int] = None,
              stats: Optional[dict] = None) -> List[Dict]:
    """并发抓取所有源（仅抓 enabled=True 的）。

    on_progress(done, total, name, count, ok)
        done: 已完成数；total: 总数；name: 源名；count: 该源抓到数；ok: 是否成功

    cancel_event 一旦被 set 就尽快返回「已经抓到的部分」，不丢成果、也不让用户
    只能等它自己跑完（各源超时叠加起来能到几十秒，看起来就是点了没反应）。

    workers / per_source / total 是「配置 · 抓取」里的三个可调项：并发源数、
    单源最多留多少条、本次最多留多少条。传 None 用出厂默认，界面改了就按界面的
    来，不传的地方（CLI / 云侧）行为不变。

    stats 传一个空 dict 进来会填上本次的漏斗：raw（源里读到的总条数）、
    per_source（按单源上限留下的）、deduped（跨源去重后）、kept（最终交给池子的）。
    界面用它把「抓回 5 万条、池里 3000 条」讲清楚，而不是让两个数互相打架。
    """
    fetched: List[tuple] = []
    # 过滤掉被禁用的源；连续失败到上限、或上次是结构异常的源也不参加批量抓取，
    # 免得每次点「抓取」都白等一个超时。单个源手动重试仍然照跑（走 fetch_source），
    # 成功一次就把失败计数清零，源自己回到正常。
    active: List[Dict] = []
    skipped_quarantined = 0
    for s in sources:
        if not s.get("enabled", True):
            continue
        try:
            if sourceguard.source_state(s) == "quarantined":
                skipped_quarantined += 1
                continue
        except Exception:
            pass
        active.append(s)
    # 进度分母叫 sources_total，别复用参数名 total：
    # 以前这里把形参 total（本次总量上限）覆盖成「源个数」，紧接着算 all_cap 时
    # 拿到的就是 36，于是「本次总量 3000」实际只留 36 条——真实抓到 5 万条、
    # 池里只有几十条，用户自然觉得数字全是乱的。
    sources_total = len(active)
    done = 0

    from core.concurrency import BUDGETS, bounded_workers, isolated
    per_cap = MAX_PER_SOURCE if per_source is None else max(1, int(per_source))
    all_cap = MAX_FETCH_RESULTS if total is None else max(1, int(total))
    want = FETCH_WORKERS if workers is None else max(1, min(32, int(workers)))
    workers = bounded_workers(min(want, sources_total or 1), want, 1, 32)
    fetch_budget = BUDGETS("fetch")

    def _fetch(src):
        slot = fetch_budget.try_slot(1.0)
        if slot is None:
            raise RuntimeError("抓取配额已满，稍后重试")
        try:
            return fetch_source(src)
        finally:
            slot.release()

    with ThreadPoolExecutor(max_workers=workers) as ex:
        future_map = {ex.submit(_fetch, src): src for src in active}
        for fut in as_completed(future_map):
            if cancel_event is not None and cancel_event.is_set():
                break
            src = future_map[fut]
            name = src.get("name", "")
            count = 0
            ok = True
            try:
                items = fut.result()
                count = len(items)
                fetched.append((src, items))
            except Exception as e:
                ok = False
                print(f"[fetcher] {name} 抓取失败: {e}")
            done += 1
            if on_progress:
                isolated(on_progress, done, sources_total, name, count, ok)

    # 单源限量后再全局去重截断：避免个别上万条的大池源独占名额，
    # 保证池子规模可控、验证耗时稳定；不再依赖无实际意义的源分级标签。
    picked: List[Dict] = []
    for _src, items in fetched:
        picked.extend(items[:per_cap])
    deduped = _dedup(picked)
    kept = deduped[:all_cap]
    if stats is not None:
        stats.update({
            "raw": sum(len(items) for _src, items in fetched),
            "per_source": len(picked),
            "deduped": len(deduped),
            "kept": len(kept),
            "skipped_quarantined": skipped_quarantined,
        })
    return kept
