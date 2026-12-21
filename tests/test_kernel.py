# -*- coding: utf-8 -*-
"""插件内核测试：副作用回滚、服务注入、热插拔、失败隔离。"""
import pytest

from core.kernel import Kernel, Context


def test_effect_lifo_rollback():
    order = []
    ctx = Context(Kernel(), "t")
    ctx.effect(lambda: order.append("a") or "a", lambda v: order.append("down-a"))
    ctx.effect(lambda: order.append("b") or "b", lambda v: order.append("down-b"))
    ctx.dispose()
    assert order == ["a", "b", "down-b", "down-a"]


def test_dispose_is_idempotent():
    calls = []
    ctx = Context(Kernel(), "t")
    ctx.on_dispose(lambda: calls.append(1))
    ctx.dispose()
    ctx.dispose()
    assert calls == [1]


def test_service_inject_waiting_then_auto_apply():
    k = Kernel()
    applied = []

    def apply(ctx, config):
        applied.append(ctx.require("router"))
        ctx.effect(lambda: None, lambda v: applied.append("down"))

    h = k.mount({"id": "a", "inject": ["router"], "apply": apply})
    assert h.state == "waiting" and applied == []

    # 服务上线 → 插件自动加载
    k.root.set_service("router", "ROUTER")
    assert h.state == "loaded" and applied == ["ROUTER"]

    # 服务下线 → 插件自动回滚
    k._remove_service("router", "kernel")
    assert h.state == "waiting" and applied[-1] == "down"


def test_routes_disappear_when_provider_unloads():
    k = Kernel()
    routes = {}

    def router_apply(ctx, config):
        class Router:
            def add(self, path):
                routes[path] = True
                return lambda: routes.pop(path, None)
        ctx.set_service("router", Router())

    def plugin_apply(ctx, config):
        # 约定：注册类操作必须包在 effect 里，才能随插件卸载自动撤销
        r = ctx.require("router")
        ctx.effect(lambda: r.add("/api/x"), lambda disposer: disposer())

    p1 = k.mount({"id": "router", "provides": ["router"], "apply": router_apply})
    p2 = k.mount({"id": "feat", "inject": ["router"], "apply": plugin_apply})
    assert p1.state == "loaded" and p2.state == "loaded"
    assert "/api/x" in routes

    k.unmount("router")
    assert routes == {}          # 消费者随提供者一起回滚
    assert p2.state == "waiting"


def test_plugin_failure_does_not_break_kernel():
    k = Kernel()

    def boom(ctx, config):
        raise RuntimeError("nope")

    h = k.mount({"id": "bad", "apply": boom})
    assert h.state == "failed" and "nope" in h.error
    # 其它插件照常装载
    ok = k.mount({"id": "good", "apply": lambda ctx, cfg: None})
    assert ok.state == "loaded"


def test_duplicate_service_rejected():
    ctx = Context(Kernel(), "t")
    ctx.set_service("x", 1)
    with pytest.raises(ValueError):
        ctx.set_service("x", 2)


def test_reload_keeps_config():
    k = Kernel()
    seen = []
    k.mount({"id": "p", "apply": lambda ctx, cfg: seen.append(cfg.get("v"))}, config={"v": 7})
    assert seen == [7]
    k.reload("p")
    assert seen == [7, 7]


def test_events_unsubscribe_on_dispose():
    ctx = Context(Kernel(), "t")
    got = []
    ctx.on("tick", lambda: got.append(1))
    ctx.emit("tick")
    ctx.dispose()
    ctx.emit("tick")
    assert got == [1]
