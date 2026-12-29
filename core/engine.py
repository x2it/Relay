# -*- coding: utf-8 -*-
"""外接内核（Engine Adapter）：把协议栈交给验证过的 C/Go 内核，自己只管供给。

自研 Python 协议栈覆盖 ss / vmess / vless / trojan 的常见组合，够用但不专业：
REALITY、uTLS 指纹、Hysteria2、TUIC、gRPC 多路复用、TUN 设备这些是常年对抗演进
的东西，自己实现等于持续追着 RFC 和封禁跑。专业做法是"协议交内核、编排留自己"：

    Relay（发现 / 验证 / 评分 / 订阅 / Web 代理 / Agent 能力）
        └── EngineAdapter ──┬── sing-box（Go，REALITY/Hysteria2/TUIC/gRPC/TUN）
                            └── native（内置 Python 栈，零依赖兜底）

这一层只做三件事：把我们的节点 dict 翻译成内核配置、把内核进程当成受管子进程
（健康检查 + 崩溃重启 + 端口复用）、把状态暴露成能力（HTTP/CLI/MCP/UI 四处）。
"""
from __future__ import annotations

import os
import shutil
import signal
import socket
import sys
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from core import fileio, proc

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FROZEN = bool(getattr(sys, "frozen", False))
# PyInstaller 单文件运行时，数据被解包到 _MEIPASS；引擎要能在那里被找到
BASE = getattr(sys, "_MEIPASS", None) or ROOT
EXE_DIR = os.path.dirname(os.path.abspath(sys.executable))


# sing-box 侧能落地的协议（新增协议时改这里 + outbound_for 的分支）
PROTOCOLS = ("ss", "vmess", "vless", "trojan", "hysteria2", "tuic", "socks5", "http")


def find_binary(name: str = "sing-box") -> Optional[str]:
    """按优先级找内核可执行文件：环境变量 → 包内 bin/ → 程序目录 → PATH。

    Windows 自动补 .exe；PyInstaller 单文件从 _MEIPASS 里找；
    不再用 os.access(X_OK) 判断（Windows 上恒真，判断不出可执行性）。
    """
    env = os.environ.get("RELAY_SINGBOX")
    if env and os.path.isfile(env):
        return env
    names = [name]
    if os.name == "nt" and not name.lower().endswith(".exe"):
        names.append(name + ".exe")
    for n in names:
        for base in (BASE, ROOT, EXE_DIR):
            for sub in ("bin", "engine"):
                cand = os.path.join(base, sub, n)
                if os.path.isfile(cand):
                    return cand
        found = shutil.which(n)
        if found:
            return found
    return None


def free_port() -> int:
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
    finally:
        s.close()


def _die_with_parent() -> None:
    """子进程启动钩子：父进程一死，自己跟着死。

    Linux 用 prctl(PR_SET_PDEATHSIG, SIGTERM)。父进程被 SIGKILL 强杀时
    没有机会执行清理代码，内核进程会留在机器上继续跑——每次重启服务
    多一个，日志里还会看到端口占用。Windows 上没有等价机制，
    那里靠 stop() 的三级终止（terminate → kill → taskkill /T）。
    """
    if not sys.platform.startswith("linux"):
        return
    try:
        import ctypes
        libc = ctypes.CDLL("libc.so.6", use_errno=True)
        libc.prctl(1, signal.SIGTERM, 0, 0, 0)   # PR_SET_PDEATHSIG
    except Exception:  # noqa: BLE001
        pass


def _stream(node: Dict[str, Any]) -> Dict[str, Any]:
    """把节点里的传输层描述翻译成 sing-box 的 transport 对象。"""
    cfg = node.get("config") or {}
    net = (cfg.get("net") or cfg.get("network") or "tcp").lower()
    if net in ("ws", "websocket"):
        out = {"type": "ws", "path": cfg.get("path") or "/"}
        host = cfg.get("host") or cfg.get("sni")
        if host:
            out["headers"] = {"Host": host}
        return out
    if net in ("grpc", "gun"):
        return {"type": "grpc", "service_name": cfg.get("service_name") or cfg.get("path") or ""}
    if net in ("h2", "http"):
        return {"type": "http", "path": cfg.get("path") or "/"}
    return {}


def _tls(node: Dict[str, Any]) -> Dict[str, Any]:
    cfg = node.get("config") or {}
    if not cfg.get("tls") and not cfg.get("reality"):
        return {}
    tls: Dict[str, Any] = {"enabled": True,
                           "server_name": cfg.get("sni") or cfg.get("host") or node.get("ip")}
    # REALITY 用服务端临时证书 + 公钥校验，写 insecure 会让校验语义自相矛盾（内核直接
    # 报 reality verification failed），因此开了 REALITY 就不下发 insecure。
    if not cfg.get("reality"):
        tls["insecure"] = bool(cfg.get("insecure", True))   # 免费节点证书基本不自洽
    alpn = cfg.get("alpn")
    if isinstance(alpn, str):
        alpn = [a for a in alpn.split(",") if a]
    if alpn:
        tls["alpn"] = alpn
    if cfg.get("reality"):
        tls["reality"] = {"enabled": True,
                          "public_key": cfg.get("public_key") or cfg.get("pbk") or "",
                          "short_id": cfg.get("short_id") or cfg.get("sid") or ""}
    fp = cfg.get("fingerprint") or cfg.get("fp")
    if fp:
        tls["utls"] = {"enabled": True, "fingerprint": fp}
    return tls


def outbound_for(node: Dict[str, Any], tag: str = "relay-out") -> Dict[str, Any]:
    """node dict → sing-box outbound。覆盖 ss/vmess/vless/trojan/http/socks/hysteria2/tuic。"""
    proto = (node.get("protocol") or "").lower()
    cfg = node.get("config") or {}
    server = node.get("ip")
    port = int(node.get("port") or 0)
    # 节点里的协议名 → sing-box 的 outbound type（两边命名不完全一样，必须映射）
    TYPE_MAP = {"ss": "shadowsocks", "socks5": "socks", "socks": "socks",
                "http": "http", "https": "http", "vmess": "vmess", "vless": "vless",
                "trojan": "trojan", "hysteria2": "hysteria2", "hy2": "hysteria2",
                "tuic": "tuic"}
    sb_type = TYPE_MAP.get(proto)
    if not sb_type:
        raise ValueError(f"内核不支持协议 {proto}")
    base: Dict[str, Any] = {"type": sb_type, "tag": tag, "server": server, "server_port": port}

    if proto == "ss":
        base.update({"method": cfg.get("method") or "aes-256-gcm",
                     "password": cfg.get("password") or ""})
        if cfg.get("plugin"):
            base["plugin"] = cfg["plugin"]
            if cfg.get("plugin_opts"):
                base["plugin_opts"] = cfg["plugin_opts"]
    elif proto == "vmess":
        base.update({"uuid": cfg.get("id") or cfg.get("uuid") or "",
                     "security": cfg.get("security") or "auto",
                     "alter_id": int(cfg.get("alter_id") or cfg.get("aid") or 0)})
    elif proto == "vless":
        base.update({"uuid": cfg.get("id") or cfg.get("uuid") or ""})
        if cfg.get("flow"):
            base["flow"] = cfg["flow"]
    elif proto == "trojan":
        base["password"] = cfg.get("password") or ""
    elif proto in ("http", "https"):
        base["type"] = "http"
        if cfg.get("username"):
            base["username"] = cfg["username"]
            base["password"] = cfg.get("password") or ""
        if proto == "https":
            base["tls"] = {"enabled": True, "insecure": True}
    elif proto == "socks5":
        base["type"] = "socks"
        base["version"] = "5"
        if cfg.get("username"):
            base["username"] = cfg["username"]
            base["password"] = cfg.get("password") or ""
    elif proto in ("hysteria2", "hy2"):
        base["type"] = "hysteria2"
        base["password"] = cfg.get("password") or cfg.get("auth") or ""
        base["tls"] = {"enabled": True, "insecure": True,
                       "server_name": cfg.get("sni") or server}
    elif proto == "tuic":
        base["type"] = "tuic"
        base.update({"uuid": cfg.get("id") or "",
                     "password": cfg.get("password") or ""})
        base["tls"] = {"enabled": True, "insecure": True,
                       "server_name": cfg.get("sni") or server}
    else:
        raise ValueError(f"内核不支持协议 {proto}")

    tls = _tls(node)
    if tls and "tls" not in base:
        base["tls"] = tls
    tr = _stream(node)
    if tr:
        base["transport"] = tr
    return base


def build_config(node: Dict[str, Any], socks_port: int,
                 log_level: str = "warn") -> Dict[str, Any]:
    """最小可用配置：一个 socks 入站 + 一个节点出站 + 直连兜底。"""
    return {
        "log": {"level": log_level, "timestamp": True},
        # DNS 一律经隧道远端解析：目标域名以明文 DNS 查询形式出现在本地链路上
        # 本身就是泄漏面（境内 DNS 还会把境外域名污染成黑洞地址）。
        # detour=relay-out 表示 DoH 查询本身也经节点发出，
        # 解析结果与请求出口保持同一视角。
        "dns": {
            "servers": [
                {"type": "https", "tag": "dns-remote", "server": "1.1.1.1",
                 "server_port": 443, "detour": "relay-out"},
                {"type": "https", "tag": "dns-remote-backup", "server": "8.8.8.8",
                 "server_port": 443, "detour": "relay-out"},
                {"type": "local", "tag": "dns-local"},
            ],
            "final": "dns-remote",
            "strategy": "prefer_ipv4",
        },
        "inbounds": [{
            "type": "socks", "tag": "relay-in",
            "listen": "127.0.0.1", "listen_port": socks_port,
            "sniff": False,
        }],
        "outbounds": [
            outbound_for(node),
            {"type": "direct", "tag": "direct"},
            {"type": "block", "tag": "block"},
        ],
        # 沙箱内 auto_detect_interface 会选到无法出网的默认网关，禁用之。
        # default_domain_resolver 只用于「节点服务器自己的域名」——它本来就是
        # 代理地址，不存在泄漏面；其余域名一律走 dns-remote。
        "route": {"final": "relay-out", "default_domain_resolver": "dns-local"},
    }


@dataclass
class EngineStatus:
    available: bool = False
    running: bool = False
    backend: str = "native"
    binary: str = ""
    version: str = ""
    pid: int = 0
    socks: str = ""
    node: str = ""
    started: float = 0.0
    restarts: int = 0
    last_error: str = ""
    log: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        d = dict(self.__dict__)
        d["uptime_s"] = int(time.time() - self.started) if self.running and self.started else 0
        from core import redact as _redact
        d["log"] = _redact.redact_lines(self.log, limit=12)
        return d


class SingBoxEngine:
    """sing-box 子进程管理：启动、健康检查、崩溃退避重启、干净退出。"""

    name = "sing-box"

    def __init__(self, binary: Optional[str] = None, workdir: Optional[str] = None,
                 log_lines: int = 200):
        self.binary = binary or find_binary("sing-box")
        self.workdir = workdir or os.path.join(tempfile.gettempdir(), "relay-engine")
        os.makedirs(self.workdir, exist_ok=True)
        self._proc: Optional[subprocess.Popen] = None
        self._lock = threading.RLock()
        self._status = EngineStatus(available=bool(self.binary),
                                    binary=self.binary or "",
                                    backend=self.name)
        self._log_lines = log_lines
        self._stopping = False
        self._node: Dict[str, Any] = {}
        self._socks_port = 0
        self._watch: Optional[threading.Thread] = None

    # ---- 自检 ----
    def version(self) -> str:
        """读内核版本。首次运行时杀软扫描会让进程启动变慢，所以重试两次。"""
        if not self.binary:
            return ""
        last = ""
        for _ in range(2):
            try:
                out = proc.run([self.binary, "version"], capture_output=True,
                               text=True, timeout=20)
                txt = (out.stdout or "") or (out.stderr or "")
                line = txt.strip().splitlines()[0] if txt.strip() else ""
                if line:
                    return line
            except Exception as e:
                last = f"{type(e).__name__}: {e}"
        if last:
            self._status.last_error = last
        return ""

    def check_config(self, cfg: Dict[str, Any]) -> tuple:
        """用内核自己校验配置，比我们猜字段名可靠。"""
        path = os.path.join(self.workdir, "check.json")
        fileio.atomic_write_json(path, cfg, indent=None)
        try:
            # 首次调用时杀毒软件要扫描 74MB 内核，10s 容易误判为节点不可用 → 放宽到 30s
            r = proc.run([self.binary, "check", "-c", path],
                         capture_output=True, text=True, timeout=30)
            return r.returncode == 0, (r.stderr or r.stdout or "").strip()[:300]
        except Exception as e:
            return False, f"{type(e).__name__}: {e}"

    # ---- 生命周期 ----
    def start(self, node: Dict[str, Any], socks_port: int = 0,
              auto_restart: bool = True) -> EngineStatus:
        if not self.binary:
            self._status.last_error = "未找到 sing-box 可执行文件"
            return self._status
        with self._lock:
            self.stop()
            self._stopping = False
            port = socks_port or free_port()
            cfg = build_config(node, port)
            ok, err = self.check_config(cfg)
            if not ok:
                self._status.last_error = f"配置校验失败: {err}"
                self._status.running = False
                return self._status
            cfg_path = os.path.join(self.workdir, "config.json")
            fileio.atomic_write_json(cfg_path, cfg)
            try:
                extra: Dict[str, Any] = {}
                if sys.platform.startswith("linux"):
                    extra["preexec_fn"] = _die_with_parent
                self._proc = proc.popen(
                    [self.binary, "run", "-c", cfg_path],
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    text=True, bufsize=1,
                    # 父进程一死，内核跟着死：sing-box 是守护进程，
                    # 父进程被强杀（SIGKILL）时没有机会调 stop()，
                    # 它会继续占着内存与端口活在本机上。
                    **extra)
            except Exception as e:
                self._status.last_error = f"启动失败: {e}"
                return self._status
            self._node = node
            self._socks_port = port
            self._status.running = True
            self._status.pid = self._proc.pid
            self._status.socks = f"127.0.0.1:{port}"
            self._status.node = f"{node.get('protocol')}://{node.get('ip')}:{node.get('port')}"
            self._status.started = time.time()
            self._status.last_error = ""
            self._status.version = self.version()
            threading.Thread(target=self._pump_log, args=(self._proc,),
                             daemon=True, name="engine-log").start()
            if not self._wait_ready(port, 6.0):
                self._status.last_error = "内核启动后未监听 socks 端口"
                self.stop()
                return self._status
            if auto_restart:
                self._watch = threading.Thread(target=self._supervise, daemon=True,
                                               name="engine-supervise")
                self._watch.start()
            return self._status

    def _wait_ready(self, port: int, timeout: float) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self._proc and self._proc.poll() is not None:
                return False
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.4):
                    return True
            except OSError:
                time.sleep(0.15)
        return False

    def _pump_log(self, proc: subprocess.Popen) -> None:
        try:
            for line in proc.stdout or []:
                line = line.rstrip()
                if not line:
                    continue
                self._status.log.append(line)
                if len(self._status.log) > self._log_lines:
                    del self._status.log[: len(self._status.log) - self._log_lines]
        except Exception:
            pass

    def _supervise(self) -> None:
        """崩溃退避重启：1s/2s/4s，最多 4 次；连续失败就停下并留下原因。"""
        backoff = 1.0
        for _ in range(4):
            proc = self._proc
            if proc is None:
                return
            proc.wait()
            if self._stopping:
                return
            self._status.restarts += 1
            self._status.last_error = f"内核退出（code={proc.returncode}），{backoff:.0f}s 后重启"
            time.sleep(backoff)
            backoff *= 2
            if self._stopping or not self._node:
                return
            self.start(self._node, self._socks_port, auto_restart=False)
            if not self._status.running:
                return
            backoff = 1.0
        self._status.last_error = self._status.last_error or "多次重启失败，已停止"

    def stop(self, timeout: float = 3.0) -> bool:
        """停内核：先礼后兵，最后必须**确认进程消失**。

        返回 True 表示确认没有内核进程留在本机。

        为什么不能只 terminate 了事：sing-box 是 Go 程序，带本地套接字与日志
        管道时 terminate 可能只是关掉窗口、进程还在；它一旦活过 app 退出，
        `bin/sing-box.exe` 就锁住了整个安装目录，用户删不掉、覆盖安装失败，
        反馈回来的话是「点了退出，文件夹正在使用」。这里 terminate → kill →
        taskkill /T 三级，每一级都等它真的消失。
        """
        with self._lock:
            self._stopping = True
            p, self._proc = self._proc, None
            pid = int(getattr(p, "pid", 0) or 0)
            if p is not None:
                try:
                    p.terminate()
                    p.wait(timeout=timeout)
                except Exception:
                    try:
                        p.kill()
                        p.wait(timeout=timeout)
                    except Exception:
                        pass
                if pid and proc.is_alive(pid):
                    proc.kill_tree(pid, timeout=5.0)
            self._status.running = False
            self._status.pid = 0
            return not (pid and proc.is_alive(pid))

    def status(self) -> EngineStatus:
        if self.binary and not self._status.version:
            self._status.version = self.version()      # 只探测一次，之后缓存
        if self._proc is not None and self._proc.poll() is not None:
            self._status.running = False
        if self._status.running:
            try:
                with socket.create_connection(("127.0.0.1", self._socks_port), timeout=0.3):
                    self._status.last_error = ""
            except OSError:
                pass
        return self._status


# ---------------------------------------------------------------- 内核适配层
# 为什么要有这一层：协议在换代，内核也在换代。把"用什么内核"与"要不要用内核"
# 分开，将来换 mihomo / Xray 或新增新协议内核时，只要注册一个适配器，
# 上层的节点、订阅、控制台、CLI、MCP 全都不用改。

class EngineAdapter:
    """内核适配器契约。实现这三个成员即可被 Engine 使用。"""

    name = "base"

    def supports(self, protocol: str) -> bool:      # pragma: no cover - 契约
        return False

    def build_config(self, node: Dict[str, Any], socks_port: int,
                     log_level: str = "warn") -> Dict[str, Any]:  # pragma: no cover
        raise NotImplementedError

    def check_config(self, config: Dict[str, Any]) -> Tuple[bool, str]:  # pragma: no cover
        raise NotImplementedError


class SingBoxAdapter(EngineAdapter):
    """sing-box 1.14：当前唯一实装的内核，协议覆盖最全（含 REALITY/Hysteria2/TUIC）。"""

    name = "sing-box"

    def supports(self, protocol: str) -> bool:
        return (protocol or "").lower() in PROTOCOLS

    def build_config(self, node, socks_port, log_level="warn"):
        return build_config(node, socks_port, log_level=log_level)

    def check_config(self, config):
        return SingBoxEngine().check_config(config)


BACKENDS: Dict[str, EngineAdapter] = {"sing-box": SingBoxAdapter()}


def register_backend(adapter: EngineAdapter) -> None:
    """注册新内核（插件/扩展用）：之后可用 RELAY_ENGINE=名字 切换。"""
    if not getattr(adapter, "name", ""):
        raise ValueError("适配器必须有 name")
    BACKENDS[adapter.name] = adapter


def backend(name: str = "") -> EngineAdapter:
    want = (name or os.environ.get("RELAY_ENGINE") or "sing-box").lower()
    return BACKENDS.get(want) or BACKENDS["sing-box"]


ENGINE = SingBoxEngine()
