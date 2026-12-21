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
from core import defaults as core_defaults

REGISTRY = caps.REGISTRY


def _payload(c) -> dict:
    if not c.get("body"):
        return {}
    try:
        return json.loads(c["body"].decode("utf-8", "ignore") or "{}")
    except (json.JSONDecodeError, AttributeError):
        return {}


def apply(ctx, config):
    mine = []

    def _add(cap):
        REGISTRY.add(cap)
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

    def _unregister(_=None):
        for cid in list(mine):
            REGISTRY.remove(cid)

    ctx.effect(lambda: None, _unregister)
    return {"capabilities": list(mine)}


PLUGIN = {
    "id": "settings",
    "name": "配置",
    "version": "1.0.0",
    "description": "出厂默认值的读取、修改与恢复默认（四个面共用同一份 profile）",
    "inject": ["router"],
    "provides": ["settings"],
    "apply": apply,
}
