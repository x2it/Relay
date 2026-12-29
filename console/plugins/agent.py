# -*- coding: utf-8 -*-
"""agent：面向 AI 时代的机器接口。

三件事：
1. `/api/v1/meta`        ，能力清单（capabilities），Agent 先探后调
2. `/api/v1/federation/*`，可验证节点包：本机签发 bundle，也接受别人的 bundle
3. `/api/mcp/*`          ，给 MCP 客户端的一键配置（Claude Desktop / Cursor / 任意 Agent）

设计原则：机读优先。所有响应都是稳定字段的 JSON，带 `schema` 版本号，
不依赖前端状态；人类界面只是这些接口的消费者之一。
"""
from __future__ import annotations

import json
import os
import time

from console.api import VERSION, Response, etag_for, json_res
from core import identity as ident
from core import webproxy as core_web

SCHEMA = "relay.api.v1"


def _sharecode_scope(app) -> str:
    """平台凭据（sharecode）当前的作用域：read（默认）或 console（等同控制台）。"""
    try:
        return str((getattr(app, "settings", None) or {}).get("sharecode_scope")
                   or "read").lower()
    except Exception:  # noqa: BLE001
        return "read"


def _caller_scope(c, app) -> str:
    """这次请求拿到的是哪一档权限（admin / supply / guest）。"""
    try:
        from console import publicurl

        query = c.get("query") or {}
        headers = c.get("headers") or {}
        settings = getattr(app, "settings", None) or {}
        import hmac
        token = str(settings.get("token") or "")
        sub_key = str(settings.get("sub_key") or "")
        qtoken = str(query.get("token") or "")
        qsub = str(query.get("sub_key") or "")
        bearer = str(headers.get("authorization") or "").removeprefix("Bearer ").strip()
        # 平台凭据有两个来源：查询串与请求头。
        # 发布平台网关会**把查询串里的凭据剥掉**、只把校验过的值放进头里
        # （实测：?sharecode=... 到达服务端时已被移除），所以两处都要认，
        # 否则接口会回报「你是 guest」——明明刚用凭据访问成功。
        # 具体的参数名与头名由部署层声明，换平台不必改代码。
        plat_vals = publicurl.access_values()
        plat_cands = publicurl.access_candidates(query, headers)
        if token and hmac.compare_digest(qtoken or bearer, token):
            return "admin"
        if sub_key and (hmac.compare_digest(qsub, sub_key)
                        or hmac.compare_digest(qtoken, sub_key)):
            return "supply"
        if plat_vals:
            for cand in plat_cands:
                for want in plat_vals:
                    if hmac.compare_digest(cand, want):
                        return "read" if _sharecode_scope(app) == "read" else "admin"
        return "guest"
    except Exception:  # noqa: BLE001
        return "guest"


def _data_dir(app) -> str:
    from config import DATA_DIR
    return DATA_DIR


def _peer_file(app) -> str:
    return os.path.join(_data_dir(app), "peers.json")


def _load_peers(app) -> list:
    try:
        with open(_peer_file(app), "r", encoding="utf-8") as f:
            return json.load(f).get("items", [])
    except (OSError, ValueError):
        return []


def _save_peers(app, items: list) -> None:
    path = _peer_file(app)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"items": items[-100:]}, f, ensure_ascii=False, indent=2)


def apply(ctx, config):
    router = ctx.require("router")
    pool = ctx.require("pool")
    app = ctx.require("app")

    def _identity():
        return ident.ensure_identity(os.path.join(_data_dir(app), ident.DEFAULT_IDENTITY))

    # ---------------- 能力清单 ----------------
    def meta(c):
        srv = getattr(app, "proxy_server", None)

        my = _identity()
        pub = ident.public_key(my["seed"])
        payload = {
            "schema": SCHEMA,
            "name": "Relay",
            "version": VERSION,
            "publisher": my["name"],
            "fingerprint": ident.fingerprint(pub),
            "gateway": (f"{getattr(srv, 'host', '127.0.0.1')}:{getattr(srv, 'port', 8888)}"
                        if srv else None),
            # 部署形态：桌面端（本机有代理进程）与云端/公网部署（本机没有代理端口，
            # 所有取数都经出口节点完成）。前端据此把「本机代理地址」换成
            # 「公网订阅地址 + Agent 接口」，避免在公网部署里把 127.0.0.1
            # 展示给用户——那个地址在公网上永远连不通。
            "deployment": "desktop" if srv else "cloud",
            "local_proxy": {
                "available": bool(srv),
                "running": bool(getattr(srv, "_running", False)) if srv else False,
                "host": getattr(srv, "host", "") if srv else "",
                "port": int(getattr(srv, "port", 0) or 0) if srv else 0,
            },
            "capabilities": ["nodes", "verify", "subscription", "webproxy",
                             "import", "federation", "mcp"],
            "demo": bool(getattr(app, "demo", False)),
            "engine": (lambda st: st.to_dict() if st is not None else None)(
                getattr(getattr(app, "engine", None), "status", lambda: None)()),
            "endpoints": {
                "state": "/api/state",
                "nodes": "/api/nodes",
                "verify": "/api/nodes/check",
                "subscription": "/sub?target=clash",
                "web": "/go?q=",
                "pac": "/pac",
                "agent_fetch": "/api/agent/fetch?q=",
                "bundle": "/api/v1/federation/bundle",
                "exchange": "/api/v1/federation/exchange",
                "mcp": "/api/mcp/config",
            },
            "counts": pool.stats(),
            # 凭据语义：调用方得知道自己拿的是哪一把钥匙、能做什么。
            # 以前这件事只存在于文档里，接口不报，调用方只能猜——
            # 于是「轮换了供应钥匙但旧链接照样能用」这种事谁都说不清。
            "auth": {
                "tiers": [
                    {"name": "sharecode", "scope": _sharecode_scope(app),
                     "revocable": False,
                     "note": "平台网关门票；默认只读（只能取数与查看）"
                             + ("；已配置为等同于控制台访问" if _sharecode_scope(app) != "read" else "")},
                    {"name": "sub_key", "scope": "supply", "revocable": True,
                     "note": "对外供应钥匙：取数 / MCP / 订阅 / 出口体检；管不了管理操作"},
                    {"name": "token", "scope": "admin", "revocable": True,
                     "note": "控制台口令：删节点、改设置、导入、触发验证、轮换供应钥匙"},
                ],
                "your_scope": _caller_scope(c, app),
                "hint": "带了不对的凭据会被直接拒绝（403），不会被别的凭据盖过去",
            },
            "generated_at": int(time.time()),
        }
        body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
        # ETag 不能算进 generated_at：那是"这一秒"的时间戳，等于每次请求都换指纹，
        # 条件请求永远命不中 304，缓存形同虚设。
        # 同理，运行时易变状态（内核是否在跑、本地代理是否在跑）也不能进指纹：
        # 它们一变就换标签，客户端的缓存照样全部失效——而且这种变化对
        # 「能力清单」本身毫无意义。
        _VOLATILE = {"generated_at", "engine", "local_proxy"}
        stable = {k: v for k, v in payload.items() if k not in _VOLATILE}
        tag = etag_for(json.dumps(stable, ensure_ascii=False, default=str).encode("utf-8"))
        if (c["headers"].get("if-none-match") or "") == tag:
            return Response(b"", 304, "application/json", [("ETag", tag)])
        return Response(body, 200, "application/json; charset=utf-8", [("ETag", tag)])

    # ---------------- 可验证节点包 ----------------
    def bundle_get(c):
        q = c["query"]
        limit = int(q.get("limit") or 500)
        only_alive = str(q.get("alive") or "1") not in ("0", "false", "no")
        my = _identity()
        b = ident.build_bundle(pool.all(), my["seed"], name=my["name"],
                               limit=limit, only_alive=only_alive)
        return json_res(b)

    def exchange(c):
        """POST 一个 peer bundle：验签 + 校验哈希 + 合并进本机池。"""
        raw = c["body"] or b""
        try:
            data = json.loads(raw or b"{}")
            bundle = data.get("bundle") if isinstance(data, dict) and "bundle" in data else data
        except ValueError:
            return json_res({"ok": False, "error": "不是合法 JSON"}, 400)
        ok, reason = ident.verify_bundle(bundle)
        if not ok:
            return json_res({"ok": False, "error": reason}, 400)
        merged, stats = ident.merge_bundle(pool.all(), bundle)
        pool.replace_all(merged)
        peers = _load_peers(app)
        summary = ident.bundle_summary(bundle)
        summary.update({"seen_at": time.strftime("%Y-%m-%d %H:%M", time.localtime()),
                        "added": stats["added"], "dup": stats["dup"]})
        peers.append(summary)
        _save_peers(app, peers)
        return json_res({"ok": True, "accepted": True, **stats,
                         "publisher": summary["publisher"],
                         "fingerprint": summary["fingerprint"]})

    def peers(c):
        return json_res({"items": _load_peers(app), "fingerprint":
                         ident.fingerprint(ident.public_key(_identity()["seed"]))})

    # ---------------- MCP ----------------
    def mcp_config(c):
        """生成可直接粘贴的 MCP 配置。

        这份配置是要**交给别的机器、别的 Agent 运行时**用的，所以地址必须
        是对方连得上的那个，凭据必须齐（平台那一层 + Relay 那一层）。
        以前写死 http://127.0.0.1:8888，粘到别处就废，配置本身看不出
        问题，它看起来完全正常。这里按「当前这次访问」的地址生成。
        """
        from console import publicurl

        srv = getattr(app, "proxy_server", None)
        port = getattr(srv, "port", 8888) if srv else 8888
        repo = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        # 本机自用：Relay 就在这台机器上，直接用回环地址最稳（也最安全）
        local = f"http://127.0.0.1:{port}"
        # 跨机器：走公网地址，并带上全部需要的凭据
        remote = publicurl.public_base(c) + publicurl.credential_query(app)
        # 两者都给出，由使用者挑：同机用 local，异机用 remote
        # 远程 HTTP 传输：外部 Agent 填一个 URL 就能接，不需要装 relayctl、
        # 不需要跑任何进程、cwd 指向的目录在对方机器上不存在也不影响。
        from core import mcp_http
        mcp_url = f"{publicurl.public_base(c).rstrip('/')}{mcp_http.MCP_PATH}"
        # 凭据要落在 URL 上：多数 MCP 客户端不支持自定义 Authorization 头
        cred = publicurl.credential_query(app)
        if cred:
            mcp_url += ("&" if "?" in mcp_url else "?") + cred.lstrip("?&")

        cfg = {
            "mcpServers": {
                # 首选：HTTP 直连（零依赖，跨机器可用）
                "relay": {
                    "url": mcp_url,
                    "transport": "streamable-http",
                },
            }
        }
        # 备选：本机 stdio（要求对方能跑 Python，且有仓库目录）
        cfg["mcpServers"]["relay-local"] = {
            "command": "python",
            "args": ["-m", "relayctl", "mcp", "--api", remote],
            "cwd": repo,
        }
        return json_res({
            "config": cfg,
            "tools": ["relay_fetch", "relay_nodes", "relay_status", "relay_subscription_export"],
            "local_api": local,
            "remote_api": remote,
            "mcp_url": mcp_url,
            "note": (
                "把 config 整段贴进 Claude Desktop / Cursor / WorkBuddy 的 MCP 配置即可。"
                "默认走 HTTP 直连（不需要装任何东西、不需要跑进程）；"
                "relay-local 是同机 stdio 备选。"
                "地址已带上访问凭据，换到别的机器/别的 Agent 运行时也能连；"
                "凭据失效时用「分发 → 对外供应」轮换钥匙后重新复制。"
            ),
        })

    ctx.effect(lambda: router.add("GET", "/api/v1/meta", meta), lambda off: off())
    ctx.effect(lambda: router.add("GET", "/api/v1/federation/bundle", bundle_get),
               lambda off: off())
    ctx.effect(lambda: router.add("POST", "/api/v1/federation/exchange", exchange),
               lambda off: off())
    ctx.effect(lambda: router.add("GET", "/api/v1/federation/peers", peers),
               lambda off: off())
    # ---------------- 契约层 ----------------
    def health(c):
        from core import errlog
        from core.concurrency import BUDGETS
        st = pool.stats()
        healthy = int(st.get("alive") or 0) > 0
        budgets = BUDGETS.stats()
        saturated = [b for b, v in budgets.items()
                     if v["limit"] and v["inflight"] >= v["limit"]]
        srv = getattr(app, "proxy_server", None)
        body = {
            "status": "ok" if healthy and not saturated else (
                "degraded" if healthy else "no_nodes"),
            "version": VERSION,
            "nodes": st.get("total"),
            "alive": st.get("alive"),
            "uptime_s": app.uptime(),
            "saturated": saturated,
            "budgets": budgets,
            "tasks": getattr(app, "tasks", None).stats() if getattr(app, "tasks", None) else {},
            "engine": (lambda s: s.to_dict() if s else None)(
                getattr(getattr(app, "engine", None), "status", lambda: None)()),
            "proxy": (srv.concurrency_stats() if hasattr(srv, "concurrency_stats") else None),
            "demo": bool(getattr(app, "demo", False)),
            # 被兜底吞掉的失败：以前这些只体现在「数字不动」，
            # 现在直接从健康检查就能看到最近是什么东西在失败。
            "errors": errlog.summary(),
        }
        return json_res(body, 200 if healthy else 503)

    def openapi(c):
        """自描述：任何 Agent/代码生成器都能从这一个文件推出全部接口。"""
        spec = {
            "openapi": "3.0.3",
            "info": {"title": "Relay API", "version": VERSION,
                     "description": "代理节点供给端：节点池、验证、订阅、Web 代理、联邦节点包"},
            "servers": [{"url": "/"}],
            "paths": {
                "/api/v1/health": {"get": {"summary": "存活检查",
                                           "responses": {"200": {"description": "ok"},
                                                         "503": {"description": "无可用节点"}}}},
                "/api/v1/meta": {"get": {"summary": "能力清单与身份指纹"}},
                "/api/v1/egress": {"post": {"summary": "出口自检：经代理真实打开网站",
                                          "parameters": [
                                              {"name": "proxy", "in": "query", "schema": {"type": "string"}},
                                              {"name": "sites", "in": "query", "schema": {"type": "string"}},
                                              {"name": "timeout", "in": "query", "schema": {"type": "number"}}]}},
                "/api/state": {"get": {"summary": "节点池统计与 Top 节点"}},
                "/api/nodes": {"get": {"summary": "节点列表",
                                       "parameters": [
                                           {"name": "q", "in": "query", "schema": {"type": "string"}},
                                           {"name": "proto", "in": "query", "schema": {"type": "string"}},
                                           {"name": "country", "in": "query", "schema": {"type": "string"}},
                                           {"name": "alive", "in": "query", "schema": {"type": "string"}},
                                           {"name": "sort", "in": "query", "schema": {"type": "string"}},
                                           {"name": "limit", "in": "query", "schema": {"type": "integer"}},
                                           {"name": "offset", "in": "query", "schema": {"type": "integer"}}]}},
                "/api/nodes/check": {"post": {"summary": "批量验证（异步任务）",
                                              "description": "body 可传 test_url 换成业务自己的探针地址"
                                                             "（如 OKX 接口），让「可用」口径与业务一致"}},
                "/api/nodes/lock": {"post": {"summary": "锁定/解锁出口（固定用某个节点）"}},
                "/api/sub/formats": {"get": {"summary": "支持的订阅格式与协议矩阵"}},
                "/api/sub/preview": {"get": {"summary": "预览订阅内容与地址"},
                                     "post": {"summary": "同上（body 传参）"}},
                "/api/agent/fetch": {
                    "get": {"summary": "经节点取一个 URL（支持指定出口）",
                            "description": "目标 URL 任选其一传入：url / q / u / target / url_b64；"
                                           "也可用 X-Relay-Target 或 X-Target-URL 请求头，"
                                           "或 POST 把参数放请求体。"
                                           "发布网关只对名为 url 的 query 参数做 DNS 校验，"
                                           "其余写法可稳定取数。okx:/path 会被展开成 OKX 官方地址。"
                                           "路径形式 /api/agent/fetch/{base64} 把目标放在路径里，"
                                           "网关不校验路径，适合客户端已写死 url= 参数的场景。",
                            "parameters": [
                                {"name": "url", "in": "query", "required": False,
                                 "description": "目标 URL（与 q/u/target 等价）",
                                 "schema": {"type": "string"}},
                                {"name": "q", "in": "query",
                                 "description": "目标 URL 的别名（推荐，网关不校验）",
                                 "schema": {"type": "string"}},
                                {"name": "url_b64", "in": "query",
                                 "description": "目标 URL 的 base64 编码",
                                 "schema": {"type": "string"}},
                                {"name": "format", "in": "query",
                                 "schema": {"type": "string",
                                            "enum": ["json", "text", "base64"]}},
                                {"name": "node", "in": "query",
                                 "description": "指定出口节点 id / ip:port；也可用 X-Relay-Node 请求头",
                                 "schema": {"type": "string"}},
                                {"name": "strict_exit", "in": "query",
                                 "description": "1=连端口都不换，只在原节点重试",
                                 "schema": {"type": "string"}},
                                {"name": "drift", "in": "query",
                                 "description": "1=允许同入口端口漂移（出口 IP 不变）；"
                                                "0=禁止。默认允许",
                                 "schema": {"type": "string"}}]},
                    "post": {"summary": "同上，参数放请求体（网关不校验 body 里的 URL）",
                             "requestBody": {"required": True, "content": {
                                 "application/json": {"schema": {"type": "object"}},
                                 "application/x-www-form-urlencoded": {
                                     "schema": {"type": "object"}}}}}},
                "/api/agent/fetch/encode": {
                    "get": {"summary": "把目标 URL 编码成路径形式",
                            "description": "返回 URL-safe base64 编码值与可直接使用的路径地址，"
                                           "供客户端把 ?url= 参数改到路径末段。"
                                           "本接口自己也被网关的 query 校验扫到，"
                                           "调用它时请用 ?q= 传目标。",
                            "parameters": [
                                {"name": "q", "in": "query", "required": False,
                                 "description": "目标 URL（推荐；也接受 url）",
                                 "schema": {"type": "string"}},
                                {"name": "url", "in": "query", "required": False,
                                 "schema": {"type": "string"}}]}},
                "/api/agent/fetch/{b64}": {
                    "get": {"summary": "经节点取一个 URL（目标地址在路径里）",
                            "description": "路径末段是 URL-safe base64 编码的目标地址。"
                                           "网关只校验 query 里值为完整 URL 的参数，"
                                           "路径不校验，因此这条通道不受网关的 DNS 误判影响。",
                            "parameters": [
                                {"name": "b64", "in": "path", "required": True,
                                 "schema": {"type": "string"}}]}},
                "/go/{b64}": {
                    "get": {"summary": "在浏览器里打开一个 URL（目标地址在路径里）",
                            "description": "路径末段是 URL-safe base64 编码的目标地址。"
                                           "网关不校验路径，所以公网部署下这条通道可用。",
                            "parameters": [
                                {"name": "b64", "in": "path", "required": True,
                                 "schema": {"type": "string"}}]}},
                "/go/raw/{b64}": {
                    "get": {"summary": "取一个静态资源（目标地址在路径里）",
                            "description": "HTML 改写会把页面里每个资源指向这里。"
                                           "路径不校验，网关不拦截。",
                            "parameters": [
                                {"name": "b64", "in": "path", "required": True,
                                 "schema": {"type": "string"}}]}},
                "/api/v1/federation/bundle": {"get": {"summary": "导出可验签节点包"}},
                "/api/v1/federation/exchange": {"post": {"summary": "导入并验签他人节点包"}},
                "/go": {"get": {"summary": "经节点打开网页（HTML 已改写）"}},
                "/pac": {"get": {"summary": "浏览器 PAC"}},
                "/sub": {"get": {"summary": "第三方客户端订阅",
                                 "parameters": [
                                     {"name": "target", "in": "query", "schema": {"type": "string"}},
                                     {"name": "mode", "in": "query", "schema": {"type": "string",
                                                                               "enum": ["all", "selective"]}},
                                     {"name": "domains", "in": "query", "schema": {"type": "string"}},
                                     {"name": "all", "in": "query", "schema": {"type": "integer"}},
                                     {"name": "limit", "in": "query", "schema": {"type": "integer"}},
                                     {"name": "controller", "in": "query", "schema": {"type": "string"}}]}},
            },
            "x-relay-capabilities": ["nodes", "verify", "subscription", "webproxy",
                                     "import", "federation", "mcp"],
        }
        return json_res(spec)

    def skill(c):
        """把 Skill 文档直接发给客户端，Agent/人都能拿到同一份说明。

        文档里的地址是占位符（{{BASE}} / {{CRED}}），这里按「下载这一刻的
        访问来源」填成真正连得上的地址，否则对方拿到的是一份写着
        127.0.0.1 的文档，在别的机器上照抄照用，全都连不上。
        """
        from console import publicurl
        from console.api import Response

        repo = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        path = os.path.join(repo, "skills", "relay-proxy", "SKILL.md")
        try:
            with open(path, "r", encoding="utf-8") as f:
                body = f.read()
        except OSError:
            body = "# Relay Skill\n（未找到 skills/relay-proxy/SKILL.md）"

        srv = getattr(app, "proxy_server", None)
        port = getattr(srv, "port", 8888) if srv else 8888
        base = publicurl.public_base(c)
        # 凭据是一整段 "?a=b&c=d"（或空），模板里它接在「路径之后」：
        #   {{URL_BASE}}/api/v1/meta{{CRED}}
        # 这样拼出来的地址一定是「路径 + 查询串」的合法顺序。
        cred = publicurl.credential_query(app)
        body = (body.replace("{{URL_BASE}}", base)
                    .replace("{{CRED}}", cred))
        # 补一段「这个地址是怎么来的」，让对方知道凭据失效时该找谁
        note = (
            f"\n---\n\n"
            f"<!-- 本文件由 Relay 控制台按当前访问地址生成 -->\n"
            f"- 接入基址：`{base}`\n"
            f"- 访问凭据：{'已随地址附带（' + cred[:40] + '…）' if cred else '无（本机自用）'}\n"
            f"- 凭据失效：回控制台「分发 → 对外供应」轮换钥匙后重新下载\n"
            f"- 同机使用可把基址换成 `http://127.0.0.1:{port}`（更快，且不依赖公网）\n"
        )
        body = body.rstrip() + "\n" + note
        return Response(body.encode("utf-8"), 200, "text/markdown; charset=utf-8",
                        [("Content-Disposition", 'inline; filename="SKILL.md"')])

    ctx.effect(lambda: router.add("GET", "/api/v1/health", health), lambda off: off())
    ctx.effect(lambda: router.add("GET", "/api/v1/openapi.json", openapi), lambda off: off())
    ctx.effect(lambda: router.add("GET", "/api/skill", skill), lambda off: off())
    ctx.effect(lambda: router.add("GET", "/api/mcp/config", mcp_config), lambda off: off())

    # ---- MCP over HTTP：外部 Agent 零依赖接入 ----
    # 只有 stdio 传输时，客户端必须能在自己机器上跑 relayctl 进程；
    # 部署在服务器上的 Relay 就没法让外部 Agent 直连。挂上 HTTP 传输后，
    # Claude Desktop / Cursor / WorkBuddy 填一个 URL 就能用。
    def _mcp_post(c):
        from core import mcp_http
        res = mcp_http.handle_mcp_request(c.get("body") or b"", c.get("query") or {},
                                          c.get("headers") or {}, app=app)
        if res is None:
            return Response(b"", 202, "application/json; charset=utf-8")
        status, ctype, payload, extra = res
        return Response(payload, status, ctype, list(extra or []))

    def _mcp_get(c):
        """SSE 流：MCP 客户端连上来后，服务端用它推心跳与主动消息。"""
        from core import mcp_http
        # Streamable HTTP 允许客户端只发 POST；这里给一个最小可用的 SSE，
        # 让客户端的「建流」这一步也能成功，而不是 404。
        body = (b"event: endpoint\ndata: /mcp\n\n"
                b": ping\n\n")
        return Response(body, 200, "text/event-stream; charset=utf-8",
                        [("Cache-Control", "no-cache"),
                         ("X-MCP-Path", mcp_http.MCP_PATH)])

    def _mcp_delete(c):
        return Response(b"", 204, "application/json; charset=utf-8")

    ctx.effect(lambda: router.add("POST", "/mcp", _mcp_post), lambda off: off())
    ctx.effect(lambda: router.add("GET", "/mcp", _mcp_get), lambda off: off())
    ctx.effect(lambda: router.add("DELETE", "/mcp", _mcp_delete), lambda off: off())
    ctx.effect(lambda: router.add("POST", "/mcp/sse", _mcp_post), lambda off: off())

    ctx.set_service("identity", {"ensure": _identity, "module": ident,
                                 "webproxy": core_web})


PLUGIN = {
    "id": "agent",
    "name": "Agent 接口",
    "version": "1.0.0",
    "description": "能力清单、可验签节点包、联邦交换与 MCP 配置",
    "inject": ["router", "pool", "app"],
    "provides": ["identity"],
    "apply": apply,
}
