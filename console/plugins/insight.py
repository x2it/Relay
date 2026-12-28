# -*- coding: utf-8 -*-
"""insight：节点池读取、筛选、锁定、删除 + 总览统计。"""
from __future__ import annotations

import time

from console.api import json_res, node_id, node_score


def _filter_items(items, q="", proto="", alive="", https="", country="",
                  cert=""):
    out = []
    q = (q or "").lower()
    for p in items:
        if proto and p.get("protocol") != proto:
            continue
        if alive in ("1", "true") and not p.get("alive"):
            continue
        if alive in ("0", "false") and p.get("alive"):
            continue
        if https in ("1", "true") and not p.get("https_ok"):
            continue
        # 证书异常是独立一档：它能建隧道、也能收到字节，但浏览器会拦下来
        if cert == "bad" and p.get("cert") != "bad":
            continue
        if cert == "ok" and p.get("cert") != "ok":
            continue
        if country and (p.get("country") or "") != country:
            continue
        if q:
            hay = f"{p.get('ip')}:{p.get('port')} {p.get('protocol')} {p.get('country')} {p.get('source')}".lower()
            if q not in hay:
                continue
        out.append(p)
    return out


_SORTS = {
    "score": lambda p: (-node_score(p), p.get("latency_ms") or 99999),
    "latency": lambda p: (p.get("latency_ms") or 99999,),
    "speed": lambda p: (-(p.get("speed_kbps") or 0),),
    "proto": lambda p: (p.get("protocol") or "", p.get("latency_ms") or 99999),
    "country": lambda p: (p.get("country") or "zz", p.get("latency_ms") or 99999),
}


def _row(p):
    from core import store as _store
    return {
        "id": node_id(p), "ip": p.get("ip"), "port": p.get("port"),
        "protocol": p.get("protocol"), "country": p.get("country") or "",
        "alive": bool(p.get("alive")), "https_ok": bool(p.get("https_ok")),
        "latency_ms": p.get("latency_ms") or 0, "speed_kbps": p.get("speed_kbps") or 0.0,
        "score": node_score(p), "source": p.get("source") or "",
        "last_check": p.get("last_check") or "",
        "name": f"{p.get('protocol', '').upper()} {p.get('ip')}:{p.get('port')}",
        # 验证三态：没测过 / 验过可用 / 验过不行。
        # 只给一个 alive 布尔值的话，「首验失败」和「还没来得及测」长得一样，
        # 用户看到一排不可用却不知道为什么，也没法只挑失败的重验。
        "verify_state": _store.verify_state(p),
        # 出口归属（实测值）：节点名里的国家是订阅方的命名，不是事实。
        # 真正决定「能不能打开境外站」的是这个出口 IP 落在哪。
        "exit_ip": p.get("exit_ip") or "",
        "exit_country": p.get("exit_country") or "",
        "exit_country_name": p.get("exit_country_name") or "",
        "exit_org": p.get("exit_org") or "",
        "exit_asn": p.get("exit_asn") or "",
        "exit_as_name": p.get("exit_as_name") or "",
        "geo_mismatch": bool(p.get("geo_mismatch")),
        # 同一出口 IP 上挂了几个节点：35 个节点可能只落在 2~3 个出口上，
        # 按 35 条去试是白费自己的时间。
        "exit_dup": bool(p.get("exit_dup")),
        "exit_dup_count": p.get("exit_dup_count") or 0,
    }


def apply(ctx, config):
    router = ctx.require("router")
    pool = ctx.require("pool")

    def state(c):
        s = pool.stats()
        items = pool.all()
        top = sorted(items, key=_SORTS["score"])[:5]
        recent = []
        try:
            app = ctx.require("app")
            srv = getattr(app, "proxy_server", None)
            if srv is not None:
                recent = list(getattr(srv, "recent_requests", []))[-8:]
        except Exception:
            recent = []
        return json_res({
            "counts": s,
            "top": [_row(p) for p in top],
            "recent": recent,
            "tasks": ctx.require("tasks").active(),
            "plugins": [h.info() for h in ctx.kernel.plugins()],
            "uptime": ctx.require("app").uptime(),
            "locked": pool.locked(),
        })

    def nodes(c):
        q = c["query"]
        try:
            limit = min(500, max(1, int(q.get("limit") or 100)))
        except ValueError:
            limit = 100
        try:
            offset = max(0, int(q.get("offset") or 0))
        except ValueError:
            offset = 0
        items = _filter_items(pool.all(), q.get("q", ""), q.get("proto", ""),
                              q.get("alive", ""), q.get("https", ""), q.get("country", ""),
                              q.get("cert", ""))
        sort = q.get("sort") or "score"
        items.sort(key=_SORTS.get(sort, _SORTS["score"]))
        return json_res({
            "total": len(items),
            "offset": offset, "limit": limit,
            "items": [_row(p) for p in items[offset:offset + limit]],
            "locked": pool.locked(),
        })

    def lock(c):
        import json as _json
        data = _json.loads(c["body"] or b"{}")
        ok = pool.lock(data.get("id"))
        return json_res({"ok": ok, "locked": pool.locked()}, 200 if ok else 400)

    def delete(c):
        import json as _json
        data = _json.loads(c["body"] or b"{}")
        ids = data.get("ids") or ([data["id"]] if data.get("id") else [])
        removed = pool.delete(ids)
        return json_res({"removed": removed, "counts": pool.stats()})

    def reuse_snapshot(c):
        """复用最近一次验证可用的节点快照，避免每次全量抓取+验证。"""
        from core import store as _store
        snap = _store.load_snapshot()
        if not snap:
            return json_res({"ok": False, "added": 0, "reason": "暂无可用快照或快照已过期"}, 404)
        added, updated = pool.add(snap)
        pool.save()
        return json_res({"ok": True, "added": added, "updated": updated,
                         "counts": pool.stats()})

    def plugins(c):
        app = ctx.require("app")
        return json_res({"items": app.plugin_infos()})

    def toggle(c):
        app = ctx.require("app")
        res = app.toggle_plugin(c["params"]["id"])
        return json_res(res, 200 if res.get("ok") else 400)

    ctx.effect(lambda: router.add("GET", "/api/plugins", plugins), lambda off: off())
    ctx.effect(lambda: router.add("POST", "/api/plugins/:id/toggle", toggle), lambda off: off())
    ctx.effect(lambda: router.add("GET", "/api/state", state),
               lambda off: off())
    ctx.effect(lambda: router.add("GET", "/api/nodes", nodes),
               lambda off: off())
    ctx.effect(lambda: router.add("POST", "/api/nodes/lock", lock),
               lambda off: off())
    ctx.effect(lambda: router.add("POST", "/api/nodes/delete", delete),
               lambda off: off())
    ctx.effect(lambda: router.add("POST", "/api/nodes/snapshot", reuse_snapshot),
               lambda off: off())
    ctx.require("app").settings.setdefault("console_since", time.strftime("%Y-%m-%d %H:%M"))


PLUGIN = {
    "id": "insight",
    "name": "节点总览",
    "version": "1.0.0",
    "description": "节点的统计、筛选、评分排序、锁定与删除",
    "inject": ["router", "pool", "tasks", "app"],
    "provides": ["insight"],
    "apply": apply,
}
