# -*- coding: utf-8 -*-
"""把 ConsoleApp 挂到标准库 HTTP 服务上（独立运行 / 测试用）。"""
from __future__ import annotations

import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Dict, List, Tuple
from urllib.parse import parse_qs, unquote, urlsplit

from core.concurrency import budget
from console.api import ConsoleApp, StreamResponse


def _header_safe(value: object) -> str:
    """HTTP 头取值必须能按 latin-1 发出：非法字符不能把整条响应打崩。"""
    s = str(value if value is not None else "")
    return (s.replace("\r", " ").replace("\n", " ")
             .encode("latin-1", "backslashreplace").decode("latin-1"))


def make_handler(app: ConsoleApp):
    class Handler(BaseHTTPRequestHandler):
        server_version = "RelayConsole/3.0"
        timeout = 30          # 单连接读超时：慢客户端不能永远占着线程

        def _dispatch(self, method: str):
            try:
                return self._dispatch_inner(method)
            except (BrokenPipeError, ConnectionResetError):
                return            # 浏览器提前关页面是常态

        def _dispatch_inner(self, method: str):
            parts = urlsplit(self.path)
            path = unquote(parts.path)
            query: Dict[str, List[str]] = parse_qs(parts.query, keep_blank_values=True)
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else b""
            headers = {k.lower(): v for k, v in self.headers.items()}
            # 反向代理透传：让对外供应等能力拿到外部真实域名与协议，
            # 而不是代理内部的 127.0.0.1:8765（否则生成的订阅地址外部连不上）。
            xf_host = headers.get("x-forwarded-host", "").strip()
            if xf_host and not xf_host.lower().startswith(("127.", "localhost")):
                headers["host"] = xf_host.split(",")[0].strip()
            xf_proto = headers.get("x-forwarded-proto", "").strip()
            if xf_proto:
                headers["x-forwarded-proto"] = xf_proto.split(",")[0].strip()
            # 显式部署配置：发布层不透传 Host 时，用它指定外部可访问域名，
            # 保证对外供应生成的订阅链接指向真实公网地址而非 127.0.0.1。
            public_host = os.environ.get("RELAY_CLOUD_PUBLIC_HOST", "").strip()
            if public_host:
                headers["host"] = public_host
                headers["x-forwarded-proto"] = "https"
            # 登记「本次请求的对外身份」：对外地址生成（订阅链接、MCP 配置）
            # 靠它得出「对方环境里真正连得上的地址与凭据」，而不是容器内的
            # 127.0.0.1:3000。网关会把 Host 改写成回环地址，因此这里只登记
            # 非回环主机，回环时交由部署层声明的域名兜底。
            try:
                from console import publicurl
                _host = headers.get("host", "").strip()
                if (_host.startswith("127.") or _host.startswith("[::1]")
                        or _host in ("localhost", "::1")):
                    _host = ""
                _sc = headers.get("x-wb-share-code", "").strip()
                if not _sc:
                    # 别的平台用自己的头名递凭据：头名由部署层声明
                    # （RELAY_PUBLIC_ACCESS_HEADERS），这里不认死一个名字。
                    for _hn in publicurl.access_header_names():
                        _sc = headers.get(_hn, "").strip()
                        if _sc:
                            break
                if not _sc:
                    # 查询串里也可能带着（平台不剥离时）
                    for _pn in publicurl.access_param_names():
                        _v = query.get(_pn) or []
                        _v = _v[0] if isinstance(_v, (list, tuple)) and _v else _v
                        if _v:
                            _sc = str(_v).strip()
                            break
                if _sc:
                    # 平台凭据快照：网关那一把是活的，写进设置后，
                    # 即使从服务器本地打开控制台，给出的对外链接也带得上凭据，
                    # 不会出现「控制台里看着正常、粘出去就 403」。
                    try:
                        _cfg = getattr(app, "settings", None)
                        if _cfg is not None and str(_cfg.get("sharecode") or "") != _sc:
                            _cfg["sharecode"] = _sc
                            from core import store
                            store.save_settings(_cfg)
                    except Exception:  # noqa: BLE001 - 快照失败不影响请求
                        pass
                publicurl.bind_request_context(
                    sharecode=_sc,
                    public_host=_host,
                    scheme=headers.get("x-forwarded-proto", "").strip(),
                )
            except Exception:  # noqa: BLE001 - 上下文登记失败不应影响请求
                pass
            resp = app.handle(method, path, query, body, headers,
                              peer=self.client_address[0] if self.client_address else None)
            if isinstance(resp, StreamResponse):
                # SSE / 流式：不设 Content-Length，逐块写并 flush
                self.send_response(resp.status)
                self.send_header("Content-Type", resp.content_type)
                self.send_header("Transfer-Encoding", "chunked")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Accel-Buffering", "no")
                for k, v in resp.headers:
                    self.send_header(_header_safe(k), _header_safe(v))
                self.end_headers()
                try:
                    for chunk in resp.chunks:
                        data = chunk.encode("utf-8") if isinstance(chunk, str) else chunk
                        if not data:
                            continue
                        self.wfile.write(f"{len(data):x}\r\n".encode() + data + b"\r\n")
                        self.wfile.flush()
                    self.wfile.write(b"0\r\n\r\n")
                except (BrokenPipeError, ConnectionResetError):
                    pass
                return
            self.send_response(resp.status)
            self.send_header("Content-Type", resp.content_type)
            self.send_header("Content-Length", str(len(resp.body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in resp.headers:
                self.send_header(_header_safe(k), _header_safe(v))
            self.end_headers()
            if method != "HEAD":
                self.wfile.write(resp.body)

        def do_GET(self):  # noqa: N802
            self._dispatch("GET")

        def do_HEAD(self):  # noqa: N802
            self._dispatch("HEAD")

        def do_POST(self):  # noqa: N802
            self._dispatch("POST")

        def do_DELETE(self):  # noqa: N802
            self._dispatch("DELETE")

        # PATCH / PUT 必须显式实现：BaseHTTPRequestHandler 默认对未实现的方法
        # 直接回 501。前端「编辑订阅」「编辑公开源」用的就是 PATCH，
        # 少了这两个方法，独立运行的控制台里一保存就是 501（桌面端走
        # local_proxy 转发，反而是好的，所以这个坑只在 console 模式下出现）。
        def do_PATCH(self):  # noqa: N802
            self._dispatch("PATCH")

        def do_PUT(self):  # noqa: N802
            self._dispatch("PUT")

        def log_message(self, fmt, *args):  # 静音
            pass

    return Handler


class BoundedServer(ThreadingHTTPServer):
    """有界线程 HTTP 服务：线程数封顶，满了直接 503，而不是无限开线程。

    这是"不崩溃"的关键一刀：ThreadingHTTPServer 默认每个连接一个线程，
    被刷或前端某个死循环轮询时线程数无上限，几百个连接就能把机器拖死。
    """

    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 128          # listen backlog
    block_on_close = False

    def __init__(self, addr, handler_cls, max_workers: int = 96,
                 queue_timeout: float = 1.5):
        self.max_workers = max(1, int(max_workers))
        self.queue_timeout = queue_timeout
        self._slots = threading.BoundedSemaphore(self.max_workers)
        self.refused = 0
        self.served = 0
        super().__init__(addr, handler_cls)

    # 抢到槽才起线程；抢不到立刻回 503，绝不排队堆积
    def process_request(self, request, client_address):
        if not self._slots.acquire(timeout=self.queue_timeout):
            self.refused += 1
            self._refuse(request)
            return
        try:
            super().process_request(request, client_address)
            self.served += 1
        except Exception:
            self._slots.release()
            raise

    def shutdown_request(self, request, *args):
        try:
            super().shutdown_request(request)
        finally:
            self._slots.release()

    @staticmethod
    def _refuse(request) -> None:
        body = b'{"error":{"code":"busy","message":"server busy, retry shortly"}}'
        head = ("HTTP/1.1 503 Service Unavailable\r\n"
                "Content-Type: application/json; charset=utf-8\r\n"
                f"Content-Length: {len(body)}\r\n"
                "Retry-After: 1\r\nConnection: close\r\n\r\n").encode("latin-1")
        try:
            request.sendall(head + body)
        except OSError:
            pass
        finally:
            try:
                request.close()
            except OSError:
                pass

    def stats(self) -> dict:
        b = budget("http").stats()
        return {"max_workers": self.max_workers, "served": self.served,
                "refused": self.refused, "inflight": b["inflight"],
                "peak": b["peak"]}


def serve(app: ConsoleApp, host: str = "127.0.0.1", port: int = 8765,
          max_workers: int = 96, queue_timeout: float = 1.5) -> ThreadingHTTPServer:
    token = str((getattr(app, "settings", {}) or {}).get("token") or "")
    if host not in ("127.0.0.1", "localhost", "::1") and not token:
        # 对外监听却没设口令 = 把控制权交给整个局域网，直接拒绝启动
        raise SystemExit("拒绝启动：绑定 %s 时必须设置访问口令（settings.token）" % host)
    httpd = BoundedServer((host, port), make_handler(app), max_workers=max_workers,
                          queue_timeout=queue_timeout)
    return httpd


def start_in_thread(app: ConsoleApp, host: str = "127.0.0.1",
                    port: int = 8765) -> Tuple[ThreadingHTTPServer, object]:
    import threading
    httpd = serve(app, host, port)
    t = threading.Thread(target=httpd.serve_forever, name="console-http", daemon=True)
    t.start()
    return httpd, t
