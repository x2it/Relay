# -*- coding: utf-8 -*-
"""本地代理转发服务器。

工作原理：
- 本地起一个 HTTP 代理端口（默认 127.0.0.1:8888）。
- 客户端（浏览器/系统代理）把请求发到本端口。
- 普通HTTP请求：本地代理解析后通过"上游代理"转发。
- HTTPS请求：客户端发 CONNECT，本地代理让上游代理建立 TCP 隧道，
  之后两端双向转发原始字节，流量由目标站点 TLS 端到端加密，
  上游代理和本地代理都看不到明文，即"加密访问"。
- 上游代理可选 http / https / socks5 / ss / vmess / vless / trojan；
  其中加密协议（ss/vmess/vless/trojan）通过统一入口 connect_proxy 建立
  直达目标站点的加密隧道，当前代理失败可自动切换。
- 可选 Token 鉴权：防止局域网他人蹭用本地端口。
"""
import os
import socket
import select
import threading
import time
import secrets
import atexit
import ipaddress
from core import netinfo as _netinfo
from collections import deque
from typing import List, Dict, Optional, Callable, Tuple

from core import errlog, fileio
from config import (DATA_DIR, DEFAULT_LOCAL_HOST, DEFAULT_LOCAL_PORT,
                    PROXY_MODE_GLOBAL, PROXY_MODE_SMART, PROXY_MODE_DIRECT,
                    APP_NAME, APP_COPYRIGHT)
from core.protocols import connect_proxy, TUNNEL_PROTOCOLS, ENCRYPTED_PROTOCOLS


def _now_text() -> str:
    import datetime
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# ---------- Windows 系统代理管理（两阶段提交 + 必达恢复） ----------

class SystemProxyManager:
    """安全地开关 Windows 系统代理。

    核心原则：两阶段提交 + 完整备份 + 必达恢复 + **崩溃后自愈**。
    - 写入前完整备份所有相关注册表键值。
    - 只有确认本地代理端口在监听时才开启系统代理。
    - 进程退出/异常时必达恢复（atexit + try/finally）。
    - 接管标记与备份同时落盘：被强杀/断电时内存里的备份没了，但盘上还在，
      下次启动 `recover_leftover()` 认得出来并自动恢复，不会把机器留在
      「系统代理指向一个已经关掉的端口」这种全网断的状态。
    - 提供紧急恢复入口：一键关闭系统代理并恢复原值。
    """

    KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
    STATE_FILE = os.path.join(DATA_DIR, "system_proxy.json")

    def __init__(self):
        self._backup = None  # {ProxyEnable, ProxyServer, ProxyOverride, AutoConfigURL}
        self._applied = False  # 当前是否由本程序接管

    def backup(self):
        """备份当前系统代理设置。"""
        import winreg
        try:
            k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.KEY_PATH, 0, winreg.KEY_READ)
            data = {}
            for val in ("ProxyEnable", "ProxyServer", "ProxyOverride", "AutoConfigURL"):
                try:
                    v, _ = winreg.QueryValueEx(k, val)
                    data[val] = v
                except FileNotFoundError:
                    data[val] = None
            winreg.CloseKey(k)
            self._backup = data
            return data
        except Exception:
            self._backup = {"ProxyEnable": None, "ProxyServer": None,
                            "ProxyOverride": None, "AutoConfigURL": None}
            return self._backup

    def _notify_changed(self):
        """通知 Windows 代理设置已变更。"""
        import ctypes
        w = ctypes.windll.wininet
        w.InternetSetOptionW(None, 39, None, 0)  # INTERNET_OPTION_SETTINGS_CHANGED
        w.InternetSetOptionW(None, 37, None, 0)  # INTERNET_OPTION_REFRESH

    def enable(self, host: str, port: int) -> bool:
        """开启系统代理指向本地代理。必须先确认本地代理在监听。"""
        import winreg
        # 两阶段：确认端口在监听
        try:
            s = socket.create_connection((host, port), timeout=3)
            s.close()
        except Exception:
            return False  # 本地代理没起来，绝不改系统代理

        self.backup()
        proxy_str = f"http={host}:{port};https={host}:{port}"
        try:
            k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.KEY_PATH, 0, winreg.KEY_ALL_ACCESS)
            winreg.SetValueEx(k, "ProxyEnable", 0, winreg.REG_DWORD, 1)
            winreg.SetValueEx(k, "ProxyServer", 0, winreg.REG_SZ, proxy_str)
            # 清空 ProxyOverride，确保所有流量都走代理
            winreg.SetValueEx(k, "ProxyOverride", 0, winreg.REG_SZ, "")
            winreg.CloseKey(k)
            self._applied = True
            self._notify_changed()
            # 接管标记 + 备份落盘：崩溃后靠它自愈（内存里的备份会随进程消失）
            fileio.atomic_write_json(self.STATE_FILE, {
                "applied": True, "proxy": proxy_str,
                "backup": self._backup or {}, "at": _now_text(),
            })
            # 装开机自愈：关机/重启来不及还原时，下次登录自动修
            self.install_login_heal()
            # 注册必达恢复（多次开启只注册一次，避免退出时重复恢复）
            if not getattr(self, "_atexit_done", False):
                atexit.register(self.restore)
                self._atexit_done = True
            return True
        except Exception:
            self.restore()  # 写失败立即恢复
            return False

    def restore(self):
        """恢复系统代理到备份状态（紧急恢复也走这里）。"""
        import winreg
        if not self._backup:
            # 没有备份也强制关闭代理（最安全）
            try:
                k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.KEY_PATH, 0, winreg.KEY_ALL_ACCESS)
                winreg.SetValueEx(k, "ProxyEnable", 0, winreg.REG_DWORD, 0)
                winreg.CloseKey(k)
                self._notify_changed()
            except Exception:
                pass
            return

        try:
            k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.KEY_PATH, 0, winreg.KEY_ALL_ACCESS)
            # 逐项恢复
            if self._backup.get("ProxyEnable") is not None:
                winreg.SetValueEx(k, "ProxyEnable", 0, winreg.REG_DWORD, self._backup["ProxyEnable"])
            else:
                try:
                    winreg.DeleteValue(k, "ProxyEnable")
                except Exception:
                    pass

            if self._backup.get("ProxyServer") is not None:
                winreg.SetValueEx(k, "ProxyServer", 0, winreg.REG_SZ, self._backup["ProxyServer"])
            else:
                try:
                    winreg.DeleteValue(k, "ProxyServer")
                except Exception:
                    pass

            if self._backup.get("ProxyOverride") is not None:
                winreg.SetValueEx(k, "ProxyOverride", 0, winreg.REG_SZ, self._backup["ProxyOverride"])
            else:
                try:
                    winreg.DeleteValue(k, "ProxyOverride")
                except Exception:
                    pass

            if self._backup.get("AutoConfigURL") is not None:
                winreg.SetValueEx(k, "AutoConfigURL", 0, winreg.REG_SZ, self._backup["AutoConfigURL"])
            else:
                try:
                    winreg.DeleteValue(k, "AutoConfigURL")
                except Exception:
                    pass

            winreg.CloseKey(k)
            self._applied = False
            self._notify_changed()
            self._clear_marker()
            self.remove_login_heal()
        except Exception as exc:  # noqa: BLE001 - 恢复失败必须留痕，否则用户以为网好了
            errlog.record(exc, "systemproxy.restore")

    def _clear_marker(self) -> None:
        try:
            if os.path.exists(self.STATE_FILE):
                os.remove(self.STATE_FILE)
        except OSError as exc:
            errlog.record(exc, "systemproxy.clear_marker")

    def recover_leftover(self) -> Optional[str]:
        """上次异常退出留下的接管标记：认出来就恢复，返回一句给用户看的话。

        为什么必须有：进程被强杀（任务管理器结束、断电、蓝屏）时 atexit 不会跑，
        注册表里留着 `127.0.0.1:8888`，而那个端口已经没人监听，浏览器报
        「代理服务器拒绝连接」，用户以为整个网络坏了，却找不到是谁改的。
        """
        state = fileio.read_json(self.STATE_FILE, None)
        if not isinstance(state, dict) or not state.get("applied"):
            return None
        backup = state.get("backup") if isinstance(state.get("backup"), dict) else {}
        self._backup = backup
        self.restore()
        self._applied = False
        return ("上次退出时没来得及还原系统代理，已自动恢复原设置"
                if not self.is_proxy_broken() else
                "上次异常退出残留了系统代理，自动恢复失败，请点「恢复」")

    # ---- 开机自愈：进程没机会退出（关机 / 重启 / 蓝屏）时，下次登录先修网络 ----

    RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
    RUN_VALUE = "RelayProxyHeal"

    def install_login_heal(self, exe_path: Optional[str] = None) -> bool:
        """把「登录时跑一次 --heal-proxy」写进当前用户的开机启动项。

        为什么必须有：关机 / 重启时进程是被系统结束的，atexit 不会跑，注册表里
        还留着 `127.0.0.1:8888` 而那个端口没人监听。用户第二天开机就是「上不了网」，
        还得先把这个程序打开才恢复，这不合理，网络不该依赖某个程序被记得启动。
        """
        import sys
        import winreg
        exe = exe_path or sys.executable
        try:
            k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.RUN_KEY, 0, winreg.KEY_ALL_ACCESS)
            try:
                winreg.SetValueEx(k, self.RUN_VALUE, 0, winreg.REG_SZ, f'"{exe}" --heal-proxy')
            finally:
                winreg.CloseKey(k)
            return True
        except Exception as exc:  # noqa: BLE001 - 装不上不阻塞主流程，但要留痕
            errlog.record(exc, "systemproxy.install_login_heal")
            return False

    def remove_login_heal(self) -> None:
        """清掉开机启动项：正常退出后不该在每次登录都拉起一个进程。"""
        import winreg
        try:
            k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.RUN_KEY, 0, winreg.KEY_ALL_ACCESS)
            try:
                winreg.DeleteValue(k, self.RUN_VALUE)
            finally:
                winreg.CloseKey(k)
        except Exception:
            pass

    def login_heal_installed(self) -> bool:
        import winreg
        try:
            k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.RUN_KEY, 0, winreg.KEY_READ)
            try:
                winreg.QueryValueEx(k, self.RUN_VALUE)
                return True
            finally:
                winreg.CloseKey(k)
        except Exception:
            return False

    def heal_orphan(self, host: str = "", port: int = 0) -> Optional[str]:
        """系统代理指着本地端口、但那个端口已经没人监听：判定为残留并恢复。

        与 `recover_leftover()` 的分工：那个看「我们自己的接管标记」，这个看
        「注册表当前值 + 端口是否活着」，所以能兜住老版本留下的现场（老版本
        `quit` 只停服务、不还原代理，标记也没清）。
        """
        host = host or DEFAULT_LOCAL_HOST
        port = port or DEFAULT_LOCAL_PORT
        target = f"{host}:{port}"
        enabled, server = 0, ""
        try:
            import winreg
            k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.KEY_PATH, 0, winreg.KEY_READ)
            try:
                try:
                    enabled = int(winreg.QueryValueEx(k, "ProxyEnable")[0] or 0)
                except FileNotFoundError:
                    enabled = 0
                try:
                    server = str(winreg.QueryValueEx(k, "ProxyServer")[0] or "")
                except FileNotFoundError:
                    server = ""
            finally:
                winreg.CloseKey(k)
        except Exception:
            return None                      # 非 Windows / 读不到：不是我们要管的事
        if not enabled or target not in server:
            return None
        try:
            s = socket.create_connection((host, port), timeout=1)
            s.close()
            return None                      # 端口活着：说明程序在跑，不能动
        except Exception:
            pass
        # 端口死了而代理还指着它，这就是「重启后上不了网」的现场
        state = fileio.read_json(self.STATE_FILE, None)
        if isinstance(state, dict) and isinstance(state.get("backup"), dict):
            self._backup = state["backup"]
        self.restore()
        self._applied = False
        return "系统代理指向本地端口但程序没在运行，已恢复原来的网络设置"

    def is_proxy_broken(self) -> bool:
        """当前注册表里是否还指着本机的代理端口（用来判断恢复有没有真的成功）。"""
        proxy = ""
        try:
            import winreg
            k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.KEY_PATH, 0, winreg.KEY_READ)
            try:
                proxy = str(winreg.QueryValueEx(k, "ProxyServer")[0] or "")
            finally:
                winreg.CloseKey(k)
        except Exception:  # noqa: BLE001 - 非 Windows 或读不到都当作「不是我们造成的」
            return False
        return "127.0.0.1" in proxy or "localhost" in proxy

    def emergency_restore(self):
        """紧急恢复网络：强制关闭系统代理 + 恢复原值。"""
        self.restore()
        self._applied = False

    @property
    def is_applied(self) -> bool:
        return self._applied


# ---------- 规则引擎：判断域名直连还是走代理 ----------

class RuleEngine:
    """根据域名清单决定 direct / proxy。"""

    def __init__(self, mode: str = PROXY_MODE_SMART,
                 direct_domains: Optional[List[str]] = None,
                 proxy_domains: Optional[List[str]] = None):
        self.mode = mode
        # 转成小写后缀集合，便于匹配
        self._direct = {d.lower().lstrip(".") for d in (direct_domains or [])}
        self._proxy = {d.lower().lstrip(".") for d in (proxy_domains or [])}

    def update(self, mode: str = None, direct_domains: List[str] = None,
               proxy_domains: List[str] = None):
        if mode is not None:
            self.mode = mode
        if direct_domains is not None:
            self._direct = {d.lower().lstrip(".") for d in direct_domains}
        if proxy_domains is not None:
            self._proxy = {d.lower().lstrip(".") for d in proxy_domains}

    @staticmethod
    def _host_base(host: str) -> str:
        h = (host or "").lower().strip()
        # 去端口
        if ":" in h:
            h = h.split(":", 1)[0]
        return h

    @staticmethod
    def _is_local_host(host: str) -> bool:
        """是否本机/局域网地址（loopback / 私网 / 链路本地 / localhost）。

        这类地址必须直连：上游海外代理无法访问用户本机的 127.0.0.1、
        局域网 IP 或 localhost 服务，否则"访问不了本地"。
        """
        h = (host or "").lower().strip()
        if not h:
            return False
        if h == "localhost" or h.endswith(".localhost"):
            return True
        if ":" in h:
            h = h.split(":", 1)[0]
        try:
            ip = ipaddress.ip_address(h)
        except ValueError:
            return False
        return (ip.is_loopback or ip.is_private or ip.is_link_local
                or ip.is_reserved or ip.is_unspecified)

    def _matches(self, host: str, domains: set) -> bool:
        h = self._host_base(host)
        if not h:
            return False
        # IP 地址直接跳过域名匹配
        if all(p.isdigit() for p in h.split(".")) and h.count(".") == 3:
            return False
        # 命中：host 等于该项，或以 .该项 结尾
        for d in domains:
            if h == d or h.endswith("." + d):
                return True
        return False

    def decide(self, host: str) -> str:
        """返回 'direct' 或 'proxy'。"""
        # 本机/局域网地址永远直连（任何模式下都不能走海外代理）
        if self._is_local_host(host):
            return "direct"
        if self.mode == PROXY_MODE_GLOBAL:
            return "proxy"
        if self.mode == PROXY_MODE_DIRECT:
            return "direct"
        # smart：用户显式直连清单 > 用户显式代理清单 > 内置境外判定 > 默认直连
        #
        # 旧逻辑是「未知域名一律走代理」。国内长尾域名（政务/银行/学校/地方门户/
        # 小程序接口）永远列不全，于是开着智能模式访问国内站点也要先出国绕一圈：
        # 上游抖动时逐个白等超时，用户看到的就是「国内网断了」。方向必须是
        # 默认直连，境外高频站点是有限集，可以维护；国内长尾无法穷举。
        if self._matches(host, self._direct):
            return "direct"
        if self._matches(host, self._proxy):
            return "proxy"
        try:
            from core import routes as _routes
            return "proxy" if _routes.is_overseas(host) else "direct"
        except Exception:
            return "direct"


# ---------- SOCKS5 上游握手（无第三方依赖） ----------

def _socks5_connect(upstream_sock: socket.socket, host: str, port: int) -> bool:
    try:
        # 握手：无需认证
        upstream_sock.sendall(b"\x05\x01\x00")
        resp = upstream_sock.recv(2)
        if len(resp) < 2 or resp[0] != 0x05 or resp[1] != 0x00:
            return False
        # 请求连接
        try:
            ip = socket.inet_aton(host)
            req = b"\x05\x01\x00\x01" + ip + port.to_bytes(2, "big")
        except OSError:
            hb = host.encode("idna")
            req = b"\x05\x01\x00\x03" + bytes([len(hb)]) + hb + port.to_bytes(2, "big")
        upstream_sock.sendall(req)
        # 读取完整 SOCKS5 响应
        def _recv_exact(n):
            data = b""
            while len(data) < n:
                chunk = upstream_sock.recv(n - len(data))
                if not chunk:
                    break
                data += chunk
            return data
        rep = _recv_exact(4)
        if len(rep) < 2 or rep[1] != 0x00:
            return False
        atyp = rep[3] if len(rep) >= 4 else 0x01
        if atyp == 0x01:  # IPv4
            _recv_exact(6)
        elif atyp == 0x03:  # Domain
            dlen_data = _recv_exact(1)
            if dlen_data:
                dlen = dlen_data[0]
                _recv_exact(dlen + 2)
        elif atyp == 0x04:  # IPv6
            _recv_exact(18)
        return True
    except Exception:
        return False


# ---------- SOCKS4/SOCKS4a 上游握手（无第三方依赖） ----------

def _recv_exact_n(sock: socket.socket, n: int) -> bytes:
    """精确读取 n 字节；EOF 时返回已读部分。"""
    data = b""
    while len(data) < n:
        chunk = sock.recv(n - len(data))
        if not chunk:
            break
        data += chunk
    return data


def build_socks4_request(host: str, port: int, userid: str = "") -> bytes:
    """构造 SOCKS4 CONNECT 请求字节流。

    格式：VN(0x04) + CD(0x01=CONNECT) + 端口(2, 大端) + IP(4) + USERID + 0x00。
    目标为域名时走 SOCKS4a：占位 IP 0.0.0.1，域名附在 USERID 之后以 0x00 终止，
    由代理侧负责解析。
    """
    port_b = int(port).to_bytes(2, "big")
    uid = userid.encode("utf-8", "ignore")
    try:
        ip_b = socket.inet_aton(host)
        return b"\x04\x01" + port_b + ip_b + uid + b"\x00"
    except OSError:
        # SOCKS4a：0.0.0.x（末字节非 0）表示交由代理解析域名
        return (b"\x04\x01" + port_b + b"\x00\x00\x00\x01"
                + uid + b"\x00" + host.encode("idna") + b"\x00")


def parse_socks4_reply(data: bytes) -> bool:
    """解析 SOCKS4 8 字节回复：VN=0x00 且 CD=0x5A(请求许可) 即成功。"""
    return len(data) >= 2 and data[0] == 0x00 and data[1] == 0x5A


def _socks4_connect(upstream_sock: socket.socket, host: str, port: int) -> bool:
    """完成 SOCKS4/SOCKS4a CONNECT 握手，成功返回 True。"""
    try:
        upstream_sock.sendall(build_socks4_request(host, port))
        reply = _recv_exact_n(upstream_sock, 8)
        return parse_socks4_reply(reply)
    except Exception:
        return False


def build_http_connect_request(host: str, port: int) -> bytes:
    """构造发往 HTTP 上游代理的 CONNECT 请求字节流（抽出便于单测）。"""
    return (f"CONNECT {host}:{port} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n\r\n").encode("latin-1")


# ---------- 上游代理选择 ----------

def _tier_rank(proxy: Dict) -> int:
    """选路优先级：0 = 自备订阅，1 = 公开源。旧数据里的 "paid" 等同自备。"""
    from core.feeds import normalize_tier, TIER_OWN
    return 0 if normalize_tier(proxy.get("tier")) == TIER_OWN else 1


class ProxyRotator:
    """从存活代理列表中挑选并轮换上游代理。"""

    def __init__(self, get_proxies: Callable[[], List[Dict]],
                 auto_switch: bool = True,
                 max_latency_ms: int = 3000,
                 min_speed_kbps: float = 0.0):
        self._get = get_proxies
        self._lock = threading.Lock()
        self._current: Optional[Dict] = None
        self._idx = 0
        self._idx_https = 0
        self._fails: Dict[tuple, int] = {}
        self.auto_switch = auto_switch
        self.max_latency_ms = max_latency_ms
        self.min_speed_kbps = min_speed_kbps
        self._fail_count = 0
        self._locked: Optional[Dict] = None   # 锁定的代理（优先级最高，不自动切换）

    def set_quality_gate(self, max_latency_ms: Optional[int] = None,
                         min_speed_kbps: Optional[float] = None):
        """运行时更新品质门槛（设置保存后调用）。"""
        with self._lock:
            if max_latency_ms is not None:
                self.max_latency_ms = max_latency_ms
            if min_speed_kbps is not None:
                self.min_speed_kbps = min_speed_kbps

    def _meets_gate(self, p: Dict) -> bool:
        """单个代理是否满足品质门槛（alive + 延迟≤上限 + 速度≥下限）。未测速的节点按 alive 放行。"""
        if not p.get("alive"):
            return False
        # 证书被替换的节点一律不当出口：它的流量在中间是可读可改的。
        # 这不是"慢"，把用户送上去只会看到浏览器的红色告警。
        if p.get("cert") == "bad":
            return False
        # 延迟门槛只对「真测出延迟」的节点生效。未测速（None / 0）不能按 99999 处理：
        # 那样刚导入订阅、还没跑验证时全部节点都被判超限，一启动就是 502 No Available Upstream。
        lat = p.get("latency_ms")
        if lat and lat > self.max_latency_ms:
            return False
        # 速度门槛：仅对已测过速度的节点生效（speed_kbps > 0 说明真测过）。
        # 新抓回来、还没验证的节点（speed_kbps=0）不应被过滤，否则用户无节点可用。
        if self.min_speed_kbps > 0:
            spd = p.get("speed_kbps") or 0.0
            if spd > 0 and spd < self.min_speed_kbps:
                return False
        return True

    def _candidates(self) -> List[Dict]:
        alive = [p for p in self._get() if self._meets_gate(p)]
        # 优先级：自备订阅（tier=own）> 公开源；再按 HTTPS 可用、延迟
        alive.sort(key=lambda p: (0 if _tier_rank(p) == 0 else 1,
                                  not p.get("https_ok", False),
                                  p.get("latency_ms", 99999)))
        return alive

    def _https_candidates(self) -> List[Dict]:
        """仅返回 HTTPS 可用代理。"""
        alive = [p for p in self._get()
                 if self._meets_gate(p) and p.get("https_ok")]
        alive.sort(key=lambda p: p.get("latency_ms", 99999))
        return alive

    # ---------- 锁定：固定当前出口，不被自动轮换 ----------

    def lock(self, proxy: Optional[Dict] = None):
        """锁定指定出口（即使失败也不自动切换）；传 None 解除锁定。线程安全。"""
        with self._lock:
            if proxy is None:
                self._locked = None
                return
            self._locked = proxy
            self._current = proxy

    def unlock(self):
        """解除锁定，恢复自动轮换。"""
        with self._lock:
            self._locked = None

    def lock_best_https(self, exclude=None) -> Optional[Dict]:
        """锁定到「HTTPS 候选里第一个不在 exclude 的节点」，并返回它。

        供「打开站点前自检失败 → 自动换一个出口」使用：只在已验证 HTTPS 的候选里挑，
        绝不把出口切到 TCP 通但建不了隧道的节点（那正是浏览器打不开的直接原因）。
        """
        skip = exclude or set()
        with self._lock:
            for p in self._https_candidates():
                key = (p.get("ip"), p.get("port"))
                if key in skip:
                    continue
                self._locked = p
                self._current = p
                return p
            return None

    def is_locked(self) -> bool:
        """当前是否处于锁定状态。"""
        with self._lock:
            return self._locked is not None

    def locked_proxy(self) -> Optional[Dict]:
        """返回当前锁定的代理（未锁定返回 None）。"""
        with self._lock:
            return self._locked

    def current(self) -> Optional[Dict]:
        with self._lock:
            # 锁定时直接返回锁定代理，不参与自动选优/轮换
            if self._locked is not None:
                return self._locked
            if self._current and self._current.get("alive"):
                return self._current
            cands = self._candidates()
            if not cands:
                return None
            self._idx %= len(cands)
            self._current = cands[self._idx]
            return self._current

    def pick(self) -> Optional[Dict]:
        """取一个可用出口。锁定优先。"""
        with self._lock:
            if self._locked is not None:
                return self._locked
            cands = self._candidates()
            if not cands:
                return self._current
            if self._current in cands:
                return self._current
            self._idx %= len(cands)
            self._current = cands[self._idx]
            return self._current

    def pick_https(self) -> Optional[Dict]:
        """取一个 HTTPS 可用出口（用于 CONNECT 隧道）。"""
        with self._lock:
            if self._locked is not None:
                if self._locked.get("https_ok") is False:
                    self._locked = None   # 锁定的节点已判定失效：不再往它身上送流量
                else:
                    return self._locked
            cands = self._https_candidates()
            if not cands:
                # 没有 HTTPS 可用代理，回退到全部可用
                all_cands = self._candidates()
                if not all_cands:
                    return self._current
                self._idx %= len(all_cands)
                self._current = all_cands[self._idx]
                return self._current
            self._idx_https %= len(cands)
            self._current = cands[self._idx_https]
            return self._current

    def rotate(self) -> Optional[Dict]:
        """主动切换到下一个。锁定时无效。"""
        with self._lock:
            if self._locked is not None:
                return self._locked
            cands = self._candidates()
            if not cands:
                return self._current
            self._idx = (self._idx + 1) % len(cands)
            self._current = cands[self._idx]
            return self._current

    def rotate_https(self) -> Optional[Dict]:
        """在 HTTPS 可用代理中切换。"""
        with self._lock:
            if self._locked is not None:
                return self._locked
            cands = self._https_candidates()
            if not cands:
                # 回退到全部
                all_cands = self._candidates()
                if not all_cands:
                    return self._current
                self._idx = (self._idx + 1) % len(all_cands)
                self._current = all_cands[self._idx]
                return self._current
            self._idx_https = (self._idx_https + 1) % len(cands)
            self._current = cands[self._idx_https]
            return self._current

    def report_fail(self, proxy: Dict):
        """出口建隧道失败。

        以前这里「不修改验证结果、锁定时不切换」，两条加在一起就是死锁：
        锁定到一个已经死掉的节点后，浏览器每个 HTTPS 请求都 502
        （Chrome/Edge 显示 ERR_TUNNEL_CONNECTION_FAILED），而界面仍然写着
        「可用 6 · 已锁定」，用户完全没有别的路可走。

        现在按「失败两次即纠正」处理：两次不同请求都建不起隧道，说明这条
        「可用」是过期结论，就地改成不可用（并让锁定让位到下一候选），
        界面数字也随之变真。一次失败可能只是抖动，不动它。
        """
        key = None
        if proxy:
            key = (proxy.get("ip"), proxy.get("port"))
        with self._lock:
            self._fail_count += 1
            if key is not None:
                n = self._fails.get(key, 0) + 1
                self._fails[key] = n
                if n >= 2:
                    proxy["https_ok"] = False
                    if not proxy.get("alive"):
                        proxy["alive"] = False
                    if self._locked is not None and \
                            (self._locked.get("ip"), self._locked.get("port")) == key:
                        # 锁定的那条已经死了：让位，但保留用户原意（下次还会优先它）
                        self._locked = None
            # 锁定模式下不自动切换（除非上面刚判定失效解了锁）
            if self._locked is not None:
                return
            if self.auto_switch:
                self._idx += 1
                cands = self._candidates()
                if cands:
                    self._idx %= len(cands)
                    self._current = cands[self._idx]


# ---------- 隧道双向转发 ----------

def _pipe(a: socket.socket, b: socket.socket):
    """双向转发。a/b 可为裸 socket 或 TunnelStream（都实现 fileno/recv/sendall）。

    TunnelStream.recv 在"暂无数据但未结束"时抛 socket.timeout，
    此处按"继续等待"处理，不中断管道。
    """
    try:
        while True:
            r, _, _ = select.select([a, b], [], [], 60)
            if not r:
                continue
            for s in r:
                try:
                    data = s.recv(8192)
                except socket.timeout:
                    continue
                if not data:
                    return
                if s is a:
                    b.sendall(data)
                else:
                    a.sendall(data)
    except Exception:
        pass
    finally:
        for s in (a, b):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except Exception:
                pass
            try:
                s.close()
            except Exception:
                pass


# ---------- 本地代理服务器 ----------

def _is_self_host(target: str, srv) -> bool:
    """绝对形式的请求是不是发给我们自己（控制台所在端口）。"""
    try:
        from urllib.parse import urlsplit

        u = urlsplit(target)
    except Exception:
        return False
    netloc = (u.netloc or "").lower().split("@")[-1]
    has_port = netloc.count(":") == 1 and "]" not in netloc
    host = netloc.rsplit(":", 1)[0].strip("[]") if has_port else netloc.strip("[]")
    try:
        port = int(netloc.rsplit(":", 1)[1]) if has_port else 80
    except ValueError:
        port = 0
    local = {"127.0.0.1", "localhost", "::1", "0.0.0.0"}
    own = {str(getattr(srv, "host", "") or "").lower(), "127.0.0.1", "localhost"}
    return port == int(getattr(srv, "port", 0) or 0) and (host in local or host in own)


def _console_path_of(target: str, srv) -> Optional[str]:
    """把请求目标归一成控制台路径；不是发给控制台的请求返回 None。

    控制台和代理共用同一个端口，所以必须分清「发给我们自己的」和「要我们
    转出去的」：经代理去 example.com 的请求，Host 是 example.com，不能被
    截成控制台首页。反过来，浏览器直接打开 127.0.0.1:8888/ 就该看到控制台，
    而不是先撞一个 407/500。
    """
    raw = target or ""
    if "://" in raw:
        if not _is_self_host(raw, srv):
            return None
        from urllib.parse import urlsplit

        path = urlsplit(raw).path or "/"
    else:
        path = raw.split("?")[0] or "/"
    if path in ("/", "/index.html", "/app.js", "/style.css", "/favicon.ico", "/console"):
        return path
    if path.startswith(("/api/", "/ui", "/go", "/pac")):
        return path
    return None


class LocalProxyServer:
    def __init__(self, rotator: ProxyRotator,
                 host: str = DEFAULT_LOCAL_HOST,
                 port: int = DEFAULT_LOCAL_PORT,
                 auth_token: str = "",
                 rule_engine: Optional[RuleEngine] = None,
                 privacy_mode: str = "encrypt-all"):
        self.rotator = rotator
        self.host = host
        self.port = port
        self.auth_token = auth_token
        from core import privacy as _privacy
        self.rule_engine = rule_engine or RuleEngine(mode=PROXY_MODE_SMART)
        # 隐私模式：默认全部走加密节点（域名/路径不出本机）；可切 smart / direct
        self.privacy_mode = _privacy.normalize(privacy_mode)
        self.rule_engine.update(mode=_privacy.rule_mode(self.privacy_mode))
        self._sock: Optional[socket.socket] = None
        self._thread: Optional[threading.Thread] = None
        self._running = False
        self.stats = {"requests": 0, "success": 0, "fail": 0,
                      "direct": 0, "proxy": 0}
        # 最近请求记录（看板展示用），保留最多 24 条
        self.recent_requests: deque = deque(maxlen=24)
        self._recent_lock = threading.Lock()
        # 状态看板挂载路径
        self._status_paths = {"/", "/index.html", "/status", "/status.html"}
        # 控制台（console.ConsoleApp）：挂到 /ui 与 /api/*，未挂载时行为与之前完全一致
        self.console = None
        # 订阅导出：最近一次生成的统计（看板展示 + 排查用）
        self.last_sub_export: Optional[Dict] = None
        # 并发票据：同时处理的客户端连接数有上限，满了快速拒绝而不是把线程堆爆
        from core.concurrency import budget as _budget
        self._conn_budget = _budget("proxy")
        self.refused_conns = 0
        self.peak_conns = 0
        # 外接内核（sing-box）：设了它，所有出站走内核 socks 口，协议覆盖交给内核
        self.engine_addr: Optional[Tuple[str, int]] = None
        # 站点级失败上报：某个域名在当前出口上连续打不开时通知上层自动换出口。
        # 只上报、不在这里做网络动作，代理线程绝不能被一次重选拖住。
        self.on_egress_fail: Optional[Callable[[str], None]] = None
        self._heal_marks: Dict[str, float] = {}
        self._heal_lock = threading.Lock()
        self.heal_events = 0

    # ----- 订阅导出（GET /sub?target=clash&token=...） -----
    def _sub_authorized(self, first: bytes, query: str) -> bool:
        """订阅请求的鉴权：口令或共享钥匙任一命中即可，都没设则视为本机自用。"""
        from urllib.parse import parse_qs
        from core import subserve

        tok = (parse_qs(query or "").get("token") or [""])[0]
        hdr = ""
        for ln in first.split(b"\r\n"):
            if ln.lower().startswith(b"x-relay-token:"):
                hdr = ln.split(b":", 1)[1].strip().decode("latin-1", "ignore")
                break
        got = tok or hdr
        if self.auth_token and got and secrets.compare_digest(got, self.auth_token):
            return True
        if got and subserve.check(got):
            return True
        return not self.auth_token and not subserve.get_key_or_empty()

    def _handle_subscription(self, client: socket.socket, path: str,
                             query: str) -> bool:
        """把当前节点池导出为第三方客户端订阅。命中 /sub 返回 True。

        token 校验：若设置了 auth_token，必须带 ?token=<值> 或 X-Relay-Token 头。
        """
        from urllib.parse import parse_qs, quote
        from core import subscription as subs

        q = parse_qs(query or "", keep_blank_values=False)

        def _one(key, default=None):
            v = q.get(key)
            return v[0] if v else default

        target = (_one("target") or "clash").lower()

        def _int(key, default=0):
            try:
                return int(_one(key, default) or default)
            except (TypeError, ValueError):
                return default

        def _float(key, default=0.0):
            try:
                return float(_one(key, default) or default)
            except (TypeError, ValueError):
                return default

        if target not in subs.TARGETS:
            body = ("# 未知的订阅格式\n# 可选：" +
                    "、".join(f"{k}({v[0]})" for k, v in subs.TARGETS.items()) + "\n")
            self._send_bytes(client, body.encode("utf-8"), "text/plain; charset=utf-8")
            return True

        proxies = []
        if self.rotator:
            try:
                proxies = list(self.rotator._get())  # noqa: SLF001 - 只读取池子
            except Exception:
                proxies = []

        try:
            body, ctype, notes = subs.build(
                target, proxies,
                only_alive=_one("only_alive", "1") not in ("0", "false", "no"),
                require_https=_one("https") in ("1", "true", "yes"),
                max_latency_ms=_int("max_latency"),
                min_speed_kbps=_float("min_speed"),
                top=_int("top"),
                smart=_one("smart", "1") not in ("0", "false", "no"),
                mixed_port=_int("port", 7890),
            )
        except Exception as e:  # 生成失败也要给出可读原因，不能让客户端拿到空响应
            body = f"# 订阅生成失败：{e}\n"
            ctype = "text/plain; charset=utf-8"
            notes = [str(e)]

        self.last_sub_export = {
            "target": target, "nodes": len([1 for p in proxies]),
            "at": time.strftime("%H:%M:%S"), "notes": notes,
        }
        head_extra = "".join(
            f"X-Relay-Note: {quote(n, safe='')}\r\n" for n in notes[:4])
        self._send_bytes(client, body.encode("utf-8"), ctype,
                         extra_headers=head_extra)
        return True

    def _send_bytes(self, client: socket.socket, body: bytes, ctype: str,
                    extra_headers: str = ""):
        head = (f"HTTP/1.1 200 OK\r\nContent-Type: {ctype}\r\n"
                f"Content-Length: {len(body)}\r\n"
                "Cache-Control: no-store\r\n"
                f"X-Relay-Sub: 1\r\n{extra_headers}\r\n").encode("latin-1", "ignore")
        try:
            client.sendall(head + body)
        except Exception:
            pass

    # ----- 状态看板（GET / 或 /status 直接返回 HTML） -----
    def _build_status_page(self) -> bytes:
        """裸代理的兜底页：把代理地址当网址打开时，给一句话 + 一个入口。

        这里刻意保持最小：节点池、订阅地址、Top5、自检清单全部归 Web 控制台
        （`/ui`）一处维护。以前这份页面自己又拼了一套订阅链接和推荐列表，
        端口号写死、结论各写一遍，是第二个真相源，删掉重复，只留指路。
        """
        up = None
        if self.rotator:
            up = self.rotator.pick_https() or self.rotator.pick()
        if up:
            up_str = f"{up.get('ip')}:{up.get('port')} · {up.get('protocol', 'http').upper()}"
            locked = " · 已锁定" if self.rotator and self.rotator.is_locked() else ""
            up_str += locked
        else:
            up_str = "暂无可用出口，先在应用里「抓取 → 验证」"
        mode = {"smart": "智能", "global": "全局", "direct": "直连"}.get(
            getattr(self.rule_engine, "mode", ""), getattr(self.rule_engine, "mode", "—"))
        html = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{APP_NAME} · 本地代理</title>
<style>
  :root{{--bg:#0F1216;--card:#171B21;--line:#2A3038;--fg:#E7E9EC;--dim:#9AA2AC;--faint:#6B7280;--pri:#6B8AFF}}
  @media (prefers-color-scheme:light){{:root{{--bg:#F6F7F9;--card:#FFF;--line:#E3E6EA;--fg:#1B1F24;--dim:#5B636D;--faint:#8A9199}}}}
  body{{margin:0;background:var(--bg);color:var(--fg);font:14px/1.6 -apple-system,"Segoe UI",system-ui,"Microsoft YaHei",sans-serif;
       display:flex;align-items:center;justify-content:center;min-height:100vh}}
  .card{{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:28px 32px;max-width:520px;width:calc(100% - 48px)}}
  h1{{margin:0 0 4px;font-size:17px;font-weight:600}}
  .sub{{color:var(--faint);font-size:13px;margin:0 0 18px}}
  .kv{{display:flex;justify-content:space-between;gap:16px;padding:7px 0;border-top:1px solid var(--line);font-size:13px}}
  .kv:first-of-type{{border-top:0}}
  .k{{color:var(--dim)}} .v{{font-family:ui-monospace,Consolas,monospace}}
  a{{color:var(--pri);text-decoration:none}} a:hover{{text-decoration:underline}}
  .foot{{margin-top:16px;color:var(--faint);font-size:12px}}
</style></head><body><div class="card">
  <h1>{APP_NAME}</h1>
  <p class="sub">这是本地代理的兜底页。完整看板在控制台。</p>
  <div class="kv"><span class="k">代理端口</span><span class="v">{self.host}:{self.port}</span></div>
  <div class="kv"><span class="k">当前出口</span><span class="v">{up_str}</span></div>
  <div class="kv"><span class="k">分流模式</span><span class="v">{mode}</span></div>
  <div class="kv"><span class="k">控制台</span><span class="v"><a href="/ui/">打开 /ui</a></span></div>
  <p class="foot">{APP_COPYRIGHT}</p>
</div></body></html>"""
        return html.encode("utf-8")

    def _serve_dashboard(self, client: socket.socket) -> bool:
        """判断是否命中本地状态页，命中则直接返回 True（已写响应）。"""
        body = self._build_status_page()
        head = (b"HTTP/1.1 200 OK\r\n"
                b"Content-Type: text/html; charset=utf-8\r\n"
                + f"Content-Length: {len(body)}\r\n".encode("latin-1")
                + b"Cache-Control: no-store\r\n"
                + b"X-Relay-Panel: 1\r\n\r\n")
        try:
            client.sendall(head + body)
        except Exception:
            pass
        return True

    # ----- 鉴权 -----
    def _check_auth(self, header_bytes: bytes, peer: str = "") -> bool:
        """本机来源免口令，外部来源必须带口令。

        局域网访问（绑定 0.0.0.0）要求口令，本意是「别把代理交给整个网段」。
        但同一个「有口令」的监听，本机浏览器走系统代理时不会带 Proxy-Authorization，
        以前就变成：一开局域网，本机所有网页 407 打不开，用户以为节点坏了。
        本机（回环）连接不经过网络，天然可信，免口令；外部来源照旧强制校验。
        """
        if not self.auth_token:
            return True
        # 只监听回环时唯一的来源就是本机，口令没有意义，也不该把本机浏览器挡在外面
        if _netinfo.is_loopback(getattr(self, "host", "")):
            return True
        if peer and _netinfo.is_loopback(peer):
            return True
        # 简单校验 Proxy-Authorization 或自定义 X-Relay-Token
        for line in header_bytes.split(b"\r\n"):
            try:
                line_s = line.decode("latin-1")
            except Exception:
                continue
            if line_s.lower().startswith("x-relay-token:"):
                if secrets.compare_digest(line_s.split(":", 1)[1].strip(),
                                           self.auth_token):
                    return True
            if line_s.lower().startswith("proxy-authorization:"):
                # Bearer <token>
                val = line_s.split(":", 1)[1].strip()
                if val.lower().startswith("bearer "):
                    val = val[7:].strip()
                if secrets.compare_digest(val, self.auth_token):
                    return True
        return False

    # ----- 处理一个客户端连接 -----
    def _handle(self, client: socket.socket, addr, slot=None):
        try:
            self._handle_inner(client, addr)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass          # 客户端半路断开是常态，不该打日志也不该崩
        except Exception as e:      # 单个连接的任何意外都不能带走服务线程
            print(f"[proxy] 连接处理异常: {type(e).__name__}: {e}")
        finally:
            try:
                client.close()
            except Exception:
                pass
            if slot is not None:
                slot.release()

    def _handle_inner(self, client: socket.socket, addr):
        ctx = {"start_ts": time.monotonic(), "host": "-", "via": "-",
               "ok": False, "record": False}
        # 对端地址只在鉴权分档时用（本机免口令，外部强制），不写日志不外传
        _peer = ""
        try:
            _peer = str((addr or ("", 0))[0] or "")
        except Exception:
            _peer = ""

        def _extract_host_from_target(method_upper: str, target_raw: str) -> str:
            """从 CONNECT host:port 或 http://host/path 或 host:port 中提取 host[:port]。"""
            try:
                if method_upper == "CONNECT":
                    h, _, p = target_raw.partition(":")
                    return f"{h}:{p}" if p else h
                if "://" in target_raw:
                    from urllib.parse import urlsplit
                    u = urlsplit(target_raw)
                    return u.netloc or "-"
                h, _, p = target_raw.partition(":")
                return f"{h}:{p}" if p else h
            except Exception:
                return "-"

        try:
            client.settimeout(15)
            first = b""
            while b"\r\n\r\n" not in first and len(first) < 8192:
                chunk = client.recv(4096)
                if not chunk:
                    return
                first += chunk
            if not first:
                return

            # 鉴权（/sub 订阅走自己的 token 校验，见下方订阅分支）
            _req_line = first.split(b"\r\n", 1)[0].decode("latin-1", "ignore").split()
            _path0 = (_req_line[1].split("://")[-1].split("?")[0]) if len(_req_line) >= 2 else ""
            _is_sub_req = _path0.rstrip("/").endswith("/sub")
            _is_console = _console_path_of(_req_line[1] if len(_req_line) >= 2 else "", self) is not None
            if not (_is_sub_req or _is_console) and not self._check_auth(first, _peer):
                try:
                    client.sendall(b"HTTP/1.1 407 Proxy Authentication Required\r\n"
                                   b"Proxy-Authenticate: Bearer\r\n\r\n")
                except Exception:
                    pass
                ctx["host"] = "auth-failed"
                ctx["via"] = "proxy"
                ctx["ok"] = False
                ctx["record"] = True
                return

            head_line = first.split(b"\r\n", 1)[0].decode("latin-1", "ignore")
            parts = head_line.split()
            if len(parts) < 3:
                return
            method, target, _ = parts[0], parts[1], parts[2]
            method_upper = method.upper()
            self.stats["requests"] += 1
            ctx["host"] = _extract_host_from_target(method_upper, target)
            ctx["record"] = True

            # ----- 控制台：/ui 静态页 + /api/* 接口 -----
            if self.console is not None:
                from urllib.parse import urlsplit, parse_qs
                c_url = urlsplit(target)
                c_path = c_url.path if "://" in target else target.split("?")[0]
                # 直接输 127.0.0.1:8888 就该见到控制台：根路径、首页与三件静态
                # 资源同样归控制台。但只认「发给我们的」请求，经我们代理出去的
                # 站点，其 Host 是远端域名，绝不能被截成控制台首页。
                _is_console_path = _console_path_of(target, self) is not None
                if c_path == "/console" or c_path.rstrip("/") == "/ui":
                    c_path = "/"
                else:
                    # 反复剥：万一前端/书签里多套了一层 /ui（/ui/ui/go）也认，
                    # 否则会被当静态文件去磁盘找，回一句纯文本 404 not found
                    while c_path.startswith("/ui/"):
                        c_path = c_path[3:]
                if _is_console_path:
                    _body = b""
                    if b"\r\n\r\n" in first:
                        _body = first.split(b"\r\n\r\n", 1)[1]
                    try:
                        _clen = int(dict(
                            (k.decode("latin-1").lower(), v.decode("latin-1").strip())
                            for k, v in (ln.split(b":", 1) for ln in first.split(b"\r\n")[1:]
                                         if b":" in ln)).get("content-length") or 0)
                    except Exception:
                        _clen = 0
                    while len(_body) < _clen:
                        _chunk = client.recv(min(65536, _clen - len(_body)))
                        if not _chunk:
                            break
                        _body += _chunk
                    _hdrs = {}
                    for ln in first.split(b"\r\n")[1:]:
                        if b":" in ln:
                            _k, _v = ln.split(b":", 1)
                            _hdrs[_k.decode("latin-1").lower()] = _v.decode("latin-1").strip()
                    # 请求行是绝对地址（http://host:port/path）说明浏览器确实把这台
                    # 机器当代理在用；控制台的 /go 要靠这个事实决定能不能把浏览器
                    # 直接放回原站，否则会把没走代理的浏览器 302 到一个打不开的域名。
                    _hdrs["x-relay-via"] = "proxy" if "://" in target else "direct"
                    try:
                        _peer = client.getpeername()[0]
                    except Exception:
                        _peer = ""
                    _resp = self.console.handle(
                        method_upper, c_path,
                        parse_qs(c_url.query, keep_blank_values=True), _body, _hdrs,
                        peer=_peer)
                    try:
                        _resp.send(client)
                    except Exception:
                        pass
                    self.stats["success"] += 1
                    ctx["via"] = "console"
                    ctx["ok"] = True
                    return

            # ----- 订阅导出拦截：GET /sub?target=clash -----
            if method_upper == "GET":
                from urllib.parse import urlsplit, parse_qs
                sub_path, _, sub_query = target.partition("?")
                local_ok = True
                if "://" in sub_path:
                    u = urlsplit(target)
                    local_ok = (u.netloc or "").lower() in {
                        f"{self.host}:{self.port}", self.host,
                        f"localhost:{self.port}", "localhost",
                        f"127.0.0.1:{self.port}", "127.0.0.1"}
                    sub_path = u.path or "/"
                    sub_query = u.query
                if local_ok and sub_path.rstrip("/") == "/sub":
                    # 两把钥匙：auth_token（自己的口令）与 sub_key（给别人的共享钥匙）。
                    # 分开口令的意义是：链接给出去以后泄露了，只换钥匙，不用改口令。
                    if not self._sub_authorized(first, sub_query):
                        try:
                            client.sendall(b"HTTP/1.1 403 Forbidden\r\n"
                                           b"Content-Length: 0\r\n"
                                           b"X-Relay-Sub: 1\r\n\r\n")
                        except Exception:
                            pass
                        self.stats["fail"] += 1
                        ctx["via"] = "sub"
                        ctx["ok"] = False
                        return
                    if self._handle_subscription(client, sub_path, sub_query):
                        try:
                            from urllib.parse import parse_qs as _pq
                            from core import subserve as _ss
                            _ua = ""
                            for ln in first.split(b"\r\n"):
                                if ln.lower().startswith(b"user-agent:"):
                                    _ua = ln.split(b":", 1)[1].strip().decode("latin-1", "ignore")
                                    break
                            _ss.record(_ua, (_pq(sub_query).get("target") or ["clash"])[0])
                        except Exception:
                            pass
                        self.stats["success"] += 1
                        ctx["via"] = "sub"
                        ctx["ok"] = True
                        return

            # ----- 状态看板拦截：GET /status 等直接返回 HTML -----
            panel_served = False
            if method_upper in ("GET", "HEAD"):
                path = None
                if target.startswith("/"):
                    path = target.split("?", 1)[0]
                elif "://" in target:
                    from urllib.parse import urlsplit
                    try:
                        u = urlsplit(target)
                        host_port = f"{self.host}:{self.port}"
                        cand = u.netloc.lower()
                        localhosts = {host_port, self.host,
                                      f"localhost:{self.port}", "localhost",
                                      f"127.0.0.1:{self.port}", "127.0.0.1"}
                        if cand in localhosts:
                            path = u.path or "/"
                    except Exception:
                        path = None
                if path is not None:
                    if path in self._status_paths:
                        if method_upper == "GET":
                            self._serve_dashboard(client)
                        else:
                            try:
                                client.sendall(b"HTTP/1.1 204 No Content\r\n"
                                               b"Content-Length: 0\r\n"
                                               b"X-Relay-Panel: 1\r\n\r\n")
                            except Exception:
                                pass
                        panel_served = True
                    elif path == "/favicon.ico":
                        try:
                            client.sendall(b"HTTP/1.1 204 No Content\r\n"
                                           b"Content-Length: 0\r\n\r\n")
                        except Exception:
                            pass
                        panel_served = True
            if panel_served:
                self.stats["success"] += 1
                self.stats["direct"] += 1
                ctx["via"] = "panel"
                ctx["ok"] = True
                return

            # ----- HTTPS CONNECT -----
            if method_upper == "CONNECT":
                host, _, port_s = target.partition(":")
                port = int(port_s or "443")
                # 智能分流：直连 or 代理
                if self.rule_engine.decide(host) == "direct":
                    up_sock = self._connect_direct(host, port)
                    if not up_sock and self.privacy_mode != "encrypt-all":
                        # 直连不通（清单没盖住、实际被墙的域名）：再给它一次机会走节点。
                        # 智能模式的意义是「哪条通走哪条」，不是「猜错就断网」。
                        up_sock = self._open_upstream_tunnel(
                            self.rotator.pick_https(), host, port)
                        if up_sock:
                            try:
                                client.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                            except Exception:
                                pass
                            self.stats["success"] += 1
                            self.stats["proxy"] += 1
                            ctx["via"] = "proxy-fallback"
                            ctx["ok"] = True
                            _pipe(client, up_sock)
                            return
                    if not up_sock:
                        try:
                            client.sendall(b"HTTP/1.1 502 Direct Connect Failed\r\n\r\n")
                        except Exception:
                            pass
                        self.stats["fail"] += 1
                        ctx["via"] = "direct"
                        ctx["ok"] = False
                        return
                    try:
                        client.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                    except Exception:
                        pass
                    self.stats["success"] += 1
                    self.stats["direct"] += 1
                    ctx["via"] = "direct"
                    ctx["ok"] = True
                    _pipe(client, up_sock)
                    return
                # 有内核时优先走内核（协议覆盖更全：REALITY/Hysteria2/TUIC…）
                if self.engine_addr:
                    eng = self._connect_via_engine(host, port)
                    if eng:
                        try:
                            client.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                        except Exception:
                            pass
                        self.stats["success"] += 1
                        self.stats["proxy"] += 1
                        ctx["via"] = "engine"
                        ctx["ok"] = True
                        _pipe(client, eng)
                        return
                # CONNECT 隧道：优先使用 HTTPS 可用代理
                upstream = self.rotator.pick_https()
                if not upstream:
                    try:
                        client.sendall(b"HTTP/1.1 502 No Available Upstream\r\n\r\n")
                    except Exception:
                        pass
                    self.stats["fail"] += 1
                    ctx["via"] = "proxy"
                    ctx["ok"] = False
                    return
                ok = None
                # 全局加密模式：多试几个节点（用户要的就是「一定走加密出口」）。
                # 智能模式：只试一个，失败立刻直连回退，5 个串行超时等于让浏览器
                # 先超时，用户看到的是「网页打不开」。
                max_retries = 5 if self.privacy_mode == "encrypt-all" else 1
                tried_ips = set()
                for attempt in range(max_retries):
                    if not upstream:
                        break
                    ip_key = f"{upstream.get('ip','')}:{upstream.get('port','')}"
                    if ip_key in tried_ips:
                        upstream = self.rotator.rotate_https()
                        continue
                    tried_ips.add(ip_key)
                    ok = self._open_upstream_tunnel(upstream, host, port)
                    if ok:
                        break
                    upstream["https_ok"] = False
                    self.rotator.report_fail(upstream)
                    upstream = self.rotator.rotate_https()
                if not ok and self.privacy_mode == "encrypt-all":
                    # 全局加密模式：宁可失败，也不悄悄直连把域名暴露给链路
                    try:
                        client.sendall(b"HTTP/1.1 502 No Encrypted Upstream\r\n\r\n")
                    except Exception:
                        pass
                    self.stats["fail"] += 1
                    ctx["via"] = "proxy"
                    ctx["ok"] = False
                    return
                if not ok:
                    # 当前出口打不开这个站点：通知上层按站点重新选路（节流，绝不阻塞代理）
                    self._note_egress_fail(host)
                if not ok:
                    direct_sock = self._connect_direct(host, port)
                    if direct_sock:
                        try:
                            client.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                        except Exception:
                            pass
                        self.stats["success"] += 1
                        self.stats["direct"] += 1
                        ctx["via"] = "direct-fallback"
                        ctx["ok"] = True
                        header_end = first.find(b"\r\n\r\n") + 4
                        leftover = first[header_end:]
                        if leftover:
                            try:
                                direct_sock.sendall(leftover)
                            except Exception:
                                pass
                        _pipe(client, direct_sock)
                        return
                    try:
                        client.sendall(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
                    except Exception:
                        pass
                    self.stats["fail"] += 1
                    ctx["via"] = "proxy"
                    ctx["ok"] = False
                    return
                try:
                    client.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                except Exception:
                    pass
                self.stats["success"] += 1
                self.stats["proxy"] += 1
                ctx["via"] = "proxy"
                ctx["ok"] = True
                up_sock = ok
                header_end = first.find(b"\r\n\r\n") + 4
                leftover = first[header_end:]
                if leftover:
                    try:
                        up_sock.sendall(leftover)
                    except Exception:
                        pass
                _pipe(client, up_sock)
                return

            # ----- 普通 HTTP 请求 -----
            host_port = target
            if "://" in target:
                from urllib.parse import urlsplit
                u = urlsplit(target)
                host = u.hostname or ""
                port = u.port or 80
            else:
                host, _, port_s = target.partition(":")
                port = int(port_s or "80")

            is_direct = (self.rule_engine.decide(host) == "direct")

            if is_direct:
                rel = self._to_relative_first(first, head_line, target)
                up_sock = self._connect_direct(host, port)
                if not up_sock and self.privacy_mode != "encrypt-all":
                    fb = self.rotator.pick()
                    if fb:
                        up_sock = self._connect_upstream(fb, host, port)
                        if up_sock:
                            first = rel
                            try:
                                up_sock.sendall(first)
                            except Exception:
                                pass
                            self.stats["success"] += 1
                            self.stats["proxy"] += 1
                            ctx["via"] = "proxy-fallback"
                            ctx["ok"] = True
                            _pipe(client, up_sock)
                            return
                if not up_sock:
                    try:
                        client.sendall(b"HTTP/1.1 502 Direct Connect Failed\r\n\r\n")
                    except Exception:
                        pass
                    self.stats["fail"] += 1
                    ctx["via"] = "direct"
                    ctx["ok"] = False
                    return
                first = rel
                try:
                    up_sock.sendall(first)
                except Exception:
                    pass
                self.stats["success"] += 1
                self.stats["direct"] += 1
                ctx["via"] = "direct"
                ctx["ok"] = True
                _pipe(client, up_sock)
                return
            if self.engine_addr:
                eng = self._connect_via_engine(host, port)
                if eng:
                    first = self._to_relative_first(first, head_line, target)
                    try:
                        eng.sendall(first)
                    except Exception:
                        pass
                    self.stats["success"] += 1
                    self.stats["proxy"] += 1
                    ctx["via"] = "engine"
                    ctx["ok"] = True
                    _pipe(client, eng)
                    return
            max_retries = 5
            tried = set()
            upstream = self.rotator.pick()
            up_sock = None
            for attempt in range(max_retries):
                if not upstream:
                    break
                key = f"{upstream.get('ip','')}:{upstream.get('port','')}:{upstream.get('protocol','')}"
                if key in tried:
                    upstream = self.rotator.rotate()
                    continue
                tried.add(key)
                if upstream.get("protocol") in TUNNEL_PROTOCOLS:
                    first = self._to_relative_first(first, head_line, target)
                up_sock = self._connect_upstream(upstream, host, port)
                if up_sock:
                    break
                self.rotator.report_fail(upstream)
                upstream = self.rotator.rotate()
            if not up_sock and self.privacy_mode != "encrypt-all":
                dsock = self._connect_direct(host, port)
                if dsock:
                    try:
                        dsock.sendall(self._to_relative_first(first, head_line, target))
                    except Exception:
                        pass
                    self.stats["success"] += 1
                    self.stats["direct"] += 1
                    ctx["via"] = "direct-fallback"
                    ctx["ok"] = True
                    _pipe(client, dsock)
                    return
            if not up_sock:
                try:
                    client.sendall(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
                except Exception:
                    pass
                self.stats["fail"] += 1
                ctx["via"] = "proxy"
                ctx["ok"] = False
                return
            try:
                up_sock.sendall(first)
            except Exception:
                pass
            self.stats["success"] += 1
            self.stats["proxy"] += 1
            ctx["via"] = "proxy"
            ctx["ok"] = True
            _pipe(client, up_sock)
        except Exception:
            self.stats["fail"] += 1
            try:
                client.sendall(b"HTTP/1.1 500 Internal Error\r\n\r\n")
            except Exception:
                pass
            if ctx["host"] == "-":
                ctx["host"] = "error"
            ctx["ok"] = False
            ctx["record"] = True
        finally:
            if ctx["record"]:
                ms = int((time.monotonic() - ctx["start_ts"]) * 1000)
                try:
                    with self._recent_lock:
                        self.recent_requests.append({
                            "host": ctx["host"], "via": ctx["via"],
                            "ok": bool(ctx["ok"]), "ms": ms,
                        })
                except Exception:
                    pass
            try:
                client.close()
            except Exception:
                pass

    # ----- 直连目标服务器 -----
    def set_privacy_mode(self, mode: str):
        """切换隐私模式：encrypt-all（默认）/ smart / direct。返回生效后的模式。"""
        from core import privacy as _privacy
        self.privacy_mode = _privacy.normalize(mode)
        self.rule_engine.update(mode=_privacy.rule_mode(self.privacy_mode))
        return self.privacy_mode

    def is_running(self) -> bool:
        """服务是否在监听（看门狗/健康检查用，比读 _running 更可靠）。"""
        if not self._running or self._sock is None:
            return False
        try:
            import socket as _s
            with _s.create_connection((_netinfo.connect_host(self.host), self.port),
                                      timeout=0.6):
                return True
        except OSError:
            return False

    def client_host(self) -> str:
        """本机连接本代理时该用的地址：监听在通配地址上时仍然是 127.0.0.1。"""
        return _netinfo.connect_host(self.host)

    def set_engine(self, addr: Optional[Tuple[str, int]]) -> None:
        """把出站切到外接内核的 socks5 口；传 None 回到内置协议栈。"""
        self.engine_addr = addr

    def engine_alive(self, timeout: float = 0.6) -> bool:
        """内核 socks 口是否已经能连上（判断"切内核是否生效"用）。"""
        if not self.engine_addr:
            return False
        try:
            with socket.create_connection(self.engine_addr, timeout=timeout):
                return True
        except OSError:
            return False

    def _connect_via_engine(self, host: str, port: int):
        """经内核 socks5 建立到目标的隧道（内核负责协议/传输/REALITY 等细节）。"""
        if not self.engine_addr:
            return None
        ehost, eport = self.engine_addr
        s = None
        try:
            s = socket.create_connection((ehost, eport), timeout=10)
            s.settimeout(30)
            if _socks5_connect(s, host, port):
                return s
        except Exception:
            pass
        if s is not None:
            try:
                s.close()
            except Exception:
                pass
        return None

    def _connect_direct(self, host: str, port: int):
        """智能模式下命中直连规则，直接 TCP 连到目标服务器，不走代理。"""
        try:
            s = socket.create_connection((host, port), timeout=10)
            s.settimeout(30)
            return s
        except Exception:
            return None

    def _note_egress_fail(self, host: str):
        """同一站点 30 秒内只上报一次，避免用户刷新页面时触发重选风暴。"""
        cb = self.on_egress_fail
        if not cb:
            return
        key = (host or "").strip().lower()
        if not key:
            return
        now = time.time()
        with self._heal_lock:
            if now - float(self._heal_marks.get(key) or 0.0) < 30.0:
                return
            self._heal_marks[key] = now
            self.heal_events += 1
        try:
            cb(key)
        except Exception:
            pass

    def _connect_upstream(self, upstream: Dict, host: str, port: int):
        """普通 HTTP 请求：连接出口并（对隧道类协议）直连到目标 host:port。"""
        proto = upstream.get("protocol", "http")
        if proto in ("http", "https"):
            # HTTP 上游代理：返回连到上游代理的 socket，请求行使用绝对 URI。
            try:
                s = socket.create_connection((upstream["ip"], upstream["port"]),
                                             timeout=10)
                s.settimeout(30)
                return s
            except Exception:
                return None
        if proto == "socks5":
            try:
                s = socket.create_connection((upstream["ip"], upstream["port"]),
                                             timeout=10)
                s.settimeout(30)
            except Exception:
                return None
            if _socks5_connect(s, host, port):
                return s
            try:
                s.close()
            except Exception:
                pass
            return None
        if proto == "socks4":
            try:
                s = socket.create_connection((upstream["ip"], upstream["port"]),
                                             timeout=10)
                s.settimeout(30)
            except Exception:
                return None
            if _socks4_connect(s, host, port):
                return s
            try:
                s.close()
            except Exception:
                pass
            return None
        if proto in ENCRYPTED_PROTOCOLS:
            try:
                return connect_proxy(upstream, host, port, timeout=15)
            except Exception:
                return None
        return None

    def _open_upstream_tunnel(self, upstream: Dict, host: str, port: int):
        """HTTPS CONNECT：通过上游建立隧道，返回上游 socket 或 TunnelStream。"""
        proto = upstream.get("protocol", "http")
        if proto in ("http", "https"):
            # 发 CONNECT 给出口代理
            try:
                s = socket.create_connection((upstream["ip"], upstream["port"]),
                                             timeout=15)
                s.settimeout(30)
            except Exception:
                return None
            req = build_http_connect_request(host, port)
            try:
                s.sendall(req)
                resp = b""
                while b"\r\n\r\n" not in resp and len(resp) < 4096:
                    chunk = s.recv(1024)
                    if not chunk:
                        break
                    resp += chunk
                # 解析 HTTP 状态行，正确提取状态码
                first_line = resp.split(b"\r\n", 1)[0].strip()
                status_ok = False
                if first_line:
                    # 格式: HTTP/1.x 200 或 HTTP/1.x 200 OK
                    parts = first_line.split(b" ", 2)
                    if len(parts) >= 2:
                        try:
                            code = int(parts[1])
                            if code == 200:
                                status_ok = True
                        except ValueError:
                            pass
                # 备用检查：响应中是否包含 " 200"
                if not status_ok and b" 200" in resp[:200]:
                    status_ok = True
                if status_ok:
                    return s
            except Exception:
                pass
            try:
                s.close()
            except Exception:
                pass
            return None
        if proto == "socks5":
            try:
                s = socket.create_connection((upstream["ip"], upstream["port"]),
                                             timeout=15)
                s.settimeout(30)
            except Exception:
                return None
            if _socks5_connect(s, host, port):
                return s
            try:
                s.close()
            except Exception:
                pass
            return None
        if proto == "socks4":
            try:
                s = socket.create_connection((upstream["ip"], upstream["port"]),
                                             timeout=15)
                s.settimeout(30)
            except Exception:
                return None
            if _socks4_connect(s, host, port):
                return s
            try:
                s.close()
            except Exception:
                pass
            return None
        if proto in ENCRYPTED_PROTOCOLS:
            # 加密协议本身即"到目标"的隧道，直接建立即可
            try:
                return connect_proxy(upstream, host, port, timeout=15)
            except Exception:
                return None
        return None

    @staticmethod
    def _to_relative_first(first: bytes, head_line: str, target: str) -> bytes:
        """隧道类协议已直达目标站点，需把绝对 URI 改为相对路径再发送。"""
        from urllib.parse import urlsplit
        if "://" not in target:
            return first
        u = urlsplit(target)
        rel = u.path or "/"
        if u.query:
            rel += "?" + u.query
        fl = head_line.split(" ", 2)
        fl[1] = rel
        new_head = " ".join(fl)
        return (new_head + "\r\n").encode("latin-1") + first.split(b"\r\n", 1)[1]

    # ----- 生命周期 -----
    LOOPBACK = ("127.0.0.1", "localhost", "::1", "")

    def start(self):
        # 绑到 0.0.0.0 / 局域网地址又不设口令 = 把代理和节点池交给整个网段，
        # 谁都能拿来当跳板。这种配置没有任何正当用途，直接拒绝启动并说清原因。
        if self.host not in self.LOOPBACK and not self.auth_token:
            raise PermissionError(
                "拒绝启动：绑定 %s 时必须设置访问口令（auth_token），"
                "否则同网段任何人都能把这个代理当跳板" % self.host)
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind((self.host, self.port))
        try:
            # port=0 时由系统分配，回读真实端口，后续日志/看门狗/console 才拿得到
            self.port = self._sock.getsockname()[1]
        except OSError:
            pass
        self._sock.listen(128)
        self._sock.settimeout(1)
        self._running = True

        def _serve():
            while self._running:
                try:
                    client, addr = self._sock.accept()
                except socket.timeout:
                    continue
                except OSError:
                    break
                slot = self._conn_budget.try_slot(0.2)
                if slot is None:
                    # 并发已到上限：回一个明确原因，然后断开。绝不无限开线程。
                    self.refused_conns += 1
                    try:
                        client.settimeout(2)
                        client.sendall(b"HTTP/1.1 503 Service Unavailable\r\n"
                                       b"Content-Length: 0\r\n"
                                       b"Retry-After: 1\r\n"
                                       b"Connection: close\r\n\r\n")
                    except OSError:
                        pass
                    try:
                        client.close()
                    except OSError:
                        pass
                    continue
                self.peak_conns = max(self.peak_conns, self._conn_budget.inflight)
                try:
                    client.settimeout(120)   # 空闲/半死连接最多占 2 分钟
                except OSError:
                    pass
                t = threading.Thread(target=self._handle,
                                     args=(client, addr, slot), daemon=True)
                t.start()

        self._thread = threading.Thread(target=_serve, daemon=True)
        self._thread.start()

    def concurrency_stats(self) -> Dict:
        b = self._conn_budget.stats()
        return {"inflight": b["inflight"], "limit": b["limit"], "peak": b["peak"],
                "refused": self.refused_conns, "served": b["served"]}

    def stop(self):
        self._running = False
        if self._sock:
            try:
                self._sock.close()
            except Exception:
                pass
        self._sock = None
