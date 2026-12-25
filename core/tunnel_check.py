# -*- coding: utf-8 -*-
"""隧道真可用性自检：判断「这个出口能不能让浏览器打开网站」。

为什么不能只看 alive / 延迟：
    公开源与自备订阅里都存在一类节点——TCP 通、延迟很好看、代理也会先回
    `200 Connection Established`，但隧道另一头根本没连到目标（Reality 参数不匹配、
    服务端拒 CONNECT、鉴权失败…）。浏览器随后拿到的不是 TLS 记录，直接报
    ERR_SSL_PROTOCOL_ERROR / 「此站点的连接不安全」。

所以唯一的判定标准是：**在这条隧道里完成一次真正的 TLS 握手**。

两个入口：
    probe_via_local_proxy()  从本地代理端口出发，等价于浏览器看到的结果（GUI/CLI 自检用）
    probe_node()             直接从某个节点建隧道做握手（选路前预筛用，不需要起代理）
"""
import socket
import ssl
from typing import Dict, Optional, Tuple

PROBE_HOST = "www.gstatic.com"
PROBE_PATH = "/generate_204"


def _tls_context() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    # 只验「隧道是否承载 TLS」，不校验目标站证书链（国内环境缺中间证书会误判不可用）
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def probe_via_local_proxy(local_host: str, local_port: int,
                          target_host: str = PROBE_HOST, target_port: int = 443,
                          timeout: float = 10.0) -> Tuple[bool, str]:
    """经本地代理 CONNECT 一条隧道，并完成 TLS 握手。返回 (ok, 说明)。"""
    raw: Optional[socket.socket] = None
    try:
        raw = socket.create_connection((local_host, int(local_port)), timeout=timeout)
        raw.settimeout(timeout)
        raw.sendall(f"CONNECT {target_host}:{target_port} HTTP/1.1\r\n"
                    f"Host: {target_host}:{target_port}\r\n\r\n".encode())
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = raw.recv(1024)
            if not chunk:
                return False, "代理在 CONNECT 阶段就断开了"
            head += chunk
            if len(head) > 8192:
                return False, "CONNECT 响应异常（过长）"
        first = head.split(b"\r\n", 1)[0].decode("latin1", "replace")
        if " 200 " not in first + " ":
            return False, f"代理拒绝建隧道：{first}"
        tls = _tls_context().wrap_socket(raw, server_hostname=target_host)
        raw = None  # 归属交给 tls
        tls.sendall(f"HEAD {PROBE_PATH} HTTP/1.1\r\nHost: {target_host}\r\n"
                    f"Connection: close\r\nUser-Agent: RelaySelfCheck\r\n\r\n".encode())
        data = tls.recv(64)
        tls.close()
        if data.startswith(b"HTTP/1."):
            return True, f"隧道可用 · TLS {tls.version() or 'ok'}"
        return False, "隧道通了但没收到 HTTP 响应（对端可能不是目标站）"
    except ssl.SSLError as e:
        return False, f"TLS 握手失败（隧道没到目标站）：{e.__class__.__name__}: {e}"
    except socket.timeout:
        return False, "自检超时（节点慢或已失效）"
    except OSError as e:
        return False, f"连接失败：{e.__class__.__name__}: {e}"
    finally:
        if raw is not None:
            try:
                raw.close()
            except OSError:
                pass


def probe_node(proxy: Dict, target_host: str = PROBE_HOST,
               target_port: int = 443, timeout: float = 8.0) -> Tuple[bool, str]:
    """不起本地代理，直接用节点建加密隧道并完成 TLS 握手（MemoryBIO 驱动）。"""
    from core.protocols import connect_proxy

    try:
        stream = connect_proxy(proxy, target_host, target_port, timeout=timeout)
    except Exception as e:  # noqa: BLE001 - 任何建隧道失败都算不可用
        return False, f"建隧道失败：{e.__class__.__name__}: {e}"
    try:
        stream.settimeout(timeout)
        ctx = _tls_context()
        incoming, outgoing = ssl.MemoryBIO(), ssl.MemoryBIO()
        obj = ctx.wrap_bio(incoming, outgoing, server_hostname=target_host)
        for _ in range(40):
            try:
                obj.do_handshake()
                return True, f"隧道可用 · TLS {obj.version() or 'ok'}"
            except ssl.SSLWantReadError:
                pending = outgoing.read()
                if pending:
                    stream.sendall(pending)
                chunk = stream.recv(16384)
                if not chunk:
                    return False, "TLS 握手阶段对端 EOF（隧道没到目标站）"
                incoming.write(chunk)
        return False, "TLS 握手未在预期轮次内完成"
    except socket.timeout:
        return False, "自检超时（节点慢或已失效）"
    except ssl.SSLError as e:
        return False, f"TLS 握手失败：{e.__class__.__name__}: {e}"
    except OSError as e:
        return False, f"隧道读写失败：{e.__class__.__name__}: {e}"
    finally:
        try:
            stream.close()
        except Exception:  # noqa: BLE001 - 关闭失败不影响结论
            pass
