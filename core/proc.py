# -*- coding: utf-8 -*-
"""起子进程的唯一入口：Windows 上不许弹黑色命令行窗口。

为什么必须统一：
    这是一个 GUI 程序（pythonw / 无控制台 exe）。在 Windows 上它启动**任何**
    控制台子进程（sing-box、icotool、reg 之类），系统都会给那个子进程新建一个
    控制台窗口——用户看到的就是「点了按钮，屏幕上冒出好几个黑框框」，第一反应
    是这软件在干什么坏事。批量探测一次会连开好几个，更像中了毒。

    修法不是逐处加参数（漏一处就复发），而是所有起进程的地方都走这里：
    `run()` / `popen()` 自动带上 CREATE_NO_WINDOW 与 SW_HIDE。
"""
from __future__ import annotations

import os
import signal
import subprocess
import time
from typing import Any, Dict, List, Optional

IS_WIN = os.name == "nt"

# 0x08000000 = CREATE_NO_WINDOW；不用 subprocess.CREATE_NO_WINDOW 是为了
# 在非 Windows 上 import 时不至于 AttributeError。
_CREATE_NO_WINDOW = 0x08000000


def hidden_kwargs() -> Dict[str, Any]:
    """给 Popen / run 用的「不弹窗」参数；非 Windows 返回空字典。"""
    if not IS_WIN:
        return {}
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 0  # SW_HIDE
    return {"creationflags": _CREATE_NO_WINDOW, "startupinfo": si}


def popen(args: List[str], **kwargs: Any) -> subprocess.Popen:
    """和 subprocess.Popen 同签名，只是不弹窗。"""
    kw = hidden_kwargs()
    kw.update(kwargs)
    return subprocess.Popen(args, **kw)


def run(args: List[str], **kwargs: Any) -> subprocess.CompletedProcess:
    """和 subprocess.run 同签名，只是不弹窗。"""
    kw = hidden_kwargs()
    kw.update(kwargs)
    return subprocess.run(args, **kw)


def binary_version(binary: str, timeout: float = 10.0) -> Optional[str]:
    """拿可执行文件版本串（失败返回 None，调用方自己兜底文案）。"""
    try:
        r = run([binary, "version"], capture_output=True, text=True,
                timeout=timeout)
        line = ((r.stdout or "") or (r.stderr or "")).strip()
        return line.splitlines()[0] if line else None
    except Exception:
        return None


# ---------------------------------------------------------------- 进程可见性
# 为什么要有这一组：用户点了「退出」，窗口没了，安装目录却删不掉——
# 「文件夹正在使用」。原因从来不是窗口，而是还在跑的进程（内核 sing-box、
# 卡住的自身进程）占着那个目录里的 exe。要判「退干净没有」，就必须能枚举
# 进程、看它的镜像路径、看它的父进程还活着没有，并能真的把它结束掉。

def image_path(pid: int) -> str:
    """进程的可执行文件全路径；取不到返回空串（无权限/已退出都算取不到）。"""
    pid = int(pid or 0)
    if pid <= 0:
        return ""
    if IS_WIN:
        import ctypes
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(32768)
            size = ctypes.c_ulong(32768)
            if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                return buf.value
            return ""
        finally:
            k32.CloseHandle(h)
    try:
        return os.readlink("/proc/%d/exe" % pid)
    except OSError:
        return ""


def _linux_state(pid: int) -> str:
    """Linux 进程状态字符（R/S/Z…）；取不到返回空串。"""
    try:
        with open("/proc/%d/stat" % pid, encoding="utf-8", errors="replace") as f:
            return f.read().rsplit(")", 1)[-1].split()[0]
    except Exception:
        return ""


def is_alive(pid: int) -> bool:
    """这个 pid 现在是不是真的活着（pid 会被复用，判断只看「有没有这个进程」）。

    Linux 上被结束但还没被父进程回收的进程是僵尸（状态 Z）：它已经不再运行，
    只是占着一个 pid 等着 wait。把它算成「活着」，会让「退干净了吗」永远答否。
    """
    pid = int(pid or 0)
    if pid <= 0:
        return False
    if IS_WIN:
        import ctypes
        SYNCHRONIZE = 0x00100000
        WAIT_TIMEOUT = 0x00000102
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(SYNCHRONIZE, False, pid)
        if not h:
            return False
        try:
            return k32.WaitForSingleObject(h, 0) == WAIT_TIMEOUT
        finally:
            k32.CloseHandle(h)
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return _linux_state(pid) != "Z"


def _win_snapshot() -> List[Dict[str, Any]]:
    import ctypes
    TH32CS_SNAPPROCESS = 0x00000002
    INVALID = ctypes.c_void_p(-1).value

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [("dwSize", ctypes.c_ulong),
                    ("cntUsage", ctypes.c_ulong),
                    ("th32ProcessID", ctypes.c_ulong),
                    ("th32DefaultHeapID", ctypes.c_void_p),
                    ("th32ModuleID", ctypes.c_ulong),
                    ("cntThreads", ctypes.c_ulong),
                    ("th32ParentProcessID", ctypes.c_ulong),
                    ("pcPriClassBase", ctypes.c_long),
                    ("dwFlags", ctypes.c_ulong),
                    ("szExeFile", ctypes.c_wchar * 260)]

    k32 = ctypes.windll.kernel32
    snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == INVALID:
        return []
    out: List[Dict[str, Any]] = []
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ok = k32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            pid = int(entry.th32ProcessID)
            out.append({"pid": pid, "ppid": int(entry.th32ParentProcessID),
                        "name": entry.szExeFile, "path": image_path(pid)})
            ok = k32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        k32.CloseHandle(snap)
    return out


def processes() -> List[Dict[str, Any]]:
    """当前进程列表：[{pid, ppid, name, path}]；拿不到的字段留空，绝不抛异常。"""
    try:
        if IS_WIN:
            return _win_snapshot()
        out: List[Dict[str, Any]] = []
        for name in os.listdir("/proc"):
            if not name.isdigit():
                continue
            pid = int(name)
            ppid, cmd = 0, ""
            try:
                with open("/proc/%d/stat" % pid, encoding="utf-8", errors="replace") as f:
                    parts = f.read().rsplit(")", 1)[-1].split()
                ppid = int(parts[1])
            except Exception:
                pass
            try:
                with open("/proc/%d/comm" % pid, encoding="utf-8", errors="replace") as f:
                    cmd = f.read().strip()
            except Exception:
                pass
            out.append({"pid": pid, "ppid": ppid, "name": cmd, "path": image_path(pid)})
        return out
    except Exception:
        return []


def kill_tree(pid: int, timeout: float = 5.0) -> bool:
    """结束进程树并等它真的消失。返回 True 表示确认已退出。

    为什么是「树」：内核（sing-box）在某些模式下会再拉起子进程，只 terminate
    父进程会留下孩子继续占着 bin 里的 exe，安装目录照样删不掉。
    """
    pid = int(pid or 0)
    if pid <= 0 or pid == os.getpid():
        return False
    if IS_WIN:
        try:
            run(["taskkill", "/F", "/T", "/PID", str(pid)],
                capture_output=True, timeout=15)
        except Exception:
            pass
    else:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
    return wait_gone(pid, timeout)


def wait_gone(pid: int, timeout: float = 5.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not is_alive(pid):
            return True
        time.sleep(0.1)
    return not is_alive(pid)


def strays(name: str = "sing-box", prefix: str = "",
           require_orphan: bool = False) -> List[Dict[str, Any]]:
    """找残留进程：镜像名以 name 开头、属于我们（在 prefix 目录里）、且父进程已不在。

    require_orphan=True 用于「别人的进程一律不碰」的场合：父进程还活着说明有人
    在用它（比如另一个代理客户端），那不是残留，杀了就是误伤。
    """
    want = (name or "").lower()
    pref = os.path.normcase(os.path.abspath(prefix)) if prefix else ""
    me = os.getpid()
    out: List[Dict[str, Any]] = []
    for p in processes():
        pid = int(p.get("pid") or 0)
        if pid <= 0 or pid == me:
            continue
        path = p.get("path") or ""
        base = os.path.basename(path or p.get("name") or "").lower()
        if not base.startswith(want):
            continue
        if pref:
            if not path or not os.path.normcase(os.path.abspath(path)).startswith(pref):
                continue
        ppid = int(p.get("ppid") or 0)
        orphan = ppid <= 0 or not is_alive(ppid)
        if require_orphan and not orphan:
            continue
        out.append({"pid": pid, "ppid": ppid, "path": path,
                    "name": base, "orphan": orphan})
    return out


def kill_strays(name: str = "sing-box", prefix: str = "",
                require_orphan: bool = False) -> List[int]:
    """结束残留进程，返回真的被结束掉的 pid 列表（用于向用户交代做了什么）。"""
    killed: List[int] = []
    for it in strays(name=name, prefix=prefix, require_orphan=require_orphan):
        if kill_tree(it["pid"]):
            killed.append(it["pid"])
    return killed
