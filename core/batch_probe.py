# -*- coding: utf-8 -*-
"""批量真探测：一个 sing-box 进程 + 本地 Clash API，并发问每个节点的真实延迟。

问题：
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


def _free_port_span(n: int) -> int:
    """拿一段从 base 开始的连续 n 个端口，确保 +1..+n 现在都能绑。

    只拿一个随机端口再往后数是不够的：随机端口可能落在 65530 附近，
    base+n 直接越过 65535；也可能正好撞上别的进程。撞上时内核起不来，
    每个节点都会得到同一个假失败，看上去像「这批节点都不行」。
    """
    for _ in range(24):
        probe = socket.socket()
        try:
            probe.bind(("127.0.0.1", 0))
            base = probe.getsockname()[1]
        finally:
            probe.close()
        if base + n + 1 > 65535:
            continue
        held = []
        try:
            for i in range(1, n + 1):
                s = socket.socket()
                try:
                    s.bind(("127.0.0.1", base + i))
                except OSError:
                    s.close()
                    raise
                held.append(s)
        except OSError:
            continue
        finally:
            for s in held:
                s.close()
        return base
    probe = socket.socket()
    try:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]
    finally:
        probe.close()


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

    # ------------------------------------------------------------------
    # 真实验证：一个内核 + 每个节点一个 socks 口，逐个真的把目标站打开
    # ------------------------------------------------------------------
    def verify(self, nodes: List[Dict],
               on_result: Callable[[int, Dict], None],
               cancel=None,
               timeout: float = 12.0,
               want_bytes: int = 200_000,
               url: Optional[str] = None) -> int:
        """按「取数用的同一条链路」逐个验证节点。

        为什么要有这一层：Clash API 的 delay 只是「内核报了一个延迟」，
        而取数真正走的是 sing-box 的 socks 口 → 节点 → 目标站。
        两条链路只要有一处不同（DNS 在哪解析、TLS 校验开不开、
        真实目标能不能打开），结论就会打架——实测里就出现过
        「面板说 8 个 vless 全不可用、面板说速度 153KB/s」这种
        自相矛盾：速度是内置协议栈量的（那条路不认识 REALITY），
        可用性是内核判的，两者根本不是同一次访问。

        这里给每个节点分配一个独立的 socks 入站，并用 route 规则
        把入站绑到对应的出站——每个口测的都是「这条节点自己的链路」。
        测的是：真的把目标站打开了吗？正文有多少字节？
        证书校验码是多少？下载速率多少？

        on_result(索引, 结果字典)，结果字典含 ok/latency/speed/cert 等。
        返回「通过」的数量。
        """
        if not self.binary:
            for i in range(len(nodes)):
                on_result(i, {"ok": False, "latency": 0, "speed": 0.0,
                              "cert": "", "cert_detail": "", "bytes": 0,
                              "error": "内核不可用"})
            return 0

        target = url or self.url
        outbounds, inbounds, rules, socks_of = [], [], [], {}
        unsupported = {}          # 原索引 → 原因。一个节点不支持不能连坐整批。
        ok_nodes = []
        for i, node in enumerate(nodes):
            try:
                outbounds.append(outbound_for(node, tag=f"n{i}"))
            except Exception as exc:  # noqa: BLE001 - 内核不认的协议逐个记下
                unsupported[i] = f"内核不支持该协议：{exc}"[:160]
                continue
            ok_nodes.append(i)
        if not ok_nodes:
            for i in range(len(nodes)):
                on_result(i, {"ok": False, "latency": 0, "speed": 0.0,
                              "cert": "", "cert_detail": "", "bytes": 0,
                              "error": unsupported.get(i) or "内核不支持该协议"})
            return 0
        port_base = _free_port_span(len(ok_nodes))
        for n, i in enumerate(ok_nodes):
            in_tag = f"in{i}"
            port = port_base + 1 + n
            inbounds.append({"type": "socks", "tag": in_tag,
                             "listen": "127.0.0.1", "listen_port": port,
                             "sniff": False})
            rules.append({"inbound": [in_tag], "outbound": f"n{i}"})
            socks_of[i] = f"127.0.0.1:{port}"
        for i, why in unsupported.items():
            on_result(i, {"ok": False, "latency": 0, "speed": 0.0,
                          "cert": "", "cert_detail": "", "bytes": 0,
                          "error": why})

        cfg = {
            "log": {"level": "error", "disabled": True},
            "dns": {"servers": [{"type": "local", "tag": "dns-local"}],
                    "final": "dns-local", "strategy": "prefer_ipv4"},
            "inbounds": inbounds,
            "outbounds": outbounds + [{"type": "direct", "tag": "direct"}],
            # 每个入站绑到自己的出站：测到的延迟/速度/证书都只属于那一个节点
            "route": {"rules": rules, "final": "direct",
                      "default_domain_resolver": "dns-local"},
        }
        workdir = os.path.join(tempfile.gettempdir(), "relay-probe")
        os.makedirs(workdir, exist_ok=True)
        path = os.path.join(workdir, f"verify-{os.getpid()}-{port_base}.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(cfg, f)

        p = None
        try:
            p = proc.popen([self.binary, "run", "-c", path],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            # 等 socks 口真的在监听：不等就开测，每个节点都会得到一个假的失败
            deadline = time.time() + 20.0
            ready = False
            while time.time() < deadline:
                if cancel is not None and cancel.is_set():
                    break
                if _port_open(port_base + 1):
                    ready = True
                    break
                if p.poll() is not None:
                    break
                time.sleep(0.2)
            if not ready:
                for i in range(len(nodes)):
                    on_result(i, {"ok": False, "latency": 0, "speed": 0.0,
                                  "cert": "", "cert_detail": "", "bytes": 0,
                                  "error": "内核没起来"})
                return 0

            from core import curlprobe, speedtest
            passed = {"n": 0}
            lock = threading.Lock()
            # 自备订阅服务器可能对同一出口 IP 的突发连接限流：探测之间留小间隔，
            # 避免把原本可用的节点误判成「HTTP 000」。
            throttle = threading.Lock()

            def one(i):
                if cancel is not None and cancel.is_set():
                    return
                if i in unsupported:      # 已就地报过原因，不再重复报一次
                    return
                with throttle:
                    time.sleep(0.35)
                socks = socks_of.get(i)
                if not socks:
                    on_result(i, {"ok": False, "latency": 0, "speed": 0.0,
                                  "cert": "", "cert_detail": "", "bytes": 0,
                                  "error": "没有分配到端口"})
                    return
                res = curlprobe.probe(socks, target, timeout=timeout)
                if not res:
                    on_result(i, {"ok": False, "latency": 0, "speed": 0.0,
                                  "cert": "", "cert_detail": "", "bytes": 0,
                                  "error": "取数失败"})
                    return
                code = res.get("code") or "000"
                ok = code in ("200", "204")
                cert, cert_detail = curlprobe.cert_verdict(res)
                latency = int(float(res.get("total") or 0) * 1000)
                speed = 0.0
                if ok:
                    host, port = socks.rsplit(":", 1)
                    speed = speedtest.measure_via_socks(
                        (host, int(port)), want_bytes=want_bytes,
                        timeout=max(timeout, 8.0))
                if ok:
                    with lock:
                        passed["n"] += 1
                on_result(i, {"ok": ok, "latency": latency if ok else 0,
                              "speed": float(speed or 0.0),
                              "cert": cert, "cert_detail": cert_detail,
                              "bytes": int(res.get("size") or 0),
                              "status": code,
                              "error": "" if ok else f"HTTP {code}"})

            with ThreadPoolExecutor(max_workers=min(3, len(nodes) or 1)) as ex:
                list(ex.map(one, range(len(nodes))))
            return passed["n"]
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


def _port_open(port: int) -> bool:
    """这个端口有人在听吗（用来等内核把 socks 口挂起来）。"""
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=0.5):
            return True
    except Exception:
        return False
