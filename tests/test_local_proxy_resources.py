# -*- coding: utf-8 -*-
"""本地代理的资源回收：大量请求之后 fd 与线程数必须回到基线。

为什么必须测：代理是常驻进程，任何一条处理路径漏 close 一个 socket，
表现都是「用了半天开始连不上、只能重启」。这种泄漏不会报错，只会越来越慢，
所以用真实压测把「基线 → 300 个请求 → 回到基线」钉住。
"""
import os
import socket
import threading
import time

import pytest

from core.local_proxy import LocalProxyServer, ProxyRotator


def _fds() -> int:
    try:
        return len(os.listdir("/proc/self/fd"))
    except OSError:  # 非 Linux
        return -1


def _hit(port, payload):
    s = None
    try:
        s = socket.create_connection(("127.0.0.1", port), timeout=5)
        s.sendall(payload)
        try:
            s.recv(4096)
        except OSError:
            pass
    except OSError:
        pass
    finally:
        if s is not None:
            try:
                s.close()
            except OSError:
                pass


@pytest.mark.skipif(_fds() < 0, reason="需要 /proc/self/fd（Linux）")
def test_no_fd_or_thread_leak_after_many_requests():
    rot = ProxyRotator(lambda: [], auto_switch=False)
    srv = LocalProxyServer(rot, host="127.0.0.1", port=0, privacy_mode="direct")
    srv.start()
    try:
        time.sleep(0.4)
        port = srv.port
        base_fd, base_th = _fds(), threading.active_count()

        ok_req = b"GET / HTTP/1.1\r\nHost: relay.test\r\nConnection: close\r\n\r\n"
        bad_req = b"CONNECT 127.0.0.1:1 HTTP/1.1\r\nHost: 127.0.0.1:1\r\n\r\n"
        for _ in range(3):
            ts = [threading.Thread(target=_hit, args=(port, ok_req)) for _ in range(20)]
            ts += [threading.Thread(target=_hit, args=(port, bad_req)) for _ in range(20)]
            for t in ts:
                t.start()
            for t in ts:
                t.join()
        time.sleep(0.8)

        assert srv.stats["requests"] >= 100
        assert _fds() <= base_fd + 2, f"fd 泄漏：{base_fd} → {_fds()}"
        assert threading.active_count() <= base_th + 2, "处理线程没有回收"
    finally:
        srv.stop()
