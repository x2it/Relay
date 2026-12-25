# -*- coding: utf-8 -*-
"""被吞掉的异常要留痕：不改控制流，只让「功能坏了但没人报错」变得可查。

背景：仓库里有上百处 `except Exception:` 兜底。兜底本身是对的——一个坏节点
不该带崩整轮验证——但代价是**真出问题时界面上只看到「数字不动」，任何地方都
没有记录**。这一层提供一个极轻量的环形记录：内存 200 条，落盘滚动一份，
「诊断」面板与 `/api/v1/health` 直接读。

设计取舍：
- 只在需要「用户能看见的失败」处调用，不包在热路径的每一次循环里；
- 写盘节流（每秒最多 5 行）并且失败绝不抛——记录器自己不能成为新的故障点；
- 只记摘要与位置，不记节点密码、订阅地址等敏感值。
"""
from __future__ import annotations

import datetime
import json
import os
import threading
import time
from collections import Counter, deque
from typing import Any, Deque, Dict, List

from config import DATA_DIR

MAX_ITEMS = 200
LOG_FILE = os.path.join(DATA_DIR, "errors.log")
LOG_MAX_BYTES = 512 * 1024

_lock = threading.Lock()
_items: Deque[Dict[str, Any]] = deque(maxlen=MAX_ITEMS)
_total = 0

_throttle = {"window": 0.0, "count": 0}
_THROTTLE_PER_SEC = 5


def _now() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _append_line(line: str) -> None:
    """追加一行到日志；滚动 + 节流，任何失败都静默（记录器不能再造故障）。"""
    now = time.time()
    with _lock:
        if now - _throttle["window"] > 1.0:
            _throttle["window"] = now
            _throttle["count"] = 0
        if _throttle["count"] >= _THROTTLE_PER_SEC:
            return
        _throttle["count"] += 1
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        try:
            if os.path.getsize(LOG_FILE) > LOG_MAX_BYTES:
                os.replace(LOG_FILE, LOG_FILE + ".1")
        except OSError:
            pass
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def record(exc: BaseException | str, where: str, detail: str = "") -> Dict[str, Any]:
    """记一条失败。`where` 用「模块.动作」这种能定位的写法，例如 `speedtest.cloudflare`。"""
    global _total
    item = {
        "at": _now(),
        "where": str(where or "")[:60],
        "kind": exc.__class__.__name__ if isinstance(exc, BaseException) else "Error",
        "message": (str(exc) if isinstance(exc, BaseException) else str(exc))[:300],
    }
    if detail:
        item["detail"] = str(detail)[:300]
    with _lock:
        last = _items[-1] if _items else None
        # 同位置同类型的连续失败合并计数：转发类错误一秒几十条，
        # 否则环形缓冲会被同一件事刷满，真正有用的旧记录全被挤掉。
        if (last and last.get("where") == item["where"]
                and last.get("kind") == item["kind"]
                and last.get("message") == item["message"]):
            last["count"] = int(last.get("count") or 1) + 1
            last["at"] = item["at"]
            _total += 1
            return last
        _items.append(item)
        _total += 1
    _append_line(json.dumps(item, ensure_ascii=False))
    return item


def recent(limit: int = 20) -> List[Dict[str, Any]]:
    with _lock:
        return list(_items)[-max(1, limit):][::-1]


def summary() -> Dict[str, Any]:
    """给诊断面板/健康检查用的一句话摘要 + 分类计数。"""
    with _lock:
        items = list(_items)
        total = _total
    kinds = Counter(i["kind"] for i in items)
    wheres = Counter(i["where"] for i in items)
    return {
        "total": total,
        "kept": len(items),
        "last_at": items[-1]["at"] if items else "",
        "kinds": dict(kinds.most_common(6)),
        "top_where": [w for w, _ in wheres.most_common(5)],
        "log_file": LOG_FILE,
    }


def clear() -> None:
    global _total
    with _lock:
        _items.clear()
        _total = 0
