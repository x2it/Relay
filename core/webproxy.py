# -*- coding: utf-8 -*-
"""Web 代理：把「打不开的网页」经 Relay 的节点取回来，并在浏览器里可用。

两条用途：
1. Web 端：`/go?url=` 返回改写过的 HTML，`/go/raw?url=` 原样透传静态资源，
   `/pac` 给出 PAC 文件，浏览器配一次就能整站走 Relay。
2. Agent skill：`WebProxy.fetch()` 是纯函数式的取数能力，Agent 拿不到某个 URL 时
   直接调它即可拿到正文，不需要理解代理协议。

取数路径：本机 Relay 代理端口 → 节点选择 → 目标站点。也就是说这里复用既有的
上游选择、规则分流与故障切换，不另建一条网络栈。
"""
from __future__ import annotations

import gzip
import http.client
import ipaddress
import re
import socket
import zlib
from dataclasses import dataclass, field
from typing import Callable, Dict, Optional, Tuple
from urllib.parse import urljoin, urlsplit

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36 Relay/2.2")

# 不改写的协议前缀
_SKIP_PREFIX = ("#", "javascript:", "mailto:", "tel:", "data:", "blob:", "about:")

# 需要走 raw 透传的属性（静态资源），其余 href 走 /go
_RAW_ATTR_TAGS = {"img", "script", "link", "source", "video", "audio", "iframe", "embed"}

_ATTR_RE = re.compile(r"""\b(href|src|action|poster)\s*=\s*(["'])(.*?)\2""", re.I | re.S)
_TAG_RE = re.compile(r"""<\s*([a-zA-Z][a-zA-Z0-9:-]*)""")
_BASE_RE = re.compile(r"""<base\b""", re.I)
_HEAD_RE = re.compile(r"""(<head\b[^>]*>)""", re.I)
_BODY_RE = re.compile(r"""(<body\b[^>]*>)""", re.I)
_CHARSET_RE = re.compile(r"""charset\s*=\s*["']?([\w-]+)""", re.I)


@dataclass
class FetchResult:
    ok: bool = False
    status: int = 0
    url: str = ""
    content_type: str = ""
    body: bytes = b""
    headers: Dict[str, str] = field(default_factory=dict)
    error: str = ""

    @property
    def text(self) -> str:
        return decode_body(self.body, self.content_type)


class SSRFBlocked(ValueError):
    """目标地址落在内网/回环，出于安全拒绝。"""


def _sniff_charset(body: bytes) -> str:
    """响应头没写 charset 时，从 HTML 头部的 meta 里嗅一个（中文站常见 GBK）。"""
    head = body[:4096].decode("ascii", "ignore")
    m = _CHARSET_RE.search(head)
    return (m.group(1) if m else "").lower()


def decode_body(body: bytes, content_type: str = "") -> str:
    candidates = []
    m = _CHARSET_RE.search(content_type or "")
    for enc in ((m.group(1) if m else ""), _sniff_charset(body), "utf-8"):
        enc = (enc or "").strip().lower()
        if enc in ("gb2312", "gbk"):
            enc = "gb18030"
        if enc and enc not in candidates:
            candidates.append(enc)
    # 先严格解码，避免"能解但解错"的整页乱码；都失败再兜底替换
    for enc in candidates:
        try:
            return body.decode(enc)
        except (LookupError, UnicodeDecodeError):
            continue
    try:
        return body.decode("gb18030")
    except Exception:
        return body.decode("utf-8", "replace")


def _is_html(content_type: str) -> bool:
    ct = (content_type or "").lower()
    return "text/html" in ct or "application/xhtml" in ct


_LOCAL_NAMES = ("localhost", "localhost.localdomain", "ip6-localhost",
                "metadata.google.internal", "metadata", "instance-data")


def _is_private_ip(ip: "ipaddress._BaseAddress") -> bool:
    return (ip.is_private or ip.is_loopback or ip.is_link_local
            or ip.is_reserved or ip.is_multicast or ip.is_unspecified)


def check_target(url: str, allow_private: bool = False,
                 resolve: bool = True) -> Tuple[str, str, int]:
    """校验 URL 并解析出 (scheme, host, port)，顺带挡掉内网地址。

    resolve=False 用于"经节点取数"：目标域名由出口节点解析，本机 DNS 结果不可信
    （被污染时会返回 2001::1 之类，误把正常站点判成内网）。这种情况下仍挡住
    字面量内网 IP 和明显的本机名，SSRF 面收窄到"字面量/本机名"，不再依赖 DNS。
    """
    parts = urlsplit(url)
    scheme = (parts.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise ValueError("只支持 http/https")
    host = parts.hostname
    if not host:
        raise ValueError("URL 缺少主机名")
    port = parts.port or (443 if scheme == "https" else 80)
    if allow_private:
        return scheme, host, port

    bare = host.strip("[]").lower()
    if bare in _LOCAL_NAMES or bare.endswith((".local", ".internal", ".localhost")):
        raise SSRFBlocked(f"拒绝访问本机/内网主机名 {host}")

    # 字面量 IP 直接判，不查 DNS
    try:
        ip = ipaddress.ip_address(bare)
    except ValueError:
        ip = None
    if ip is not None:
        if _is_private_ip(ip):
            raise SSRFBlocked(f"拒绝访问内网地址 {ip}")
        return scheme, host, port

    if not resolve:
        return scheme, host, port      # 交给出口节点解析

    try:
        infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except socket.gaierror as e:
        raise ValueError(f"域名解析失败: {host} ({e})") from e
    for info in infos:
        if _is_private_ip(ipaddress.ip_address(info[4][0])):
            raise SSRFBlocked(f"拒绝访问内网地址 {info[4][0]}")
    return scheme, host, port


class WebProxy:
    """经 Relay 代理取网页。proxy_addr 返回 (host, port)；None 表示直连。"""

    def __init__(self, proxy_addr: Optional[Callable[[], Optional[Tuple[str, int]]]] = None,
                 timeout: float = 20.0, max_bytes: int = 8 * 1024 * 1024,
                 allow_private: bool = False, ui: bool = True,
                 cache_ttl: float = 45.0, cache_size: int = 64):
        from core.concurrency import CircuitBreaker, TTLMap
        self._proxy_addr = proxy_addr or (lambda: None)
        # 同一个页面/资源被反复取时直接命中缓存；同一站点连续失败则短暂熔断，
        # 避免"页面狂刷 → 每个请求都去撞一个已经挂掉的出口"。
        self.cache = TTLMap(ttl=cache_ttl, maxsize=cache_size)
        self.breaker = CircuitBreaker(threshold=3, cooldown=20.0)
        self.timeout = timeout
        self.max_bytes = max_bytes
        self.allow_private = allow_private
        self.ui = ui

    # ---------- 取数 ----------
    def fetch(self, url: str, method: str = "GET", body: Optional[bytes] = None,
              headers: Optional[Dict[str, str]] = None, timeout: Optional[float] = None,
              max_bytes: Optional[int] = None) -> FetchResult:
        proxy = self._proxy_addr()
        try:
            scheme, host, port = check_target(url, self.allow_private,
                                              resolve=proxy is None)
        except (ValueError, SSRFBlocked) as e:
            return FetchResult(ok=False, url=url, error=str(e))

        cache_key = f"GET {url}"
        if method.upper() == "GET":
            hit = self.cache.get(cache_key)
            if hit is not None:
                return hit
        if not self.breaker.allow(host):
            return FetchResult(ok=False, url=url,
                               error="该站点连续失败，熔断冷却中（约 20 秒）")

        parts = urlsplit(url)
        path_qs = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        hdrs = {
            "Host": parts.netloc,
            "User-Agent": UA,
            "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Accept-Encoding": "identity",
            "Connection": "close",
        }
        hdrs.update(headers or {})
        limit = max_bytes or self.max_bytes
        tmo = timeout or self.timeout
        conn = None
        try:
            if proxy:
                phost, pport = proxy
                if scheme == "https":
                    conn = http.client.HTTPSConnection(phost, pport, timeout=tmo)
                    conn.set_tunnel(host, port)
                    target_req, req_headers = path_qs, hdrs
                else:
                    conn = http.client.HTTPConnection(phost, pport, timeout=tmo)
                    target_req, req_headers = url, hdrs
            else:
                cls = http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection
                conn = cls(host, port, timeout=tmo)
                target_req, req_headers = path_qs, hdrs
            conn.request(method.upper(), target_req, body=body, headers=req_headers)
            resp = conn.getresponse()
            raw = resp.read(limit + 1)
            if len(raw) > limit:
                raw = raw[:limit]
            resp_headers = {k.lower(): v for k, v in resp.getheaders()}
            enc = (resp_headers.get("content-encoding") or "").lower()
            if enc == "gzip":
                try:
                    raw = gzip.decompress(raw)
                except OSError:
                    pass
            elif enc == "deflate":
                try:
                    raw = zlib.decompress(raw)
                except zlib.error:
                    pass
            out = FetchResult(ok=True, status=resp.status, url=url,
                              content_type=resp_headers.get("content-type", ""),
                              body=raw, headers=resp_headers)
            self.breaker.ok(host)
            if method.upper() == "GET" and out.status == 200 and len(raw) <= 1024 * 1024:
                self.cache.set(cache_key, out)
            return out
        except socket.timeout:
            self.breaker.fail(host)
            return FetchResult(ok=False, url=url, error="取数超时（节点可能不稳）")
        except (OSError, http.client.HTTPException) as e:
            self.breaker.fail(host)
            return FetchResult(ok=False, url=url, error=f"{type(e).__name__}: {e}")
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

    def fetch_text(self, url: str, **kw) -> Dict[str, object]:
        """给 Agent 用的一步到位结果（永远是可 JSON 化的 dict）。"""
        r = self.fetch(url, **kw)
        out: Dict[str, object] = {
            "ok": r.ok, "url": url, "status": r.status,
            "content_type": r.content_type, "bytes": len(r.body),
        }
        if r.error:
            out["error"] = r.error
        if r.ok:
            out["text"] = r.text if len(r.body) <= 512 * 1024 else r.text[:512 * 1024]
            out["truncated"] = len(r.body) > 512 * 1024
        return out

    # ---------- HTML 改写 ----------
    def rewrite_html(self, html: str, base_url: str, chrome: bool = True) -> str:
        """改写相对链接，并在 chrome=True 时挂右下角浮标。

        浮标会占用页面右下角，与"外壳页"顶部那条信息重复 —— 装进 iframe 时
        传 chrome=False，避免同一件事在页面上说两遍。
        """
        if not html:
            return html
        out = _ATTR_RE.sub(lambda m: self._rewrite_attr(m, html, base_url), html)
        if not _BASE_RE.search(out):
            base_tag = f'<base href="{_attr_escape(base_url)}">'
            if _HEAD_RE.search(out):
                out = _HEAD_RE.sub(lambda m: m.group(1) + base_tag, out, count=1)
            else:
                out = base_tag + out
        if self.ui and chrome:
            bar = self._bar(base_url)
            if _BODY_RE.search(out):
                out = _BODY_RE.sub(lambda m: m.group(1) + bar, out, count=1)
            else:
                out = bar + out
        return out

    def _rewrite_attr(self, m: "re.Match[str]", html: str, base_url: str) -> str:
        name, quote, value = m.group(1), m.group(2), m.group(3)
        v = value.strip()
        if not v or v.startswith(_SKIP_PREFIX) or "{{" in v:
            return m.group(0)
        tag = _tag_before(html, m.start())
        endpoint = "/go/raw" if tag in _RAW_ATTR_TAGS else "/go"
        absolute = urljoin(base_url, v)
        if not absolute.lower().startswith(("http://", "https://")):
            return m.group(0)
        return f'{name}={quote}{endpoint}?url={_q(absolute)}{quote}'

    def _bar(self, base_url: str) -> str:
        safe = _attr_escape(base_url)
        host = urlsplit(base_url).netloc or base_url
        return (
            '<div id="relay-bar" style="position:fixed;right:14px;bottom:14px;z-index:2147483647;'
            'font:12px/1.6 -apple-system,Segoe UI,Roboto,sans-serif;background:rgba(17,19,26,.92);'
            'color:#e8e8ee;border:1px solid rgba(255,255,255,.12);border-radius:10px;'
            'padding:8px 11px;box-shadow:0 6px 22px rgba(0,0,0,.35);backdrop-filter:blur(8px);'
            'max-width:46ch">'
            '<b style="color:#a596ff">经 Relay 代理</b> '
            f'<span style="opacity:.62;word-break:break-all">{_attr_escape(host)}</span><br>'
            f'<a href="{safe}" target="_blank" rel="noreferrer" '
            'style="color:#8ab4ff;text-decoration:none">原始页面</a>'
            '<span style="opacity:.35"> · </span>'
            '<a href="/" style="color:#8ab4ff;text-decoration:none">控制台</a>'
            '<span style="opacity:.35"> · JS 重的站点可能显示不全</span>'
            "</div>"
        )


def _tag_before(html: str, pos: int) -> str:
    """找出属性所属标签名（往前找最近的 <tag）。"""
    head = html[max(0, pos - 400):pos]
    last = None
    for m in _TAG_RE.finditer(head):
        last = m.group(1).lower()
    return last or ""


def _q(s: str) -> str:
    from urllib.parse import quote
    return quote(s, safe="")


def _attr_escape(s: str) -> str:
    return (s.replace("&", "&amp;").replace('"', "&quot;")
             .replace("<", "&lt;").replace(">", "&gt;"))


def pac_script(proxy_host: str, proxy_port: int) -> str:
    """浏览器 PAC：本机/内网直连，其余走 Relay。"""
    return f"""// Relay PAC · 内网直连，其余经本地代理
var RELAY = "PROXY {proxy_host}:{proxy_port}; DIRECT";

function FindProxyForURL(url, host) {{
  if (isPlainHostName(host)) return "DIRECT";
  if (shExpMatch(host, "127.*") || shExpMatch(host, "10.*") ||
      shExpMatch(host, "192.168.*") || shExpMatch(host, "localhost")) return "DIRECT";
  if (/^172\\.(1[6-9]|2\\d|3[01])\\./.test(host)) return "DIRECT";
  if (shExpMatch(host, "*.local") || shExpMatch(host, "*.lan")) return "DIRECT";
  return RELAY;
}}
"""
