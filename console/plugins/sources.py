# -*- coding: utf-8 -*-
"""sources：公开公开源的管理接口（增 / 改 / 删 / 启停 / 单源刷新状态）。

桌面端一直有「公开源管理」，Web 控制台没有，同一个产品，换个入口就少一种
能力。这里把桌面那份数据结构（config.DEFAULT_SOURCES + store.load_sources）
原样暴露出来：字段、默认值、脱敏口径都保持一致，不加第二套模型。
"""
from __future__ import annotations

import json
from urllib.parse import urlsplit, urlunsplit

from console.api import error_res, json_res
from core import capabilities as caps
from core import sourceguard
from core import store as core_store

# 动态取注册表：注册表是进程级的，测试里会换成全新的实例，别名会指向旧对象
def _registry():
    return caps.REGISTRY

PARSERS = ("auto", "plain", "clash", "v2ray", "surge", "quantumult", "json")
PROTOCOLS = ("http", "https", "socks4", "socks5", "vmess", "vless", "trojan", "ss", "ssr", "hysteria2", "tuic")


def _state(s: dict) -> str:
    try:
        return sourceguard.source_state(s)
    except Exception:  # noqa: BLE001
        return "ok"


def _payload(c) -> dict:
    if not c.get("body"):
        return {}
    try:
        return json.loads(c["body"].decode("utf-8", "ignore") or "{}")
    except (json.JSONDecodeError, AttributeError):
        return {}


def _mask(url: str) -> str:
    """带账号或 token 的来源在界面上只显示到主机名，路径一律打码。"""
    try:
        u = urlsplit(url or "")
    except Exception:
        return url or ""
    if u.username or u.password or "@" in (u.netloc or ""):
        netloc = u.netloc.split("@")[-1]
        return urlunsplit((u.scheme, netloc, "/***", "", ""))
    q = u.query
    if q and any(k in q.lower() for k in ("token", "key=", "sub=", "auth")):
        return urlunsplit((u.scheme, u.netloc, u.path, "***", ""))
    return url


def _public(s: dict, idx: int) -> dict:
    return {
        "index": idx,
        "name": s.get("name") or "",
        "url": _mask(s.get("url") or ""),
        "parser": s.get("parser") or "auto",
        "protocol": s.get("protocol") or "http",
        "enabled": bool(s.get("enabled", True)),
        "mirrors": len(s.get("mirrors") or []),
        "last_status": s.get("last_status") or "N",
        "last_count": int(s.get("last_count") or 0),
        "last_error": s.get("last_error") or "",
        "last_fetched_at": s.get("last_fetched_at") or 0,
        # 源还值不值得抓：正常 / 长期未更新 / 已停用（连续失败或结构异常）
        "state": _state(s),
        "state_label": sourceguard.STATE_LABELS.get(_state(s), "正常"),
        "skipped": s.get("last_skipped") or "",
        "err_streak": int(s.get("err_streak") or 0),
        "deletable": not core_store.is_default_source(s.get("url") or ""),
    }


def _clean(body: dict) -> dict:
    """校验一条公开源；错就抛 CapabilityError，让前端拿到可读原因。"""
    name = str(body.get("name") or "").strip()
    url = str(body.get("url") or "").strip()
    if not url:
        raise caps.CapabilityError("invalid_source", "地址不能为空", 400)
    if not url.lower().startswith(("http://", "https://")):
        raise caps.CapabilityError("invalid_source", "地址必须是 http(s)", 400)
    parser = str(body.get("parser") or "auto").strip().lower()
    if parser not in PARSERS:
        raise caps.CapabilityError("invalid_source", f"解析器只能是 {'/'.join(PARSERS)}", 400)
    protocol = str(body.get("protocol") or "http").strip().lower()
    if protocol not in PROTOCOLS:
        raise caps.CapabilityError("invalid_source", f"协议只能是 {'/'.join(PROTOCOLS)}", 400)
    return {"name": name or urlsplit(url).netloc or url, "url": url,
            "parser": parser, "protocol": protocol}


def apply(ctx, config):
    router = ctx.require("router")
    mine = []

    def _add(cap):
        _registry().add(cap)
        mine.append(cap.id)
        return cap

    def _list():
        return core_store.load_sources()

    def _save(items):
        core_store.save_sources(items)

    def list_route(c):
        items = _list()
        st = core_store.source_stats(items)
        return json_res({"items": [_public(s, i) for i, s in enumerate(items)],
                         "total": st["total"], "enabled": st["enabled"],
                         "ok": st["ok"], "err": st["err"], "suspect": st["suspect"],
                         "untested": st["untested"],
                         "parsers": list(PARSERS), "protocols": list(PROTOCOLS)})

    def add_route(c):
        try:
            return _add_route(c)
        except caps.CapabilityError as exc:
            return error_res(exc.code, exc.message, status=exc.status)

    def _add_route(c):
        body = _payload(c)
        src = _clean(body)
        items = _list()
        if any((s.get("url") or "") == src["url"] for s in items):
            return error_res("duplicate_source", "这个地址已经在列表里了", status=409)
        src.update({"mirrors": [], "timeout": 20_000, "enabled": True,
                    "last_status": "N", "last_count": 0, "last_fetched_at": 0})
        items.append(src)
        _save(items)
        return json_res({"ok": True, "total": len(items),
                         "items": [_public(s, i) for i, s in enumerate(items)]}, 200)

    def update_route(c):
        try:
            return _update_route(c)
        except caps.CapabilityError as exc:
            return error_res(exc.code, exc.message, status=exc.status)

    def _update_route(c):
        body = _payload(c)
        items = _list()
        idx = body.get("index")
        if not isinstance(idx, int) or not (0 <= idx < len(items)):
            return error_res("not_found", "没有这一条公开源", status=404)
        # 部分更新：界面上的地址是脱敏的，改个名字不该逼人把地址重打一遍。
        # 缺省字段一律沿用原值，只有显式传了才校验。
        cur = items[idx]
        merged = {"name": body.get("name", cur.get("name")),
                  "url": body.get("url", cur.get("url")),
                  "parser": body.get("parser", cur.get("parser")),
                  "protocol": body.get("protocol", cur.get("protocol"))}
        src = _clean(merged)
        if any(i != idx and (s.get("url") or "") == src["url"] for i, s in enumerate(items)):
            return error_res("duplicate_source", "这个地址已经在列表里了", status=409)
        items[idx].update(src)
        if "enabled" in body:
            items[idx]["enabled"] = bool(body["enabled"])
        _save(items)
        return json_res({"ok": True, "items": [_public(s, i) for i, s in enumerate(items)]}, 200)

    def toggle_route(c):
        body = _payload(c)
        items = _list()
        idx = body.get("index")
        if not isinstance(idx, int) or not (0 <= idx < len(items)):
            return error_res("not_found", "没有这一条公开源", status=404)
        items[idx]["enabled"] = bool(body.get("enabled", not items[idx].get("enabled", True)))
        _save(items)
        return json_res({"ok": True, "enabled": items[idx]["enabled"]}, 200)

    def remove_route(c):
        q = c.get("query") or {}
        raw = q.get("index")
        try:
            idx = int(raw)
        except (TypeError, ValueError):
            return error_res("invalid_source", "缺少 index", status=400)
        items = _list()
        if not (0 <= idx < len(items)):
            return error_res("not_found", "没有这一条公开源", status=404)
        if core_store.is_default_source(items[idx].get("url") or ""):
            return error_res(
                "builtin_source",
                "内置源不可删除（删掉会被内置清单补回），请改用停用",
                status=409,
            )
        gone = items.pop(idx)
        _save(items)
        return json_res({"ok": True, "removed": gone.get("name"), "total": len(items)}, 200)

    def reset_route(c):
        """把某条源的失败计数与结构异常标记清掉，让它重新参与批量抓取。

        清标记不等于「相信它」：下一次抓取仍然按同一套规则过筛，
        结构异常会再次被标出来，失败也会从 1 重新数。
        """
        body = _payload(c)
        items = _list()
        indexes = body.get("index")
        if isinstance(indexes, int):
            indexes = [indexes]
        if not isinstance(indexes, list) or not indexes:
            return error_res("invalid_source", "缺少 index", status=400)
        touched = 0
        for idx in indexes:
            if not isinstance(idx, int) or not (0 <= idx < len(items)):
                return error_res("not_found", "没有这一条公开源", status=404)
            items[idx].update({"err_streak": 0})
            if items[idx].get("last_status") == "SUSPECT":
                items[idx]["last_status"] = "N"
                items[idx]["last_error"] = ""
            touched += 1
        _save(items)
        return json_res({"ok": True, "reset": touched,
                         "items": [_public(s, i) for i, s in enumerate(items)]}, 200)

    # ---------------- 能力（给 Agent / CLI / MCP 用） ----------------
    def cap_sources(args, c):
        items = _list()
        st = core_store.source_stats(items)
        return {**st, "items": [_public(s, i) for i, s in enumerate(items)]}

    _add(caps.Capability(
        id="relay.sources", title="公开源",
        desc="公开节点来源清单：名称、地址（脱敏）、解析器、协议、启用状态、上次抓取结果与失败原因",
        kind="query", handler=cap_sources, surfaces=("http", "cli", "mcp", "ui"),
        annotations={"readOnlyHint": True, "openWorldHint": False},
        schema={"type": "object", "properties": {}},
        ui=[{"type": "stats", "fields": [
                {"key": "total", "label": "来源总数"},
                {"key": "enabled", "label": "启用"},
                {"key": "ok", "label": "正常"},
                {"key": "err", "label": "失败"},
                {"key": "suspect", "label": "结构异常"},
                {"key": "untested", "label": "未测"}]},
            {"type": "table", "source": "items", "columns": [
                {"key": "name", "label": "名称"},
                {"key": "url", "label": "地址", "mono": True},
                {"key": "parser", "label": "解析器"},
                {"key": "enabled", "label": "启用"},
                {"key": "last_status", "label": "上次"},
                {"key": "state_label", "label": "源状态"},
                {"key": "skipped", "label": "剔除原因"},
                {"key": "last_error", "label": "失败原因"},
                {"key": "last_count", "label": "源内条数"}]}],
    ))

    ctx.effect(lambda: router.add("GET", "/api/sources", list_route), lambda _=None: None)
    ctx.effect(lambda: router.add("POST", "/api/sources", add_route), lambda _=None: None)
    ctx.effect(lambda: router.add("PATCH", "/api/sources", update_route), lambda _=None: None)
    ctx.effect(lambda: router.add("POST", "/api/sources/toggle", toggle_route), lambda _=None: None)
    ctx.effect(lambda: router.add("DELETE", "/api/sources", remove_route), lambda _=None: None)
    ctx.effect(lambda: router.add("POST", "/api/sources/reset", reset_route), lambda _=None: None)


PLUGIN = {
    "id": "sources",
    "name": "公开源",
    "version": "1.0.0",
    "description": "公开节点来源台账，可增删改与启停，与桌面端同一份",
    "inject": ["router"],
    "provides": ["sources"],
    "apply": apply,
}
