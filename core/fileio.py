# -*- coding: utf-8 -*-
"""把「写文件」这一件事一次做对：唯一临时名 + fsync + 原子替换 + 每路径串行。

为什么值得单独一层（都是真出现过或必然出现的故障）：

1. **固定临时名会互相截断。** 以前十几处都是 `open(path + ".tmp", "w")`：
   界面自动保存、后台验证回写、另一个实例导入，三者同时写就共用一个 `.tmp`，
   谁后写完谁 rename，盘上留下半个 JSON。表现是「设置莫名回到默认」「订阅源
   被清空」「刚导入的节点一会儿没了」，而现场没有任何报错。
2. **不 fsync 就 rename，断电会得到 0 字节的「有效文件」。** 目录项比数据先
   落地，文件存在、长度 0，下次启动读出来是空——比写坏更难查。
3. **每路径一把锁**，让同进程内多线程保存同一个文件时排队，而不是互相覆盖。

对外只暴露三个函数，调用方不需要知道临时文件、锁、目录同步这些细节。
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
from typing import Any, Dict

# 每路径一把可重入锁：同一个文件被 UI 线程与后台线程同时保存时排队
_locks: Dict[str, "threading.RLock"] = {}
_locks_guard = threading.Lock()


def _lock_for(path: str) -> "threading.RLock":
    key = os.path.abspath(path)
    with _locks_guard:
        lock = _locks.get(key)
        if lock is None:
            lock = threading.RLock()
            _locks[key] = lock
        return lock


def _fsync_dir(directory: str) -> None:
    """让目录项也落盘。Windows 不支持对目录开 fd，跳过即可（os.replace 已是原子的）。"""
    try:
        fd = os.open(directory, os.O_RDONLY)
    except (OSError, AttributeError):
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


def atomic_write_text(path: str, text: str, encoding: str = "utf-8") -> None:
    """原子写文本：要么是完整的新内容，要么保持原样，不存在「写了一半」。"""
    path = os.path.abspath(path)
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    with _lock_for(path):
        fd, tmp = tempfile.mkstemp(
            prefix=os.path.basename(path) + ".", suffix=".tmp", dir=directory)
        try:
            with os.fdopen(fd, "w", encoding=encoding, newline="\n") as f:
                f.write(text)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
            _fsync_dir(directory)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise


def atomic_write_json(path: str, obj: Any, indent: int = 2,
                      ensure_ascii: bool = False) -> None:
    """原子写 JSON。序列化先做完再落盘：序列化失败不会动到原文件。"""
    text = json.dumps(obj, ensure_ascii=ensure_ascii, indent=indent)
    atomic_write_text(path, text)


def read_json(path: str, default: Any = None) -> Any:
    """读 JSON；文件不存在或已损坏时返回 default，并把损坏文件留档。

    留档（`<name>.corrupt-<时间戳>`）是为了：用户报「设置丢了」时还能找回原文件，
    而不是被下一轮保存直接覆盖掉现场。
    """
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default
    except (OSError, ValueError):
        try:
            if os.path.exists(path) and os.path.getsize(path) > 0:
                stamp = str(int(os.path.getmtime(path)))
                os.replace(path, f"{path}.corrupt-{stamp}")
        except OSError:
            pass
        return default
