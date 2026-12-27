# -*- coding: utf-8 -*-
"""后台保活：最小化、锁屏、断网、崩溃都不能把用户的网搞断。

三类问题，三类对策：

1. **窗口最小化/隐藏 → 进程被当成"没用"**
   代理服务与看门狗都是独立线程，不依赖 UI 事件循环；窗口只是外壳，
   关掉窗口 = 退到后台继续跑（见 ui/main_window.py 的 on_close）。

2. **进程异常退出 → 系统代理还指着死端口（这是真实的"断网"）**
   两阶段提交只能保证正常路径；这里加 crash guard：未捕获异常、线程崩溃
   都会先把系统代理恢复原值再退出，绝不把机器留在"代理开着但没人接"的状态。

3. **网络切换/节点失效/代理被别的软件改掉 → 表面在跑，实际不通**
   看门狗按固定节奏做四项体检，并只做能自愈的动作：
   服务没起 → 重启；系统代理丢了 → 重新接管；端口死了 → 先恢复系统代理再重启；
   出口连续失败 → 换节点。所有动作有次数上限与退避，失败就记录，不进死循环。
"""
from __future__ import annotations

import sys
import threading
import time
import traceback
from collections import deque
from typing import Any, Callable, Deque, Dict, Optional


class Watchdog:
    """轻量看门狗：只看"能不能用"，只做能自愈的动作，绝不把主流程拖死。"""

    def __init__(self, server: Any = None, system_proxy: Any = None,
                 rotator: Any = None, interval: float = 15.0,
                 max_restarts: int = 5, on_event: Optional[Callable[[str, str], None]] = None):
        self.server = server
        self.system_proxy = system_proxy
        self.rotator = rotator
        self.interval = max(2.0, float(interval))
        self.max_restarts = max_restarts
        self.on_event = on_event
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.RLock()
        self.restarts = 0
        self.proxy_reapplied = 0
        self.proxy_restored = 0
        self.switches = 0
        self.checks = 0
        self.last_check = 0.0
        self.last_error = ""
        self.started_at = 0.0
        self.events: Deque[Dict[str, Any]] = deque(maxlen=40)
        self._fail_streak = 0
        self._last_fail_stat = 0

    # ---- 生命周期 ----
    def start(self) -> "Watchdog":
        with self._lock:
            if self._thread and self._thread.is_alive():
                return self
            self._stop.clear()
            self.started_at = time.time()
            self._thread = threading.Thread(target=self._loop, daemon=True,
                                            name="relay-watchdog")
            self._thread.start()
            self._log("start", f"看门狗启动，每 {self.interval:.0f}s 体检一次")
            return self

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        t = self._thread
        if t and t.is_alive():
            t.join(timeout=timeout)
        self._thread = None

    # ---- 主循环 ----
    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.check_once()
            except Exception as e:          # 看门狗自己绝不能把进程带走
                self.last_error = f"{type(e).__name__}: {e}"
                self._log("error", self.last_error)
            self._stop.wait(self.interval)

    def check_once(self) -> Dict[str, Any]:
        """一次体检。返回本次结果，便于测试与 /api 展示。"""
        self.checks += 1
        self.last_check = time.time()
        actions = []

        if self.server is not None and not self._server_alive():
            actions += self._restart_server()

        if self.system_proxy is not None and getattr(self.system_proxy, "_applied", False):
            if not self._port_listening():
                # 代理端口没了但系统代理还开着，先恢复，防止用户上不了网
                self._safe(self.system_proxy.restore)
                self.proxy_restored += 1
                actions.append("restore-system-proxy(port-down)")
                self._log("warn", "本地代理端口不可用，已先恢复系统代理避免断网")
                actions += self._restart_server()
            elif not self._system_proxy_enabled():
                self._safe(lambda: self.system_proxy.enable(self._host(), self._port()))
                self.proxy_reapplied += 1
                actions.append("reapply-system-proxy")
                self._log("warn", "系统代理被外部关闭，已重新接管")

        actions += self._check_upstream()
        return {"ok": not self.last_error, "actions": actions, "checks": self.checks}

    # ---- 具体检查 ----
    def _server_alive(self) -> bool:
        srv = self.server
        if srv is None:
            return True
        if hasattr(srv, "is_running"):
            return bool(srv.is_running())
        return bool(getattr(srv, "_running", False))

    def _host(self) -> str:
        """探测与系统代理都用「本机可连地址」：局域网监听时是 0.0.0.0，不能拿它去 connect。"""
        from core import netinfo
        srv = self.server
        if srv is not None and hasattr(srv, "client_host"):
            try:
                return srv.client_host()
            except Exception:
                pass
        return netinfo.connect_host(getattr(srv, "host", "127.0.0.1") or "127.0.0.1")

    def _port(self) -> int:
        return int(getattr(self.server, "port", 0) or 0)

    def _port_listening(self) -> bool:
        import socket
        try:
            with socket.create_connection((self._host(), self._port()), timeout=1.0):
                return True
        except OSError:
            return False

    def _system_proxy_enabled(self) -> bool:
        """Windows：读注册表确认系统代理仍指向我们；其他平台一律视为正常。"""
        if sys.platform != "win32":
            return True
        try:
            import winreg
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                 self.system_proxy.KEY_PATH, 0, winreg.KEY_READ)
            try:
                enabled = winreg.QueryValueEx(key, "ProxyEnable")[0]
                server = str(winreg.QueryValueEx(key, "ProxyServer")[0])
            finally:
                winreg.CloseKey(key)
            return bool(enabled) and str(self._port()) in server
        except Exception:
            return False

    def _restart_server(self) -> list:
        if self.restarts >= self.max_restarts:
            if self.last_error != "已达重启上限":
                self.last_error = "已达重启上限"
                self._log("error", f"重启已达 {self.max_restarts} 次上限，请手动检查")
            return []
        backoff = min(30.0, 1.5 ** min(self.restarts, 4))
        time.sleep(backoff)
        ok = self._safe(self.server.start)
        if ok is False:
            self._log("error", "本地代理重启失败")
            return ["restart-failed"]
        self.restarts += 1
        self._log("warn", f"本地代理已重启（第 {self.restarts} 次）")
        return ["restart-server"]

    def _check_upstream(self) -> list:
        """出口连续失败就换一个；只换不换得了由 rotator 决定，失败也不报错。"""
        srv = self.server
        rot = self.rotator or getattr(srv, "rotator", None)
        if rot is None or srv is None:
            return []
        try:
            stats = getattr(srv, "stats", {}) or {}
            fails = int(stats.get("fail") or 0)
        except Exception:
            return []
        delta = fails - self._last_fail_stat
        self._last_fail_stat = fails
        if delta <= 0:
            self._fail_streak = 0
            return []
        self._fail_streak += delta
        if self._fail_streak < 5:
            return []
        self._fail_streak = 0
        try:
            rotate = getattr(rot, "rotate", None)
            if callable(rotate):
                rotate()
                self.switches += 1
                self._log("warn", "出口连续失败，已自动切换节点")
                return ["rotate-upstream"]
        except Exception as e:
            self.last_error = f"切换出口失败: {e}"
        return []

    # ---- 工具 ----
    @staticmethod
    def _safe(fn: Optional[Callable], *a, **kw):
        if fn is None:
            return None
        try:
            return fn(*a, **kw)
        except Exception as e:
            print(f"[watchdog] 动作失败已忽略: {type(e).__name__}: {e}")
            return False

    def _log(self, level: str, message: str) -> None:
        self.events.append({"ts": int(time.time()), "level": level, "message": message})
        if self.on_event:
            try:
                self.on_event(level, message)
            except Exception:
                pass

    def status(self) -> Dict[str, Any]:
        return {
            "running": bool(self._thread and self._thread.is_alive()),
            "interval_s": self.interval,
            "checks": self.checks,
            "last_check": int(self.last_check),
            "uptime_s": int(time.time() - self.started_at) if self.started_at else 0,
            "restarts": self.restarts,
            "proxy_reapplied": self.proxy_reapplied,
            "proxy_restored": self.proxy_restored,
            "switches": self.switches,
            "last_error": self.last_error,
            "events": list(self.events)[-8:],
        }


def install_crash_guard(system_proxy: Any = None,
                        log_path: str = "") -> None:
    """未捕获异常/线程崩溃时先恢复系统代理，再让进程退出。

    没有这一步，崩溃之后 Windows 上 `ProxyEnable=1` 还指着已经死掉的端口，
    用户看到的就是"整个电脑上不了网"。
    """
    original_hook = sys.excepthook

    def _hook(exc_type, exc, tb):
        try:
            if system_proxy is not None:
                system_proxy.restore()
        except Exception:
            pass
        if log_path:
            try:
                with open(log_path, "a", encoding="utf-8") as f:
                    f.write(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] 未捕获异常\n")
                    traceback.print_exception(exc_type, exc, tb, file=f)
            except Exception:
                pass
        original_hook(exc_type, exc, tb)

    sys.excepthook = _hook

    if hasattr(threading, "excepthook"):
        original_thread_hook = threading.excepthook

        def _thread_hook(args):
            try:
                if system_proxy is not None:
                    system_proxy.restore()
            except Exception:
                pass
            try:
                original_thread_hook(args)
            except Exception:
                pass

        threading.excepthook = _thread_hook
