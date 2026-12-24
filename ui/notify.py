# -*- coding: utf-8 -*-
"""统一提示：同一时刻只允许一个模态提示，重复消息不叠加。

为什么需要：
    验证、抓取这些长任务会在回调里报错/提醒，而回调可能在同一轮里被多次触发
    （用户连点、多个批次先后失败）。`messagebox` 是模态阻塞的，一次调用没关掉
    之前再调用就会排队——用户看到的就是「弹出一个又一个窗口，得挨个点掉」。

    这里做两件事：
    1. **串行**：已经有提示在显示时，新的提示不再叠上去，只落到状态行；
    2. **去重**：同一类消息（key 相同）在短时间内只提示一次，避免"同一个错刷屏"。
"""
from __future__ import annotations

import time
from tkinter import messagebox
from typing import Callable, Optional

# 正在显示的提示（None = 没有）
_open: Optional[str] = None
# key -> 上次提示时间
_seen: dict = {}
DEDUPE_SECONDS = 5.0


def busy() -> bool:
    return _open is not None


def _should_skip(key: Optional[str]) -> bool:
    if not key:
        return False
    last = _seen.get(key)
    now = time.time()
    if last is not None and now - last < DEDUPE_SECONDS:
        return True
    _seen[key] = now
    return False


def notify(kind: str, title: str, message: str, *, key: Optional[str] = None,
           parent=None, fallback: Optional[Callable[[str], None]] = None) -> bool:
    """弹一次提示；返回是否真的弹了（False = 被串行/去重挡掉）。

    fallback(text)：被挡掉时把同一句话交给状态行，信息不丢但不再抢焦点。
    """
    global _open
    text = f"{title}：{message}" if title else message
    if _should_skip(key) or _open is not None:
        if fallback is not None:
            try:
                fallback(text)
            except Exception:
                pass
        return False
    fn = {
        "info": messagebox.showinfo,
        "warn": messagebox.showwarning,
        "error": messagebox.showerror,
    }.get(kind, messagebox.showinfo)
    _open = title or message
    try:
        if parent is not None:
            fn(title, message, parent=parent)
        else:
            fn(title, message)
    except Exception:
        pass
    finally:
        _open = None
    return True


def info(title: str, message: str, **kw) -> bool:
    return notify("info", title, message, **kw)


def warn(title: str, message: str, **kw) -> bool:
    return notify("warn", title, message, **kw)


def error(title: str, message: str, **kw) -> bool:
    return notify("error", title, message, **kw)
