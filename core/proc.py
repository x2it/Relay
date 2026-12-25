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
import subprocess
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
