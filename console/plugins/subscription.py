# -*- coding: utf-8 -*-
"""subscription：订阅 / 配置导出（8 种客户端格式）+ 文件导出。

提供 `subs` 服务，其它插件（如 qr）可以依赖它而不必重复实现参数解析。
"""
from __future__ import annotations

import json

from console.api import Response, json_res
from core import subscription as core_sub


def _params(c) -> dict:
    """GET 走 query，POST 走 body，两者合并；body 优先。"""
    p = dict(c["query"])
    if c["body"]:
        try:
            raw = (c["body"] or b"").strip()
            if "application/json" in (c["headers"].get("content-type") or "") \
                    or raw.startswith(b"{"):
                p.update(json.loads(raw or b"{}"))
        except Exception:
            pass

    def _int(key, default=0):
        try:
            return int(p.get(key) or default)
        except (TypeError, ValueError):
            return default

    def _float(key, default=0.0):
        try:
            return float(p.get(key) or default)
        except (TypeError, ValueError):
            return default

    return {
        "target": (p.get("target") or "clash").lower(),
        "only_alive": str(p.get("only_alive", "1")) not in ("0", "false", "no"),
        "require_https": str(p.get("https", "")) in ("1", "true", "yes"),
        "max_latency_ms": _int("max_latency"),
        "min_speed_kbps": _float("min_speed"),
        "top": _int("top"),
        "smart": str(p.get("smart", "1")) not in ("0", "false", "no"),
        "mixed_port": _int("port", 7890),
    }


class SubsService:
    """供其它插件复用的订阅门面。"""

    def __init__(self, pool, settings_getter):
        self.pool = pool
        self._settings = settings_getter

    @property
    def targets(self):
        return core_sub.all_targets()

    def build(self, params: dict):
        kw = {k: v for k, v in params.items() if k != "target"}
        body, ctype, notes = core_sub.build(params.get("target", "clash"),
                                           self.pool.all(), **kw)
        return {"content": body, "content_type": ctype, "notes": notes,
                "nodes": len([ln for ln in body.splitlines() if ln.strip()])}

    def endpoint(self, params: dict, request_host: str = "") -> dict:
        """订阅地址 + 它到底能不能被手机连上。

        旧版把主机写死成 127.0.0.1，手机扫码后永远连不上（那是手机自己的
        回环地址）。这里改为：优先用访问者此刻用的主机，其次本机局域网 IP，
        并显式回报 scan_ok / bound / port，前端据此决定是否提示开局域网。
        """
        from core import netinfo

        s = self._settings() or {}
        port = int(s.get("local_port") or s.get("port") or 8888)
        token = s.get("auth_token") or s.get("token") or ""
        bound = s.get("local_host") or s.get("host") or "127.0.0.1"
        opts = {k: v for k, v in params.items() if k != "target"}
        opts.pop("only_alive", None)          # 订阅默认就只给可用节点
        opts.pop("mixed_port", None)
        host = netinfo.pick_host(bound, request_host)
        url = core_sub.subscription_url(host, port, params.get("target", "clash"),
                                        token=token, **opts)
        scan_ok = (not netinfo.is_loopback(host)) and netinfo.listens_lan(bound)
        return {
            "url": url,
            "host": host,
            "port": port,
            "bound": bound,
            "lan_ip": netinfo.lan_ip(),
            "scan_ok": scan_ok,
            "has_token": bool(token),
            "reason": "" if scan_ok else (
                "本地代理只监听 127.0.0.1，手机连不到" if not netinfo.listens_lan(bound)
                else "没取到局域网 IP"),
        }

    def url(self, params: dict, request_host: str = "") -> str:
        return self.endpoint(params, request_host)["url"]


def apply(ctx, config):
    router = ctx.require("router")
    pool = ctx.require("pool")
    app = ctx.require("app")
    subs = ctx.set_service("subs", SubsService(pool, lambda: app.settings))

    def formats(c):
        return json_res({"items": [
            {"id": k, "name": v[0], "content_type": v[1],
             "capability": sorted(core_sub.CAPABILITY.get(k, []))}
            for k, v in core_sub.TARGETS.items()
        ], "probe": core_sub.PROBE_URL})

    def preview(c):
        params = _params(c)
        if params["target"] not in core_sub.TARGETS:
            return json_res({"error": "unknown_target",
                             "detail": f"未知格式 {params['target']}"}, 400)
        req_host = (c["headers"].get("host") or "") if c.get("headers") else ""
        built = subs.build(params)
        ep = subs.endpoint(params, req_host)
        built.update({"target": params["target"], "url": ep["url"],
                      "endpoint": ep, "params": params})
        return json_res(built)

    def export(c):
        """文件下载：/api/export?target=clash|links 或 format=json|csv|txt"""
        q = c["query"]
        fmt = (q.get("format") or "").lower()
        if fmt in ("json", "csv", "txt"):
            nodes = pool.all()
            if fmt == "json":
                body = json.dumps(nodes, ensure_ascii=False, indent=2)
                name, ctype = "relay-nodes.json", "application/json; charset=utf-8"
            elif fmt == "csv":
                cols = ["ip", "port", "protocol", "country", "alive", "https_ok",
                        "latency_ms", "speed_kbps", "last_check", "source"]
                lines = [",".join(cols)]
                for p in nodes:
                    lines.append(",".join(str(p.get(col, "")) for col in cols))
                body = "\n".join(lines) + "\n"
                name, ctype = "relay-nodes.csv", "text/csv; charset=utf-8"
            else:
                body = "\n".join(f"{p['ip']}:{p['port']} {p.get('protocol', '')}" for p in nodes)
                name, ctype = "relay-nodes.txt", "text/plain; charset=utf-8"
            return Response(body.encode("utf-8"), 200, ctype,
                            [("Content-Disposition", f'attachment; filename="{name}"')])

        params = _params(c)
        built = subs.build(params)
        ext = {"clash": "yaml", "hiddify": "json", "surge": "conf",
               "surfboard": "conf", "quantumultx": "conf",
               "shadowrocket": "txt", "v2ray": "txt", "links": "txt"}.get(params["target"], "txt")
        name = f"relay-{params['target']}.{ext}"
        return Response(built["content"].encode("utf-8"), 200, built["content_type"],
                        [("Content-Disposition", f'attachment; filename="{name}"')])

    def sub(c):
        """订阅本体：让二维码里的地址在"控制台独立启动"时也能取到内容。"""
        params = _params(c)
        if params["target"] not in core_sub.TARGETS:
            return json_res({"error": "unknown_target"}, 400)
        built = subs.build(params)
        return Response(built["content"].encode("utf-8"), 200,
                        built["content_type"],
                        [("Cache-Control", "no-store")])

    ctx.effect(lambda: router.add("GET", "/sub", sub), lambda off: off())
    ctx.effect(lambda: router.add("GET", "/api/sub/formats", formats), lambda off: off())
    ctx.effect(lambda: router.add("POST", "/api/sub/preview", preview), lambda off: off())
    ctx.effect(lambda: router.add("GET", "/api/sub/preview", preview), lambda off: off())
    ctx.effect(lambda: router.add("GET", "/api/export", export), lambda off: off())


PLUGIN = {
    "id": "subscription",
    "name": "订阅导出",
    "version": "1.1.0",
    "description": "Clash / Surge / Surfboard / QuantumultX / Shadowrocket / v2rayN / Hiddify / 纯链接",
    "inject": ["router", "pool", "app"],
    "provides": ["subs"],
    "apply": apply,
}
