# -*- coding: utf-8 -*-
"""退出清算：把「退出到底做了什么、做完没有」落成一份可核对的文件。

为什么需要它
------------
「点了退出，安装目录删不掉 / 文件夹正在使用」这类反馈，靠界面看不出来：
窗口确实没了，进程却还在，用户只能去任务管理器猜。退出是**唯一**一个
用户点完就走、没人再看结果的流程，所以它必须自己留证据：

    data/last_exit.json   {"at": ..., "clean": true, "steps": [{step, ok, ms, error}],
                          "killed": [pid...], "leftover": [pid...]}

诊断面板第 8 节、CLI、以及下一次启动都可以读它：上一次退出到底干不干净。
"""
from __future__ import annotations

import json
import os
import time
from typing import Any, Dict, List, Optional


def _path() -> str:
    from config import DATA_DIR
    return os.path.join(DATA_DIR, "last_exit.json")


def write(rows: List[Dict[str, Any]], killed: Optional[List[int]] = None,
          leftover: Optional[List[int]] = None,
          note: str = "") -> Dict[str, Any]:
    """写一份退出报告；任何异常都吞掉（退出路径上不能再抛）。"""
    rep = {
        "at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "steps": list(rows or []),
        "killed": list(killed or []),
        "leftover": list(leftover or []),
        "note": note,
    }
    bad = [r for r in rep["steps"] if not r.get("ok")]
    rep["clean"] = not bad and not rep["leftover"]
    try:
        os.makedirs(os.path.dirname(_path()), exist_ok=True)
        tmp = _path() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(rep, f, ensure_ascii=False, indent=2)
        os.replace(tmp, _path())
    except Exception:
        pass
    return rep


def last() -> Dict[str, Any]:
    try:
        with open(_path(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def summary_line(rep: Optional[Dict[str, Any]] = None) -> str:
    """一句话结论，给诊断面板和状态行用。"""
    rep = last() if rep is None else rep
    if not rep:
        return "上次退出：暂无记录"
    steps = rep.get("steps") or []
    bad = [r.get("step") for r in steps if not r.get("ok")]
    secs = sum(float(r.get("ms") or 0) for r in steps) / 1000.0
    head = f"{rep.get('at', '')} · {len(steps)} 步 · {secs:.1f}s"
    if bad:
        return f"上次退出：{head}，{len(bad)} 步未完成（{'、'.join(bad)}）"
    left = rep.get("leftover") or []
    if left:
        return f"上次退出：{head}，仍有进程残留 {left}"
    killed = rep.get("killed") or []
    tail = f"，清掉残留进程 {len(killed)} 个" if killed else ""
    return f"上次退出：干净 · {head}{tail}"


__all__ = ["write", "last", "summary_line"]
