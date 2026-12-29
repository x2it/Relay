# -*- coding: utf-8 -*-
"""relayctl 命令行入口（也用作 Headless 部署的启动器）。"""
from __future__ import annotations

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

DEFAULT_API = "http://127.0.0.1:8888"

_DIM, _OK, _BAD, _WARN, _BOLD, _OFF = "\033[2m", "\033[32m", "\033[31m", "\033[33m", "\033[1m", "\033[0m"


def color_on() -> bool:
    return sys.stdout.isatty() and not os.environ.get("NO_COLOR")


def c(text, code) -> str:
    return f"{code}{text}{_OFF}" if color_on() else str(text)


def _api(args):
    from relayctl.mcp import Api
    return Api(getattr(args, "api", DEFAULT_API) or DEFAULT_API)


def cmd_status(args):
    from relayctl.mcp import ApiError
    try:
        s = _api(args).get("/api/state") or {}
    except ApiError as e:
        print(f"× {e}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(s, ensure_ascii=False, indent=2))
        return 0
    d = s.get("counts") or {}
    alive = int(d.get("alive") or 0)
    mark = c("●", _OK if alive else _BAD)
    rate = c("可用率 %s%%" % d.get('alive_rate'), _DIM)
    lat = c("平均延迟 %sms" % d.get('avg_latency'), _DIM)
    https = c("HTTPS %s" % d.get('https'), _DIM)
    print("%s 节点 %s · 可用 %s  %s  %s  %s" % (mark, c(d.get('total'), _BOLD),
                                                c(alive, _BOLD), rate, lat, https))
    return 0 if alive else 1


def cmd_nodes(args):
    d = _api(args).get("/api/nodes", {"limit": args.limit, "protocol": args.protocol,
                                      "country": args.country, "alive": "1"}) or {}
    items = d.get("items") or []
    if args.json:
        print(json.dumps(items, ensure_ascii=False, indent=2))
        return 0
    if items:
        head = f"{'节点':<22}{'协议':<9}{'国家':<6}{'延迟':>8}{'评分':>7}"
        print(c(head, _DIM))
        for it in items:
            addr = f"{it.get('ip')}:{it.get('port')}"
            lat = int(it.get("latency_ms") or 0)
            lat_s = f"{lat}ms"
            lat_c = _OK if lat < 500 else (_WARN if lat < 1500 else _BAD)
            print(f"{addr:<22}{it.get('protocol',''):<9}{(it.get('country') or '-'):<6}"
                  f"{c(f'{lat_s:>8}', lat_c)}{it.get('score'):>7}")
    if not items:
        print("（没有可用节点，先在控制台抓取+验证）", file=sys.stderr)
    return 0


def cmd_fetch(args):
    payload = {"url": args.url, "format": "json"}
    # 出口控制与 HTTP 接口保持同一套语义：--node 固定出口，
    # --strict 严格锁定端口，--drift / --no-drift 显式控制同入口端口漂移。
    if getattr(args, "node", ""):
        payload["node"] = args.node
    if getattr(args, "strict", False):
        payload["strict_exit"] = "1"
    drift = getattr(args, "drift", None)
    if drift is True:
        payload["drift"] = "1"
    elif drift is False:
        payload["drift"] = "0"
    # 取数通道按「网关是否校验」逐级降级：POST 体 → ?q= → ?url=<base64> → ?url=。
    # 公网部署时只有前三种不会被网关的本地 DNS 误判拦下。
    from relayctl.mcp import _fetch_via_api
    data = _fetch_via_api(_api(args), payload)
    if args.raw:
        payload["format"] = "text"
        out = _fetch_via_api(_api(args), payload)
        print(out if isinstance(out, str) else json.dumps(out, ensure_ascii=False))
        return 0 if (isinstance(data, dict) and data.get("ok")) else 1
    if args.json or not isinstance(data, dict):
        print(json.dumps(data, ensure_ascii=False, indent=2))
    elif data.get("ok"):
        print(data.get("text", ""))
    else:
        print(f"失败：{data.get('error')}", file=sys.stderr)
    return 0 if (isinstance(data, dict) and data.get("ok")) else 1


def cmd_sub(args):
    q = {"target": args.target}
    if args.top:
        q["top"] = args.top
    # 与 /sub 的参数口径一致：selective 分流、白名单、全量、条数、控制器端口
    if getattr(args, "mode", ""):
        q["mode"] = args.mode
    if getattr(args, "domains", ""):
        q["domains"] = args.domains
    if getattr(args, "all", False):
        q["all"] = 1
    if getattr(args, "limit", 0):
        q["limit"] = args.limit
    if getattr(args, "controller", ""):
        q["controller"] = args.controller
    d = _api(args).get("/api/sub/preview", q) or {}
    if args.content:
        print(d.get("content", ""))
    else:
        print(d.get("url", ""))
    return 0


def cmd_settings(args):
    api = _api(args)
    action = args.action
    if action in ("show", "list"):
        d = api.get("/api/v1/call/relay.settings") or {}
        d = d.get("data") or d          # 能力调用统一包一层 {ok, capability, data}
        if args.json:
            print(json.dumps(d, ensure_ascii=False, indent=2))
            return 0
        print(f"{'项':<16}{'当前':<18}{'默认':<18}状态")
        def _fmt(v):
            if isinstance(v, dict):
                parts = []
                if "alive" in v:
                    parts.append(f"可用{v['alive'] // 60}分")
                if "latency" in v:
                    parts.append(f"延迟{v['latency'] // 60}分")
                if "speed" in v:
                    parts.append(f"速度{v['speed'] // 3600}时")
                return "·".join(parts)
            return str(v)

        def _pad(text, width):
            """按显示宽度补齐：CJK 字符占两列，直接 str.ljust 会错位。"""
            import unicodedata
            w = sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in text)
            return text + " " * max(0, width - w)

        for row in d.get("rows") or []:
            label = {"privacy_mode": "隐私模式", "selection_mode": "选路方式",
                     "ttls": "测量有效期"}.get(row["name"], row["name"])
            print(_pad(label, 14) + _pad(_fmt(row["current"]), 30)
                  + _pad(_fmt(row["default"]), 30) + row["state"])
        print(c("说明：" + "；".join((d.get("explain") or {}).values()), _DIM))
        return 0
    if action == "reset":
        d = api.post("/api/v1/call/relay.settings.reset", {"scope": args.scope}) or {}
        d = d.get("data") or d
        if d.get("error"):
            print(f"× {d['error']}", file=sys.stderr)
            return 1
        print(f"已恢复默认（{args.scope}）：{json.dumps(d.get('current'), ensure_ascii=False)}")
        return 0
    if action == "set":
        payload = {}
        if args.privacy:
            payload["privacy_mode"] = args.privacy
        if args.selection:
            payload["selection_mode"] = args.selection
        if args.node:
            payload["node_id"] = args.node
        d = api.post("/api/v1/call/relay.settings.apply", payload) or {}
        d = d.get("data") or d
        if d.get("error"):
            print(f"× {d['error']}", file=sys.stderr)
            return 1
        print(f"已生效：{json.dumps(d.get('current'), ensure_ascii=False)}")
        return 0
    print("用法：relayctl settings [show|set|reset]", file=sys.stderr)
    return 2


def cmd_feeds(args):
    api = _api(args)
    action = args.action
    if action == "list":
        d = api.get("/api/feeds") or {}
        if args.json or not d.get("feeds"):
            print(json.dumps(d, ensure_ascii=False, indent=2))
            return 0
        print(f"共 {d.get('total')} 个订阅，{d.get('own')} 个自备，"
              f"{d.get('ok')} 个可用，合计 {d.get('nodes')} 个节点")
        for f in d["feeds"]:
            state = "停用" if not f.get("enabled", True) else (
                f.get("error") or f"{f.get('count')} 个节点")
            usage = f"  {f['usage']}" if f.get("usage") else ""
            print(f"  {f.get('name'):<18} {f.get('url'):<44} {state}{usage}")
        return 0
    if action == "add":
        if not args.url:
            print("需要订阅地址：relayctl feeds add <url> [--name 名称]", file=sys.stderr)
            return 2
        d = api.post("/api/feeds", {"url": args.url, "name": args.name or ""}) or {}
        if d.get("error"):
            print(f"失败：{d['error']}", file=sys.stderr)
            return 1
        print(f"已接入 {d.get('name')}：{d.get('count')} 个节点"
              f"{'，错误：' + d['error'] if d.get('error') else ''}")
        return 0 if not d.get("error") else 1
    if action == "refresh":
        d = api.post("/api/feeds/refresh", {"id": args.id or ""}) or {}
        print(json.dumps(d, ensure_ascii=False, indent=2))
        return 0 if not d.get("failed") else 1
    if action == "rm":
        d = api.delete("/api/feeds", {"id": args.id or ""}) or {}
        print("已移除" if d.get("removed") else f"失败：{d.get('error')}")
        return 0 if d.get("removed") else 1
    print(f"未知动作 {action}", file=sys.stderr)
    return 2


def cmd_bundle(args):
    d = _api(args).get("/api/v1/federation/bundle", {"limit": args.limit,
                                                     "alive": "1" if args.alive else "0"})
    text = json.dumps(d, ensure_ascii=False, indent=2)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text)
        print(f"已写入 {args.out}（{d.get('count')} 个节点，签名 {d.get('sig', '')[:16]}…）")
    else:
        print(text)
    return 0


def cmd_exchange(args):
    with open(args.file, "r", encoding="utf-8") as f:
        bundle = json.load(f)
    api = _api(args)
    from relayctl.mcp import ApiError
    try:
        res = api.post("/api/v1/federation/exchange", {"bundle": bundle})
    except ApiError as e:
        print(f"失败：{e}", file=sys.stderr)
        return 1
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 1


def cmd_doctor(args):
    """一条命令回答「为什么不能用了」。"""
    from relayctl.mcp import ApiError
    api = _api(args)
    checks = []

    def add(ok, name, detail=""):
        checks.append((ok, name, detail))

    try:
        h = api.get("/api/v1/health")
        add(True, "控制台可达", args.api)
        add(h.get("status") == "ok", "节点池健康",
            f"{h.get('alive')}/{h.get('nodes')} 可用")
        add(True, "服务版本", h.get("version", "?"))
    except ApiError as e:
        add(False, "控制台可达", str(e))
        for name in ("节点池健康", "订阅接口", "Web 代理", "MCP 配置"):
            add(False, name, "跳过")
        return _doctor_out(checks, args)

    for name, path, key in (("订阅接口", "/api/sub/formats", "items"),
                            ("Web 代理", "/api/webproxy/presets", "items"),
                            ("MCP 配置", "/api/mcp/config", "config"),
                            ("身份与节点包", "/api/v1/meta", "fingerprint")):
        try:
            d = api.get(path)
            v = (d or {}).get(key)
            if isinstance(v, list):
                detail = f"{len(v)} 项"
            elif isinstance(v, dict):
                detail = ", ".join(list(v)[:3])
            else:
                detail = str(v)[:40]
            add(bool(v), name, detail)
        except ApiError as e:
            add(False, name, str(e)[:60])
    return _doctor_out(checks, args)


def _doctor_out(checks, args):
    if args.json:
        print(json.dumps([{"ok": o, "check": n, "detail": d} for o, n, d in checks],
                         ensure_ascii=False, indent=2))
    else:
        for ok, name, detail in checks:
            # 终端里也只用文字：通过 / 失败，两字对齐比符号更稳（等宽字体下符号会偏）
            print(f"{c('通过', _OK) if ok else c('失败', _BAD)} {name:<12} {c(detail, _DIM)}")
    return 0 if all(o for o, _, _ in checks) else 1


def cmd_version(args):
    from console.api import VERSION
    from relayctl.mcp import ApiError
    print(f"relayctl {VERSION} · python {sys.version.split()[0]}")
    try:
        h = _api(args).get("/api/v1/health")
        print(f"服务端 {h.get('version', '?')} · {args.api}")
    except ApiError:
        print(c("服务端未运行", _DIM))
    return 0


def cmd_api(args):
    """万能透传：新接口没进 CLI 时也不至于没法用。"""
    from relayctl.mcp import ApiError
    api = _api(args)
    try:
        if args.method.upper() == "GET":
            out = api.get(args.path)
        else:
            out = api.post(args.path, json.loads(args.data or "{}"))
    except ApiError as e:
        print(f"× {e}", file=sys.stderr)
        return 2
    except ValueError as e:
        print(f"× -d 不是合法 JSON：{e}", file=sys.stderr)
        return 2
    print(out if isinstance(out, str) else json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def cmd_open(args):
    url = args.url
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    base = args.api.rstrip("/")
    # 目标地址放路径里：发布平台网关会校验 query 里值为完整 URL 的参数，
    # 境外域名在网关侧被判成私网地址，请求在到达 Relay 之前就被 400 拦掉；
    # 路径不在校验范围内。
    from core.webproxy import encode_target
    link = f"{base}/go/{encode_target(url)}"
    print(link)
    if not args.print_only:
        import webbrowser
        webbrowser.open(link)
    return 0


def cmd_cap(args):
    """能力注册表的 CLI 面：加一个能力，这里自动多一条命令。"""
    from relayctl.mcp import ApiError
    api = _api(args)
    if args.action == "list":
        try:
            d = api.get("/api/v1/capabilities") or {}
        except ApiError as e:
            print(f"× {e}", file=sys.stderr)
            return 2
        items = d.get("items") or []
        if args.json:
            print(json.dumps(items, ensure_ascii=False, indent=2))
            return 0
        print(c(f"{'能力':<22}{'类型':<7}{'说明'}", _DIM))
        for it in items:
            print(f"{it['id']:<22}{it['kind']:<7}{it['title']} — {it['desc']}")
        return 0
    payload = {}
    if args.data:
        try:
            payload = json.loads(args.data)
        except ValueError as e:
            print(f"× -d 不是合法 JSON：{e}", file=sys.stderr)
            return 2
    try:
        out = api.post(f"/api/v1/call/{args.capability}", payload)
    except ApiError as e:
        print(f"× {e}", file=sys.stderr)
        return 2
    if isinstance(out, dict) and out.get("ok"):
        print(json.dumps(out.get("data"), ensure_ascii=False, indent=2))
        return 0
    err = (out or {}).get("error") or out
    print(f"× {err}", file=sys.stderr)
    return 1


def _lock_call(args, node_id):
    from relayctl.mcp import ApiError
    api = _api(args)
    try:
        out = api.post("/api/v1/call/relay.egress.lock",
                       {"node_id": node_id, "id": node_id})
    except ApiError as e:
        print(f"× {e}", file=sys.stderr)
        return 2, None
    if out and out.get("ok") is False:
        err = (out.get("error") or {}).get("message") or out
        print(f"× {err}", file=sys.stderr)
        return 1, None
    return 0, (out or {}).get("data") or {}


def cmd_lock(args):
    """锁定出口：把出口固定在某个节点上。

    以前这一步在 CLI 里只能 `cap call relay.egress.lock -d '{"id": ...}'`，
    等于「能力有、命令没有」。动作名与桌面右键、Android 长按、网页按钮一致：
    锁定 / 解锁，不多一个字。
    """
    node_id = str(getattr(args, "node", "") or "").strip()
    if not node_id:
        print("× 需要节点：relayctl lock --node <id>（relayctl nodes --json 里取 id）",
              file=sys.stderr)
        return 2
    code, data = _lock_call(args, node_id)
    if code:
        return code
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    print(c("●", _OK) + f" 已锁定 {c(data.get('node') or node_id, _BOLD)} · 出口固定")
    return 0


def cmd_unlock(args):
    """解锁：回到自动选路，出口重新随评分变化。"""
    code, data = _lock_call(args, "")
    if code:
        return code
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    print(c("●", _OK) + " 已解锁 · 自动选路")
    return 0


def cmd_route(args):
    """分流模式：查看或设置 智能 / 全局 / 直连。"""
    from relayctl.mcp import ApiError
    api = _api(args)
    try:
        if getattr(args, "set", ""):
            out = api.post("/api/v1/call/relay.route.set", {"mode": args.set})
            data = (out or {}).get("data") or {}
            if out and out.get("ok") is False:
                print(f"× {(out.get('error') or {}).get('message') or out}", file=sys.stderr)
                return 1
            if args.json:
                print(json.dumps(data, ensure_ascii=False, indent=2))
            else:
                note = "" if data.get("applied_live") else "（本地代理未运行，下次启动生效）"
                print(c("●", _OK) + f" 分流模式：{data.get('label') or args.set}{note}")
            return 0
        out = api.get("/api/v1/call/relay.route")
        data = (out or {}).get("data") or {}
        if args.json:
            print(json.dumps(data, ensure_ascii=False, indent=2))
            return 0
        print(f"分流模式：{c(data.get('label') or data.get('mode') or '—', _BOLD)}")
        for ch in data.get("choices") or []:
            print("  " + ch["mode"].ljust(8) + ch["label"])
        return 0
    except ApiError as e:
        print(f"× {e}", file=sys.stderr)
        return 2


def cmd_events(args):
    """跟着 SSE 看实时状态，任何终端都能用（手机上的 Termux 也行）。"""
    import urllib.request
    url = f"{args.api.rstrip('/')}/api/v1/events?n={args.n}&interval={args.interval}"
    try:
        with urllib.request.urlopen(url, timeout=30) as r:
            for raw in r:
                line = raw.decode("utf-8", "replace").rstrip()
                if not line or line.startswith("event:"):
                    if line.startswith("event:"):
                        print(c(line, _DIM))
                    continue
                if line.startswith("data:"):
                    body = line[5:].strip()
                    try:
                        d = json.loads(body)
                    except ValueError:
                        print(body)
                        continue
                    cc = d.get("counts") or {}
                    print(f"{c('·', _OK)} tick={d.get('tick')} 节点 {cc.get('total')} "
                          f"可用 {cc.get('alive')} 延迟 {cc.get('avg_latency')}ms")
    except Exception as e:  # noqa: BLE001 - CLI 边界统一兜底
        print(f"× {e}", file=sys.stderr)
        return 2
    return 0


def cmd_mcp(args):
    from relayctl.mcp import serve_stdio
    return serve_stdio(args.api or DEFAULT_API)


def cmd_check(args):
    urls = [u.strip() for u in (args.urls or "").split(",") if u.strip()]
    payload = {"timeout": args.timeout}
    if urls:
        payload["urls"] = urls
    d = _api(args).post("/api/v1/call/relay.egress.check", payload)
    data = d.get("data") or {}
    rows = data.get("rows") or []
    if not rows:
        print(json.dumps(d, ensure_ascii=False, indent=2))
        return 1
    print(f"出口体检：{data.get('reachable')}/{data.get('checked')} 可达")
    for r in rows:
        flag = "OK  " if r.get("ok") else "FAIL"
        extra = r.get("title") or r.get("error") or ""
        print(f"  {flag} {r.get('status') or '-':>4} {r.get('ms', 0):>6}ms "
              f"{r.get('url'):38s} {extra[:40]}")
    return 0 if data.get("reachable") else 1


def cmd_ready(args):
    """一键找可用：按目标站点与够用标准查找，可用即停。"""
    from core import ready as ready_mod

    bar = ready_mod.ReadyBar(
        site=args.site,
        max_latency_ms=args.max_latency,
        min_kbps=args.min_kbps,
        need=args.need,
    ).normalized()

    def _progress(text, pct, ready_n):
        if not args.quiet:
            print(f"  {pct:>3}%  {text}")

    out = ready_mod.find_ready(
        bar, workers=args.workers, timeout=args.timeout,
        on_progress=_progress,
    )
    print(out["message"])
    for p in out["ready"]:
        print(f"  OK  {p.get('ip')}:{p.get('port')} "
              f"{p.get('protocol', ''):<10} {p.get('latency_ms', 0):>5}ms "
              f"{float(p.get('speed_kbps') or 0):>8.1f} KB/s")
    if args.json:
        import json as _json
        print(_json.dumps({
            "site": bar.site, "need": bar.need,
            "probed": out["probed"], "reused": out["reused"],
            "stopped_early": out["stopped_early"],
            "ready": [{"ip": q.get("ip"), "port": q.get("port"),
                       "protocol": q.get("protocol"),
                       "latency_ms": q.get("latency_ms"),
                       "speed_kbps": q.get("speed_kbps")} for q in out["ready"]],
        }, ensure_ascii=False, indent=2))
    return 0 if out["ready"] else 1


def cmd_engine(args):
    api = _api(args)
    act = args.action or "status"
    if act == "start":
        if not args.node_id:
            print("用法: relayctl engine start <节点id>（用 `relayctl nodes` 查 id）")
            return 2
        d = api.post("/api/v1/call/relay.engine.start", {"id": args.node_id})
        print(json.dumps(d, ensure_ascii=False, indent=2))
        return 0 if (d.get("ok") and (d.get("data") or {}).get("running")) else 1
    if act == "stop":
        d = api.post("/api/v1/call/relay.engine.stop", {})
        print(json.dumps(d, ensure_ascii=False, indent=2))
        return 0 if d.get("ok") else 1
    st = api.get("/api/v1/call/relay.engine") or {}
    data = st.get("data") or st
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print(f"内核     {data.get('backend','-')} {data.get('version','')}".strip())
        print(f"状态     {'运行中' if data.get('running') else '未运行'}")
        if data.get("socks"):
            print(f"SOCKS    {data.get('socks')}")
        print(f"当前节点 {data.get('node') or '-'}")
        print(f"重启次数 {data.get('restarts',0)}")
        if data.get("last_error"):
            print(f"最近错误 {data.get('last_error')}")
    return 0 if data.get("available") else 1


def cmd_serve(args):
    """无界面常驻：本地代理 + 控制台，适合部署在服务器上给 Agent/VPN 用。"""
    from core import store
    from core.local_proxy import LocalProxyServer, ProxyRotator
    from console.api import build_default_app

    if args.host not in ("127.0.0.1", "localhost", "::1") and not (args.token or ""):
        # 提前说清，别等 LocalProxyServer 抛异常再打一串 traceback
        print("拒绝启动：--host %s 是对外监听，必须同时给 --token <口令>，"
              "否则同网段任何人都能把这里当跳板" % args.host, file=sys.stderr)
        return 2
    proxies = store.load_proxies()
    settings = store.load_settings()
    rotator = ProxyRotator(get_proxies=lambda: proxies)
    srv = LocalProxyServer(rotator, args.host, args.port,
                           auth_token=args.token or "",
                           rule_engine=_rule_engine(settings))
    app = build_default_app(proxy_server=srv, hooks=_hooks(proxies))
    srv.console = app
    srv.start()
    print(f"Relay {args.host}:{args.port} 已启动 · 控制台 http://127.0.0.1:{args.port}/ui "
          f"· {len(proxies)} 个节点")
    try:
        import time
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        srv.stop()
    return 0


def _rule_engine(settings):
    from core.local_proxy import RuleEngine
    return RuleEngine(settings.get("mode", "smart"),
                      settings.get("custom_direct", []),
                      settings.get("custom_proxy", []))


def _hooks(proxies):
    from core import checker, fetcher, store

    def _fetch(sources, on_progress=None):
        return fetcher.fetch_all(sources, on_progress=on_progress)

    def _check(items, on_done=None):
        return checker.check_batch(items, on_done=on_done)

    return {"fetch": _fetch, "check": _check, "sources": store.load_sources}


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="relayctl", description="Relay 3.0 命令行")
    p.add_argument("--api", default=DEFAULT_API, help="控制台地址（默认 127.0.0.1:8888）")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("status", help="节点池健康度")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_status)

    s = sub.add_parser("nodes", help="列可用节点")
    s.add_argument("--limit", type=int, default=10)
    s.add_argument("--protocol", default="")
    s.add_argument("--country", default="")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_nodes)

    s = sub.add_parser("fetch", help="经节点取一个 URL")
    s.add_argument("url")
    s.add_argument("--raw", action="store_true", help="只输出正文")
    s.add_argument("--json", action="store_true")
    s.add_argument("--node", default="", help="固定出口节点 id（relayctl nodes --json 里取 id）")
    s.add_argument("--strict", action="store_true",
                   help="严格锁定该出口的端口，连端口都不换")
    s.add_argument("--drift", action="store_true",
                   help="允许在同一入口服务器的其他端口漂移（默认已启用，此参数为显式声明）")
    s.add_argument("--no-drift", dest="drift", action="store_false",
                   help="禁止同入口端口漂移，只在原节点重试")
    s.set_defaults(func=cmd_fetch, drift=None)

    s = sub.add_parser("subscription", aliases=["sub"], help="生成订阅地址（别名 sub）")
    s.add_argument("--target", default="clash")
    s.add_argument("--top", type=int, default=0)
    s.add_argument("--content", action="store_true", help="输出订阅内容而不是地址")
    s.add_argument("--mode", default="", choices=["", "all", "selective"],
                   help="selective=只让白名单域名走代理")
    s.add_argument("--domains", default="", help="selective 模式的白名单域名，逗号分隔")
    s.add_argument("--all", action="store_true", help="导出全部可用节点")
    s.add_argument("--limit", type=int, default=0, help="限制导出条数")
    s.add_argument("--controller", default="", help="Clash external-controller 端口，如 9091")
    s.set_defaults(func=cmd_sub)

    s = sub.add_parser("bundle", help="导出可验签节点包")
    s.add_argument("--limit", type=int, default=500)
    s.add_argument("--alive", action="store_true", default=True)
    s.add_argument("--out", default="")
    s.set_defaults(func=cmd_bundle)

    s = sub.add_parser("exchange", help="导入别人的节点包")
    s.add_argument("file")
    s.set_defaults(func=cmd_exchange)

    s = sub.add_parser("mcp", help="MCP stdio 服务（给 AI 客户端接入）")
    s.set_defaults(func=cmd_mcp)

    s = sub.add_parser("cap", help="能力注册表（list / call）")
    s.add_argument("action", choices=["list", "call"])
    s.add_argument("capability", nargs="?", default="")
    s.add_argument("-d", "--data", default="", help="JSON 参数")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_cap)

    s = sub.add_parser("lock", help="锁定：把出口固定在某个节点")
    s.add_argument("--node", default="", help="节点 id（relayctl nodes --json 里取 id）")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_lock)

    s = sub.add_parser("unlock", help="解锁：回到自动选路")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_unlock)

    s = sub.add_parser("route", help="分流模式：智能 / 全局 / 直连")
    s.add_argument("--set", default="", choices=["", "smart", "global", "direct"],
                   help="设置分流模式；省略则只查看")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_route)

    s = sub.add_parser("events", help="SSE 实时状态")
    s.add_argument("--n", type=int, default=5)
    s.add_argument("--interval", type=float, default=2.0)
    s.set_defaults(func=cmd_events)

    s = sub.add_parser("doctor", help="自检：为什么不能用了")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_doctor)

    s = sub.add_parser("version", help="版本")
    s.set_defaults(func=cmd_version)

    s = sub.add_parser("api", help="直接调接口（调试/未封装能力）")
    s.add_argument("path")
    s.add_argument("-X", "--method", default="GET")
    s.add_argument("-d", "--data", default="")
    s.set_defaults(func=cmd_api)

    s = sub.add_parser("open", help="在浏览器经 Relay 打开网址")
    s.add_argument("url")
    s.add_argument("--print-only", action="store_true")
    s.set_defaults(func=cmd_open)

    s = sub.add_parser("check", help="出口体检：经当前出口实测站点可达性")
    s.add_argument("urls", nargs="?", default="", help="逗号分隔；省略则测内置站点")
    s.add_argument("--timeout", type=float, default=15)
    s.set_defaults(func=cmd_check)
    s = sub.add_parser("ready", help="一键找可用：按目标站点可用即停")
    s.add_argument("--site", default="google",
                   choices=sorted(__import__("core.ready", fromlist=["SITES"]).SITES),
                   help="目标站点（默认 google）")
    s.add_argument("--max-latency", type=int, default=1500, help="延迟上限 ms")
    s.add_argument("--min-kbps", type=float, default=0.0, help="速度下限 KB/s，0=不限")
    s.add_argument("--need", type=int, default=1, help="需要几个可用节点")
    s.add_argument("--workers", type=int, default=16)
    s.add_argument("--timeout", type=int, default=5)
    s.add_argument("--quiet", action="store_true")
    s.add_argument("--json", action="store_true", help="同时输出 JSON")
    s.set_defaults(func=cmd_ready)
    s = sub.add_parser("engine", help="外接内核：status / start <节点id> / stop")
    s.add_argument("action", nargs="?", default="status",
                   choices=["status", "start", "stop"])
    s.add_argument("node_id", nargs="?", default="")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_engine)
    s = sub.add_parser("feeds", help="自备订阅：list / add <url> / refresh / rm")
    s.add_argument("action", nargs="?", default="list",
                   choices=["list", "add", "refresh", "rm"])
    s.add_argument("url", nargs="?", default="")
    s.add_argument("--name", default="")
    s.add_argument("--id", default="")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_feeds)
    s = sub.add_parser("settings", help="配置：show / set / reset（恢复默认）")
    s.add_argument("action", nargs="?", default="show", choices=["show", "list", "set", "reset"])
    s.add_argument("--privacy", default="", choices=["", "encrypt-all", "smart", "direct"])
    s.add_argument("--selection", default="", choices=["", "auto", "fastest", "locked"])
    s.add_argument("--node", default="")
    s.add_argument("--scope", default="all",
                   choices=["all", "selection", "privacy", "ttls"])
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_settings)
    s = sub.add_parser("serve", help="无界面常驻服务")
    s.add_argument("--host", default="127.0.0.1",
                   help="监听地址；对外（0.0.0.0 / 局域网 IP）必须同时给 --token")
    s.add_argument("--port", type=int, default=8888)
    s.add_argument("--token", default="")
    s.set_defaults(func=cmd_serve)
    # 子命令也能写 --api（MCP 配置里就是这么拼的）
    # 别名会让同一个 parser 在 choices 里出现两次，必须按对象去重，
    # 否则 argparse 会因重复添加 --api 直接抛 ArgumentError（整个 CLI 打不开）
    for sp in {id(p2): p2 for p2 in sub.choices.values()}.values():
        sp.add_argument("--api", default=argparse.SUPPRESS,
                        help="控制台地址（默认 127.0.0.1:8888）")
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if not getattr(args, "api", None):
        args.api = DEFAULT_API
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
