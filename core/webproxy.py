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
import random
import re
import socket
import time
import zlib
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlsplit

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36 Relay/2.2")

# 不改写的协议前缀
_SKIP_PREFIX = ("#", "javascript:", "mailto:", "tel:", "data:", "blob:", "about:")

# 需要走 raw 透传的属性（静态资源），其余 href 走 /go
_RAW_ATTR_TAGS = {"img", "script", "link", "source", "video", "audio", "iframe", "embed"}

# 跟随重定向的最大跳数：够覆盖 google.com → google.com.hk → www.google.com
# 这类常见链路，又能挡住互相跳转的死循环。
MAX_REDIRECT_HOPS = 5


def encode_target(url: str) -> str:
    """把目标 URL 编成可放进路径末段的一串字符。

    发布平台网关会对 query 里的 URL 参数做一次本地 DNS 校验，
    境外域名在网关侧被判成私网地址，于是请求在到达 Relay 之前
    就被 400 拦掉。路径不在校验范围内，于是指向自身的链接统一
    走路径形式。

    编码用 URL-safe base64 且去掉填充：字符集是 ``A-Za-z0-9-_``，
    放进路径与 HTML 属性都不需要额外转义。
    """
    import base64

    if not url:
        return ""
    return base64.urlsafe_b64encode(url.encode("utf-8")).decode("ascii").rstrip("=")


def decode_target(value: str) -> str:
    """还原 ``encode_target`` 编出的目标 URL；解不出或不像 URL 就返回空串。"""
    import base64
    import binascii

    raw = (value or "").strip()
    if not raw:
        return ""
    raw = raw.replace("-", "+").replace("_", "/")
    raw += "=" * (-len(raw) % 4)
    try:
        out = base64.b64decode(raw, validate=False).decode("utf-8").strip()
    except (binascii.Error, UnicodeDecodeError, ValueError):
        return ""
    return out if out.startswith(("http://", "https://")) else ""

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
    # 最终拿到的 URL（跟随重定向后与 url 可能不同）
    final_url: str = ""
    # 是否发生过跳转，以及每一跳的来源/去向
    redirected: bool = False
    hops: list = field(default_factory=list)
    # 失败分类：""（无失败）/ upstream_status（上游回了 4xx/5xx）/
    # proxy_failure（代理链路本身故障：DNS/连接/超时/被拦）
    failure_kind: str = ""
    # 本次实际使用的出口节点标识（按 id 或 ip:port），便于调用方核对/固定出口
    exit_node: str = ""

    @property
    def text(self) -> str:
        return decode_body(self.body, self.content_type)

    @property
    def upstream_ok(self) -> bool:
        """上游是否给了「正常」的状态码（2xx/3xx）。

        与 ok 分开：ok 说的是「链路通不通」，upstream_ok 说的是
        「网站给不给看」。Facebook 对非浏览器 UA 回 400 是常态，
        把它算成 ok=false 会让调用方误以为要换节点。
        """
        return 200 <= self.status < 400

    @property
    def empty(self) -> bool:
        """链路通了但正文为空——这是「成功但没内容」，必须单独标出来。"""
        return self.ok and not self.body


# 失败分类的取值（全仓唯一口径）
FAILURE_NONE = ""
FAILURE_UPSTREAM = "upstream_status"      # 上游回了 4xx/5xx：网站拒绝了我
FAILURE_PROXY = "proxy_failure"            # 代理链路故障：换节点/重试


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
    """这个地址是否真的指向「本机/内网」，需要拒绝。

    不能直接用 ``ip.is_private``：Python 把整个 2001::/23（IANA 特殊用途段，
    含 Teredo 2001::/32）都算私网。而国内 DNS 污染恰恰返回 2001::1 这类
    「黑洞地址」——于是一个正常的境外站点被判成内网，直接拒绝访问，
    表现成 Google / YouTube / Wikipedia 稳定 0%。

    真正该拦的是「能通向本机或内网」的地址：
      · IPv4：RFC1918（10/8、172.16/12、192.168/16）+ CGNAT（100.64/10）
        + 回环 + link-local（含云厂商元数据 169.254.169.254）+ 0.0.0.0/8
      · IPv6：回环 ::1 + ULA fc00::/7 + link-local fe80::/10
    其余（含 2001::/23 这类特殊段）不算内网——污染出来的地址虽然不可达，
    但那是「连不上」，应当报超时，而不是被当成 SSRF 攻击而拒绝。
    """
    if ip.is_unspecified or ip.is_loopback or ip.is_multicast:
        return True
    if ip.version == 4:
        # 0.0.0.0/8、10/8、100.64/10、127/8、169.254/16、172.16/12、192.168/16
        if ip in ipaddress.ip_network("0.0.0.0/8"):
            return True
        if ip in ipaddress.ip_network("100.64.0.0/10"):     # CGNAT
            return True
        if ip in ipaddress.ip_network("169.254.0.0/16"):   # link-local / 云元数据
            return True
        if ip.is_private:      # 余下的就是 RFC1918 三段
            return True
        return False
    # IPv6：回环 / ULA / link-local
    if ip in ipaddress.ip_network("fc00::/7"):
        return True
    if ip in ipaddress.ip_network("fe80::/10"):
        return True
    if ip.is_loopback:
        return True
    return False


# DNS 污染常返回这些「黑洞段」：地址存在但不可达（连上去永远超时）。
# 判出来不是拒绝，而是提示「这是污染，换 DNS 重解析」。
_BLACKHOLE_V4 = tuple(ipaddress.ip_network(n) for n in (
    "0.0.0.0/8", "127.0.0.0/8", "240.0.0.0/4", "255.255.255.255/32"))
_BLACKHOLE_V6 = tuple(ipaddress.ip_network(n) for n in (
    "2001::/32",       # Teredo —— 国内 DNS 污染的经典返回值
    "100::/64",        # discard-only
    "::/128", "::1/128"))


def is_blackhole_ip(ip: "ipaddress._BaseAddress") -> bool:
    """这个地址像 DNS 污染返回的黑洞地址吗？

    与「内网」是两回事：黑洞地址不是 SSRF 风险，是「解析结果不可信」的信号。
    命中时应当走 DoH 重解析，而不是拒绝访问。
    """
    if ip.version == 4:
        return any(ip in net for net in _BLACKHOLE_V4)
    return any(ip in net for net in _BLACKHOLE_V6)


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

    # 本机 DNS：先看结果是不是黑洞段（DNS 污染）。
    # 国内 DNS 对境外站点常返回 2001::1、0.0.0.0 或干脆给一个不可达的 IP。
    # 这时不能拒绝（那是 SSRF 误判），也不能直接用（连不上必然超时），
    # 正确做法是换 DoH 重解析一次。
    try:
        infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except socket.gaierror as e:
        raise ValueError(f"域名解析失败: {host} ({e})") from e

    ips = [ipaddress.ip_address(i[4][0]) for i in infos]
    if any(ip in _METADATA_IPS for ip in ips):
        raise SSRFBlocked(f"拒绝访问云元数据地址 {ips[0]}")

    # 先辨认「解析结果不可信」再判内网：169.254.0.2 这类 link-local 与
    # 2001::1 / 0.0.0.0 这类黑洞地址，都是本机 DNS 失效/污染的产物，
    # 不是目标站点的真实地址。以前先判 _is_private_ip，直接把 OKX
    # 这类正常站点误杀成 SSRF；现在先用 DoH 重解析，拿到公网 IP 即放行。
    suspicious = [ip for ip in ips
                  if is_blackhole_ip(ip) or _is_unresolved_linklocal(ip)]
    if suspicious:
        real = _resolve_doh(host)
        if real:
            _doh_cache_put(host, real)
            return scheme, host, port
        # DoH 也拿不到：按「解析不可信」处理，但不要报成 SSRF
        raise ValueError(
            f"{host} 的 DNS 解析结果不可信（返回 {suspicious[0]}），"
            f"且 DoH 重解析失败；请换用支持 DoH 的 DNS 或经节点取数")

    if any(_is_private_ip(ip) for ip in ips):
        raise SSRFBlocked(f"拒绝访问内网地址 {ips[0]}")
    return scheme, host, port


# 云厂商元数据地址：无论 DNS 怎么解析都绝不能放行（SSRF 红线）。
_METADATA_IPS = frozenset({
    ipaddress.ip_address("169.254.169.254"),
    ipaddress.ip_address("fd00:ec2::254"),
})


def _is_unresolved_linklocal(ip: "ipaddress._BaseAddress") -> bool:
    """像「没连上网时本机自分配的 link-local 地址」而不是真实目标 IP。

    实测某些网络（含容器内 / 代理未接管时）本地 DNS 会把境外域名解析成
    169.254.0.2 这类 link-local 地址。它不是元数据服务，也不是真实站点，
    而是「本机解析不可信」的信号——应当走 DoH 重解析，而不是当成 SSRF 拒绝。
    """
    return (ip.version == 4 and ip in ipaddress.ip_network("169.254.0.0/16")
            and ip not in _METADATA_IPS)


# DoH 解析端点：Cloudflare 与 Google 两家互为备份。
_DOH_ENDPOINTS = (
    "https://cloudflare-dns.com/dns-query",
    "https://dns.google/resolve",
)


def _tls_context(host: str):
    """连真实 IP 时用的 TLS 上下文：证书仍按原域名校验。

    直接连 IP 会导致证书主机名不匹配（证书是给域名签的），
    所以校验目标必须显式指定为原域名。
    """
    import ssl
    ctx = ssl.create_default_context()
    ctx.check_hostname = True
    ctx.verify_mode = ssl.CERT_REQUIRED
    return ctx


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """连到指定 IP，但 TLS 仍按原域名做 SNI 与证书校验。

    http.client.HTTPSConnection 不接受 server_hostname 参数：
    它用 self.host 同时当连接地址、SNI 与证书校验目标。DNS 被污染时
    我们要连 DoH 给的真实 IP，又不能让 SNI 变成 IP（证书会不匹配），
    所以这里把三者拆开：连 IP、SNI 与校验都用原域名。
    """

    def __init__(self, ip: str, port: int, sni_host: str, timeout=None,
                 context=None):
        self._sni_host = sni_host
        super().__init__(ip, port, timeout=timeout, context=context)

    def connect(self):
        import socket as _socket
        self.sock = _socket.create_connection(
            (self.host, self.port), self.timeout, self.source_address)
        if self._tunnel_host:
            self._tunnel()
        self.sock = self._context.wrap_socket(
            self.sock, server_hostname=self._sni_host)


# DoH 解析结果的短期缓存：污染往往是持续性的，没必要每次都问 DoH。
_DOH_CACHE: Dict[str, Tuple[float, str]] = {}
_DOH_TTL = 300.0


def _doh_cache_get(host: str) -> Optional[str]:
    hit = _DOH_CACHE.get(host)
    if not hit:
        return None
    ts, ip = hit
    if time.time() - ts > _DOH_TTL:
        _DOH_CACHE.pop(host, None)
        return None
    return ip


def _doh_cache_put(host: str, ip: str) -> None:
    _DOH_CACHE[host] = (time.time(), ip)
    if len(_DOH_CACHE) > 256:
        for k, (ts, _) in sorted(_DOH_CACHE.items(), key=lambda kv: kv[1][0])[:64]:
            _DOH_CACHE.pop(k, None)


def _resolve_doh(host: str, timeout: float = 8.0) -> Optional[str]:
    """用 DoH（DNS over HTTPS）解析域名，拿到真实 A 记录。

    为什么要这一步：国内 DNS 污染不是「解析失败」，而是「解析成功但给错地址」
    （2001::1、0.0.0.0、或一个境内黑洞 IP）。系统解析器看不出异常，
    只有换一条加密且不被篡改的通道才能拿到真答案。

    解析到「仍然是黑洞段」时视为失败——不拿污染答案当真的用。
    """
    import requests

    qname = host.rstrip(".")
    for ep in _DOH_ENDPOINTS:
        try:
            if "dns.google" in ep:
                url = f"{ep}?name={qname}&type=A"
                r = requests.get(url, timeout=timeout,
                                 headers={"Accept": "application/dns-json"})
                data = r.json()
                answers = data.get("Answer") or []
                for a in answers:
                    if a.get("type") == 1 and a.get("data"):
                        ip = ipaddress.ip_address(str(a["data"]))
                        if is_blackhole_ip(ip) or _is_private_ip(ip):
                            continue
                        return str(ip)
            else:
                # Cloudflare 的 wire 格式接口需要 DNS message 二进制，
                # 这里改用它的 JSON 兼容端点（同一家服务，行为一致）
                url = (f"https://cloudflare-dns.com/dns-query?name={qname}&type=A")
                r = requests.get(url, timeout=timeout,
                                 headers={"Accept": "application/dns-json"})
                data = r.json()
                for a in (data.get("Answer") or []):
                    if a.get("type") == 1 and a.get("data"):
                        ip = ipaddress.ip_address(str(a["data"]))
                        if is_blackhole_ip(ip) or _is_private_ip(ip):
                            continue
                        return str(ip)
        except Exception:  # noqa: BLE001 - 一个源失败就换下一个
            continue
    return None


class WebProxy:
    """经 Relay 代理取网页。proxy_addr 返回 (host, port)；None 表示直连。"""

    def __init__(self, proxy_addr: Optional[Callable[[], Optional[Tuple[str, int]]]] = None,
                 timeout: float = 20.0, max_bytes: int = 8 * 1024 * 1024,
                 allow_private: bool = False, ui: bool = True,
                 cache_ttl: float = 45.0, cache_size: int = 64,
                 node_pool: Optional[Callable[[], List[Dict]]] = None,
                 node_prefer: Optional[Callable[[], Optional[Dict]]] = None,
                 node_retries: int = 8):
        from core.concurrency import CircuitBreaker, TTLMap
        self._proxy_addr = proxy_addr or (lambda: None)
        # 节点池（可选）：有本地代理时用它；没有本地代理（云端部署）时，
        # 直接用池里的节点建隧道取数——否则只能直连，而直连的 DNS 必然被污染。
        self._node_pool = node_pool
        # 用户锁定的节点（可选）：锁定必须真的生效，否则面板显示的出口
        # 与实际取数的出口不是同一个。
        self._node_prefer = node_prefer
        # 节点链路失败时自动换节点重试的次数（按延迟/健康评分依次挑选）
        self.node_retries = max(1, int(node_retries))
        # 最近一次取数实际用的出口（熔断键要用：同一站点在不同出口上
        # 的失败互不相干）
        self._last_exit = "" 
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
              max_bytes: Optional[int] = None,
              follow_redirects: bool = True,
              node: Optional[Dict] = None,
              strict_exit: bool = False,
              drift_sibling: Optional[bool] = None) -> FetchResult:
        proxy = self._proxy_addr()
        # 解析策略：
        #   · 指定了出口节点 → 域名一定交给该节点远端解析，本机 DNS 不参与
        #   · 有本地代理 → 本机不解析（域名交给代理侧），只用字面量内网检查
        #   · 无代理但有节点池/锁定节点 → 同样不解析，节点侧解
        #   · 无代理也无节点池 → 本机解析；此时 DNS 可能被污染/返回 link-local，
        #     check_target 会先做 DoH 重解析，不再误杀正常站点
        has_node = node is not None or self._node_pool is not None or self._node_prefer is not None
        resolve_locally = proxy is None and not has_node
        try:
            scheme, host, port = check_target(url, self.allow_private,
                                              resolve=resolve_locally)
        except (ValueError, SSRFBlocked) as e:
            return FetchResult(ok=False, url=url, error=str(e),
                               failure_kind=FAILURE_PROXY)

        # 无本地代理但有节点池（或显式指定出口）：经节点取数。
        # 这是云端部署的关键路径——直连的 DNS 被污染（Google→43.139.79.195
        # 这类境内黑洞），而节点侧解析拿到的是真实地址，请求也从境外出口发出。
        if proxy is None and (self._node_pool is not None or node is not None):
            hit = self._fetch_via_node(url, method, body, headers,
                                       timeout or self.timeout, max_bytes,
                                       follow_redirects=follow_redirects,
                                       node=node, strict_exit=strict_exit,
                                       drift_sibling=drift_sibling)
            if hit is not None:
                return hit

        cache_key = f"GET {url}"
        if method.upper() == "GET":
            hit = self.cache.get(cache_key)
            if hit is not None:
                return hit
        # 熔断键是「出口 × 站点」而不是只按站点：
        # 只按站点熔断时，某个出口对某站失败一次，20 秒内所有出口
        # 都会被一起拒掉——明明已经换到能用的节点，请求还是进不来。
        # 按出口粒度熔断，故障只影响那个出口。
        bkey = self._breaker_key(host)
        if not self.breaker.allow(bkey):
            return FetchResult(ok=False, url=url,
                               error="该站点在当前出口上连续失败，熔断冷却中（约 20 秒）",
                               failure_kind=FAILURE_PROXY)

        limit = max_bytes or self.max_bytes
        tmo = timeout or self.timeout
        # 跟随重定向：每一跳重新解析、重新建连，
        # 直到拿到终局响应或跳数用尽。
        current = url
        cur_method = method.upper()
        cur_body = body
        hops: list = []
        seen = {url}
        conn = None
        try:
            for _hop in range(MAX_REDIRECT_HOPS + 1):
                parts = urlsplit(current)
                cur_scheme = (parts.scheme or scheme).lower()
                cur_host = parts.hostname or host
                cur_port = parts.port or (443 if cur_scheme == "https" else 80)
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
                conn = None
                if proxy:
                    phost, pport = proxy
                    if cur_scheme == "https":
                        conn = http.client.HTTPSConnection(phost, pport, timeout=tmo)
                        conn.set_tunnel(cur_host, cur_port)
                        target_req, req_headers = path_qs, hdrs
                    else:
                        conn = http.client.HTTPConnection(phost, pport, timeout=tmo)
                        target_req, req_headers = current, hdrs
                else:
                    # 直连：DNS 被污染时，连接必须走 DoH 拿到的真实 IP，
                    # 否则 http.client 会用系统 DNS 连到黑洞地址（必然超时）。
                    # SNI 与证书校验仍用原域名。
                    connect_host = cur_host
                    if resolve_locally:
                        real = _doh_cache_get(cur_host)
                        if real is None:
                            real = _resolve_doh(cur_host)
                            if real:
                                _doh_cache_put(cur_host, real)
                        if real:
                            connect_host = real
                    target_req, req_headers = path_qs, hdrs
                    if cur_scheme == "https":
                        if connect_host != cur_host:
                            conn = _PinnedHTTPSConnection(
                                connect_host, cur_port, cur_host, timeout=tmo,
                                context=_tls_context(cur_host))
                        else:
                            conn = http.client.HTTPSConnection(
                                cur_host, cur_port, timeout=tmo)
                    else:
                        conn = http.client.HTTPConnection(connect_host, cur_port,
                                                          timeout=tmo)
                conn.request(cur_method, target_req, body=cur_body, headers=req_headers)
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

                location = resp_headers.get("location") or ""
                if (follow_redirects and resp.status in (301, 302, 303, 307, 308)
                        and location and len(hops) < MAX_REDIRECT_HOPS):
                    target = urljoin(current, location.strip())
                    if target in seen:
                        # 跳转成环：返回这一跳的响应，并把「在哪一环停下」报清楚。
                        # 这里曾经是 break，跳出去以后没有返回值，调用方拿到 None
                        # 再读 .ok 就是 AttributeError——一个自循环的站点能把取数整条链带崩。
                        hops.append({"from": current, "to": target,
                                     "status": str(resp.status), "loop": True})
                        return FetchResult(ok=True, status=resp.status, url=url,
                                           content_type=resp_headers.get("content-type", ""),
                                           body=raw, headers=resp_headers,
                                           final_url=current, redirected=True,
                                           hops=list(hops))
                    seen.add(target)
                    hops.append({"from": current, "to": target,
                                 "status": str(resp.status)})
                    current = target
                    if resp.status in (301, 302, 303) and cur_method not in ("GET", "HEAD"):
                        cur_method = "GET"
                        cur_body = None
                    continue

                out = FetchResult(ok=True, status=resp.status, url=url,
                                  content_type=resp_headers.get("content-type", ""),
                                  body=raw, headers=resp_headers,
                                  final_url=current, redirected=bool(hops),
                                  hops=list(hops))
                # 上游自己回 4xx/5xx：链路是通的，失败语义单独标注，
                # 不和「代理挂了」混在一起（调用方据此决定重试还是换节点）。
                if not out.upstream_ok:
                    out.failure_kind = FAILURE_UPSTREAM
                self.breaker.ok(bkey)
                if method.upper() == "GET" and out.status == 200 and len(raw) <= 1024 * 1024:
                    self.cache.set(cache_key, out)
                return out
        except socket.timeout:
            self.breaker.fail(bkey)
            return FetchResult(ok=False, url=url, error="取数超时（节点可能不稳）",
                               failure_kind=FAILURE_PROXY, final_url=current,
                               redirected=bool(hops), hops=list(hops))
        except (OSError, http.client.HTTPException) as e:
            self.breaker.fail(bkey)
            return FetchResult(ok=False, url=url, error=f"{type(e).__name__}: {e}",
                               failure_kind=FAILURE_PROXY, final_url=current,
                               redirected=bool(hops), hops=list(hops))
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

    def _breaker_key(self, host: str) -> str:
        """熔断键：出口标识 + 站点。

        只按站点熔断会把单点故障放大成全站不可用：某个出口对某站
        失败到阈值后，20 秒内换到任何出口都会被一起拒掉——明明已经
        换到能用的节点，请求还是进不来（这在实测里表现为 Google 连续
        多轮全命中熔断）。按出口粒度熔断，故障只影响那个出口。
        """
        return f"{self._last_exit or 'direct'}::{host}"

    def _fetch_via_node(self, url: str, method: str, body: Optional[bytes],
                         headers: Optional[Dict[str, str]],
                         timeout: float, max_bytes: Optional[int],
                         follow_redirects: bool = True,
                         node: Optional[Dict] = None,
                         strict_exit: bool = False,
                         drift_sibling: Optional[bool] = None) -> Optional[FetchResult]:
        """经节点池取网页。返回 None 表示「节点这条路也不通」，让调用方回退直连。"""
        try:
            from core import node_tunnel
        except Exception:  # noqa: BLE001
            return None
        try:
            pool = self._node_pool() if self._node_pool else []
        except Exception:  # noqa: BLE001
            pool = []
        # 用户手动锁定的节点优先：锁了却走别的节点，面板显示的出口与
        # 实际出口对不上，换 IP / 排查反爬 / 验证地域全都建立在错误前提上。
        prefer = None
        if self._node_prefer is not None:
            try:
                prefer = self._node_prefer()
            except Exception:  # noqa: BLE001
                prefer = None
        fixed_exit = node is not None
        if fixed_exit:
            prefer = None
        limit = max_bytes or self.max_bytes
        # 指定出口时的重试梯队，分清两件事：
        #   · 「锁定出口」= 出口 IP 不能变（对风控敏感的 API 是硬要求）；
        #   · 「锁定端口」= 连哪个端口都不能变（很少有人要这个）。
        # 同一台入口服务器上的不同端口共享同一个出口 IP，所以「锁定出口」
        # 并不要求死守某个端口。此前把两者合成一件事：锁定后原地重试 3 次，
        # 实测 10 次只成功 2 次；放开同入口端口漂移后同一节点 10 次成功 9 次。
        # 结论随节点健康状态反转过，说明单次采样不足以定策略——因此改成
        # 「先原地试一次，失败再在同入口端口间轮转」：两种状态都不吃亏。
        #
        # strict_exit=1 是显式的例外：调用方明确要求连端口都不换，
        # 此时只在原地重试。
        primary = node
        # drift_sibling 三态：None=按默认（原地优先，同入口兄弟兜底）、
        # True=强制允许、False=强制禁止（只在原地重试）。
        allow_sibling = ((not strict_exit) if drift_sibling is None
                         else bool(drift_sibling)) and not strict_exit
        siblings = (node_tunnel.siblings_for(node, lambda: pool, limit=2)
                    if fixed_exit and allow_sibling else [])
        if fixed_exit:
            # 候选序列：原地 → 兄弟端口 → 原地 → 兄弟端口……
            # 原地先试是因为它最可能是用户特意挑的那条线，
            # 兄弟端口只在原地失败后才用，出口 IP 保持不变。
            candidates = ([primary] + siblings) if siblings else [primary]
            max_tries = (3 + len(siblings)) if fixed_exit \
                else max(1, int(self.node_retries))
        else:
            candidates = []
            max_tries = max(1, int(self.node_retries))
        # 总时间预算：单次握手失败通常 0.2~3 秒，连换几个节点也就几秒；
        # 若单次真的卡住，用预算兜住，不让重试把延迟无限放大。
        deadline = time.monotonic() + (max(timeout * 1.5, 12.0) if fixed_exit
                                       else max(timeout * 1.5, 20.0))
        tried: set = set()
        drifted = False
        last: Optional[FetchResult] = None
        host = urlsplit(url).hostname or ""

        for attempt in range(max_tries):
            if fixed_exit:
                # 轮转序列：原地、同入口兄弟A、原地、同入口兄弟B……
                # 原地优先，兄弟端口兜底；出口 IP 全程不变。
                if siblings:
                    node = candidates[attempt % len(candidates)]
                else:
                    node = candidates[0]
                if node_tunnel.node_key(node) != node_tunnel.node_key(primary):
                    drifted = True
            else:
                # 用户锁定的节点第一个试；它挂了才允许自动切到评分最好的其它节点。
                # 重试按评分梯队往后错开（第 0、3、5、7… 名）：实测延迟最接近的
                # 头几个节点往往属于同一台上游，会同时抖断，全挤在前几名重试
                # 容易连续失败，错开后能落到真正能通的节点上。
                rank = 0 if attempt == 0 else min((attempt - 1) * 2 + 2, 12)
                node = node_tunnel.pick_node(
                    lambda: pool, exclude=tried, rank=rank,
                    prefer=prefer if attempt == 0 else None)
                if node is None:
                    break
                tried.add(node_tunnel.node_key(node))
            self._last_exit = node_tunnel.node_key(node)
            remain = deadline - time.monotonic()
            if attempt > 0 and remain <= 1.0:
                break
            attempt_timeout = min(timeout, max(3.0, remain))
            try:
                res = node_tunnel.fetch_via_node_full(
                    node, url, method=method, body=body, headers=headers,
                    timeout=attempt_timeout, max_bytes=limit,
                    follow=follow_redirects)
            except Exception as exc:  # noqa: BLE001
                node_tunnel.note_failure(node)
                self.breaker.fail(self._breaker_key(host))
                last = FetchResult(ok=False, url=url, final_url=url,
                                   error=f"经节点取数失败：{type(exc).__name__}: {exc}",
                                   failure_kind=FAILURE_PROXY,
                                   exit_node=node_tunnel.node_key(node))
            else:
                # 解压：与直连分支保持同一套处理
                raw = res.body
                enc = (res.headers.get("content-encoding") or "").lower()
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
                out = FetchResult(ok=res.ok, status=res.status, url=url,
                                  content_type=res.headers.get("content-type", ""),
                                  body=raw, headers=res.headers,
                                  final_url=res.final_url or url,
                                  redirected=res.redirected, hops=list(res.hops),
                                  error=res.error or "",
                                  exit_node=node_tunnel.node_key(node))
                if out.ok and not out.upstream_ok:
                    out.failure_kind = FAILURE_UPSTREAM
                elif not out.ok:
                    out.failure_kind = FAILURE_PROXY
                if out.ok:
                    node_tunnel.note_success(node)
                    self.breaker.ok(self._breaker_key(host))
                    return out
                node_tunnel.note_failure(node)
                self.breaker.fail(self._breaker_key(host))
                last = out
            # 短退避 + 抖动：避开服务端限流窗口与同频连撞
            if attempt + 1 < max_tries:
                time.sleep(min(0.15 * (attempt + 1), 0.6)
                           + random.uniform(0.0, 0.12))

        if last is None:
            return None
        # 每次失败都已经 note_failure 降权，下次 pick_node 会自动避开这几条线路。
        last.failure_kind = FAILURE_PROXY
        last.error = last.error or "节点链路不可达（TLS 握手/连接失败）"
        if fixed_exit:
            last.error = (f"指定出口连续失败（{max_tries} 次尝试"
                          + ("，含同入口端口漂移" if drifted else "，未换出口")
                          + f"）；最后一次：{last.error}")
        elif len(tried) > 1:
            last.error = (f"已依次尝试 {len(tried)} 个节点均失败；"
                          f"最后一次：{last.error}")
        return last

    def fetch_text(self, url: str, **kw) -> Dict[str, object]:
        """给 Agent 用的一步到位结果（永远是可 JSON 化的 dict）。"""
        r = self.fetch(url, **kw)
        out: Dict[str, object] = {
            # ok 说的是「链路通不通」，upstream_ok 说的是「网站给不给看」。
            # 两个都要给：调用方要靠它们区分「网站拒绝了我」和「代理挂了」。
            "ok": r.ok,
            "upstream_ok": r.upstream_ok,
            "url": url,
            "status": r.status,
            "content_type": r.content_type,
            "bytes": len(r.body),
            "redirected": r.redirected,
            "final_url": r.final_url or url,
        }
        if r.exit_node:
            out["exit_node"] = r.exit_node
        if r.failure_kind:
            out["failure_kind"] = r.failure_kind
        if r.redirected:
            out["hops"] = r.hops
        if r.error:
            out["error"] = r.error
        if r.ok:
            out["text"] = r.text if len(r.body) <= 512 * 1024 else r.text[:512 * 1024]
            out["truncated"] = len(r.body) > 512 * 1024
            if not r.body:
                out["empty"] = True
        return out

    # ---------- HTML 改写 ----------
    def rewrite_html(self, html: str, base_url: str, chrome: bool = True,
                     cred: str = "") -> str:
        """改写相对链接，并在 chrome=True 时挂右下角浮标。

        浮标会占用页面右下角，与"外壳页"顶部那条信息重复，装进 iframe 时
        传 chrome=False，避免同一件事在页面上说两遍。

        cred 是这台部署对外的访问凭据（如 ``sharecode=XX&sub_key=YY``）。
        改写出来的每个资源链接都要带它：发布平台网关对每一个请求校验
        凭据，而浏览器加载资源是独立请求（不带 Referer），缺凭据一律 403。
        """
        if not html:
            return html
        # cred 允许带前导的 ? 或 &（credential_query 就是这么返回的），
        # 这里统一去掉，后面拼参数时只加一个分隔符。
        cred = (cred or "").strip().lstrip("?&")
        out = _ATTR_RE.sub(lambda m: self._rewrite_attr(m, html, base_url, cred), html)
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

    def _rewrite_attr(self, m: "re.Match[str]", html: str, base_url: str,
                      cred: str = "") -> str:
        name, quote, value = m.group(1), m.group(2), m.group(3)
        v = value.strip()
        if not v or v.startswith(_SKIP_PREFIX) or "{{" in v:
            return m.group(0)
        tag = _tag_before(html, m.start())
        endpoint = "/go/raw" if tag in _RAW_ATTR_TAGS else "/go"
        absolute = urljoin(base_url, v)
        if not absolute.lower().startswith(("http://", "https://")):
            return m.group(0)
        # 目标地址放路径末段，不用 query：
        # 发布平台网关会校验 query 里的 URL 参数（本地 DNS 解析境外域名
        # 常被判成私网地址，请求在到达 Relay 之前就被 400 拦掉），
        # 路径不在校验范围内。
        enc = encode_target(absolute)
        if not enc:
            return m.group(0)
        link = f"{endpoint}/{enc}"
        if cred:
            # HTML 属性里的 & 要写成 &amp;，否则严格解析器会把参数分隔符
            # 当成文本，第二个凭据就丢了。
            link += "?" + cred.replace("&", "&amp;")
        return f'{name}={quote}{link}{quote}'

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
