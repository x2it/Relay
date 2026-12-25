# -*- coding: utf-8 -*-
"""批量真探测：一个 sing-box 进程 + 本地 Clash API，并发问每个节点的真实延迟。

为什么要有这一层：
    逐节点起内核、再用一把全局锁串行跑，实测只有 9 个/秒，两万多个节点要跑一个多小时。
    内核本身就是并发的：把几百个节点作为 outbound 挂进同一个配置，再用
    /proxies/{tag}/delay 并发问延迟，连接调度交给内核，量级能到每秒几十上百。
    这条路径测的仍然是「真隧道能不能通到 generate_204」，不是 TCP 握手糊弄。
"""
import json
import os
import socket
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Dict, List, Optional

from config import CHECK_TEST_URL
from core import proc
from core.engine import find_binary, outbound_for


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _http_json(url: str, timeout: float = 6.0) -> Optional[dict]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8") or "{}")
    except Exception:
        return None


class BatchProber:
    """把一批节点塞进一个 sing-box，用 Clash API 并发取延迟。"""

    def __init__(self, binary: Optional[str] = None, chunk: int = 300,
                 concurrency: int = 32, timeout_ms: int = 5000,
                 url: str = CHECK_TEST_URL, boot_timeout: float = 20.0):
        self.binary = binary or find_binary("sing-box")
        self.chunk = max(20, chunk)
        self.concurrency = max(4, concurrency)
        self.timeout_ms = timeout_ms
        self.url = url
        self.boot_timeout = boot_timeout
        self._lock = threading.Lock()

    # ---- 单个 chunk：起内核 → 并发问延迟 → 关内核 ----
    def _run_chunk(self, nodes: List[Dict], on_result, cancel) -> None:
        tags, outbounds = [], []
        for i, node in enumerate(nodes):
            tag = f"n{i}"
            try:
                ob = outbound_for(node, tag=tag)
            except Exception:
                continue
            outbounds.append(ob)
            tags.append((i, tag))
        if not outbounds:
            for i, _ in enumerate(nodes):
                on_result(i, 0)
            return

        port = _free_port()
        cfg = {
            "log": {"level": "error", "disabled": True},
            "dns": {"servers": [{"type": "local", "tag": "dns-local"}]},
            "inbounds": [],
            "outbounds": outbounds + [{"type": "direct", "tag": "direct"}],
            "route": {"final": "direct"},
            "experimental": {"clash_api": {
                "external_controller": f"127.0.0.1:{port}", "secret": ""}},
        }
        workdir = os.path.join(tempfile.gettempdir(), "relay-probe")
        os.makedirs(workdir, exist_ok=True)
        path = os.path.join(workdir, f"probe-{os.getpid()}-{port}.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(cfg, f)

        p = None
        try:
            p = proc.popen([self.binary, "run", "-c", path],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            # 等 API 起来
            t0 = time.time()
            ready = False
            while time.time() - t0 < self.boot_timeout:
                if cancel is not None and cancel.is_set():
                    break
                if _http_json(f"http://127.0.0.1:{port}/version", timeout=1.5):
                    ready = True
                    break
                if p.poll() is not None:
                    break
                time.sleep(0.2)
            if not ready:
                for i, _tag in tags:
                    on_result(i, 0)
                return

            base = f"http://127.0.0.1:{port}/proxies/"
            query = f"?timeout={self.timeout_ms}&url={urllib.request.quote(self.url, safe='')}"

            def one(item):
                idx, tag = item
                if cancel is not None and cancel.is_set():
                    return
                data = _http_json(base + tag + "/delay" + query,
                                  timeout=self.timeout_ms / 1000.0 + 3)
                delay = int(data.get("delay") or 0) if isinstance(data, dict) else 0
                with self._lock:
                    on_result(idx, delay)

            with ThreadPoolExecutor(max_workers=self.concurrency) as ex:
                list(ex.map(one, tags))
                if cancel is not None and cancel.is_set():
                    # 立刻放弃排队中的任务：否则取消后还要等剩余节点各自超时才退出
                    try:
                        ex.shutdown(wait=False, cancel_futures=True)
                    except TypeError:  # Python < 3.9
                        pass
        finally:
            if p is not None and p.poll() is None:
                try:
                    p.terminate()
                    p.wait(timeout=6)
                except Exception:
                    try:
                        p.kill()
                    except Exception:
                        pass
            try:
                os.remove(path)
            except Exception:
                pass

    def probe(self, nodes: List[Dict], on_result: Callable[[int, int], None],
              cancel=None) -> int:
        """逐 chunk 探测。on_result(索引, 延迟ms)，延迟 0 表示不通。返回可用数。"""
        if not self.binary:
            for i in range(len(nodes)):
                on_result(i, 0)
            return 0
        alive = 0
        counter = {"ok": 0}

        def _cb(idx, delay):
            if delay:
                counter["ok"] += 1
            on_result(idx, delay)

        for start in range(0, len(nodes), self.chunk):
            if cancel is not None and cancel.is_set():
                break
            self._run_chunk(nodes[start:start + self.chunk], _cb, cancel)
        alive = counter["ok"]
        return alive
