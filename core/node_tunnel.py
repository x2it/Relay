# -*- coding: utf-8 -*-
"""从节点池直接建隧道取网页（不依赖本地代理进程）。

为什么需要它：云端部署没有本地代理进程，``web.fetch`` 只能直连——
而直连意味着本机 DNS 参与解析。国内 DNS 对境外站点返回的是
「解析成功但给错地址」（2001::1、0.0.0.0、或境内黑洞 IP），
于是 Google / YouTube / Wikipedia 稳定 0%，而且错误信息还会被
SSRF 防护误判成「拒绝访问内网地址」。

节点池里明明有可用节点，只是没被取数链路用上。这个模块把两者接起来：
直接拿节点建隧道，DNS 由节点侧解析（本机污染不影响），
请求也真正从境外出口发出。

它与本地代理的区别：本地代理是「常驻进程 + 端口」，适合浏览器接 PAC；
这里是一次性建连，适合 Agent 按需取一次内容。
"""
from __future__ import annotations

import ssl
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

from core.protocols import connect_proxy, tls_over_stream

# 隧道复用的等待：一条隧道建一次、取完即弃，不长期占用节点。
TUNNEL_TIMEOUT = 15.0

# 跟随重定向的上限。浏览器默认最多 20 跳，但那是给整条导航链的；
# 取数接口只要够拿到最终内容就行，5 跳足够覆盖
# google.com → google.com.hk → www.google.com 这类常见链路，
# 又能挡住「互相跳转的死循环」。
MAX_REDIRECTS = 5

# 需要跟随的状态码：301/302/303/307/308。
# 303 之后一定是 GET；301/302 对 POST 也按浏览器惯例降级成 GET
# （浏览器对 301/302 的 POST 就是转成 GET）。
REDIRECT_STATUS = (301, 302, 303, 307, 308)


class NodeTunnel:
    """一条到目标站点的隧道（已建好 TCP/TLS，可直接读写 HTTP）。"""

    def __init__(self, stream, host: str, port: int, node_id: str = ""):
        self._stream = stream
        self.host = host
        self.port = port
        self.node_id = node_id

    def send(self, data: bytes) -> None:
        self._stream.sendall(data)

    def read(self, n: int) -> bytes:
        return self._stream.recv(n)

    def settimeout(self, t: float) -> None:
        try:
            self._stream.settimeout(t)
        except Exception:  # noqa: BLE001
            pass

    def close(self) -> None:
        try:
            self._stream.close()
        except Exception:  # noqa: BLE001
            pass


def builtin_supports(node: Dict) -> bool:
    """内置协议栈能不能处理这个节点。

    内置栈覆盖 ss / vmess / vless(明文或普通 TLS) / trojan。
    **REALITY（vless + reality + xtls-rprx-vision）做不了**：
    它要的是 X25519 密钥交换 + uTLS 指纹伪装，内置栈既没有密钥协商
    也没有指纹伪装，硬连的结果是一句 ``WRONG_VERSION_NUMBER``
    （REALITY 服务端会把鉴权失败的客户端转到一个真实站点，
    TLS 握手回来的不是 TLS 记录）。

    hysteria2 / tuic / ssr 同理，内置栈没有这些协议。
    这类节点必须走 sing-box 内核——也就是说「取数」与「验证」必须
    用同一个内核，否则两边结论会打架（验证说可用、取数说失败）。
    """
    proto = (node.get("protocol") or "").lower()
    cfg = node.get("config") or {}
    if proto in ("hysteria2", "hy2", "tuic", "ssr", "wireguard", "anytls"):
        return False
    if proto == "vless" and (cfg.get("reality") or cfg.get("flow")):
        return False
    return True


# 内核回退用的引擎缓存：节点 id → (引擎, socks 地址, 落盘时刻)
_ENGINE_LOCK = threading.Lock()
_ENGINE_CACHE: Dict[str, Tuple[object, str, float]] = {}
ENGINE_TTL = 180.0


def _engine_for(node: Dict) -> Optional[str]:
    """拿（必要时起）一个内核，返回它的 socks 地址。

    缓存一个节点的结果：起一次内核约 1~2 秒，每次取数都重启会把
    取数接口拖成「每次等两秒」。同一节点连续用就复用。
    """
    key = str(node.get("id") or f"{node.get('ip')}:{node.get('port')}")
    now = time.time()
    with _ENGINE_LOCK:
        hit = _ENGINE_CACHE.get(key)
        if hit and now - hit[2] < ENGINE_TTL:
            return hit[1]
        try:
            from core.engine import SingBoxEngine
        except Exception:  # noqa: BLE001
            return None
        try:
            eng = SingBoxEngine()
            st = eng.start(node)
            if not (st.running and st.socks):
                return None
            socks = st.socks
            _ENGINE_CACHE[key] = (eng, socks, now)
            return socks
        except Exception:  # noqa: BLE001
            return None


def release_engines() -> None:
    """把缓存的内核停掉（进程退出/切换部署时用）。"""
    with _ENGINE_LOCK:
        for eng, _socks, _ts in list(_ENGINE_CACHE.values()):
            try:
                eng.stop()
            except Exception:  # noqa: BLE001
                pass
        _ENGINE_CACHE.clear()


def _fetch_via_engine(node: Dict, url: str, method: str, body: Optional[bytes],
                      headers: Optional[Dict[str, str]], timeout: float,
                      max_bytes: int, max_redirects: int) -> Optional[NodeFetch]:
    """经 sing-box 内核取数：REALITY / hysteria2 这类内置栈做不了的节点走这里。

    走 requests + socks5h：
      · socks5h 表示**域名交给代理侧解析**（节点侧解析），
        本机 DNS 污染不影响；
      · requests 自带重定向处理，final_url / redirected 直接拿得到。
    """
    socks = _engine_for(node)
    if not socks:
        return None
    try:
        import requests
    except Exception:  # noqa: BLE001
        return None
    proxies = {"http": f"socks5h://{socks}", "https": f"socks5h://{socks}"}
    from core.webproxy import UA
    hdrs = {
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en-US;q=0.8",
        "Accept-Encoding": "identity",
    }
    hdrs.update(headers or {})
    try:
        sess = requests.Session()
        sess.max_redirects = max(1, int(max_redirects))
        resp = sess.request(method.upper(), url, data=body, headers=hdrs,
                            proxies=proxies, timeout=timeout,
                            allow_redirects=bool(max_redirects),
                            verify=False, stream=True)
    except Exception as exc:  # noqa: BLE001
        raise OSError(f"经内核取数失败：{type(exc).__name__}: {exc}") from exc
    try:
        # decode_content=True：让 urllib3 负责 chunked 与内容编码，
        # 不把分块头留在正文里（与裸 socket 分支保持同一口径）。
        raw = resp.raw.read(max_bytes + 1, decode_content=True) or b""
    except Exception:  # noqa: BLE001
        try:
            raw = resp.raw.read(max_bytes + 1) or b""
        except Exception:
            raw = b""
    finally:
        try:
            resp.close()
        except Exception:  # noqa: BLE001
            pass
    if len(raw) > max_bytes:
        raw = raw[:max_bytes]
    resp_headers = {k.lower(): v for k, v in resp.headers.items()}
    hops = [{"from": h.url, "to": h.headers.get("location", ""),
             "status": str(h.status_code)} for h in (resp.history or [])]
    return NodeFetch(status=resp.status_code, headers=resp_headers, body=raw,
                     url=url, final_url=str(resp.url or url),
                     redirected=bool(resp.history), hops=hops)


# 节点健康：最近失败过的节点要降权，而不是等它每次都被排到最前面。
# 高并发下 TLS 握手失败是分散发生的（同一节点 30 并发里挂几次），
# 按节点统计比按池统计更能说明「是哪条线路在抖」。
HEALTH_WINDOW = 180.0          # 秒：超过这个窗口的失败不再计权
_GOOD_WINDOW = 120.0           # 秒：这段时间内成功过的节点优先复用（sticky）
_HEALTH: Dict[str, Tuple[float, int]] = {}
_GOOD: Dict[str, float] = {}
_HEALTH_LOCK = threading.Lock()


def node_key(node: Optional[Dict]) -> str:
    if not node:
        return ""
    return str(node.get("id") or f"{node.get('ip')}:{node.get('port')}")


def note_failure(node: Optional[Dict]) -> int:
    """记一次失败，返回窗口内的累计次数。"""
    k = node_key(node)
    if not k:
        return 0
    now = time.time()
    with _HEALTH_LOCK:
        ts, n = _HEALTH.get(k, (0.0, 0))
        if now - ts > HEALTH_WINDOW:
            n = 0
        n += 1
        _HEALTH[k] = (now, n)
        # 一旦失败就撤掉 sticky，避免刚炸过的节点仍被「最近成功」顶到前面
        _GOOD.pop(k, None)
        return n


def note_success(node: Optional[Dict]) -> None:
    k = node_key(node)
    if not k:
        return
    now = time.time()
    with _HEALTH_LOCK:
        _HEALTH.pop(k, None)
        _GOOD[k] = now
        if len(_GOOD) > 256:
            for old in sorted(_GOOD, key=_GOOD.get)[:64]:
                _GOOD.pop(old, None)


def health_fails(node: Optional[Dict]) -> int:
    """窗口内的失败次数（给面板与选路用，过了窗口就归零）。"""
    k = node_key(node)
    if not k:
        return 0
    with _HEALTH_LOCK:
        ts, n = _HEALTH.get(k, (0.0, 0))
    if time.time() - ts > HEALTH_WINDOW:
        return 0
    return n


def recently_good(node: Optional[Dict]) -> bool:
    """这条线路在 sticky 窗口内验证过可用吗？"""
    k = node_key(node)
    if not k:
        return False
    with _HEALTH_LOCK:
        ts = _GOOD.get(k, 0.0)
    return time.time() - ts <= _GOOD_WINDOW


def siblings_for(node: Optional[Dict],
                 pool_getter: Callable[[], List[Dict]],
                 limit: int = 8) -> List[Dict]:
    """找「同一入口服务器、同一凭据」的其他端口节点。

    这批订阅的 24 个节点共用同一服务器域名的不同端口，出口 IP 相同；
    锁定某端口取数时若服务端随机 RST，只在同一入口的其他端口间漂移，
    既显著提高成功率，又不改变出口 IP（对 OKX 这类风控敏感的 API 很重要）。
    """
    if not node:
        return []
    ip = str(node.get("ip") or "")
    proto = str(node.get("protocol") or "")
    if not ip:
        return []
    my_cfg = node.get("config") or {}
    my_auth = (my_cfg.get("method"), my_cfg.get("password"), my_cfg.get("uuid"))
    me = node_key(node)
    try:
        pool = pool_getter() or []
    except Exception:  # noqa: BLE001
        return []
    out = []
    for p in pool:
        if not p.get("alive") or node_key(p) == me:
            continue
        if str(p.get("ip") or "") != ip or str(p.get("protocol") or "") != proto:
            continue
        cfg = p.get("config") or {}
        auth = (cfg.get("method"), cfg.get("password"), cfg.get("uuid"))
        if auth != my_auth:
            continue
        out.append(p)
    out.sort(key=lambda p: (health_fails(p), int(p.get("latency_ms") or 99999)))
    return out[:max(0, limit)]


def reset_health() -> None:
    with _HEALTH_LOCK:
        _HEALTH.clear()
        _GOOD.clear()


def _exclude_set(exclude: Optional[object]) -> set:
    """把 exclude 归一化成节点 key 集合（兼容单个 id 或一批节点）。"""
    if not exclude:
        return set()
    items = [exclude] if isinstance(exclude, (str, int)) else list(exclude)
    out = set()
    for x in items:
        if isinstance(x, dict):
            out.add(node_key(x))
        elif x is not None:
            out.add(str(x))
    return out


def pick_node(pool_getter: Callable[[], List[Dict]],
              exclude: Optional[object] = None,
              prefer: Optional[Dict] = None,
              rank: int = 0) -> Optional[Dict]:
    """从池里挑一个可用节点。

    排序依据：先按是否可用，再按延迟、最后按速度——和界面里的选路口径一致，
    免得「面板推荐的节点」和实际取数用的节点不是同一个。

    ``prefer``：调用方指定的节点（用户手动锁定的那一个）。锁定必须真的生效，
    否则「我锁了 A，取数却走了 B」——面板显示的出口与实际出口对不上，
    换 IP、排查反爬、验证地域全都建立在错误的前提上。
    """
    if prefer:
        if prefer.get("alive") and (not exclude
                                    or node_key(prefer) not in _exclude_set(exclude)):
            return prefer
    nodes = [p for p in pool_getter() if p.get("alive")]
    excluded = _exclude_set(exclude)
    if excluded:
        nodes = [p for p in nodes if node_key(p) not in excluded]
    if not nodes:
        return None
    # 最近挂过的节点排在后面：失败按次加权（每次约等于 3 秒延迟，封顶 60 秒），
    # 但不禁用——它可能只是抖了一下，竞速里输了自然就轮不到它。
    def _score(p: Dict) -> tuple:
        penalty = min(health_fails(p) * 3000, 60000)
        # sticky 排在失败惩罚之后：最近成功过的稳定节点在同分梯队里优先复用，
        # 但一旦失败降权，立刻让位给其它节点。
        return (0 if p.get("https_ok") else 1,
                penalty,
                0 if recently_good(p) else 1,
                int(p.get("latency_ms") or 99999),
                -float(p.get("speed_kbps") or 0.0))
    nodes.sort(key=_score)
    return nodes[min(max(0, int(rank)), len(nodes) - 1)]


# 同时进行的「节点建连 + TLS 握手」上限。
# 实测这批 SS 节点对瞬时并发握手很敏感：并发 4 个取数请求时，
# 同一节点被同时握手会大量返回「TLS 握手期间隧道断开」；
# 顺序请求则接近 100% 成功。这里只限握手阶段，读完正文不受影响。
TUNNEL_CONCURRENCY = 4
PER_NODE_HANDSHAKE = 1
_TUNNEL_SEM = threading.BoundedSemaphore(TUNNEL_CONCURRENCY)
_NODE_SEMS: Dict[str, threading.BoundedSemaphore] = {}
_NODE_SEMS_LOCK = threading.Lock()


def _node_sem(node: Dict) -> threading.BoundedSemaphore:
    """单节点同时只允许一个 TLS 握手。

    实测这批 SS 节点的服务端在收到并发握手时会直接 FIN/RST（表现为
    「TLS 握手期间隧道断开」）。全局信号量的 4 个槽位可能全被同一个节点
    占满，于是既打挂了它又堵住了别的节点；按节点再加一把锁后，4 个槽位
    会分散到不同入口端口，并发吞吐和成功率同时上升。
    """
    k = node_key(node) or f"{node.get('ip')}:{node.get('port')}"
    with _NODE_SEMS_LOCK:
        sem = _NODE_SEMS.get(k)
        if sem is None:
            sem = threading.BoundedSemaphore(PER_NODE_HANDSHAKE)
            _NODE_SEMS[k] = sem
        return sem


def open_tunnel(node: Dict, host: str, port: int,
                timeout: float = TUNNEL_TIMEOUT,
                tls: bool = True) -> NodeTunnel:
    """经一个节点建到 host:port 的隧道。

    域名由节点侧解析（connect_proxy 里传的 host 就是给节点解的），
    所以本机 DNS 污染完全不影响——这正是要的。

    ``tls=False`` 走明文 HTTP（80 端口）。以前这里无条件做 TLS 握手，
    于是 ``http://`` 开头的目标一律握手失败：
    ``SSLError: [SSL: WRONG_VERSION_NUMBER]``——明文服务端回的是 HTTP，
    不是 TLS 记录。这个回归让所有明文目标（httpbin、1.1.1.1、一些只提供
    http 的站点）一律 502，看起来像节点坏了，其实是协议选错了。
    """
    with _TUNNEL_SEM, _node_sem(node):
        raw = connect_proxy(node, host, port, timeout=timeout)
        if not tls:
            return NodeTunnel(raw, host, port, str(node.get("id") or ""))
        try:
            tls_stream = tls_over_stream(raw, host, timeout=timeout, verify_cert=True)
        except ssl.SSLCertVerificationError:
            # 证书不可信：关掉校验重来一次（节点侧 MITM 时常见），
            # 至少先把内容取回来；是否信任由上层判断。
            tls_stream = tls_over_stream(raw, host, timeout=timeout, verify_cert=False)
        except Exception:
            try:
                raw.close()
            except Exception:  # noqa: BLE001
                pass
            raise
        return NodeTunnel(tls_stream, host, port, str(node.get("id") or ""))


@dataclass
class NodeFetch:
    """一次经节点取数的完整结果。"""

    status: int = 0
    headers: Dict[str, str] = field(default_factory=dict)
    body: bytes = b""
    url: str = ""                 # 实际请求的 URL（跟随重定向后会变）
    final_url: str = ""           # 最后一跳的 URL
    redirected: bool = False
    hops: List[Dict[str, str]] = field(default_factory=list)
    error: str = ""

    @property
    def ok(self) -> bool:
        """链路层成功：确实拿到了一个 HTTP 响应。

        注意这里**不**看状态码：上游回 403/404 是「网站拒绝了我」，
        属于另一类语义（failure_kind=upstream_status），不能和
        「代理挂了」（failure_kind=proxy_failure）混成一个布尔值。
        """
        return self.status > 0


def _parse_head(head: bytes) -> Tuple[int, Dict[str, str]]:
    """把 HTTP 响应头拆成 (状态码, 头字典)。"""
    status_line = head.split(b"\r\n", 1)[0].decode("latin-1", "replace")
    parts_sl = status_line.split(" ", 2)
    try:
        status = int(parts_sl[1]) if len(parts_sl) > 1 and parts_sl[1].isdigit() else 0
    except ValueError:
        status = 0
    resp_headers: Dict[str, str] = {}
    for line in head.split(b"\r\n")[1:]:
        if b":" in line:
            k, _, v = line.partition(b":")
            resp_headers[k.decode("latin-1").strip().lower()] = \
                v.decode("latin-1", "replace").strip()
    return status, resp_headers


class _ChunkedDecoder:
    """增量解码 HTTP/1.1 chunked 传输编码。

    裸 socket 取数时看到的是「原始」HTTP 响应：Transfer-Encoding: chunked
    的分块大小行（如 ``74c7\\r\\n``）会混在正文前面。以前直接把 socket 读到的
    字节当正文返回，于是 HTML/JSON 开头带着十六进制脏行、base64 解出的图片
    开头多出 chunk 头（甚至挡住后续的 gzip 解压）。这里按 RFC 7230 逐块剥掉。
    """

    def __init__(self):
        self.buf = b""
        self.out = bytearray()
        self.done = False
        self._state = "size"      # size -> data -> crlf
        self._need = 0

    def feed(self, data: bytes, max_bytes: int) -> None:
        if self.done or not data:
            return
        self.buf += data
        while not self.done:
            if self._state == "size":
                i = self.buf.find(b"\r\n")
                if i < 0:
                    break
                line = self.buf[:i].split(b";", 1)[0].strip()
                self.buf = self.buf[i + 2:]
                try:
                    size = int(line, 16)
                except ValueError:
                    # 遇到非法的分块头：停止解码，不再往正文里塞脏数据
                    self.done = True
                    break
                if size == 0:
                    self.done = True     # 0 长度块 + 尾部 trailer：正文到此结束
                    break
                self._need = size
                self._state = "data"
            elif self._state == "data":
                if len(self.buf) < self._need:
                    break
                room = max(0, max_bytes - len(self.out))
                if room:
                    self.out.extend(self.buf[:min(self._need, room)])
                self.buf = self.buf[self._need:]
                self._state = "crlf"
            else:  # crlf
                if len(self.buf) < 2:
                    break
                if self.buf[:2] == b"\r\n":
                    self.buf = self.buf[2:]
                elif self.buf[:1] == b"\n":
                    self.buf = self.buf[1:]
                self._state = "size"


def _decode_chunked(body: bytes, max_bytes: int) -> Tuple[bytes, bool]:
    """一次性解 chunked 编码，返回 (正文, 是否完整结束)。"""
    dec = _ChunkedDecoder()
    dec.feed(body, max_bytes)
    return bytes(dec.out), dec.done


def _body_complete(headers: Dict[str, str], body_len: int) -> bool:
    """Content-Length 型响应是否已收齐正文。"""
    cl = (headers.get("content-length") or "").strip()
    return cl.isdigit() and body_len >= int(cl)


def _parse_response(raw: bytes, max_bytes: int) -> Tuple[int, Dict[str, str], bytes]:
    """把原始响应字节拆成 (状态码, 头, 正文)，正确解码 chunked / Content-Length。"""
    head, _, body_bytes = raw.partition(b"\r\n\r\n")
    status, resp_headers = _parse_head(head)
    te = (resp_headers.get("transfer-encoding") or "").lower()
    if "chunked" in te:
        body_bytes, _done = _decode_chunked(body_bytes, max_bytes)
    else:
        cl = (resp_headers.get("content-length") or "").strip()
        if cl.isdigit():
            body_bytes = body_bytes[:int(cl)]
    return status, resp_headers, body_bytes[:max_bytes]


def fetch_via_node_full(node: Dict, url: str, method: str = "GET",
                        body: Optional[bytes] = None,
                        headers: Optional[Dict[str, str]] = None,
                        timeout: float = 20.0,
                        max_bytes: int = 8 * 1024 * 1024,
                        max_redirects: int = MAX_REDIRECTS,
                        follow: bool = True) -> NodeFetch:
    """经节点取一次网页，默认跟随重定向。

    与 core.webproxy.WebProxy.fetch 同一套语义（同样的 UA、同样的
    Accept-Encoding 处理），但出口在节点上。

    重定向为什么必须跟：不跟的话调用方拿到的是「200 OK + 一张跳转页」，
    字节数几十到几百，看着像成功，内容却是空的——调用方无从判断自己
    到底有没有拿到目标站的内容。跟到最后一跳才拿到真正的正文，
    同时把 final_url / redirected 回传，调用方能自己核对「拿到的到底是哪一页」。
    """
    from urllib.parse import urljoin, urlsplit
    from core.webproxy import UA

    # 内置栈做不了的协议（REALITY vless / hysteria2 / tuic…）改走内核，
    # 保证「验证用内核、取数也用内核」，两边结论不会打架。
    if not builtin_supports(node):
        try:
            res = _fetch_via_engine(node, url, method, body, headers,
                                    timeout, max_bytes, max_redirects)
        except Exception as exc:  # noqa: BLE001
            return NodeFetch(status=0, headers={}, body=b"", url=url,
                             final_url=url, error=f"{type(exc).__name__}: {exc}")
        if res is not None:
            return res

    current = url
    cur_method = method.upper()
    cur_body = body
    hops: List[Dict[str, str]] = []
    seen = {current}
    limit = max_bytes

    for _hop in range(max_redirects + 1):
        parts = urlsplit(current)
        scheme = (parts.scheme or "https").lower()
        host = parts.hostname or ""
        port = parts.port or (443 if scheme == "https" else 80)
        path_qs = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        hdrs = {
            "Host": parts.netloc,
            "User-Agent": UA,
            "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9,en-US;q=0.8",
            "Accept-Encoding": "identity",
            "Connection": "close",
        }
        hdrs.update(headers or {})

        # 明文 HTTP 目标不做 TLS 握手（见 open_tunnel 的说明）
        tunnel = open_tunnel(node, host, port, timeout=timeout,
                             tls=(scheme == "https"))
        try:
            tunnel.settimeout(timeout)
            tunnel.send(f"{cur_method} {path_qs} HTTP/1.1\r\n".encode("latin-1")
                        + "".join(f"{k}: {v}\r\n" for k, v in hdrs.items()).encode("latin-1")
                        + b"\r\n" + (cur_body or b""))
            # 流式读取响应：拿到头之后立刻按 Transfer-Encoding / Content-Length
            # 判断正文是否收齐，且在读到正文时就增量剥掉 chunked 分块头。
            header_buf = b""
            body_buf = bytearray()
            decoder: Optional[_ChunkedDecoder] = None
            status, resp_headers = 0, {}
            got_head = False
            while len(body_buf) <= limit + 1:
                try:
                    chunk = tunnel.read(65536)
                except (OSError, ssl.SSLError):
                    # 已收到完整 HTTP 响应时（尤其 chunked 结束块已到），
                    # 对端关闭连接偶尔会抛「连接被重置」，不应把成功结果扔掉。
                    if got_head and (decoder is not None and decoder.done
                                     or _body_complete(resp_headers, len(body_buf))):
                        break
                    raise
                if not chunk:
                    break
                if not got_head:
                    header_buf += chunk
                    i = header_buf.find(b"\r\n\r\n")
                    if i < 0:
                        if len(header_buf) > 65536:
                            break
                        continue
                    status, resp_headers = _parse_head(header_buf[:i])
                    rest = header_buf[i + 4:]
                    got_head = True
                    if "chunked" in (resp_headers.get("transfer-encoding") or "").lower():
                        decoder = _ChunkedDecoder()
                        decoder.feed(rest, limit + 1)
                        body_buf = decoder.out
                    else:
                        body_buf.extend(rest)
                elif decoder is not None:
                    decoder.feed(chunk, limit + 1)
                    body_buf = decoder.out
                else:
                    body_buf.extend(chunk)
                if got_head:
                    if decoder is not None:
                        if decoder.done:
                            break
                    elif _body_complete(resp_headers, len(body_buf)):
                        break
        finally:
            tunnel.close()

        body_bytes = bytes(body_buf[:limit])

        location = resp_headers.get("location") or resp_headers.get("Location") or ""
        if (follow and status in REDIRECT_STATUS and location
                and len(hops) < max_redirects):
            target = urljoin(current, location.strip())
            if target in seen:      # 死循环：停在这一跳，把跳转链如实报出去
                hops.append({"from": current, "to": target,
                             "status": str(status), "loop": True})
                return NodeFetch(status=status, headers=resp_headers,
                                 body=body_bytes, url=current, final_url=current,
                                 redirected=True, hops=hops)
            seen.add(target)
            hops.append({"from": current, "to": target, "status": str(status)})
            current = target
            if status in (301, 302, 303) and cur_method not in ("GET", "HEAD"):
                cur_method = "GET"
                cur_body = None
            continue

        return NodeFetch(status=status, headers=resp_headers, body=body_bytes,
                         url=current, final_url=current,
                         redirected=bool(hops), hops=hops)

    # 跳数用尽：返回最后一跳的内容，并如实说明跳了几跳
    return NodeFetch(status=status, headers=resp_headers, body=body_bytes,
                     url=current, final_url=current, redirected=bool(hops), hops=hops)


def fetch_via_node(node: Dict, url: str, method: str = "GET",
                   body: Optional[bytes] = None,
                   headers: Optional[Dict[str, str]] = None,
                   timeout: float = 20.0,
                   max_bytes: int = 8 * 1024 * 1024
                   ) -> Tuple[int, Dict[str, str], bytes]:
    """经节点取一次网页。返回 (status, headers, body)。

    与 core.webproxy.WebProxy.fetch 同一套语义（同样的 UA、同样的
    Accept-Encoding 处理），但出口在节点上。默认跟随重定向。
    """
    res = fetch_via_node_full(node, url, method=method, body=body,
                              headers=headers, timeout=timeout,
                              max_bytes=max_bytes)
    return res.status, res.headers, res.body


def node_exit_ip(node: Dict, timeout: float = 12.0) -> Optional[str]:
    """查这个节点出去时的公网 IP（经节点问 ipify）。

    用于「导入即核验出口归属」——节点名标着哪个国家不重要，
    真正出去的是哪个 IP 才是事实。
    """
    import re
    try:
        tunnel = open_tunnel(node, "api.ipify.org", 443, timeout=timeout)
    except Exception:  # noqa: BLE001
        return None
    try:
        tunnel.settimeout(timeout)
        tunnel.send(b"GET /?format=json HTTP/1.1\r\nHost: api.ipify.org\r\n"
                    b"Accept: application/json\r\nConnection: close\r\n\r\n")
        raw = b""
        while len(raw) < 4096:
            try:
                chunk = tunnel.read(2048)
            except Exception:  # noqa: BLE001
                break
            if not chunk:
                break
            raw += chunk
            if b"\r\n\r\n" in raw and len(raw) > 120:
                break
        m = re.search(rb'"ip"\s*:\s*"([0-9.]+)"', raw)
        return m.group(1).decode() if m else None
    finally:
        tunnel.close()
