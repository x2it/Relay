# -*- coding: utf-8 -*-
"""极简插件内核 —— 借鉴 Cordis / DeepSeek Harness 的两个核心思想：

1. **可回滚的副作用（reversible effect）**
   `ctx.effect(acquire, release)` 把「做了什么」和「怎么撤销」成对入栈，
   卸载时按 LIFO 逆序弹栈执行。插件作者不需要记住清理顺序，也不会漏清理。

2. **依赖即服务（service + inject，自动重连）**
   插件声明 `inject = ["router", "pool"]`；服务不在时插件不加载，
   服务消失时插件自动卸载（回滚），服务回来时自动重新加载。
   这样"关掉一个功能"就是把它的服务卸掉，依赖它的插件自然下线，不留悬挂引用。

不做的事：不做类型系统、不做 fiber 调度、不做远程加载。够用即可。
"""
from __future__ import annotations

import logging
import threading
import traceback
from typing import Any, Callable, Dict, List, Optional

log = logging.getLogger("relay.kernel")


class EffectStack:
    """LIFO 的撤销栈，每个撤销函数最多执行一次。"""

    def __init__(self):
        self._items: List[Any] = []
        self._disposed = False
        self._lock = threading.RLock()

    def push(self, release: Optional[Callable[[], None]]) -> None:
        with self._lock:
            if release is not None:
                self._items.append(release)

    def dispose(self) -> None:
        with self._lock:
            if self._disposed:
                return
            self._disposed = True
            items, self._items = self._items, []
        # 逆序执行；单个失败不影响其它撤销
        for release in reversed(items):
            try:
                release()
            except Exception:
                log.warning("dispose hook failed:\n%s", traceback.format_exc())

    @property
    def disposed(self) -> bool:
        return self._disposed


class Context:
    """插件上下文。所有副作用都挂在它上面，卸载 = dispose。"""

    def __init__(self, kernel: "Kernel", plugin_id: str,
                 parent: Optional["Context"] = None):
        self.kernel = kernel
        self.plugin_id = plugin_id
        self.parent = parent
        self.effects = EffectStack()
        self._services: Dict[str, Any] = {}   # 本插件提供的服务
        self._listeners: Dict[str, List[Callable]] = {}
        self.config: Dict[str, Any] = {}

    # ---------- 服务 ----------
    def set_service(self, name: str, impl: Any) -> Any:
        """注册服务（随插件卸载自动移除）。返回 impl 以便链式使用。"""
        if name in self._services:
            raise ValueError(f"service {name!r} already provided by {self.plugin_id}")
        self._services[name] = impl
        self.effects.push(lambda: self.kernel._remove_service(name, self.plugin_id))
        self.kernel._add_service(name, impl, self.plugin_id)
        return impl

    def get(self, name: str, default: Any = None) -> Any:
        return self.kernel.service(name, default)

    def require(self, name: str) -> Any:
        svc = self.kernel.service(name)
        if svc is None:
            raise LookupError(f"service {name!r} 不可用（插件 {self.plugin_id} 依赖它）")
        return svc

    def __getattr__(self, item: str) -> Any:
        # 只对已注册服务生效，避免把拼写错误静默吞掉
        if item.startswith("_"):
            raise AttributeError(item)
        svc = self.kernel.service(item)
        if svc is None:
            raise AttributeError(f"service {item!r} 不可用")
        return svc

    # ---------- 副作用 ----------
    def effect(self, acquire: Callable[[], Any],
               release: Optional[Callable[[Any], None]] = None) -> Any:
        """执行 acquire，并把对应的 release 入栈。卸载时自动撤销。"""
        value = acquire()
        if release is not None:
            self.effects.push(lambda: release(value))
        return value

    def on_dispose(self, fn: Callable[[], None]) -> None:
        self.effects.push(fn)

    # ---------- 事件 ----------
    def on(self, event: str, handler: Callable) -> Callable[[], None]:
        self._listeners.setdefault(event, []).append(handler)
        self.effects.push(lambda: self._listeners.get(event, []).remove(handler)
                          if handler in self._listeners.get(event, []) else None)

        def off():
            handlers = self._listeners.get(event, [])
            if handler in handlers:
                handlers.remove(handler)
        return off

    def emit(self, event: str, *args: Any, **kwargs: Any) -> None:
        for handler in list(self._listeners.get(event, [])):
            try:
                handler(*args, **kwargs)
            except Exception:
                log.warning("event handler failed (%s):\n%s", event, traceback.format_exc())

    # ---------- 子插件 ----------
    def plugin(self, manifest: Any, config: Optional[Dict] = None) -> "PluginHandle":
        return self.kernel.mount(manifest, config=config, parent=self)

    def dispose(self) -> None:
        self.kernel._detach(self)
        self.effects.dispose()


class PluginHandle:
    """已装载插件。状态：loaded / waiting（缺依赖）/ failed。"""

    def __init__(self, manifest: Dict[str, Any], context: Context):
        self.manifest = manifest
        self.context = context
        self.state = "loaded"
        self.error: Optional[str] = None

    @property
    def id(self) -> str:
        return self.manifest["id"]

    @property
    def name(self) -> str:
        return self.manifest.get("name") or self.id

    @property
    def inject(self) -> List[str]:
        return list(self.manifest.get("inject") or [])

    @property
    def provides(self) -> List[str]:
        return list(self.manifest.get("provides") or [])

    def info(self) -> Dict[str, Any]:
        return {
            "id": self.id, "name": self.name, "version": self.manifest.get("version", "0.0.0"),
            "description": self.manifest.get("description", ""),
            "inject": self.inject, "provides": self.provides,
            "state": self.state, "error": self.error,
            "optional": bool(self.manifest.get("optional")),
        }

    def __repr__(self) -> str:  # pragma: no cover
        return f"<PluginHandle {self.id} {self.state}>"


def _normalize(manifest: Any) -> Dict[str, Any]:
    """接受 dict / 模块 / 函数三种写法，统一成 dict。"""
    if isinstance(manifest, dict):
        m = dict(manifest)
    elif callable(getattr(manifest, "apply", None)):
        m = {k: getattr(manifest, k) for k in ("id", "name", "version", "description",
                                               "inject", "provides", "optional")
             if hasattr(manifest, k)}
        m["apply"] = manifest.apply
    else:
        raise TypeError("插件必须是 dict 或带 apply() 的模块")
    if not m.get("id"):
        m["id"] = getattr(m.get("apply"), "__name__", "plugin")
    if not callable(m.get("apply")):
        raise TypeError(f"插件 {m['id']} 缺少 apply()")
    m.setdefault("inject", [])
    m.setdefault("provides", [])
    return m


class Kernel:
    """服务容器 + 插件生命周期管理。"""

    def __init__(self):
        self.services: Dict[str, Any] = {}
        self._owners: Dict[str, str] = {}
        self._plugins: Dict[str, PluginHandle] = {}
        self._contexts: List[Context] = []
        self._lock = threading.RLock()
        self.root = Context(self, plugin_id="kernel")
        self._contexts.append(self.root)

    # ---------- 服务 ----------
    def _add_service(self, name: str, impl: Any, owner: str) -> None:
        with self._lock:
            self.services[name] = impl
            self._owners[name] = owner
        self._reconcile()
        self.root.emit("service:added", name, impl)

    def _remove_service(self, name: str, owner: str) -> None:
        with self._lock:
            if self._owners.get(name) != owner:
                return
            self.services.pop(name, None)
            self._owners.pop(name, None)
        self._reconcile()
        self.root.emit("service:removed", name)

    def service(self, name: str, default: Any = None) -> Any:
        return self.services.get(name, default)

    def has(self, name: str) -> bool:
        return self.services.get(name) is not None

    # ---------- 插件 ----------
    def mount(self, manifest: Any, config: Optional[Dict] = None,
              parent: Optional[Context] = None) -> PluginHandle:
        m = _normalize(manifest)
        with self._lock:
            if m["id"] in self._plugins:
                raise ValueError(f"插件 {m['id']} 已装载")
            ctx = Context(self, m["id"], parent=parent or self.root)
            ctx.config = dict(config or m.get("config") or {})
            handle = PluginHandle(m, ctx)
            self._plugins[m["id"]] = handle
            self._contexts.append(ctx)

        missing = [s for s in handle.inject if not self.has(s)]
        if missing:
            handle.state = "waiting"
            handle.error = "缺少依赖：" + ", ".join(missing)
            return handle
        self._apply(handle)
        return handle

    def _apply(self, handle: PluginHandle) -> None:
        try:
            handle.manifest["apply"](handle.context, handle.context.config)
            handle.state = "loaded"
            handle.error = None
        except Exception as e:
            handle.state = "failed"
            handle.error = f"{type(e).__name__}: {e}"
            log.warning("插件 %s 装载失败:\n%s", handle.id, traceback.format_exc())
            handle.context.effects.dispose()

    def unmount(self, plugin_id: str) -> bool:
        with self._lock:
            handle = self._plugins.pop(plugin_id, None)
        if not handle:
            return False
        handle.context.dispose()
        if handle.context in self._contexts:
            self._contexts.remove(handle.context)
        handle.state = "unmounted"
        self._reconcile()
        return True

    def reload(self, plugin_id: str) -> bool:
        handle = self._plugins.get(plugin_id)
        if not handle:
            return False
        manifest, config = handle.manifest, dict(handle.context.config)
        self.unmount(plugin_id)
        self.mount(manifest, config=config)
        return True

    def _detach(self, ctx: Context) -> None:
        self._contexts = [c for c in self._contexts if c is not ctx]

    def _reconcile(self) -> None:
        """服务变化后重新评估插件（Cordis 的自动重连语义）。

        - 依赖消失 → 回滚该插件已注册的副作用，进入 waiting（不留悬挂引用）
        - 依赖恢复 → 用全新的 Context 重新 apply
        """
        with self._lock:
            handles = list(self._plugins.values())
        for handle in handles:
            if handle.state in ("unmounted", "failed"):
                continue
            missing = [s for s in handle.inject if not self.has(s)]
            if missing:
                if handle.state == "loaded":
                    # 回滚：服务撤走时插件必须可逆地卸载
                    handle.context.effects.dispose()
                    handle.context = Context(self, handle.id, parent=handle.context.parent)
                    self._contexts.append(handle.context)
                handle.state = "waiting"
                handle.error = "缺少依赖：" + ", ".join(missing)
            elif handle.state == "waiting":
                self._apply(handle)

    def plugins(self) -> List[PluginHandle]:
        return list(self._plugins.values())

    def get_plugin(self, plugin_id: str) -> Optional[PluginHandle]:
        return self._plugins.get(plugin_id)

    def dispose(self) -> None:
        for pid in list(self._plugins):
            self.unmount(pid)
        self.root.dispose()


__all__ = ["Kernel", "Context", "PluginHandle", "EffectStack"]
