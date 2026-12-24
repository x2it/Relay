# -*- coding: utf-8 -*-
"""节点实测吞吐：给「速度」这一列一个真数字，测不出就说测不出。

为什么单独一层：
    以前两条路径各写了一份测速——加密节点下载 2 MB，明文代理走 `generate_204`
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

# 取样字节数：256 KB ≈ 3 秒 @ 85 KB/s，慢到 30 KB/s 也能在 8 秒内测出
WANT_BYTES = 256 * 1024

# 下载源：都返回指定字节数的真实数据，不依赖具体机场。
# 顺序即优先级：Cloudflare 最近且稳，其余作为被挡时的备选。
SPEED_SOURCES: List[Tuple[str, str]] = [
    ("speed.cloudflare.com", "/__down?bytes=%d"),
    ("speedtest.tele2.net", "/%dKB.zip"),          # 占位：按 KB 生成，见 _path_for
    ("proof.ovh.net", "/files/100Mb.dat"),
]


def _request_paths(want_bytes: int) -> List[Tuple[str, str]]:
    kb = max(64, want_bytes // 1024)
    return [
        ("speed.cloudflare.com", f"/__down?bytes={want_bytes}"),
        ("speedtest.tele2.net", f"/{kb}KB.zip"),
        ("proof.ovh.net", "/files/100Mb.dat"),
    ]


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
    """实测单个节点的下行为 KB/s；所有下载源都失败时返回 0.0（并如实显示为未测得）。"""
    from core.protocols import connect_proxy, tls_over_stream

    deadline_total = time.time() + max(timeout, 6.0)
    for host, path in _request_paths(want_bytes):
        stream = None
        try:
            left = deadline_total - time.time()
            if left <= 1.0:
                break
            stream = connect_proxy(proxy, host, 443, timeout=min(left, timeout))
            tls = tls_over_stream(stream, host, timeout=max(min(left, timeout), 6.0))
            tls.sendall(
                f"GET {path} HTTP/1.1\r\nHost: {host}\r\n"
                f"Connection: close\r\nUser-Agent: Relay\r\n\r\n".encode("latin-1"))
            body, dt = _read_body(tls, b"\r\n\r\n", want_bytes,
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
