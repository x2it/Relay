# -*- coding: utf-8 -*-
"""能力注册表：一个模块只声明一次，四个界面自动长出来。

这是本轮架构改造的核心。以前加一个功能要改四处（后端路由、控制台 JS、
CLI 子命令、MCP 工具）；现在只需要写一个 Capability 并 `registry.add()`：

    registry.add(Capability(
        id="relay.ports",            # 全局唯一，点号分层
        title="端口占用",
        desc="列出本机被占用的端口",
        kind="query",                # query(只读) / action(有副作用) / view(纯展示)
        schema={"type": "object", "properties": {...}},
        handler=fn,                  # fn(args: dict, ctx: dict) -> dict
        surfaces=("http", "cli", "mcp", "ui"),
        ui=[{"type": "table", ...}], # 只有 ui 面板需要
    ))

于是：`GET /api/v1/capabilities` 能列出来、`POST /api/v1/call/relay.ports`
能调、CLI 有 `relayctl cap call relay.ports`、MCP 多一个工具、控制台扩展页
自动多一个面板。前端不用改一行 JS，移动端/无终端场景复用同一套 HTTP。
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

KINDS = ("query", "action", "view")
SURFACES = ("http", "cli", "mcp", "ui")


class CapabilityError(Exception):
    """能力调用失败：带机器可读 code 和给人看 message。"""

    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


@dataclass
class Capability:
    id: str
    title: str
    desc: str
    handler: Callable[[Dict[str, Any], Dict[str, Any]], Any]
    kind: str = "query"
    schema: Dict[str, Any] = field(default_factory=lambda: {"type": "object", "properties": {}})
    surfaces: Tuple[str, ...] = ("http", "cli", "mcp")
    ui: Optional[List[Dict[str, Any]]] = None
    annotations: Dict[str, bool] = field(default_factory=dict)
    tags: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise ValueError(f"kind 必须是 {KINDS}，收到 {self.kind!r}")
        bad = set(self.surfaces) - set(SURFACES)
        if bad:
            raise ValueError(f"未知 surface: {bad}")
        if not self.annotations:
            self.annotations = default_annotations(self.kind)

    def to_dict(self) -> Dict[str, Any]:
        out = {
            "id": self.id,
            "title": self.title,
            "desc": self.desc,
            "kind": self.kind,
            "surfaces": list(self.surfaces),
            "schema": self.schema,
            "annotations": self.annotations,
            "tags": list(self.tags),
        }
        if self.ui:
            out["ui"] = self.ui
        return out

    def cli_name(self) -> str:
        return self.id.split(".", 1)[-1].replace(".", "-")

    def mcp_name(self) -> str:
        return "relay_" + self.id.split(".", 1)[-1].replace(".", "_")


def default_annotations(kind: str) -> Dict[str, bool]:
    if kind == "action":
        return {"readOnlyHint": False, "destructiveHint": False,
                "idempotentHint": False, "openWorldHint": False}
    return {"readOnlyHint": True, "destructiveHint": False,
            "idempotentHint": True, "openWorldHint": False}


def validate(schema: Dict[str, Any], args: Dict[str, Any]) -> Dict[str, Any]:
    """够用的 JSON Schema 校验：type / required / enum / 基本类型转换。"""
    if schema.get("type") not in (None, "object"):
        raise CapabilityError("bad_schema", "能力参数必须是 object")
    props = schema.get("properties") or {}
    out: Dict[str, Any] = {}
    for name in schema.get("required") or []:
        if args.get(name) in (None, ""):
            raise CapabilityError("missing_arg", f"缺少参数 {name}")
    for name, spec in props.items():
        if name not in args or args[name] is None:
            if "default" in spec:
                out[name] = spec["default"]
            continue
        val = args[name]
        want = spec.get("type")
        try:
            if want == "integer":
                val = int(val)
            elif want == "number":
                val = float(val)
            elif want == "boolean" and isinstance(val, str):
                val = val.lower() in ("1", "true", "yes", "on")
            elif want == "string":
                val = str(val)
            elif want == "array" and isinstance(val, str):
                val = [v for v in val.split(",") if v]
        except (TypeError, ValueError) as e:
            raise CapabilityError("bad_type", f"参数 {name} 类型不对：{e}") from e
        enum = spec.get("enum")
        if enum and val not in enum:
            raise CapabilityError("bad_value", f"参数 {name} 只能是 {enum}")
        out[name] = val
    for k, v in args.items():          # 允许 schema 之外的透传，由 handler 自己判断
        out.setdefault(k, v)
    return out



def _panel_args(cap) -> Dict[str, Any]:
    """面板自动渲染时要带的默认参数。

    没有它，需要必需参数的能力（如 relay.fetch 要 url）会被面板以空参调用，
    直接 400，界面留一张空白卡片——那是最难发现的假功能。
    """
    props = (getattr(cap, "schema", None) or {}).get("properties") or {}
    out: Dict[str, Any] = {}
    for key, spec in props.items():
        if isinstance(spec, dict) and "default" in spec:
            out[key] = spec["default"]
    return out

class Registry:
    def __init__(self) -> None:
        self._items: Dict[str, Capability] = {}
        self._lock = threading.RLock()
        self._listeners: List[Callable[[str, Capability], None]] = []
        self.stats: Dict[str, Dict[str, Any]] = {}

    # ---- 注册 ----
    def add(self, cap: Capability) -> Capability:
        with self._lock:
            if cap.id in self._items:
                raise ValueError(f"能力 {cap.id} 已存在")
            self._items[cap.id] = cap
        for fn in self._listeners:
            fn("add", cap)
        return cap

    def remove(self, cap_id: str) -> bool:
        with self._lock:
            cap = self._items.pop(cap_id, None)
        if cap:
            for fn in self._listeners:
                fn("remove", cap)
            return True
        return False

    def on_change(self, fn: Callable[[str, Capability], None]) -> None:
        self._listeners.append(fn)

    # ---- 查询 ----
    def get(self, cap_id: str) -> Optional[Capability]:
        return self._items.get(cap_id)

    def list(self, surface: Optional[str] = None, kind: Optional[str] = None) -> List[Capability]:
        items = sorted(self._items.values(), key=lambda c: (KINDS.index(c.kind), c.id))
        if surface:
            items = [c for c in items if surface in c.surfaces]
        if kind:
            items = [c for c in items if c.kind == kind]
        return items

    def manifest(self, surface: str = "ui") -> Dict[str, Any]:
        caps = self.list(surface=surface)
        return {
            "schema": "relay.ui.v1",
            "generated_at": int(time.time()),
            "panels": [{"capability": c.id, "title": c.title, "desc": c.desc,
                        "blocks": c.ui or [], "args": _panel_args(c)} for c in caps if c.ui],
            "items": [c.to_dict() for c in caps],
        }

    # ---- 调用 ----
    def call(self, cap_id: str, args: Dict[str, Any], ctx: Optional[Dict[str, Any]] = None) -> Any:
        from core.concurrency import BUDGETS, BudgetFull

        cap = self.get(cap_id)
        if not cap:
            raise CapabilityError("unknown_capability", f"没有能力 {cap_id}", 404)
        clean = validate(cap.schema, args or {})
        started = time.time()
        try:
            with BUDGETS("cap").slot(2.0):
                result = cap.handler(clean, ctx or {})
        except BudgetFull as e:
            raise CapabilityError("busy", f"{e}，请稍后重试", 503) from e
        except CapabilityError:
            self._record(cap_id, started, error=True)
            raise
        except Exception as e:                    # 统一成可读错误
            self._record(cap_id, started, error=True)
            raise CapabilityError("handler_failed", f"{type(e).__name__}: {e}", 500) from e
        self._record(cap_id, started)
        return result

    def _record(self, cap_id: str, started: float, error: bool = False) -> None:
        cost = int((time.time() - started) * 1000)
        with self._lock:                         # 并发调用下统计也要一致
            rec = self.stats.setdefault(cap_id, {"calls": 0, "errors": 0,
                                                 "last_ms": 0, "max_ms": 0})
            rec["calls"] += 1
            rec["last_ms"] = cost
            rec["max_ms"] = max(rec.get("max_ms") or 0, cost)
            if error:
                rec["errors"] += 1


REGISTRY = Registry()
