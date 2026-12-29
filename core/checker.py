# -*- coding: utf-8 -*-
"""代理验证与测速。多线程并发。

验证策略：
1. 先测 HTTP 连通性（http://httpbin.org/ip），宽松
2. 再测 CONNECT 隧道能力（socket 连接 + CONNECT google.com:443），浏览器实际需要
3. HTTP 通但 CONNECT 不通 → alive=True, https_ok=False（仅 HTTP 可用，浏览器无法访问 HTTPS）
4. CONNECT 通 → alive=True, https_ok=True（浏览器可访问 Google/YouTube 等）
5. 都不通 → alive=False
"""
import ssl
import time
import socket
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import List, Dict, Callable, Optional, Tuple

import requests

from core import errlog
from config import (CHECK_TIMEOUT, CHECK_TEST_URL, CHECK_WORKERS,
                    SPEED_SAMPLE_BYTES, SCREEN_TIMEOUT)
from core import store
from core.concurrency import bounded_workers, isolated

try:
    import urllib3
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
except Exception:
    pass


def _tcp_ok(ip: str, port: int, timeout: float = SCREEN_TIMEOUT) -> bool:
    """第一段快筛：只做 TCP 握手。

    死节点占绝大多数（公开源实测 99.7%），对它们跑完整真探测是纯浪费：
    8 秒超时 × 上万个节点，怎么调并发都慢。1.2 秒握手能把 90%+ 的死节点挡在外面，
    而且不占内核探针配额。
    """
    try:
        with socket.create_connection((ip, int(port)), timeout=timeout):
            return True
    except Exception:
        return False


def _proxy_url(p: Dict) -> str:
    proto = p.get("protocol", "http")
    return f"{proto}://{p['ip']}:{p['port']}"


# ---------------------------------------------------------------- 证书校验
# 「可用」的旧标准是「隧道能建 + 收到 TLS 字节」，但握手时把校验关掉了
# （CERT_NONE）。免费池里有一类节点会在中间换掉证书，浏览器打开就是
# 「你的连接不是专用连接 / 攻击者可能试图窃取你的信息」。它们不是慢，
# 是**不安全**，必须判成不可用并单独标出来，不能让用户点了才发现。
CERT_OK = "ok"          # 证书链可信、域名对得上
CERT_BAD = "bad"        # 证书不可信（自签 / 签发者不明 / 域名不符 / 过期）
CERT_UNKNOWN = ""       # 没测：仅 HTTP 节点、加密协议节点

_CERT_REASONS = {
    10: "证书已过期",
    18: "证书是自己签的",
    19: "签发者不在受信任列表",
    20: "取不到本地签发者",
    62: "证书与域名不符",
}


def cert_reason(exc: BaseException) -> str:
    """把 ssl 的校验错误翻成一句白话（界面、诊断、报告共用同一句）。"""
    code = getattr(exc, "verify_code", 0) or 0
    head = _CERT_REASONS.get(code, "证书校验未通过")
    detail = (getattr(exc, "verify_message", "") or "").strip()
    return f"{head}（{detail[:48]}）" if detail else head


def _recv_exact(sock, n: int) -> bytes:
    data = b""
    while len(data) < n:
        chunk = sock.recv(n - len(data))
        if not chunk:
            break
        data += chunk
    return data


def _tls_verdict(sock, host: str, timeout: int = 10,
                 meta: Optional[Dict] = None) -> tuple:
    """在已建好的隧道上做「会校验证书」的 TLS，返回 (握手成功, 证书状态, 说明)。

    这里绝不能再用 CERT_NONE：判据一旦不校验证书，MITM 节点就会被算成「可用」，
    用户点开就是一屏红色告警，正是「免费池里的不安全节点」这件事本身。

    「慢」不等于「不通」：握手一旦成功、证书一旦可信，这条链路就已经能满足
    「浏览器能打开目标站」的定义。以前把「随后读到 body 字节」也算进判据，
    慢节点（握手 3s、首字节 8s）就被判成不可用，而它其实能用；现在 body 只当
    连通性的旁证，读超时不再翻转结论。握手耗时单独放进 meta，供延迟口径使用。
    """
    import ssl
    ctx = ssl.create_default_context()          # 默认就校验链 + 主机名
    t0 = time.time()
    try:
        tls = ctx.wrap_socket(sock, server_hostname=host)
    except ssl.SSLCertVerificationError as exc:
        try:
            sock.close()
        except Exception:
            pass
        return False, CERT_BAD, cert_reason(exc)
    except Exception:
        try:
            sock.close()
        except Exception:
            pass
        return False, CERT_UNKNOWN, ""
    if meta is not None:
        meta["handshake_ms"] = int((time.time() - t0) * 1000)
    data = b""
    try:
        tls.settimeout(timeout)
        tls.sendall(b"GET / HTTP/1.0\r\nHost: " + host.encode("idna")
                    + b"\r\nConnection: close\r\n\r\n")
        while len(data) < 4096:
            chunk = tls.recv(4096)
            if not chunk:
                break
            data += chunk
    except Exception:
        pass
    finally:
        try:
            tls.close()
        except Exception:
            pass
    return True, CERT_OK, ""


def _open_tunnel(proxy: Dict, target_host: str, target_port: int, timeout: int):
    """按协议建一条到目标的隧道；成功返回 socket，失败返回 None。

    HTTP(S) 用 CONNECT、SOCKS5/SOCKS4 用各自的握手。抽出来是为了让「建隧道」
    与「验证书」互不纠缠：证书校验对四种明文代理是同一段代码。
    """
    proto = (proxy.get("protocol") or "http").lower()
    s = None
    try:
        s = socket.create_connection((proxy["ip"], int(proxy["port"])), timeout=timeout)
        s.settimeout(timeout)
        if proto in ("http", "https"):
            s.sendall((f"CONNECT {target_host}:{target_port} HTTP/1.1\r\n"
                       f"Host: {target_host}:{target_port}\r\n\r\n").encode("latin-1"))
            resp = b""
            while b"\r\n\r\n" not in resp and len(resp) < 4096:
                chunk = s.recv(1024)
                if not chunk:
                    break
                resp += chunk
            first = resp.split(b"\r\n", 1)[0].strip()
            ok = False
            parts = first.split(b" ", 2)
            if len(parts) >= 2:
                try:
                    ok = int(parts[1]) == 200
                except ValueError:
                    ok = False
            if not ok and b"200" in resp[:200]:
                ok = True
            if not ok:
                raise OSError("CONNECT 被拒")
            return s
        if proto == "socks5":
            s.sendall(b"\x05\x01\x00")
            hello = _recv_exact(s, 2)
            if len(hello) < 2 or hello[1] != 0x00:
                raise OSError("SOCKS5 握手失败")
            try:
                req = (b"\x05\x01\x00\x01" + socket.inet_aton(target_host)
                       + int(target_port).to_bytes(2, "big"))
            except OSError:
                hb = target_host.encode("idna")
                req = (b"\x05\x01\x00\x03" + bytes([len(hb)]) + hb
                       + int(target_port).to_bytes(2, "big"))
            s.sendall(req)
            rep = _recv_exact(s, 4)
            if len(rep) < 4 or rep[1] != 0x00:
                raise OSError("SOCKS5 CONNECT 被拒")
            atyp = rep[3]
            if atyp == 0x01:
                _recv_exact(s, 6)
            elif atyp == 0x03:
                d = _recv_exact(s, 1)
                if d:
                    _recv_exact(s, d[0] + 2)
            elif atyp == 0x04:
                _recv_exact(s, 18)
            return s
        if proto == "socks4":
            from core.local_proxy import (build_socks4_request, parse_socks4_reply,
                                          _recv_exact_n)
            s.sendall(build_socks4_request(target_host, target_port))
            if not parse_socks4_reply(_recv_exact_n(s, 8)):
                raise OSError("SOCKS4 CONNECT 被拒")
            return s
        raise OSError("不支持的协议")
    except Exception:
        if s is not None:
            try:
                s.close()
            except Exception:
                pass
        return None


def _test_connect_tunnel(proxy: Dict, target_host: str = "www.google.com",
                         target_port: int = 443, timeout: int = 10) -> tuple:
    """测隧道 + 证书。返回 (可用, 延迟ms, 证书状态, 说明)。

    证书状态是 bad 时可用一律为 False：隧道通了但证书被换掉，浏览器会自己拦下来，
    报「可用」等于骗用户去点一次才失败。
    """
    t0 = time.time()
    s = _open_tunnel(proxy, target_host, target_port, timeout)
    if s is None:
        return False, int((time.time() - t0) * 1000), CERT_UNKNOWN, ""
    connect_ms = int((time.time() - t0) * 1000)
    meta: Dict = {}
    ok, cert, detail = _tls_verdict(s, target_host, timeout, meta=meta)
    # 延迟只算「建隧道 + 握手」，不把随后读 body 的时间算进去：
    # 否则首字节慢的节点会被自己的读超时抬成高延迟，再被延迟上限淘汰一遍。
    latency = connect_ms + int(meta.get("handshake_ms") or 0)
    return ok, latency, cert, detail


def _mark_cert(proxy: Dict, cert: str, detail: str = "") -> None:
    """把证书结论写进节点。`cert` 是持久字段，跟着节点走，四端读同一份。"""
    proxy["cert"] = cert or CERT_UNKNOWN
    proxy["cert_detail"] = detail or ""


ENCRYPTED_PROTOCOLS = ("ss", "vmess", "vless", "trojan")

# 加密节点的验证必须走真实内核：内置协议实现只用于兜底，
# 否则会出现"内核能连通、验证器说不可用"的假阴性（用户看到可用 0）。
_PROBE_LOCK = threading.Lock()
_PROBE_ENGINE = None


def _socks_tunnel_ok(socks: str, timeout: int = CHECK_TIMEOUT) -> bool:
    """经内核的 socks 入站取 204，和实际加速用的是同一条链路。"""
    from core.selftest import _socks_probe
    code = _socks_probe(socks, "https://www.gstatic.com/generate_204", timeout=max(8, timeout))
    return code in ("204", "200")


def _check_via_engine(proxy: Dict, timeout: int = CHECK_TIMEOUT) -> Optional[Dict]:
    global _PROBE_ENGINE
    from core.engine import SingBoxEngine
    ok = False
    latency = 0
    speed = 0.0
    with _PROBE_LOCK:
        try:
            if _PROBE_ENGINE is None:
                _PROBE_ENGINE = SingBoxEngine()
            if not _PROBE_ENGINE.binary:
                return None
            st = _PROBE_ENGINE.start(proxy)
            if st.running and st.socks:
                from core import curlprobe
                cert = CERT_UNKNOWN
                cert_detail = ""
                budget = max(8.0, min(float(timeout), 12.0))
                # 状态码、证书、速度都从同一次真实访问里取：和浏览器走的是同一条
                # 隧道、同一套证书校验，结论不会自相矛盾。
                res = curlprobe.probe(st.socks, curlprobe.PROBE_204, timeout=budget)
                if res is None:
                    # 没有 curl（或被安全软件挡住）才退回内置探测；此时证书未测
                    ok = _socks_tunnel_ok(st.socks, timeout)
                else:
                    ok = res["code"] in ("200", "204")
                    cert, cert_detail = curlprobe.cert_verdict(res)
                # 延迟只算这一次访问本身（curl 的 time_total），不含内核启动。
                # 含启动的话每个节点都会多出拉起内核的两三秒，400ms 的节点被记成
                # 4000ms，再被「延迟上限」判成不达标，明明能用却显示不达标。
                latency = int(float(res.get("total") or 0) * 1000) if (ok and res) else 0
                if cert:
                    # 证书结论跟着节点走，四端读同一份：以前这条路从不写 cert，
                    # 于是加密节点的「证书」列整列是「—」，看起来像没做这件事。
                    _mark_cert(proxy, cert, cert_detail)
                if ok and cert == CERT_BAD:
                    # 隧道通了但证书被换掉：浏览器会自己拦下来，报「可用」等于骗人去点
                    ok = False
                    latency = 0
                if ok:
                    # 测速必须与探测走同一条链路（同一个内核 socks 口）。
                    # 以前这里走的是内置协议栈——那条路不认识 REALITY，
                    # 会把「连不上」记成一个漂亮的数字：面板上出现过
                    # 「不可用」与「153KB/s」并存的自相矛盾。
                    host, _, port = str(st.socks).rpartition(":")
                    from core import speedtest
                    speed = speedtest.measure_via_socks(
                        (host, int(port)), want_bytes=SPEED_SAMPLE_BYTES,
                        timeout=max(budget, 8.0))
                    if speed <= 0:
                        # 节点能用但没测到字节：留痕，否则整列「未测得」无从判断
                        # 是节点太慢、下载源被挡，还是测速链路自己坏了。
                        errlog.record("speed 0 via engine", "checker.engine",
                                      f"{proxy.get('protocol')}://{proxy.get('ip')}:"
                                      f"{proxy.get('port')}")

        except Exception:
            ok = False
        finally:
            try:
                if _PROBE_ENGINE is not None:
                    _PROBE_ENGINE.stop()
            except Exception:
                pass
    proxy["https_ok"] = ok
    store.update_proxy_status(proxy, ok, latency, speed)
    return proxy


def _check_encrypted(proxy: Dict, timeout: int = CHECK_TIMEOUT) -> Dict:
    """加密代理检测：优先用真实内核起节点再探测 204，内核不可用时退回内置实现。

    分两步，缺一不可：
    1) 可达性：经隧道与目标站点完成 TLS 握手并取到响应头，决定「能不能用」；
    2) 真实吞吐：下载一段固定大小的真实数据，决定「够不够快」。
    只下 generate_204（几十字节）算出的速度没有意义，会让慢节点被误判为可用。
    """
    via_engine = _check_via_engine(proxy, timeout=timeout)
    if via_engine is not None:
        return via_engine
    from core.protocols import connect_proxy, tls_over_stream
    t0 = time.time()
    stream = None
    try:
        stream = connect_proxy(proxy, "www.google.com", 443, timeout=timeout)
        # 加密节点同样要校验证书：tls_over_stream 默认关校验，MITM 节点会照样
        # 「握手成功」，浏览器点开却是一屏红警告。证书不可信就判证书异常。
        try:
            tls = tls_over_stream(stream, "www.google.com", timeout=timeout,
                                  verify_cert=True)
        except ssl.SSLCertVerificationError as exc:
            _mark_cert(proxy, CERT_BAD, cert_reason(exc))
            proxy["https_ok"] = False
            store.update_proxy_status(proxy, False, 0, 0.0)
            return proxy
        tls.sendall(b"GET /generate_204 HTTP/1.0\r\n"
                    b"Host: www.google.com\r\nConnection: close\r\n\r\n")
        data = b""
        tls.settimeout(timeout)
        try:
            while len(data) < 4096:
                chunk = tls.recv(4096)
                if not chunk:
                    break
                data += chunk
                if b"\r\n\r\n" in data:
                    break
        except socket.timeout:
            pass
        except Exception:
            pass
        reachable = data.startswith(b"HTTP/")
        elapsed = int((time.time() - t0) * 1000)

        speed = 0.0
        if reachable:
            speed = _measure_throughput(proxy, timeout=timeout)
        proxy["https_ok"] = reachable
        store.update_proxy_status(proxy, reachable, elapsed if reachable else 0, speed)
    except Exception as exc:  # noqa: BLE001 - 记一条再判死，别让真故障看起来像「节点不行」
        errlog.record(exc, "checker.encrypted",
                      f"{proxy.get('protocol')}://{proxy.get('ip')}:{proxy.get('port')}")
        proxy["https_ok"] = False
        store.update_proxy_status(proxy, False, 0, 0.0)
    finally:
        if stream is not None:
            try:
                stream.close()
            except Exception:
                pass
    return proxy


# 采样上限：够算出稳定速率，又不会为测速本身消耗过多流量
SPEED_BYTES_ENCRYPTED = 2_000_000


def _measure_throughput(proxy: Dict, timeout: int = CHECK_TIMEOUT,
                        want_bytes: int = SPEED_BYTES_ENCRYPTED) -> float:
    """经加密隧道实测下行吞吐（KB/s）。取样与多源策略见 core/speedtest.py。

    这里不再自己拼 HTTP：以前只测 speed.cloudflare.com 且要 2 MB，
    慢节点跑不完、被挡的节点直接 0，列表里「速度」就整列空着。
    """
    from core import speedtest
    return speedtest.measure(proxy, want_bytes=min(want_bytes, speedtest.WANT_BYTES),
                             timeout=max(timeout, 8.0))


def check_one(proxy: Dict, test_url: str = CHECK_TEST_URL,
              timeout: int = CHECK_TIMEOUT) -> Dict:
    """验证单个代理：HTTP 连通性 → CONNECT 隧道能力 → 测速。"""
    proto = proxy.get("protocol", "http")

    # 第 0 段：TCP 快筛。连不上就没有后面的指标可谈，1.2 秒判死。
    if not _tcp_ok(proxy.get("ip"), proxy.get("port") or 0):
        proxy["alive"] = False
        proxy["https_ok"] = False
        proxy["latency_ms"] = 0
        proxy["speed_kbps"] = 0.0
        store.update_proxy_status(proxy, False, 0, 0.0)
        proxy["fail_streak"] = int(proxy.get("fail_streak") or 0) + 1
        return proxy

    if proto in ENCRYPTED_PROTOCOLS:
        return _check_encrypted(proxy, timeout=timeout)

    # SOCKS4 不被 requests/PySocks 支持，跳过 HTTP 连通性步骤，直接以隧道测试为准
    if proto == "socks4":
        connect_ok, connect_latency, cert, cert_detail = _test_connect_tunnel(
            proxy, "www.google.com", 443, timeout=timeout)
        alive = connect_ok
        https_ok = connect_ok
        latency_ms = connect_latency if connect_ok else 0
        proxy["https_ok"] = https_ok
        _mark_cert(proxy, cert, cert_detail)
        store.update_proxy_status(proxy, alive, latency_ms, 0.0)
        return proxy

    purl = _proxy_url(proxy)
    proxies = {"http": purl, "https": purl}
    alive = False
    https_ok = False
    latency_ms = 0
    speed_kbps = 0.0
    proto = proxy.get("protocol", "http")

    # Step 1: HTTP 连通性测试（所有协议都测）
    http_ok = False
    try:
        t0 = time.time()
        resp = requests.get("http://httpbin.org/ip", proxies=proxies,
                            timeout=timeout, verify=False,
                            headers={"User-Agent": "Relay/1.7"})
        # 严格检查：状态码正常 + 响应内容像是 httpbin 的 JSON
        if resp.status_code < 500:
            try:
                data = resp.json()
                if "origin" in data:
                    http_ok = True
                    latency_ms = int((time.time() - t0) * 1000)
            except Exception:
                # 不是有效 JSON，可能是假代理返回的垃圾数据
                http_ok = False
    except Exception:
        http_ok = False

    if not http_ok:
        # HTTP 不通，整体不可用
        alive = False
    else:
        alive = True
        # Step 2: CONNECT 隧道测试（真正决定浏览器能否用）
        connect_ok, connect_latency, cert, cert_detail = _test_connect_tunnel(
            proxy, "www.google.com", 443, timeout=timeout)
        if connect_ok:
            https_ok = True
            latency_ms = connect_latency
        _mark_cert(proxy, cert, cert_detail)

    # Step 3: 测速（下载真实数据；generate_204 的响应体是空的，测不出任何速率）
    # 只对「能建 HTTPS 隧道」的节点测：仅 HTTP 的节点本来就打不开 HTTPS 站点，
    # 给它测速既慢又误导，那 66 个「仅 HTTP」以前也进测速，白等超时。
    if alive and https_ok:
        from core import speedtest
        speed_kbps = speedtest.measure(proxy, want_bytes=SPEED_SAMPLE_BYTES,
                                       timeout=max(timeout, 8.0))

    proxy["https_ok"] = https_ok
    store.update_proxy_status(proxy, alive, latency_ms, speed_kbps)
    return proxy


def _measure_batch_speeds(nodes: List[Dict], cancel=None,
                          workers: int = 8) -> None:
    """给批量探测通过的加密节点补测速，并记录真实出口 IP。

    为什么必须单独补：批量路径（BatchProber）只探延迟，不做下载测速。
    而订阅导出按「延迟 ≤ 门槛 且 速度 ≥ 门槛」双条件筛节点——速度值缺失时
    全部节点被滤掉，第三方拉到的订阅是空的，而节点明明「可用」。

    测速比延迟探测慢得多（要真下载一段数据），所以放在延迟阶段之后单独跑，
    并发压到 8 以免把带宽和目标站压垮；每个节点只测一次，失败即记 0。

    顺带记录出口 IP：节点名里标的「美国01」只是订阅方的命名，不是事实。
    真正出去的是哪个 IP 才是事实——它决定这个节点能不能真的打开境外站。
    同一份订阅里，出口可能随机落在境内段（那样 Google 必然 0%），
    所以这个字段是「能不能用」的硬指标，不是装饰。
    """
    from core import speedtest
    from core.store import update_proxy_status

    targets = [p for p in nodes
               if p.get("alive") and p.get("https_ok")
               and (p.get("protocol") or "").lower() in ENCRYPTED_PROTOCOLS]
    if not targets:
        return

    def _one(p):
        if cancel and cancel():
            return
        try:
            kbps = speedtest.measure(
                p, want_bytes=SPEED_SAMPLE_BYTES, timeout=max(CHECK_TIMEOUT, 8.0))
        except Exception:  # noqa: BLE001 - 测速失败只是「没测得」，不是节点不可用
            kbps = 0.0
        p["speed_kbps"] = float(kbps or 0.0)
        # 出口 IP 与归属：真实出去的是哪个地址，只有连上去问才知道。
        # 节点名里的国家是订阅方的命名，不是事实——这个字段才是硬指标。
        try:
            from core import exit_geo
            geo = exit_geo.lookup(p, timeout=12.0)
        except Exception:  # noqa: BLE001
            geo = None
        if geo:
            exit_geo.annotate(p, geo)
        try:
            update_proxy_status(p, bool(p.get("alive")),
                                int(p.get("latency_ms") or 0),
                                p["speed_kbps"])
        except Exception:  # noqa: BLE001
            pass

    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        list(ex.map(_one, targets))

    # update_proxy_status 只改内存字典，落盘要显式调 save_proxies()——
    # 少了这一步，速度值停在内存里，订阅导出时读到的仍是磁盘上的 0。
    #
    # full=False：这里只更新了「部分节点」的状态（目标子集），
    # 池子里其余节点必须原样保留。用 full=True 会把整个池子覆盖成这个子集
    # ——实测 35 个节点被 8 个子集覆盖成了 8 个。
    try:
        store.save_proxies(nodes, full=False)
    except Exception:  # noqa: BLE001 - 存盘失败不该让整轮验证崩掉
        pass


def _attach_exit_geo(nodes: List[Dict], cancel=None,
                     workers: int = 6) -> None:
    """只补出口归属（不测速）——批量真实验证已经测过速度了。

    归属与可测速分两步：测速要下载几百 KB（慢），归属只要一次小请求（快）。
    先把「这个节点出去是哪个 IP、哪个国家」问清楚，
    面板才能告诉用户「你标的是美国，实测出口在香港」。
    """
    from core import exit_geo
    from core.store import update_proxy_status

    targets = [p for p in nodes if p.get("alive")]
    if not targets:
        return

    def _one(p):
        if cancel and cancel():
            return
        try:
            geo = exit_geo.lookup(p, timeout=12.0)
        except Exception:  # noqa: BLE001
            geo = None
        if geo:
            exit_geo.annotate(p, geo)
        try:
            update_proxy_status(p, bool(p.get("alive")),
                                int(p.get("latency_ms") or 0),
                                float(p.get("speed_kbps") or 0.0))
        except Exception:  # noqa: BLE001
            pass

    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        list(ex.map(_one, targets))

    try:
        exit_geo.mark_duplicate_exits(nodes)
        store.save_proxies(nodes, full=False)
    except Exception:  # noqa: BLE001
        pass


def _priority_key(p: Dict) -> tuple:
    """验证顺序：自备订阅 > 历史可用 > 历史快 > 其余。

    用户要的是「尽快有能用的节点」，而不是「把两万多个死节点挨个礼貌地问一遍」。
    """
    own = 0 if (p.get("tier") == "own") else 1
    alive = 0 if p.get("alive") else 1
    lat = int(p.get("latency_ms") or 99999)
    return (own, alive, lat)


def _recheck_dead_by_fetch(nodes: List[Dict], on_alive, on_dead, report,
                           cancel=None, timeout: float = 12.0,
                           limit: int = 120, workers: int = 8,
                           test_url: str = CHECK_TEST_URL) -> int:
    """批量验证判死的节点，按取数链路复核一次，返回复核通过的个数。

    为什么必须复核：批量验证是「一个内核 + 每个节点一个 socks 口」并行跑，
    争用下会把本来能用的节点判成不能用（实测 8 个 vless 面板说不可用，
    锁死其中一个后 Google 正常）。面板数字与真实能力相反，比数字偏低更糟：
    用户会去换订阅、换工具，问题却不在那里。

    复核走 core.node_tunnel（与取数完全同一条链路，含内核回退），
    只做一次、只复核判死的节点，且数量有上限，不会把整轮拖长。
    """
    from core import node_tunnel
    from core import speedtest

    victims = [p for p in nodes if not p.get("alive")][:limit]
    if not victims:
        return 0
    passed = {"n": 0}
    lock = threading.Lock()

    def one(p):
        if cancel is not None and cancel.is_set():
            return
        started = time.time()
        try:
            res = node_tunnel.fetch_via_node_full(p, test_url,
                                                  timeout=timeout,
                                                  max_bytes=64 * 1024)
        except Exception:  # noqa: BLE001
            on_dead(p)
            report(p)
            return
        ok = bool(res and res.ok and res.status in (200, 204))
        if not ok:
            on_dead(p)
            report(p)
            return
        latency = int((time.time() - started) * 1000)
        speed = speedtest.measure_via_node(p, timeout=max(timeout, 8.0))
        p["speed_kbps"] = float(speed or 0.0)
        on_alive(p, latency)
        with lock:
            passed["n"] += 1
        report(p)

    with ThreadPoolExecutor(max_workers=workers) as ex:
        list(ex.map(one, victims))
    return passed["n"]


def check_batch(proxies: List[Dict],
                workers: int = CHECK_WORKERS,
                on_done: Optional[Callable[[Dict, int, int], None]] = None,
                only_unchecked: bool = False,
                cancel_event: Optional["threading.Event"] = None,
                test_url: str = CHECK_TEST_URL) -> Tuple[List[Dict], bool]:
    """两段式验证：TCP 快筛 → 分批真探测，边验边出结果。

    返回 (proxies, was_cancelled)。
    """
    workers = bounded_workers(workers, CHECK_WORKERS, 1, 96)
    targets = [p for p in proxies if not (only_unchecked and p.get("last_check"))]
    targets.sort(key=_priority_key)
    total = len(targets)
    done = 0
    cancelled = False
    lock = threading.Lock()

    def _is_cancel():
        return cancel_event is not None and cancel_event.is_set()

    def _mark_dead(p):
        p["alive"] = False
        p["https_ok"] = False
        p["latency_ms"] = 0
        p["speed_kbps"] = 0.0
        store.update_proxy_status(p, False, 0, 0.0)
        p["fail_streak"] = int(p.get("fail_streak") or 0) + 1

    def _mark_alive(p, latency):
        p["alive"] = True
        p["https_ok"] = True
        p["latency_ms"] = int(latency)
        p["speed_kbps"] = float(p.get("speed_kbps") or 0.0)
        store.update_proxy_status(p, True, int(latency), p["speed_kbps"])
        p["fail_streak"] = 0

    def _report(p):
        nonlocal done
        with lock:
            done += 1
            d = done
        if on_done:
            isolated(on_done, p, d, total)

    # ---- 第一段：TCP 快筛（高并发、不占内核）----
    SCREEN_WORKERS = 256
    screen_batch = SCREEN_WORKERS * 4
    survivors: List[Dict] = []
    for i in range(0, total, screen_batch):
        if _is_cancel():
            cancelled = True
            break
        chunk = targets[i:i + screen_batch]
        with ThreadPoolExecutor(max_workers=SCREEN_WORKERS) as ex:
            verdicts = list(ex.map(
                lambda q: _tcp_ok(q.get("ip"), q.get("port") or 0), chunk))
        for p, ok in zip(chunk, verdicts):
            if ok:
                survivors.append(p)
            else:
                _mark_dead(p)
                _report(p)
    if cancelled:
        return proxies, True

    # ---- 第二段：真探测，分批交付 ----
    enc, plain = [], []
    for p in survivors:
        if (p.get("protocol") or "").lower() in ENCRYPTED_PROTOCOLS:
            enc.append(p)
        else:
            plain.append(p)

    # 2a 加密协议：一个内核挂一批 outbound，每个节点一个 socks 口，
    #     逐个真的把目标站打开——与取数走的是同一条链路。
    #
    #     以前这里只问 Clash API 的延迟：那只是「内核报了个延迟」，
    #     与取数链路（socks → 节点 → 目标站）不是同一次访问，
    #     于是会出现「面板说不可用、面板又报了个漂亮速度」这种自相矛盾。
    #     现在判据只有一条：这条节点能不能真的打开目标站并拿到正文。
    if enc and not _is_cancel():
        try:
            from core.batch_probe import BatchProber
            prober = BatchProber(chunk=300, concurrency=max(16, workers // 2),
                                 url=test_url)

            def _on_verified(idx, r):
                p = enc[idx]
                cert = r.get("cert") or ""
                if cert:
                    _mark_cert(p, cert, r.get("cert_detail") or "")
                if r.get("ok") and cert != CERT_BAD:
                    _mark_alive(p, int(r.get("latency") or 0))
                    p["speed_kbps"] = float(r.get("speed") or 0.0)
                    store.update_proxy_status(p, True, int(p.get("latency_ms") or 0),
                                              p["speed_kbps"])
                else:
                    _mark_dead(p)
                _report(p)

            prober.verify(enc, _on_verified, cancel=cancel_event,
                          timeout=max(8.0, min(float(CHECK_TIMEOUT) + 4.0, 20.0)),
                          want_bytes=SPEED_SAMPLE_BYTES)
        except Exception as exc:
            print(f"[check] 批量内核不可用，退回逐节点：{exc}")
            for p in enc:
                if _is_cancel():
                    cancelled = True
                    break
                try:
                    check_one(p, test_url=test_url)
                except Exception:
                    _mark_dead(p)
                _report(p)

        # 2a-1b 复核：批量路径判死的节点，按取数链路再确认一次。
        # 「面板说不可用、实际能用」会把人带去修错的地方，必须先对齐。
        if not _is_cancel():
            try:
                _recheck_dead_by_fetch(enc, _mark_alive, _mark_dead, _report,
                                       cancel=lambda: _is_cancel(),
                                       test_url=test_url)
            except Exception as exc:  # noqa: BLE001 - 复核失败不影响主结论
                print(f"[check] 判死复核未完成：{exc}")

        # 2a-2 出口归属：问清楚「这条节点出去是哪个 IP、落在哪个国家」。
        # 标注与实测不符的，面板要显式提示「地域存疑」。
        if not _is_cancel():
            _attach_exit_geo(enc, cancel=lambda: _is_cancel())

    # 2b 明文协议：轻量 HTTP/SOCKS 探测，并发跑
    if plain and not _is_cancel():
        def _one(p):
            if _is_cancel():
                return
            try:
                check_one(p, test_url=test_url)
            except Exception:
                _mark_dead(p)
            _report(p)

        with ThreadPoolExecutor(max_workers=workers) as ex:
            list(ex.map(_one, plain))

    if _is_cancel():
        cancelled = True
    return proxies, cancelled
