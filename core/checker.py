# -*- coding: utf-8 -*-
"""代理验证与测速。多线程并发。

验证策略：
1. 先测 HTTP 连通性（http://httpbin.org/ip）—— 宽松
2. 再测 CONNECT 隧道能力（socket 连接 + CONNECT google.com:443）—— 浏览器实际需要
3. HTTP 通但 CONNECT 不通 → alive=True, https_ok=False（仅 HTTP 可用，浏览器无法访问 HTTPS）
4. CONNECT 通 → alive=True, https_ok=True（浏览器可访问 Google/YouTube 等）
5. 都不通 → alive=False
"""
import time
import socket
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import List, Dict, Callable, Optional, Tuple

import requests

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


def _test_connect_tunnel(proxy: Dict, target_host: str = "www.google.com",
                        target_port: int = 443, timeout: int = 10) -> tuple:
    """测试 CONNECT 隧道能力 + TLS 握手验证。返回 (ok, latency_ms)。"""
    proto = proxy.get("protocol", "http")
    ip = proxy["ip"]
    port = proxy["port"]
    t0 = time.time()
    s = None
    try:
        s = socket.create_connection((ip, port), timeout=timeout)
        s.settimeout(timeout)
        if proto in ("http", "https"):
            req = f"CONNECT {target_host}:{target_port} HTTP/1.1\r\nHost: {target_host}:{target_port}\r\n\r\n"
            s.sendall(req.encode("latin-1"))
            resp = b""
            while b"\r\n\r\n" not in resp and len(resp) < 4096:
                chunk = s.recv(1024)
                if not chunk:
                    break
                resp += chunk
            first_line = resp.split(b"\r\n", 1)[0].strip()
            connect_ok = False
            if first_line:
                parts = first_line.split(b" ", 2)
                if len(parts) >= 2:
                    try:
                        code = int(parts[1])
                        if code == 200:
                            connect_ok = True
                    except ValueError:
                        pass
            if not connect_ok and b"200" in resp[:200]:
                connect_ok = True
            if not connect_ok:
                try: s.close()
                except: pass
                return False, int((time.time() - t0) * 1000)
            # TLS
            try:
                import ssl
                ctx = ssl.create_default_context()
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
                tls_sock = ctx.wrap_socket(s, server_hostname=target_host)
                tls_sock.sendall(b"GET / HTTP/1.0\r\nHost: www.google.com\r\nConnection: close\r\n\r\n")
                data = b""
                tls_sock.settimeout(timeout)
                try:
                    while True:
                        chunk = tls_sock.recv(4096)
                        if not chunk:
                            break
                        data += chunk
                        if len(data) >= 4096:
                            break
                except Exception:
                    pass
                elapsed = int((time.time() - t0) * 1000)
                try: tls_sock.close()
                except: pass
                return (len(data) > 0), elapsed
            except Exception:
                elapsed = int((time.time() - t0) * 1000)
                try: s.close()
                except: pass
                return False, elapsed
        elif proto == "socks5":
            s.sendall(b"\x05\x01\x00")
            resp = s.recv(2)
            if len(resp) < 2 or resp[1] != 0x00:
                try: s.close()
                except: pass
                return False, int((time.time() - t0) * 1000)
            try:
                ip_bytes = socket.inet_aton(target_host)
                req = b"\x05\x01\x00\x01" + ip_bytes + target_port.to_bytes(2, "big")
            except OSError:
                hb = target_host.encode()
                req = b"\x05\x01\x00\x03" + bytes([len(hb)]) + hb + target_port.to_bytes(2, "big")
            s.sendall(req)
            # 读取完整 SOCKS5 响应（处理变长域名）
            def _recv_exact(n):
                data = b""
                while len(data) < n:
                    chunk = s.recv(n - len(data))
                    if not chunk:
                        break
                    data += chunk
                return data
            rep = _recv_exact(4)
            if len(rep) < 4:
                try: s.close()
                except: pass
                return False, int((time.time() - t0) * 1000)
            atyp = rep[3]
            if atyp == 0x01:  # IPv4: 4 bytes addr + 2 bytes port
                rep += _recv_exact(6)
            elif atyp == 0x03:  # Domain
                dlen_data = _recv_exact(1)
                if dlen_data:
                    dlen = dlen_data[0]
                    rep += dlen_data + _recv_exact(dlen + 2)
            elif atyp == 0x04:  # IPv6: 16 bytes addr + 2 bytes port
                rep += _recv_exact(18)
            connect_ok = len(rep) >= 2 and rep[1] == 0x00
            if not connect_ok:
                try: s.close()
                except: pass
                return False, int((time.time() - t0) * 1000)
            # TLS handshake
            try:
                import ssl
                ctx = ssl.create_default_context()
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
                tls_sock = ctx.wrap_socket(s, server_hostname=target_host)
                tls_sock.sendall(b"GET / HTTP/1.0\r\nHost: www.google.com\r\nConnection: close\r\n\r\n")
                data = b""
                tls_sock.settimeout(timeout)
                try:
                    while True:
                        chunk = tls_sock.recv(4096)
                        if not chunk:
                            break
                        data += chunk
                        if len(data) >= 4096:
                            break
                except Exception:
                    pass
                elapsed = int((time.time() - t0) * 1000)
                try: tls_sock.close()
                except: pass
                return (len(data) > 0), elapsed
            except Exception:
                elapsed = int((time.time() - t0) * 1000)
                try: s.close()
                except: pass
                return False, elapsed
        elif proto == "socks4":
            # SOCKS4/SOCKS4a CONNECT 握手（复用 local_proxy 的纯函数，无第三方依赖）
            from core.local_proxy import (build_socks4_request,
                                          parse_socks4_reply, _recv_exact_n)
            s.sendall(build_socks4_request(target_host, target_port))
            reply = _recv_exact_n(s, 8)
            if not parse_socks4_reply(reply):
                try: s.close()
                except: pass
                return False, int((time.time() - t0) * 1000)
            # TLS handshake
            try:
                import ssl
                ctx = ssl.create_default_context()
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
                tls_sock = ctx.wrap_socket(s, server_hostname=target_host)
                tls_sock.sendall(b"GET / HTTP/1.0\r\nHost: www.google.com\r\nConnection: close\r\n\r\n")
                data = b""
                tls_sock.settimeout(timeout)
                try:
                    while True:
                        chunk = tls_sock.recv(4096)
                        if not chunk:
                            break
                        data += chunk
                        if len(data) >= 4096:
                            break
                except Exception:
                    pass
                elapsed = int((time.time() - t0) * 1000)
                try: tls_sock.close()
                except: pass
                return (len(data) > 0), elapsed
            except Exception:
                elapsed = int((time.time() - t0) * 1000)
                try: s.close()
                except: pass
                return False, elapsed
        else:
            try: s.close()
            except: pass
            return False, int((time.time() - t0) * 1000)
    except Exception:
        try:
            if s: s.close()
        except: pass
        return False, int((time.time() - t0) * 1000)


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
    t0 = time.time()
    with _PROBE_LOCK:
        try:
            if _PROBE_ENGINE is None:
                _PROBE_ENGINE = SingBoxEngine()
            if not _PROBE_ENGINE.binary:
                return None
            st = _PROBE_ENGINE.start(proxy)
            if st.running and st.socks:
                ok = _socks_tunnel_ok(st.socks, timeout)
                latency = int((time.time() - t0) * 1000) if ok else 0
        except Exception:
            ok = False
        finally:
            try:
                if _PROBE_ENGINE is not None:
                    _PROBE_ENGINE.stop()
            except Exception:
                pass
    proxy["https_ok"] = ok
    store.update_proxy_status(proxy, ok, latency, 0.0)
    return proxy


def _check_encrypted(proxy: Dict, timeout: int = CHECK_TIMEOUT) -> Dict:
    """加密代理检测：优先用真实内核起节点再探测 204，内核不可用时退回内置实现。

    分两步，缺一不可：
    1) 可达性：经隧道与目标站点完成 TLS 握手并取到响应头 —— 决定「能不能用」；
    2) 真实吞吐：下载一段固定大小的真实数据 —— 决定「够不够快」。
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
        tls = tls_over_stream(stream, "www.google.com", timeout=timeout)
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
    except Exception:
        proxy["https_ok"] = False
        store.update_proxy_status(proxy, False, 0, 0.0)
    finally:
        if stream is not None:
            try:
                stream.close()
            except Exception:
                pass
    return proxy


# 真实测速用的下载源：返回指定字节数，跨节点可比，且不依赖具体机场。
_SPEED_HOST = "speed.cloudflare.com"
_SPEED_PATH = "/__down?bytes=%d"
# 采样上限：够算出稳定速率，又不会为测速本身消耗过多流量
SPEED_BYTES_ENCRYPTED = 2_000_000


def _measure_throughput(proxy: Dict, timeout: int = CHECK_TIMEOUT,
                        want_bytes: int = SPEED_BYTES_ENCRYPTED) -> float:
    """经加密隧道下载真实数据，返回 KB/s。失败返回 0.0。

    只统计响应体字节（跳过 HTTP 头），并用「开始收到响应体」作为计时起点，
    避免把握手与首包延迟算进吞吐。
    """
    from core.protocols import connect_proxy, tls_over_stream
    stream = None
    try:
        stream = connect_proxy(proxy, _SPEED_HOST, 443, timeout=timeout)
        tls = tls_over_stream(stream, _SPEED_HOST, timeout=max(timeout, 15))
        tls.sendall(
            f"GET {_SPEED_PATH % want_bytes} HTTP/1.1\r\n"
            f"Host: {_SPEED_HOST}\r\nConnection: close\r\n\r\n".encode("latin-1"))
        body = 0
        head_done = False
        t_start = None
        deadline = time.time() + max(timeout, 15)
        while body < want_bytes and time.time() < deadline:
            try:
                chunk = tls.recv(65536)
            except socket.timeout:
                break
            except Exception:
                break
            if not chunk:
                break
            if not head_done:
                idx = chunk.find(b"\r\n\r\n")
                if idx < 0:
                    continue
                head_done = True
                chunk = chunk[idx + 4:]
                t_start = time.time()
            body += len(chunk)
        if not head_done or t_start is None or body <= 0:
            return 0.0
        dt = max(time.time() - t_start, 0.001)
        return (body / 1024.0) / dt
    except Exception:
        return 0.0
    finally:
        if stream is not None:
            try:
                stream.close()
            except Exception:
                pass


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
        connect_ok, connect_latency = _test_connect_tunnel(
            proxy, "www.google.com", 443, timeout=timeout)
        alive = connect_ok
        https_ok = connect_ok
        latency_ms = connect_latency if connect_ok else 0
        proxy["https_ok"] = https_ok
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
        connect_ok, connect_latency = _test_connect_tunnel(
            proxy, "www.google.com", 443, timeout=timeout)
        if connect_ok:
            https_ok = True
            latency_ms = connect_latency

    # Step 3: 测速
    if alive:
        try:
            t1 = time.time()
            # 用 requests 测速（自动处理 HTTP/HTTPS）
            with requests.get(
                    "https://www.google.com/generate_204" if https_ok else "http://httpbin.org/ip",
                    proxies=proxies, timeout=timeout, stream=True, verify=False,
                    headers={"User-Agent": "Relay/1.7"}) as r:
                downloaded = 0
                for chunk in r.iter_content(8192):
                    downloaded += len(chunk)
                    if downloaded >= SPEED_SAMPLE_BYTES:
                        break
            dt = time.time() - t1
            if dt > 0 and downloaded > 0:
                speed_kbps = (downloaded / 1024) / dt
        except Exception:
            speed_kbps = 0.0

    proxy["https_ok"] = https_ok
    store.update_proxy_status(proxy, alive, latency_ms, speed_kbps)
    return proxy


def _measure_plain_speed(proxy: Dict, timeout: int = CHECK_TIMEOUT,
                         want_bytes: int = SPEED_SAMPLE_BYTES) -> float:
    """明文代理（http/https/socks）实测吞吐，返回 KB/s。失败返回 0.0。

    用 requests 经代理下载真实数据，只统计响应体字节，并以「开始收到响应体」
    作为计时起点，避免把连接建立时间算进吞吐。
    """
    purl = _proxy_url(proxy)
    proxies = {"http": purl, "https": purl}
    try:
        t0 = None
        body = 0
        with requests.get(
                f"https://{_SPEED_HOST}{_SPEED_PATH % want_bytes}",
                proxies=proxies, timeout=max(timeout, 15), stream=True, verify=False,
                headers={"User-Agent": "Relay/3.3"}) as r:
            for chunk in r.iter_content(65536):
                if not chunk:
                    continue
                if t0 is None:
                    t0 = time.time()
                body += len(chunk)
                if body >= want_bytes:
                    break
        if t0 is None or body <= 0:
            return 0.0
        dt = max(time.time() - t0, 0.001)
        return (body / 1024.0) / dt
    except Exception:
        return 0.0


def _priority_key(p: Dict) -> tuple:
    """验证顺序：自备订阅 > 历史可用 > 历史快 > 其余。

    用户要的是「尽快有能用的节点」，而不是「把两万多个死节点挨个礼貌地问一遍」。
    """
    own = 0 if (p.get("tier") == "own") else 1
    alive = 0 if p.get("alive") else 1
    lat = int(p.get("latency_ms") or 99999)
    return (own, alive, lat)


def check_batch(proxies: List[Dict],
                workers: int = CHECK_WORKERS,
                on_done: Optional[Callable[[Dict, int, int], None]] = None,
                only_unchecked: bool = False,
                cancel_event: Optional["threading.Event"] = None) -> Tuple[List[Dict], bool]:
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

    # 2a 加密协议：一个内核挂一批 outbound，Clash API 并发问延迟
    if enc and not _is_cancel():
        try:
            from core.batch_probe import BatchProber
            prober = BatchProber(chunk=300, concurrency=max(16, workers // 2))

            def _on_batch(idx, delay):
                if idx >= len(enc):
                    return
                p = enc[idx]
                if delay:
                    _mark_alive(p, delay)
                else:
                    _mark_dead(p)
                _report(p)

            prober.probe(enc, on_result=_on_batch, cancel=cancel_event)
        except Exception as exc:
            print(f"[check] 批量内核不可用，退回逐节点：{exc}")
            for p in enc:
                if _is_cancel():
                    cancelled = True
                    break
                try:
                    check_one(p)
                except Exception:
                    _mark_dead(p)
                _report(p)

    # 2b 明文协议：轻量 HTTP/SOCKS 探测，并发跑
    if plain and not _is_cancel():
        def _one(p):
            if _is_cancel():
                return
            try:
                check_one(p)
            except Exception:
                _mark_dead(p)
            _report(p)

        with ThreadPoolExecutor(max_workers=workers) as ex:
            list(ex.map(_one, plain))

    if _is_cancel():
        cancelled = True
    return proxies, cancelled
