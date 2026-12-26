# -*- coding: utf-8 -*-
"""feeds：接入用户自备的订阅（Clash / V2Ray / sing-box / Surge / Quantumult X）。

面向专业用户：来源可命名、可停用、可单独刷新；订阅里的 token 只落本地，
接口与界面一律脱敏回显。刷新失败如实返回原因，不谎报成功。
"""
from __future__ import annotations

import json

from console.api import error_res, json_res
from core import capabilities as caps
from core import feeds as core_feeds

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
    router = ctx.require("router")
    pool = ctx.require("pool")
    mine = []

    def _add(cap):
        _registry().add(cap)
        mine.append(cap.id)
        return cap

    # ---------------- 能力 ----------------
    def cap_feeds(args, c):
        return core_feeds.summary()

    def cap_refresh(args, c):
        fid = (args or {}).get("id") or ""
        if fid:
            hit = [f for f in core_feeds.load() if f.get("id") == fid]
            if not hit:
                raise caps.CapabilityError("not_found", f"没有订阅 {fid}", 404)
            return core_feeds.public_feed(core_feeds.refresh_one(hit[0], pool))
        done = core_feeds.refresh_all(pool)
        return {
            "refreshed": len(done),
            "failed": [{"name": f.get("name"), "error": f.get("error")}
                       for f in done if f.get("error")],
            "summary": core_feeds.summary(),
        }

    _add(caps.Capability(
        id="relay.feeds", title="订阅源", desc="自备订阅的接入状态：URL 脱敏，用量与到期取自订阅响应头",
        kind="query", handler=cap_feeds, surfaces=("http", "cli", "mcp", "ui"),
        annotations={"readOnlyHint": True, "openWorldHint": False},
        ui=[{"type": "stats", "fields": [
                {"key": "total", "label": "订阅"},
                {"key": "own", "label": "自备"},
                {"key": "ok", "label": "可用"},
                {"key": "nodes", "label": "节点"}]},
            {"type": "table", "source": "feeds",
             "columns": [{"key": "name", "label": "名称"},
                         {"key": "url", "label": "地址"},
                         {"key": "count", "label": "节点"},
                         {"key": "usage", "label": "用量"},
                         {"key": "updated_at", "label": "最近刷新"},
                         {"key": "error", "label": "错误"}]}],
    ))
    _add(caps.Capability(
        id="relay.feeds.refresh", title="刷新订阅", desc="重新抓取订阅并合并节点；失败逐条给出原因",
        kind="action", handler=cap_refresh, surfaces=("http", "cli", "mcp"),
        schema={"type": "object", "properties": {"id": {"type": "string"}}},
        annotations={"readOnlyHint": False, "idempotentHint": True},
    ))

    # ---------------- 便捷路由 ----------------
    def list_route(c):
        return json_res(core_feeds.summary())

    def add_route(c):
        p = _payload(c)
        url = p.get("url") or c["query"].get("url") or ""
        name = p.get("name") or c["query"].get("name") or ""
        tier = p.get("tier") or "own"
        try:
            feed = core_feeds.add(url, name=name, tier=tier)
        except ValueError as exc:
            return error_res("bad_request", str(exc), status=400)
        if p.get("refresh", True):
            feed = core_feeds.refresh_one(feed, pool)
        return json_res(core_feeds.public_feed(feed))

    def refresh_route(c):
        try:
            return json_res(cap_refresh(_payload(c), c))
        except caps.CapabilityError as exc:
            return error_res(exc.code, exc.message, status=exc.status)

    def remove_route(c):
        fid = c["query"].get("id") or ""
        if not fid:
            return error_res("bad_request", "缺少 id", status=400)
        ok = core_feeds.remove(fid)
        return json_res({"removed": ok}) if ok else error_res("not_found", "订阅不存在", status=404)

    def update_route(c):
        """就地改名称/地址：机场换域名、token 重置时不必删了重加。"""
        fid = c["query"].get("id") or ""
        if not fid:
            return error_res("bad_request", "缺少 id", status=400)
        p = _payload(c)
        name = p.get("name") if "name" in p else None
        url = p.get("url") if "url" in p else None
        if name is None and url is None:
            return error_res("bad_request", "name / url 至少要给一个", status=400)
        try:
            feed = core_feeds.update(fid, name=name, url=url)
        except ValueError as exc:
            return error_res("bad_request", str(exc), status=400)
        except KeyError:
            return error_res("not_found", "订阅不存在", status=404)
        return json_res(core_feeds.public_feed(feed))

    def toggle_route(c):
        # 兼容两种入口：`?id=&enabled=` 的查询串，和 {"id":..,"enabled":..} 的 JSON 体。
        # Web 控制台按 JSON 体调（与公开源一致），脚本/CLI 走查询串更省事。
        p = _payload(c)
        fid = p.get("id") or c["query"].get("id") or ""
        if "enabled" in p:
            enabled = bool(p.get("enabled"))
        else:
            enabled = c["query"].get("enabled") in ("1", "true")
        ok = core_feeds.set_enabled(fid, enabled)
        return json_res({"updated": ok}) if ok else error_res("not_found", "订阅不存在", status=404)

    for method, path, fn in (
        ("GET", "/api/feeds", list_route),
        ("POST", "/api/feeds", add_route),
        ("POST", "/api/feeds/refresh", refresh_route),
        ("DELETE", "/api/feeds", remove_route),
        ("POST", "/api/feeds/toggle", toggle_route),
        ("PATCH", "/api/feeds", update_route),
    ):
        ctx.effect(lambda m=method, p=path, f=fn: router.add(m, p, f), lambda off: off())

    def _unregister(_=None):
        for cid in mine:
            _registry().remove(cid)

    ctx.effect(lambda: None, _unregister)


PLUGIN = {
    "id": "feeds",
    "name": "订阅源",
    "version": "1.0.0",
    "description": "导入你自己的订阅，按来源刷新，可选路时优先用",
    "inject": ["router", "pool"],
    "provides": ["feeds"],
    "apply": apply,
}
