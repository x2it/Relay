# -*- coding: utf-8 -*-
"""节点实测吞吐：给「速度」这一列一个真数字，测不出就说测不出。

问题：
    以前两条路径各写了一份测速，加密节点下载 2 MB，明文代理走 `generate_204`
    （响应体本来就是空的）。于是列表里「速度」几乎永远是「—」，看起来像假能力。
    真实情况是：**取样太大＋单一下载源**。免费节点大多 20~200 KB/s，
    2 MB 在超时前跑不完；而 speed.cloudflare.com 在某些节点上根本建不起 TLS。

    所以这里只做三件事：
    1. 取样降到 256 KB：慢节点也能在几秒内出数，不把「慢」判成「没有」；
    2. 多个下载源轮换：一个源被挡换下一个，而不是直接放弃；
    3. 读到多少字节就按多少算：部分下载同样能得出速率（计时从首字节开始）。
"""
from __future__ import annotations

import socket
import time
from typing import Dict, List, Optional, Tuple

from core import errlog
from config import ENCRYPTED_PROTOCOLS

# 取样字节数：256 KB ≈ 3 秒 @ 85 KB/s，慢到 30 KB/s 也能在 8 秒内测出
WANT_BYTES = 256 * 1024

# 下载源：都返回指定字节数的真实数据，不依赖具体机场。
# 顺序即优先级：Cloudflare 最近且稳，其余作为被挡时的备选；
# 最后一条是**明文 HTTP**：有些节点能过 80 但过不了 443（也有些线路把
# Cloudflare 的 speed 域名整段 RST），不给一条明文兜底，这些节点就永远是
# 「未测得」，那不是没测，是测法只留了一条路。
# 2026-12-25 实测（直连 256 KB）：Cloudflare 443 约 194~244 KB/s、
# OVH 443 约 115~138 KB/s 均正常；tele2 与 cachefly 已超时，故不再列入，
# 写进去只是让每个节点白等一个超时。明文兜底用 OVH 的 80（实测 200）。
SOURCES: List[Dict] = [
    {"host": "speed.cloudflare.com", "port": 443, "tls": True,
     "path": "/__down?bytes={bytes}"},
    {"host": "proof.ovh.net", "port": 443, "tls": True,
     "path": "/files/100Mb.dat"},
    {"host": "proof.ovh.net", "port": 80, "tls": False,
     "path": "/files/100Mb.dat"},
]


def _plan(want_bytes: int) -> List[Dict]:
    """把取样字节数填进各源的路径。Cloudflare 按字节，其余按 KB 取整。"""
    kb = max(64, min(4096, want_bytes // 1024))
    return [dict(src, path=src["path"].format(bytes=want_bytes, kb=kb))
            for src in SOURCES]


def _read_http_body(resp, want_bytes: int, deadline: float) -> Tuple[int, float]:
    """requests 流式读响应体，返回 (字节数, 用时秒)；计时从首块开始。"""
    body = 0
    t_start: Optional[float] = None
    try:
        for chunk in resp.iter_content(65536):
            if not chunk:
                continue
            if t_start is None:
                t_start = time.time()
            body += len(chunk)
            if body >= want_bytes or time.time() > deadline:
                break
    except Exception:  # noqa: BLE001
        pass
    if t_start is None or body <= 0:
        return 0, 0.0
    return body, max(time.time() - t_start, 0.001)


def _read_body(stream, head_marker: bytes, want_bytes: int, deadline: float) -> Tuple[int, float]:
    """读响应体，返回 (字节数, 用时秒)。计时从「响应头结束」开始，不把握手算进去。"""
    body = 0
    t_start: Optional[float] = None
    pending = b""
    while body < want_bytes and time.time() < deadline:
        try:
            chunk = stream.recv(65536)
        except (socket.timeout, OSError):
            break
        except Exception:  # noqa: BLE001
            break
        if not chunk:
            break
        if t_start is None:
            pending += chunk
            idx = pending.find(head_marker)
            if idx < 0:
                # 头还没收全；但数据量已经不小，说明不是 HTTP，直接放弃
                if len(pending) > 16384:
                    return 0, 0.0
                continue
            chunk = pending[idx + len(head_marker):]
            pending = b""
            t_start = time.time()
        body += len(chunk)
    if t_start is None or body <= 0:
        return 0, 0.0
    return body, max(time.time() - t_start, 0.001)


def measure(proxy: Dict, want_bytes: int = WANT_BYTES, timeout: float = 8.0) -> float:
    """实测单个节点下行为 KB/s；所有源都失败时返回 0.0（如实显示为未测得）。

    明文代理（http/socks）走 requests 流式下载，加密节点走自建隧道，
    以前两种情况都往 connect_proxy 里塞，明文节点必然抛「非加密协议」，
    于是整列速度恒为「未测得」。
    """
    proto = (proxy.get("protocol") or "http").lower()
    if proto in ENCRYPTED_PROTOCOLS:
        kbps = _measure_tunnel(proxy, want_bytes, timeout)
    else:
        kbps = _measure_http_proxy(proxy, want_bytes, timeout)
    if kbps <= 0:
        # 所有源都拿不到数据：这是「未测得」的现场，必须留一条痕，
        # 否则用户只看到整列空白，无从判断是节点慢还是测速链路坏了。
        errlog.record("all sources failed", "speedtest.measure",
                      f"{proto}://{proxy.get('ip')}:{proxy.get('port')} want={want_bytes}B")
    return kbps


def measure_via_node(node: Dict, want_bytes: int = WANT_BYTES,
                     timeout: float = 8.0) -> float:
    """经节点（走取数同一条链路）实测下行为 KB/s。

    为什么不是 measure()：那条路走的是内置协议栈，REALITY 之类的节点在
    那里根本建不起隧道，于是「面板说不可用、速度却有数字」或相反的假象。
    这里直接用取数用的隧道取一段真实数据来算速率，能用就等于真能用。
    """
    from core import node_tunnel

    deadline = time.time() + max(timeout, 6.0)
    for src in _plan(want_bytes):
        if time.time() >= deadline - 1.0:
            break
        scheme = "https" if src["tls"] else "http"
        url = f"{scheme}://{src['host']}:{src['port']}{src['path']}"
        started = time.time()
        try:
            res = node_tunnel.fetch_via_node_full(
                node, url, timeout=min(timeout, max(deadline - time.time(), 2.0)),
                max_bytes=want_bytes, max_redirects=0, follow=False)
        except Exception:  # noqa: BLE001 - 单个源失败就换下一个
            continue
        dt = time.time() - started
        if not res or not res.ok or res.status >= 400 or not res.body or dt <= 0:
            continue
        return (len(res.body) / 1024.0) / dt
    return 0.0


def _measure_http_proxy(proxy: Dict, want_bytes: int, timeout: float) -> float:
    import requests

    proto = (proxy.get("protocol") or "http").lower()
    purl = f"{proto or 'http'}://{proxy['ip']}:{int(proxy['port'])}"
    proxies = {"http": purl, "https": purl}
    deadline = time.time() + max(timeout, 6.0)
    for src in _plan(want_bytes):
        left = deadline - time.time()
        if left <= 1.0:
            break
        scheme = "https" if src["tls"] else "http"
        url = f"{scheme}://{src['host']}:{src['port']}{src['path']}"
        resp = None
        try:
            resp = requests.get(url, proxies=proxies, timeout=min(left, timeout),
                                verify=False, stream=True,
                                headers={"User-Agent": "Relay"})
            if resp.status_code >= 400:
                continue
            body, dt = _read_http_body(resp, want_bytes,
                                       deadline=min(deadline, time.time() + timeout))
            if body > 0:
                return (body / 1024.0) / dt
        except Exception:  # noqa: BLE001 - 单个源失败就换下一个
            pass
        finally:
            if resp is not None:
                try:
                    resp.close()
                except Exception:  # noqa: BLE001
                    pass
    return 0.0


def _measure_tunnel(proxy: Dict, want_bytes: int, timeout: float) -> float:
    from core.protocols import connect_proxy, tls_over_stream

    deadline_total = time.time() + max(timeout, 6.0)
    for src in _plan(want_bytes):
        stream = None
        try:
            left = deadline_total - time.time()
            if left <= 1.0:
                break
            stream = connect_proxy(proxy, src["host"], src["port"],
                                   timeout=min(left, timeout))
            io_stream = stream
            if src["tls"]:
                io_stream = tls_over_stream(stream, src["host"],
                                            timeout=max(min(left, timeout), 6.0))
            io_stream.sendall(
                f"GET {src['path']} HTTP/1.1\r\nHost: {src['host']}\r\n"
                f"Connection: close\r\nUser-Agent: Relay\r\n\r\n".encode("latin-1"))
            body, dt = _read_body(io_stream, b"\r\n\r\n", want_bytes,
                                  deadline=min(deadline_total, time.time() + timeout))
            if body > 0:
                return (body / 1024.0) / dt
        except Exception:  # noqa: BLE001 - 单个源失败就换下一个
            pass
        finally:
            if stream is not None:
                try:
                    stream.close()
                except Exception:  # noqa: BLE001
                    pass
    return 0.0


def _socks5_connect(socks: Tuple[str, int], host: str, port: int,
                    timeout: float) -> socket.socket:
    """经本地 SOCKS5 端口建一条到 host:port 的 TCP（无认证，只支持 CONNECT）。

    为什么不走 requests：测速要的是「这条隧道到底多快」，用最薄的一层 socket
    就够；多引一个 PySocks 依赖只为测速不划算，也更容易在打包后缺失。
    """
    s = socket.create_connection((socks[0], int(socks[1])), timeout=timeout)
    s.settimeout(timeout)

    def read_exact(n: int) -> bytes:
        """必须收满 n 字节：TCP 是字节流，`recv(n)` 只保证「最多 n 字节」。

        这里以前直接 `s.recv(2) != b"\x05\x00"`、`head = s.recv(4)`，
        握手回复被拆成两个报文时就会误判成「SOCKS 拒绝」，
        于是每个节点测速都失败、速度列恒为「未测得」，这正是当初的现象。
        """
        buf = b""
        while len(buf) < n:
            chunk = s.recv(n - len(buf))
            if not chunk:
                raise OSError("socks5 peer closed")
            buf += chunk
        return buf

    try:
        s.sendall(b"\x05\x01\x00")
        if read_exact(2) != b"\x05\x00":
            raise OSError("socks5 greeting rejected")
        host_b = host.encode("idna")
        s.sendall(b"\x05\x01\x00\x03" + bytes([len(host_b)]) + host_b
                  + int(port).to_bytes(2, "big"))
        head = read_exact(4)
        if head[1] != 0:
            raise OSError("socks5 connect rejected")
        atyp = head[3]
        if atyp == 1:
            read_exact(4 + 2)
        elif atyp == 3:
            read_exact(read_exact(1)[0] + 2)
        elif atyp == 4:
            read_exact(16 + 2)
    except Exception:
        s.close()
        raise
    return s


def measure_via_socks(socks: Tuple[str, int], want_bytes: int = WANT_BYTES,
                      timeout: float = 8.0) -> float:
    """经本地 SOCKS 端口（内核起的那条链路）实测下行速率 KB/s。

    存在意义：加密节点现在由 sing-box 内核验证，验证完就直接拿到了一个真实的
    SOCKS 端口。以前这里不测速，于是「速度」列对所有这些节点恒为「未测得」，
    用户看到的是「网络明明能用，为什么一个数都没有」。
    """
    import ssl
    deadline_total = time.time() + max(timeout, 6.0)
    for src in _plan(want_bytes):
        sock = None
        try:
            left = deadline_total - time.time()
            if left <= 1.0:
                break
            sock = _socks5_connect(socks, src["host"], src["port"], min(left, timeout))
            io_stream = sock
            if src["tls"]:
                ctx = ssl.create_default_context()
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
                io_stream = ctx.wrap_socket(sock, server_hostname=src["host"])
                sock = io_stream
            io_stream.sendall(
                f"GET {src['path']} HTTP/1.1\r\nHost: {src['host']}\r\n"
                f"Connection: close\r\nUser-Agent: Relay\r\n\r\n".encode("latin-1"))
            body, dt = _read_body(io_stream, b"\r\n\r\n", want_bytes,
                                  deadline=min(deadline_total, time.time() + timeout))
            if body > 0:
                return (body / 1024.0) / dt
        except Exception:  # noqa: BLE001 - 单源失败换下一个
            pass
        finally:
            if sock is not None:
                try:
                    sock.close()
                except Exception:
                    pass
    return 0.0
