# -*- coding: utf-8 -*-
"""capabilities：把引擎能力摊平成「注册表」，四个界面自动生成。

新增功能只要在 REGISTRY 里 add 一个 Capability（见 core/capabilities.py），
HTTP / CLI / MCP / 控制台扩展页同时生效，不需要改任何前端代码。

路由：
  GET  /api/v1/capabilities      能力清单（含 JSON Schema 与 UI 块）
  GET  /api/v1/call/:id          只读能力也能用 GET 调（便于 curl/浏览器）
  POST /api/v1/call/:id          统一调用入口
  GET  /api/v1/ui/manifest       控制台扩展页的渲染清单
  GET  /api/v1/events            SSE 事件流（任务进度 / 状态心跳）
"""
from __future__ import annotations

import json
import time

from console.api import (StreamResponse, error_res, json_res,
                         node_id, node_score)
from core import capabilities as caps
from core import importer as core_importer
from core import identity as ident
from core import sorting
from core import state as runtime_state
from core import store
from core import webproxy as core_web

# 动态取注册表：注册表是进程级的，测试里会换成全新的实例，别名会指向旧对象
def _registry():
    return caps.REGISTRY


def _rows(pool, limit=20, protocol="", country="", alive="", sort="score"):
    """筛选 + 排序。排序键与规则来自 core.sorting（桌面端 / 安卓同一套）。"""
    items = [p for p in pool.all()
             if (not protocol or p.get("protocol") == protocol)
             and (not country or (p.get("country") or "").upper() == country.upper())
             and (alive != "1" or p.get("alive"))]
    return sorting.sort_nodes(items, sort)[:limit]


def _bar(pairs, total=None):
    total = total or max([v for _, v in pairs] or [1])
    return [{"label": k, "value": v, "pct": round(v / total * 100)} for k, v in pairs]


def apply(ctx, config):
    router = ctx.require("router")
    pool = ctx.require("pool")
    app = ctx.require("app")
    tasks = ctx.require("tasks")

    def web():
        return ctx.require("web")

    def subs():
        return ctx.require("subs")

    def _identity():
        import os
        from config import DATA_DIR
        return ident.ensure_identity(os.path.join(DATA_DIR, ident.DEFAULT_IDENTITY))

    # ---------------------------------------------------------------- 注册
    mine = []

    def _add(cap):
        mine.append(_registry().add(cap).id)
        return cap

    def cap_status(args, _ctx):
        s = pool.stats()
        return {"counts": s, "uptime_s": app.uptime()}

    def cap_nodes(args, _ctx):
        rows = _rows(pool, int(args.get("limit") or 20),
                     args.get("protocol") or "", args.get("country") or "",
                     args.get("alive") or "", args.get("sort") or "score")
        return {"total": len(rows), "items": [
            {"id": node_id(p), "address": f"{p.get('ip')}:{p.get('port')}",
             "protocol": p.get("protocol"), "country": p.get("country") or "",
             "latency_ms": int(p.get("latency_ms") or 0),
             "score": node_score(p), "alive": bool(p.get("alive"))}
            for p in rows]}

    def cap_lock(args, _ctx):
        nid = args.get("id") or ""
        node = pool.find(nid) if nid else None
        if nid and not node:
            raise caps.CapabilityError("not_found", f"没有节点 {nid}", 404)
        if node is not None and not store.usable(node):
            # 锁定 = 让浏览器走它。TCP 通/延迟低不等于能开网站：
            # 这类节点隧道建不起来，锁定后浏览器必然 ERR_SSL_PROTOCOL_ERROR。
            raise caps.CapabilityError(
                "node_not_usable",
                "该节点没通过 HTTPS 隧道验证，锁定后浏览器打不开网站；请先「一键复用」或选一个可用节点",
                409)
        srv = getattr(app, "proxy_server", None)
        from core import selection
        if node is None:
            selection.unlock(srv)
            pool.lock(None)
            return {"locked": pool.locked()}
        # 与桌面右键同一套语义：真测隧道 → 锁 → 切内核 → 本地端口自检，失败即回滚
        ok, detail = selection.lock_to(srv, node)
        if not ok:
            raise caps.CapabilityError("node_not_locked", detail, 409)
        pool.lock(nid)
        return {"locked": pool.locked(), "detail": detail}

    def cap_selection(args, _ctx):
        return runtime_state.summary(pool.all())

    def cap_selection_set(args, _ctx):
        mode = (args.get("mode") or "").strip()
        if mode not in runtime_state.MODES:
            raise caps.CapabilityError("bad_request", f"mode 必须是 {runtime_state.MODES}")
        node = None
        if mode == "locked":
            node = pool.find(args.get("id") or "")
            if node is None:
                raise caps.CapabilityError("not_found", "locked 需要有效的节点 id", 404)
        srv = getattr(app, "proxy_server", None)
        from core import selection
        if mode == "locked" and node is not None:
            # 选路也要落到真实出口：只改指针的话界面说 A、流量还走 B
            ok, detail = selection.lock_to(srv, node)
            if not ok:
                raise caps.CapabilityError("node_not_locked", detail, 409)
        elif mode == "fastest":
            fastest = runtime_state.resolve_fastest(pool.all())
            if fastest:
                selection.lock_to(srv, fastest, verify=False)
            else:
                selection.unlock(srv)
        else:
            selection.unlock(srv)
        sel = runtime_state.set_selection(mode, runtime_state.node_key(node) if node else "")
        return {"selection": sel, "summary": runtime_state.summary(pool.all())}

    def cap_fetch(args, _ctx):
        r = web().fetch_text(args["url"])
        return r

    def cap_subscription(args, _ctx):
        target = args.get("target") or "clash"
        params = {"target": target}
        if args.get("top"):
            params["top"] = int(args["top"])
        built = subs().build(params)
        # 订阅地址必须让「拿到链接的人」能打开，所以按访问者此刻用的主机生成，
        # 而不是服务端自己的回环地址。ctx 缺 headers 时退回订阅路由那套默认。
        req_host = str((_ctx or {}).get("host") or "")
        return {"target": target, "url": subs().url(params, req_host),
                "bytes": len(built["content"]), "lines": built["nodes"]}

    def cap_import(args, _ctx):
        res = core_importer.parse(args["text"], source="capability")
        out = {"format": res.format, "count": res.count, "skipped": res.skipped}
        if args.get("apply"):
            added, dup = pool.add(res.proxies)
            out.update({"applied": True, "added": added, "dup": dup})
        return out

    def cap_bundle(args, _ctx):
        my = _identity()
        b = ident.build_bundle(pool.all(), my["seed"], name=my["name"],
                               limit=int(args.get("limit") or 100),
                               only_alive=bool(args.get("alive", True)))
        return {"schema": ident.SCHEMA, "count": b["count"], "hash": b["hash"],
                "publisher": b["publisher"],
                "fingerprint": ident.fingerprint(bytes.fromhex(b["pubkey"])),
                "bundle": b}

    def cap_pac(args, _ctx):
        """PAC 脚本：浏览器自动代理配置。

        代理地址要按「拿到这份 PAC 的那台机器」来定：写死 127.0.0.1 只在
        运行 Relay 的本机有效，别的机器（同事的电脑、另一台服务器）拿到
        就连不上——PAC 里写着 127.0.0.1，浏览器会往自己的回环地址发请求，
        那里什么都没有。

        端口只有一个来源：**本地代理的实际监听端口**（srv.port）。
        不能拿设置里的 port/local_port 顶替——那两个是控制台的 HTTP 端口，
        与代理端口无关。端口错了的表现极隐蔽：浏览器显示「已配置代理」，
        但所有请求都发到一个没有代理在监听的端口，于是「配了却完全走不出去」。
        """
        srv = getattr(app, "proxy_server", None)
        host = getattr(srv, "host", "127.0.0.1") if srv else "127.0.0.1"
        # 代理的真实监听端口（本地代理跑在 8888，控制台在 8765，别混）
        port = int(getattr(srv, "port", 0) or 0) if srv else 0
        if not port:
            port = int((app.settings or {}).get("proxy_port")
                       or (app.settings or {}).get("local_proxy_port") or 8888)
        if host in ("0.0.0.0", "::"):
            host = "127.0.0.1"

        # 访问者在别的机器上：用他此刻用的主机（他显然连得上），端口不变
        req_host = str((_ctx or {}).get("host") or "")
        if req_host and not req_host.startswith("127.") and req_host != "localhost":
            host = req_host.split("://")[-1].split("/")[0]
            if host.count(":") == 1:
                host = host.rsplit(":", 1)[0]

        return {"pac": core_web.pac_script(host, port), "host": host, "port": port}

    def cap_countries(args, _ctx):
        stat = {}
        for p in pool.all():
            k = (p.get("country") or "未知").upper()
            stat[k] = stat.get(k, 0) + 1
        pairs = sorted(stat.items(), key=lambda kv: -kv[1])[:8]
        return {"total": sum(stat.values()), "items": _bar(pairs)}

    def cap_protocols(args, _ctx):
        stat = {}
        for p in pool.all():
            k = (p.get("protocol") or "?").lower()
            stat[k] = stat.get(k, 0) + 1
        pairs = sorted(stat.items(), key=lambda kv: -kv[1])
        return {"total": sum(stat.values()), "items": _bar(pairs)}

    _add(caps.Capability(
        id="relay.status", title="节点池状态", desc="节点总数、可用数、可用率、平均延迟",
        kind="query", handler=cap_status,
        surfaces=("http", "cli", "mcp", "ui"),
        ui=[{"type": "stats", "source": "counts", "fields": [
            {"key": "total", "label": "节点总数"},
            {"key": "alive", "label": "可用"},
            {"key": "alive_rate", "label": "可用率", "suffix": "%"},
            {"key": "avg_latency", "label": "平均延迟", "suffix": "ms"}]}],
        tags=("core",)))

    _add(caps.Capability(
        id="relay.nodes", title="节点列表", desc="按评分排序的节点，可按协议/国家/可用性筛选",
        kind="query", handler=cap_nodes,
        schema={"type": "object", "properties": {
            "limit": {"type": "integer", "default": 20},
            "protocol": {"type": "string", "enum": ["", "ss", "vmess", "vless", "trojan",
                                                    "http", "socks5"]},
            "country": {"type": "string"},
            "alive": {"type": "string", "enum": ["", "1"]},
            "sort": {"type": "string", "enum": list(sorting.SORT_KEYS)}}},
        surfaces=("http", "cli", "mcp", "ui"),
        ui=[{"type": "table", "source": "items",
             "columns": [{"key": "address", "label": "节点"},
                         {"key": "protocol", "label": "协议"},
                         {"key": "country", "label": "国家"},
                         {"key": "latency_ms", "label": "延迟", "suffix": "ms"},
                         {"key": "score", "label": "评分"}]}],
        tags=("core",)))

    _add(caps.Capability(
        id="relay.selection", title="选路策略", desc="自动 / 延迟最低 / 锁定某节点；含测量新鲜度与持久化位置",
        kind="query", handler=cap_selection, surfaces=("http", "cli", "mcp", "ui"),
        annotations={"readOnlyHint": True, "openWorldHint": False},
        ui=[{"type": "stats", "fields": [
                {"key": "selection.mode", "label": "策略"},
                {"key": "selection.node_id", "label": "锁定节点"},
                {"key": "privacy_mode", "label": "隐私模式"},
                {"key": "pending", "label": "待测节点"}]}]))
    _add(caps.Capability(
        id="relay.selection.set", title="设置选路", desc="auto 自动 / fastest 延迟最低（按延迟锁一座） / locked 指定节点，重启后沿用",
        kind="action", handler=cap_selection_set, surfaces=("http", "cli", "mcp"),
        schema={"type": "object", "required": ["mode"], "properties": {
            "mode": {"type": "string", "enum": list(runtime_state.MODES)},
            "id": {"type": "string"}}},
        annotations={"readOnlyHint": False, "idempotentHint": True}))

    _add(caps.Capability(
        id="relay.egress.lock", title="锁定出口", desc="锁定某个节点为出口，传空 id 解锁",
        kind="action", handler=cap_lock,
        schema={"type": "object", "properties": {"id": {"type": "string"}}},
        surfaces=("http", "cli"),
        annotations={"readOnlyHint": False, "destructiveHint": False,
                     "idempotentHint": True, "openWorldHint": False},
        tags=("core",)))

    _add(caps.Capability(
        id="relay.fetch", title="经节点取网页", desc="经当前出口取回网页正文，用于受限站点与无浏览器场景",
        kind="query", handler=cap_fetch,
        schema={"type": "object", "required": ["url"],
                # default 是给「扩展」页面板用的：面板会按默认参数自动渲染一次，
                # 没有默认值就会 400，用户看到的是一张空白卡（等于假面板）。
                # 用 example.org 而不是 example.com：后者会被发布网关的
                # WAF 词法检测拦下（返回 403 拦截页），面板就变成一片红。
                # 两者同属 IANA 保留的示例域名，语义等价。
                "properties": {"url": {"type": "string", "default": "https://example.org/"},
                               "format": {"type": "string", "enum": ["json", "text"]}}},
        surfaces=("http", "cli", "mcp", "ui"),
        annotations={"readOnlyHint": True, "destructiveHint": False,
                     "idempotentHint": True, "openWorldHint": True},
        ui=[{"type": "table", "source": "sites", "columns": [
                {"key": "site", "label": "站点"},
                {"key": "status", "label": "状态码"},
                {"key": "title", "label": "标题"},
                {"key": "ms", "label": "耗时", "suffix": "ms"}]}],
        tags=("web",)))

    _add(caps.Capability(
        id="relay.subscription.export", title="导出订阅", desc="生成第三方客户端可导入的订阅",
        kind="query", handler=cap_subscription,
        schema={"type": "object", "properties": {
            "target": {"type": "string", "enum": ["clash", "surge", "surfboard",
                                                  "quantumultx", "shadowrocket",
                                                  "v2ray", "hiddify", "links"],
                       "default": "clash"},
            "top": {"type": "integer"}}},
        surfaces=("http", "cli", "mcp", "ui"),
        ui=[{"type": "stats", "fields": [
                {"key": "target", "label": "格式"},
                {"key": "lines", "label": "节点数"},
                {"key": "bytes", "label": "体积", "suffix": " B"},
                {"key": "url", "label": "订阅地址", "mono": True}]}],
        tags=("subs",)))

    _add(caps.Capability(
        id="relay.nodes.import", title="导入节点", desc="自动识别并导入任意客户端配置",
        kind="action", handler=cap_import,
        schema={"type": "object", "required": ["text"],
                "properties": {"text": {"type": "string"},
                               "apply": {"type": "boolean", "default": False}}},
        surfaces=("http", "cli"),
        annotations={"readOnlyHint": False, "destructiveHint": False,
                     "idempotentHint": False, "openWorldHint": False},
        tags=("io",)))

    _add(caps.Capability(
        id="relay.bundle", title="签名节点包", desc="导出可离线验签的节点包",
        kind="query", handler=cap_bundle,
        schema={"type": "object", "properties": {
            "limit": {"type": "integer", "default": 100},
            "alive": {"type": "boolean", "default": True}}},
        surfaces=("http", "cli", "mcp", "ui"),
        ui=[{"type": "stats", "fields": [
                {"key": "count", "label": "节点数"},
                {"key": "publisher", "label": "发布者"},
                {"key": "fingerprint", "label": "公钥指纹", "mono": True}]}],
        tags=("federation",)))

    _add(caps.Capability(
        id="relay.pac", title="PAC 脚本", desc="浏览器自动代理配置",
        kind="query", handler=cap_pac,
        surfaces=("http", "cli", "mcp", "ui"),
        ui=[{"type": "stats", "fields": [
                {"key": "host", "label": "代理地址"},
                {"key": "port", "label": "端口"}]},
            {"type": "code", "source": "pac"}],
        tags=("web",)))

    _add(caps.Capability(
        id="relay.countries", title="国家分布", desc="节点按国家聚合",
        kind="view", handler=cap_countries,
        surfaces=("http", "cli", "mcp", "ui"),
        ui=[{"type": "bars", "source": "items"}],
        tags=("insight",)))

    _add(caps.Capability(
        id="relay.protocols", title="协议分布", desc="节点按协议聚合",
        kind="view", handler=cap_protocols,
        surfaces=("http", "cli", "mcp", "ui"),
        ui=[{"type": "bars", "source": "items"}],
        tags=("insight",)))

    # 插件卸载时把注册过的能力一并摘掉（与路由同生命周期）
    def _unregister(_=None):
        for cid in mine:
            _registry().remove(cid)

    ctx.effect(lambda: None, _unregister)

    # ---------------------------------------------------------------- HTTP
    def list_caps(c):
        surface = c["query"].get("surface") or ""
        return json_res({"schema": "relay.capabilities.v1",
                         "items": [x.to_dict() for x in _registry().list(surface=surface or None)],
                         "stats": _registry().stats})

    def call_cap(c):
        cap_id = c["params"]["id"]
        if c["method"] == "GET":
            args = dict(c["query"])
        else:
            raw = c["body"] or b"{}"
            try:
                args = json.loads(raw or b"{}")
            except ValueError:
                return error_res("bad_json", "请求体不是合法 JSON")
            if not isinstance(args, dict):
                return error_res("bad_json", "请求体必须是对象")
            args.update({k: v for k, v in c["query"].items() if k not in args})
        try:
            # 把请求头带进 ctx：relay.subscription.export 要按「访问者此刻用的主机」
            # 生成可达地址，缺了它就只能退回 127.0.0.1 —— 第三方拿到的是
            # 服务端自己的回环地址，贴到自己机器上必然连不上。
            data = _registry().call(cap_id, args, {
                "app": app, "surface": "http",
                "headers": c.get("headers") or {},
                "host": (c.get("headers") or {}).get("host") or "",
            })
        except caps.CapabilityError as e:
            return error_res(e.code, e.message, status=e.status)
        return json_res({"ok": True, "capability": cap_id, "data": data})

    def ui_manifest(c):
        body = _registry().manifest("ui")
        if isinstance(body, dict):
            from config import APP_VERSION
            body.setdefault("version", APP_VERSION)
        return json_res(body)

    def events(c):
        """SSE：先给一帧现状，再按 interval 推心跳；n 控制帧数便于测试。

        长连接最容易被滥用：这里用独立配额（默认 32 条），满了立刻 429，
        不排队。生成器 finally 里归还配额，客户端断开也不会泄漏。
        """
        from core.concurrency import BUDGETS
        slot = BUDGETS("sse").try_slot(0)
        if slot is None:
            return error_res("too_many_streams", "同时打开的事件流过多，请先关闭一些页面",
                             status=429)
        try:
            n = max(1, min(120, int(c["query"].get("n") or 12)))
        except ValueError:
            n = 12
        try:
            interval = max(0.2, min(10.0, float(c["query"].get("interval") or 2.0)))
        except ValueError:
            interval = 2.0

        def gen():
            try:
                yield 'event: hello\ndata: {"schema":"relay.events.v1"}\n\n'
                for i in range(n):
                    try:
                        st = pool.stats()
                        active = tasks.active() if hasattr(tasks, "active") else 0
                        payload = {"tick": i, "counts": st, "tasks_active": active,
                                   "ts": int(time.time())}
                        yield (f"event: tick\ndata: "
                               f"{json.dumps(payload, ensure_ascii=False)}\n\n")
                    except Exception as e:      # 单帧算错不该断流
                        yield ('event: error\ndata: '
                               + json.dumps({"detail": f"{type(e).__name__}"}) + "\n\n")
                    if i < n - 1:
                        time.sleep(interval)
            finally:
                slot.release()

        return StreamResponse(gen(), headers=[("Cache-Control", "no-store")])

    ctx.effect(lambda: router.add("GET", "/api/v1/capabilities", list_caps), lambda off: off())
    ctx.effect(lambda: router.add("GET", "/api/v1/call/:id", call_cap), lambda off: off())
    ctx.effect(lambda: router.add("POST", "/api/v1/call/:id", call_cap), lambda off: off())
    ctx.effect(lambda: router.add("GET", "/api/v1/ui/manifest", ui_manifest), lambda off: off())
    ctx.effect(lambda: router.add("GET", "/api/v1/events", events), lambda off: off())

    ctx.set_service("capabilities", _registry())


PLUGIN = {
    "id": "capabilities",
    "name": "能力注册表",
    "version": "1.0.0",
    "description": "模块注册一次，HTTP、CLI、MCP 与控制台同时生效",
    "inject": ["router", "pool", "tasks", "app"],
    "provides": ["capabilities"],
    "apply": apply,
}
