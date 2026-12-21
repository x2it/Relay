# -*- coding: utf-8 -*-
"""并发与稳定性基础设施：有界配额、超时、熔断、TTL 缓存。

设计原则（为什么不是"开个线程池就完事"）：

1. **一切入口必须有界**：HTTP 请求、SSE 长连接、探针、取数、后台任务各自有独立
   配额。某一类打满只会让那一类排队/被拒（503 + Retry-After），不会把进程里
   的线程数拖到几千个然后整机卡死。
2. **排队要有时限**：拿不到配额超过 queue_timeout 立即失败，而不是无限等。
   失败是廉价的，挂住是昂贵的。
3. **失败要隔离**：单个任务抛异常不能带走循环、不能带走回调；熔断器把
   "同一个坏目标反复重试"变成"安静地快速失败"。
4. **可观测**：每个配额都记 inflight / peak / waiting / rejected / served，
   `/api/v1/health` 直接能看到现在是不是快满了。
"""
from __future__ import annotations

import contextlib
import threading
import time
from collections import OrderedDict
from typing import Any, Callable, Dict, Iterator, Optional


class BudgetFull(RuntimeError):
    """配额已满且排队超时。调用方应回 503/429，而不是继续排队。"""


class Budget:
    """有界并发配额。用信号量 + 排队超时，而不是无界线程。"""

    __slots__ = ("name", "limit", "queue_timeout", "_sem", "_lock",
                 "inflight", "peak", "waiting", "served", "rejected")

    def __init__(self, name: str, limit: int, queue_timeout: float = 3.0):
        self.name = name
        self.limit = max(1, int(limit))
        self.queue_timeout = max(0.0, float(queue_timeout))
        self._sem = threading.BoundedSemaphore(self.limit)
        self._lock = threading.Lock()
        self.inflight = 0
        self.peak = 0
        self.waiting = 0
        self.served = 0
        self.rejected = 0

    # ---- 取用 ----
    def acquire(self, timeout: Optional[float] = None) -> bool:
        tmo = self.queue_timeout if timeout is None else timeout
        with self._lock:
            self.waiting += 1
        try:
            ok = self._sem.acquire(timeout=tmo) if tmo > 0 else self._sem.acquire(
                blocking=False)
        finally:
            with self._lock:
                self.waiting -= 1
        with self._lock:
            if not ok:
                self.rejected += 1
                return False
            self.inflight += 1
            self.peak = max(self.peak, self.inflight)
            self.served += 1
        return True

    def release(self) -> None:
        with self._lock:
            self.inflight = max(0, self.inflight - 1)
        try:
            self._sem.release()
        except ValueError:  # 重复释放，忽略而不是崩
            pass

    @contextlib.contextmanager
    def slot(self, timeout: Optional[float] = None) -> Iterator["Budget"]:
        if not self.acquire(timeout):
            raise BudgetFull(f"{self.name} 配额已满（limit={self.limit}）")
        try:
            yield self
        finally:
            self.release()

    def try_slot(self, timeout: Optional[float] = None) -> Optional["_Slot"]:
        """非异常式取用：拿不到返回 None，适合"拒绝比等待更合适"的入口。"""
        if not self.acquire(timeout):
            return None
        return _Slot(self)

    def stats(self) -> Dict[str, Any]:
        with self._lock:
            return {"name": self.name, "limit": self.limit, "inflight": self.inflight,
                    "waiting": self.waiting, "peak": self.peak,
                    "served": self.served, "rejected": self.rejected}

    def __repr__(self) -> str:  # pragma: no cover
        s = self.stats()
        return (f"<Budget {s['name']} {s['inflight']}/{s['limit']} "
                f"wait={s['waiting']} rej={s['rejected']}>")


class _Slot:
    __slots__ = ("_b", "_done")

    def __init__(self, b: Budget):
        self._b = b
        self._done = False

    def release(self) -> None:
        if not self._done:
            self._done = True
            self._b.release()

    def __enter__(self) -> "_Slot":
        return self

    def __exit__(self, *exc) -> None:
        self.release()


class Budgets:
    """全局配额表。名字即用途，便于日志和 /health 对齐。"""

    DEFAULTS = {
        "http": (64, 3.0),      # 控制台请求（含静态）
        "proxy": (256, 0.5),    # 本地代理客户端连接（高并发、短任务）
        "sse": (32, 0.0),       # 长连接：满即拒，绝不排队
        "probe": (48, 2.0),     # 节点探活
        "fetch": (12, 2.0),     # 上游源抓取
        "web": (24, 4.0),       # 经节点取网页
        "task": (4, 0.0),       # 后台大任务（抓取/验证）
        "cap": (64, 2.0),       # 能力调用
    }

    def __init__(self) -> None:
        self._items: Dict[str, Budget] = {}
        self._lock = threading.RLock()
        for name, (limit, q) in self.DEFAULTS.items():
            self._items[name] = Budget(name, limit, q)

    def __call__(self, name: str) -> Budget:
        with self._lock:
            b = self._items.get(name)
            if b is None:
                b = self._items[name] = Budget(name, 16, 2.0)
            return b

    def get(self, name: str) -> Budget:
        return self(name)

    def reconfigure(self, name: str, limit: int, queue_timeout: Optional[float] = None) -> Budget:
        with self._lock:
            old = self._items.get(name)
            q = old.queue_timeout if queue_timeout is None else queue_timeout
            b = Budget(name, limit, q)
            self._items[name] = b
            return b

    def stats(self) -> Dict[str, Dict[str, Any]]:
        with self._lock:
            items = list(self._items.values())
        return {b.name: b.stats() for b in items}


BUDGETS = Budgets()


def budget(name: str) -> Budget:
    return BUDGETS(name)


def isolated(fn: Optional[Callable], *args, **kwargs) -> Optional[BaseException]:
    """跑一个"不应该影响主流程"的回调；异常只记录不抛出。"""
    if fn is None:
        return None
    try:
        fn(*args, **kwargs)
    except Exception as e:  # 回调不该有能力弄崩调度循环
        print(f"[concurrency] 回调异常已隔离: {type(e).__name__}: {e}")
        return e
    return None


# ---------------------------------------------------------------- 缓存

class TTLMap:
    """线程安全的 TTL + LRU 缓存。用于网页取数、订阅构建这类重复计算。"""

    def __init__(self, ttl: float = 60.0, maxsize: int = 128):
        self.ttl = ttl
        self.maxsize = maxsize
        self._data: "OrderedDict[str, tuple[float, Any]]" = OrderedDict()
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0

    def get(self, key: str) -> Any:
        now = time.time()
        with self._lock:
            item = self._data.get(key)
            if not item:
                self.misses += 1
                return None
            ts, val = item
            if now - ts > self.ttl:
                self._data.pop(key, None)
                self.misses += 1
                return None
            self._data.move_to_end(key)
            self.hits += 1
            return val

    def set(self, key: str, val: Any) -> None:
        with self._lock:
            self._data[key] = (time.time(), val)
            self._data.move_to_end(key)
            while len(self._data) > self.maxsize:
                self._data.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()

    def stats(self) -> Dict[str, Any]:
        with self._lock:
            return {"size": len(self._data), "maxsize": self.maxsize,
                    "ttl": self.ttl, "hits": self.hits, "misses": self.misses}


# ---------------------------------------------------------------- 熔断

class CircuitBreaker:
    """按 key（主机/节点）熔断：连续失败 N 次后冷却，期间快速失败。

    避免"某个节点死了，几百个请求还在排队重试它"这种雪崩。
    """

    def __init__(self, threshold: int = 3, cooldown: float = 30.0,
                 max_keys: int = 512):
        self.threshold = threshold
        self.cooldown = cooldown
        self.max_keys = max_keys
        self._state: Dict[str, list] = {}   # key -> [fails, opened_at]
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = time.time()
        with self._lock:
            rec = self._state.get(key)
            if not rec:
                return True
            fails, opened = rec
            if opened and now - opened >= self.cooldown:
                rec[1] = 0.0          # 半开：放一个试试
                return True
            return opened == 0.0 and fails < self.threshold

    def ok(self, key: str) -> None:
        with self._lock:
            self._state.pop(key, None)

    def fail(self, key: str) -> None:
        now = time.time()
        with self._lock:
            rec = self._state.setdefault(key, [0, 0.0])
            rec[0] += 1
            if rec[0] >= self.threshold:
                rec[1] = now
            if len(self._state) > self.max_keys:      # 防止 key 无限增长
                for k in list(self._state)[: self.max_keys // 4]:
                    self._state.pop(k, None)

    def stats(self) -> Dict[str, int]:
        with self._lock:
            opened = sum(1 for v in self._state.values() if v[1])
            return {"keys": len(self._state), "open": opened}


# ---------------------------------------------------------------- 超时工具

class Deadline:
    """软超时：让循环能在"整体超时"内主动收尾，而不是被外层硬砍。"""

    def __init__(self, seconds: float):
        self.seconds = seconds
        self.started = time.time()

    @property
    def expired(self) -> bool:
        return time.time() - self.started > self.seconds

    @property
    def left(self) -> float:
        return max(0.0, self.seconds - (time.time() - self.started))


def bounded_workers(value: Any, default: int, low: int = 1, high: int = 128) -> int:
    """把任何来源的 worker 数夹到安全区间——配置写错不该把机器打死。"""
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(low, min(high, n))
