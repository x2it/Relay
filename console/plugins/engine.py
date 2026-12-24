# -*- coding: utf-8 -*-
"""外接内核插件：把 sing-box 作为受管子进程暴露成能力。

能力（注册一次，HTTP/CLI/UI 同时生效）：

    relay.engine        查询  内核状态（版本、是否运行、socks 口、重启次数）
    relay.engine.start  动作  用节点池里的某个节点启动内核
    relay.engine.stop   动作  停内核，回到内置协议栈

真实约束（不粉饰）：
- 没装 sing-box 时 `relay.engine` 返回 available=false，start 会明确报错，不会假装成功。
- 只有内核自己 `check` 通过的配置才会启动；配置错误会在状态里带出原始报错。
"""
from __future__ import annotations


from console.api import error_res, json_res
from core import capabilities as caps
from core.engine import ENGINE

# 动态取注册表：注册表是进程级的，测试里会换成全新的实例，别名会指向旧对象
def _registry():
    return caps.REGISTRY


def apply(ctx, config):
    router = ctx.require("router")
    pool = ctx.require("pool")
    app = ctx.require("app")
    engine = getattr(app, "engine", None) or ENGINE
    app.engine = engine

    def _find_node(nid: str):
        from console.api import node_id
        for p in pool.all():
            if node_id(p) == nid:
                return p
        return None

    # ---------------- 能力实现 ----------------
    def cap_status(args, c):
        st = engine.status()
        d = st.to_dict()
        raw = d.get("version") or ""
        d["version_short"] = raw.replace("sing-box version ", "").strip() or "未安装"
        d["started_short"] = d.get("node") or "未启动"
        d["pool_nodes"] = len(pool.all())
        return d

    def cap_start(args, c):
        nid = (args.get("id") or "").strip()
        node = _find_node(nid)
        if node is None:
            raise caps.CapabilityError("not_found", f"节点池里没有 {nid}", 404)
        st = engine.start(node)
        if not st.running:
            raise caps.CapabilityError("engine_failed",
                                       st.last_error or "内核没能启动", 500)
        srv = getattr(app, "proxy_server", None)
        if srv is not None and hasattr(srv, "set_engine"):
            srv.set_engine((st.socks.split(":")[0], int(st.socks.split(":")[1])))
        return st.to_dict()

    def cap_stop(args, c):
        engine.stop()
        srv = getattr(app, "proxy_server", None)
        if srv is not None and hasattr(srv, "set_engine"):
            srv.set_engine(None)
        return engine.status().to_dict()

    # ---------------- 注册 ----------------
    mine = []

    def _add(cap):
        _registry().add(cap)
        mine.append(cap.id)
        return cap

    _add(caps.Capability(
        id="relay.engine", title="外接内核", desc="sing-box 子进程状态：协议覆盖 REALITY/Hysteria2/TUIC/gRPC",
        kind="query", handler=cap_status, surfaces=("http", "cli", "mcp", "ui"),
        annotations={"readOnlyHint": True, "openWorldHint": False},
        ui=[{"type": "stats", "fields": [
            {"key": "backend", "label": "内核"},
            {"key": "version_short", "label": "版本"},
            {"key": "running", "label": "状态"},
            {"key": "socks", "label": "SOCKS 口"},
            {"key": "restarts", "label": "重启次数"},
            {"key": "uptime_s", "label": "运行时长", "suffix": "s"},
        ]}],
    ))
    _add(caps.Capability(
        id="relay.engine.start", title="启动内核", desc="用指定节点启动 sing-box，之后所有出站走内核",
        kind="action", handler=cap_start, surfaces=("http", "cli"),
        schema={"type": "object", "required": ["id"],
                "properties": {"id": {"type": "string"}}},
        annotations={"readOnlyHint": False},
    ))
    _add(caps.Capability(
        id="relay.engine.stop", title="停止内核", desc="停内核并回到内置协议栈",
        kind="action", handler=cap_stop, surfaces=("http", "cli"),
        annotations={"readOnlyHint": False, "destructiveHint": True},
    ))

    # ---------------- 便捷路由 ----------------
    def engine_status_route(c):
        return json_res(engine.status().to_dict())

    def engine_start_route(c):
        try:
            return json_res(cap_start({"id": c["body"].decode() if isinstance(c["body"], bytes) else ""}, c))
        except Exception:
            return error_res("bad_request", "请求体要是节点 id 字符串", status=400)

    ctx.effect(lambda: router.add("GET", "/api/engine", engine_status_route),
               lambda off: off())

    def _unregister(_=None):
        for cid in mine:
            _registry().remove(cid)

    ctx.effect(lambda: None, _unregister)


PLUGIN = {
    "id": "engine",
    "name": "外接内核",
    "version": "1.0.0",
    "description": "sing-box 子进程，覆盖 REALITY、Hysteria2、TUIC 与 gRPC，崩溃后自动重启",
    "inject": ["router", "pool", "app"],
    "provides": ["engine"],
    "apply": apply,
}
