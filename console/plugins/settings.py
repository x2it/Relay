# -*- coding: utf-8 -*-
"""settings：出厂配置的读取与复位。

设计约束（与 HTTP/CLI/MCP/UI 四面保持一致）：
- 默认值只从 `core.defaults` 取，界面不自己写常量；
- 复位是"删自定义项"而不是"写一份新默认值"，避免把历史默认钉死；
- 回显带 `customized` 列表，界面可以据此显示"已自定义"与"恢复默认"按钮。
"""
from __future__ import annotations

import json

from core import capabilities as caps
from console.api import json_res
from core import defaults as core_defaults
from core import store as core_store

# 动态取注册表：注册表是进程级的，测试里会换成全新的实例，别名会指向旧对象
def _registry():
    return caps.REGISTRY


def _payload(c) -> dict:
    if not c.get("body"):
        return {}
    try:
        return json.loads(c["body"].decode("utf-8", "ignore") or "{}")
    except (json.JSONDecodeError, AttributeError):
        return {}


def apply(ctx, config):
    mine = []
    router = ctx.require("router")
    app = ctx.require("app")

    def _lan_share(c):
        """开启/关闭局域网访问：让手机能真的连上订阅地址。

        只改显示地址没用——必须真的把监听从 127.0.0.1 换到 0.0.0.0，
        而且对外监听必须有口令，否则等于把代理和看板交给整个局域网。
        """
        from core import netinfo
        from core import store as core_store

        body = _payload(c)
        enable = body.get("enable", True)
        if isinstance(enable, str):
            enable = enable not in ("0", "false", "no", "")

        s = dict(core_store.load_settings())
        srv = getattr(app, "proxy_server", None)
        if enable:
            token = s.get("auth_token") or ""
            if not token:
                import secrets
                token = secrets.token_urlsafe(12)
                s["auth_token"] = token
            s["local_host"] = "0.0.0.0"
        else:
            s["local_host"] = "127.0.0.1"
        s["token"] = s.get("auth_token") or ""
        core_store.save_settings(s)
        app.settings.update(s)

        port = int(s.get("local_port") or 8888)
        if srv is not None:
            running = bool(getattr(srv, "_running", False))
            try:
                if running:
                    srv.stop()
                srv.host = s["local_host"]
                srv.port = port
                srv.auth_token = s.get("auth_token") or ""
                srv.start()
            except OSError as e:
                return json_res({"error": "bind_failed",
                                 "detail": f"端口 {port} 占用：{e}"}, 500)
        host = netinfo.lan_ip()
        ok = enable and bool(host)
        tok = s.get("auth_token") or ""
        ui_url = ""
        if ok:
            # 直接把口令带进链接：手机打开就是登录态，不用再猜口令
            ui_url = "http://%s:%d/ui" % (host, port) + ("?token=" + tok if tok else "")
        return json_res({
            "enabled": bool(enable),
            "bound": s["local_host"],
            "port": port,
            "lan_ip": host,
            "url_host": host if ok else "127.0.0.1",
            "scan_ok": ok,
            "has_token": bool(tok),
            "ui_url": ui_url,
        })

    router.add("POST", "/api/lan/share", _lan_share)
    router.add("GET", "/api/lan/share", _lan_share)


    def _add(cap):
        _registry().add(cap)
        mine.append(cap.id)
        return cap

    def cap_settings(args, _c):
        return core_defaults.profile()

    def cap_apply(args, c):
        body = _payload(c) or (args or {})
        try:
            return core_defaults.apply(
                privacy_mode=(body.get("privacy_mode") or ""),
                selection_mode=(body.get("selection_mode") or ""),
                ttls=body.get("ttls") or None,
                node_id=(body.get("node_id") or ""),
            )
        except ValueError as e:
            raise caps.CapabilityError("bad_request", str(e), 400)

    def cap_reset(args, c):
        body = _payload(c) or (args or {})
        scope = body.get("scope") or "all"
        try:
            prof = core_defaults.reset(scope)
        except ValueError as e:
            raise caps.CapabilityError("bad_request", str(e), 400)
        return {"reset": scope, **prof}

    _add(caps.Capability(
        id="relay.settings", title="默认配置", desc="出厂默认值与当前生效值，含已自定义项",
        kind="query", handler=cap_settings, surfaces=("http", "cli", "mcp", "ui"),
        annotations={"readOnlyHint": True, "openWorldHint": False},
        ui=[{"type": "table", "source": "rows",
             "columns": [{"key": "name", "label": "项"},
                         {"key": "current", "label": "当前"},
                         {"key": "default", "label": "默认"},
                         {"key": "state", "label": "状态"}]}],
        tags=("core",)))

    _add(caps.Capability(
        id="relay.settings.apply", title="修改配置", desc="设置隐私模式 / 选路方式 / 测量有效期",
        kind="action", handler=cap_apply, surfaces=("http", "cli", "mcp"),
        schema={"type": "object", "properties": {
            "privacy_mode": {"type": "string", "enum": ["encrypt-all", "smart", "direct"]},
            "selection_mode": {"type": "string", "enum": ["auto", "fastest", "locked"]},
            "node_id": {"type": "string"},
            "ttls": {"type": "object"}}},
        annotations={"readOnlyHint": False, "idempotentHint": True}))

    _add(caps.Capability(
        id="relay.settings.reset", title="恢复默认", desc="把配置恢复到出厂状态（可只复位某一项）",
        kind="action", handler=cap_reset, surfaces=("http", "cli", "mcp"),
        schema={"type": "object", "properties": {
            "scope": {"type": "string", "enum": ["all", "selection", "privacy", "ttls"],
                      "default": "all"}}},
        annotations={"readOnlyHint": False, "destructiveHint": False,
                     "idempotentHint": True}))

    def cap_route(args, _c):
        """分流模式：智能 / 全局 / 直连。

        存在意义：这是唯一一个**桌面端有、其它三面没有**的开关——
        顶栏能切，CLI 只能干瞪眼，也谈不上 MCP 与网页控制台。
        桌面端以前的切法是「改 settings["mode"] + 热更新规则引擎」，
        这里照同一份语义走，不另发明一套。
        """
        from config import MODE_LABELS, PROXY_MODES
        s = dict(core_store.load_settings())
        mode = s.get("mode") if s.get("mode") in PROXY_MODES else "smart"
        return {"mode": mode, "label": MODE_LABELS.get(mode, "智能"),
                "choices": [{"mode": m, "label": MODE_LABELS[m]} for m in PROXY_MODES]}

    def cap_route_set(args, c):
        from config import MODE_LABELS, PROXY_MODES
        body = _payload(c) or (args or {})
        mode = str(body.get("mode") or "").strip().lower()
        if mode not in PROXY_MODES:
            raise caps.CapabilityError(
                "bad_mode", "分流模式只支持 " + " / ".join(
                    f"{m}（{MODE_LABELS[m]}）" for m in PROXY_MODES), 400)
        s = dict(core_store.load_settings())
        s["mode"] = mode
        core_store.save_settings(s)
        app.settings.update(s)
        srv = getattr(app, "proxy_server", None)
        engine = getattr(srv, "rule_engine", None) if srv else None
        applied = False
        if engine is not None:
            try:
                engine.update(mode=mode)
                applied = True
            except Exception:  # noqa: BLE001 - 热更新失败不影响落盘，如实回报
                applied = False
        return {"mode": mode, "label": MODE_LABELS[mode], "applied_live": applied}

    _add(caps.Capability(
        id="relay.route", title="分流模式", desc="智能（国内直连、海外走节点）/ 全局 / 直连",
        kind="query", handler=cap_route, surfaces=("http", "cli", "mcp", "ui"),
        annotations={"readOnlyHint": True, "openWorldHint": False},
        ui=[{"type": "stats", "fields": [
            {"key": "mode", "label": "分流模式"},
            {"key": "label", "label": "当前"}]}],
        tags=("core",)))

    _add(caps.Capability(
        id="relay.route.set", title="设置分流模式", desc="智能 / 全局 / 直连，写入即对下一次请求生效",
        kind="action", handler=cap_route_set, surfaces=("http", "cli", "mcp"),
        schema={"type": "object", "properties": {
            "mode": {"type": "string", "enum": ["smart", "global", "direct"]}},
            "required": ["mode"]},
        annotations={"readOnlyHint": False, "idempotentHint": True}))

    def _unregister(_=None):
        for cid in list(mine):
            _registry().remove(cid)

    ctx.effect(lambda: None, _unregister)
    return {"capabilities": list(mine)}


PLUGIN = {
    "id": "settings",
    "name": "配置",
    "version": "1.0.0",
    "description": "默认值的读取、修改与恢复，四处共用同一份配置",
    "inject": ["router", "app"],
    "provides": ["settings"],
    "apply": apply,
}
