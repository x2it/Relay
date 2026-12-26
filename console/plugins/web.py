# -*- coding: utf-8 -*-
"""web：Web 端代理（浏览器直接打开打不开的页面）+ Agent 取数接口。

路由：
  GET /go?url=...        默认：302 到原站，让浏览器自己经 Relay 代理取全部资源
  GET /go?url=...&mode=text   文本模式：取回 HTML 并改写（样式/脚本基本丢失，只保证能读）
  GET /go/raw?url=...    静态资源原样透传（文本模式下的图片/CSS/JS）
  GET /pac               浏览器 PAC，配一次整站走 Relay
  GET /api/webproxy/presets   常用站点 + 本机代理/PAC 地址
  GET /api/agent/fetch?url=   给 Agent 用：返回 {ok,status,text,content_type}
"""
from __future__ import annotations

import base64

from console.api import Response, json_res
from core import webproxy as core_web

PRESETS = [
    {"name": "GitHub", "url": "https://github.com/", "tag": "代码"},
    {"name": "GitHub API", "url": "https://api.github.com/", "tag": "代码"},
    {"name": "Google", "url": "https://www.google.com/", "tag": "搜索"},
    {"name": "YouTube", "url": "https://www.youtube.com/", "tag": "视频"},
    {"name": "Binance", "url": "https://www.binance.com/", "tag": "行情"},
    {"name": "Coinbase", "url": "https://www.coinbase.com/", "tag": "行情"},
    {"name": "CoinGecko", "url": "https://www.coingecko.com/", "tag": "行情"},
    {"name": "Etherscan", "url": "https://etherscan.io/", "tag": "链上"},
    {"name": "OKX", "url": "https://www.okx.com/", "tag": "行情"},
    {"name": "Wikipedia", "url": "https://zh.wikipedia.org/", "tag": "百科"},
    {"name": "Hugging Face", "url": "https://huggingface.co/", "tag": "模型"},
    {"name": "PyPI", "url": "https://pypi.org/", "tag": "依赖"},
]


def _error_page(msg: str, url: str) -> Response:
    html = f"""<!doctype html><meta charset="utf-8">
<title>Relay 取数失败</title>
<style>body{{margin:0;min-height:100vh;display:grid;place-items:center;
background:#0f1117;color:#e8e8ee;font:14px/1.7 -apple-system,Segoe UI,Roboto,sans-serif}}
.card{{max-width:560px;padding:28px 30px;border:1px solid rgba(255,255,255,.1);
border-radius:16px;background:rgba(255,255,255,.03)}}
h1{{font-size:16px;margin:0 0 10px;color:#ff8f8f}}
code{{color:#a596ff;word-break:break-all}}
a{{color:#8ab4ff;text-decoration:none}}</style>
<div class="card"><h1>这个页面没取回来</h1>
<p><code>{core_web._attr_escape(url)}</code></p>
<p>{core_web._attr_escape(msg)}</p>
<p style="opacity:.6">常见原因：当前没有可用节点 / 节点被墙 / 站点要求登录。回
<a href="/ui#nodes">控制台</a> 验证一批节点再来。</p>
<p><a href="/ui">← 返回控制台</a></p></div>"""
    return Response(html.encode("utf-8"), 502, "text/html; charset=utf-8")


def apply(ctx, config):
    router = ctx.require("router")
    app = ctx.require("app")

    def _proxy_addr():
        srv = getattr(app, "proxy_server", None)
        if not srv:
            return None
        host = getattr(srv, "host", "127.0.0.1")
        if host in ("0.0.0.0", "::"):
            host = "127.0.0.1"
        return (host, int(getattr(srv, "port", 8888)))

    web = ctx.set_service("web", core_web.WebProxy(proxy_addr=_proxy_addr))

    def _url(c):
        return (c["query"].get("url") or "").strip()

    def _ready() -> bool:
        """本机代理在跑、且已经选定了出口——只有这样直连跳转才有意义。"""
        srv = getattr(app, "proxy_server", None)
        if srv is None or not getattr(srv, "_running", False):
            return False
        rot = getattr(srv, "rotator", None)
        return bool(getattr(rot, "current", None) or getattr(rot, "locked", None))

    def _home_page(url: str) -> Response:
        """还不能直连打开时，说清楚缺什么，并给出可点的下一步。"""
        from urllib.parse import quote
        text_url = "/go?url=" + quote(url, safe="") + "&mode=text"
        html = f"""<!doctype html><meta charset="utf-8">
<title>Relay · 还没接通</title>
<style>body{{margin:0;min-height:100vh;display:grid;place-items:center;
background:#0f1117;color:#e8e8ee;font:14px/1.75 -apple-system,Segoe UI,Roboto,sans-serif}}
.card{{max-width:600px;padding:30px 32px;border:1px solid rgba(255,255,255,.1);
border-radius:16px;background:rgba(255,255,255,.03)}}
h1{{font-size:17px;margin:0 0 12px;color:#e8e8ee}}
code{{color:#a596ff;word-break:break-all}}
a.btn{{display:inline-block;margin-top:14px;padding:9px 16px;border-radius:10px;
background:#6d5efc;color:#fff;text-decoration:none}}
a.link{{color:#8ab4ff;text-decoration:none;margin-left:14px}}
p{{margin:8px 0;color:#b9bfd0}}</style>
<div class="card"><h1>本地代理还没选好出口</h1>
<p><code>{core_web._attr_escape(url)}</code></p>
<p>这个页面要"原样渲染"，得让浏览器自己经 Relay 取回全部样式和脚本，
所以需要：<b>本地代理在运行</b> + <b>已选定出口节点</b>。</p>
<p>回控制台点一次「快速开始 · 一键复用」，再回来打开；或者先在桌面端把系统代理打开。</p>
<a class="btn" href="/ui#overview">去控制台接通</a>
<a class="link" href="{text_url}">先用文本模式看内容 →</a></div>"""
        return Response(html.encode("utf-8"), 200, "text/html; charset=utf-8",
                        [("X-Relay-Webproxy", "need-egress")])

    def go(c):
        url = _url(c)
        if not url:
            return _error_page("缺少 url 参数", "")
        mode = (c["query"].get("mode") or [""])[0].lower()
        if mode in ("text", "rewrite"):
            # 文本模式：只为"读到内容"，样式与脚本必然丢失，界面上必须自报家门
            r = web.fetch(url)
            if not r.ok:
                return _error_page(r.error, url)
            if 300 <= r.status < 400 and r.headers.get("location"):
                from urllib.parse import quote, urljoin
                target = urljoin(url, r.headers["location"])
                return Response(b"", 302, "text/plain; charset=utf-8",
                                [("Location", "/go?url=" + quote(target, safe="")
                                  + "&mode=text")])
            if core_web._is_html(r.content_type):
                html = web.rewrite_html(r.text, url)
                return Response(html.encode("utf-8"), 200, "text/html; charset=utf-8",
                                [("X-Relay-Webproxy", "rewrite")])
            ctype = r.content_type or "application/octet-stream"
            return Response(r.body, r.status, ctype, [("X-Relay-Webproxy", "raw")])

        # 默认：不代管页面。改写 HTML 只能拿到一个没有样式和脚本的骨架，
        # 现代站点全是 JS + 相对路径资源，越改越乱；正确做法是让浏览器直连。
        if not _ready():
            return _home_page(url)
        return Response(b"", 302, "text/plain; charset=utf-8",
                        [("Location", url), ("X-Relay-Webproxy", "redirect"),
                         ("Cache-Control", "no-store")])

    def go_raw(c):
        url = _url(c)
        if not url:
            return Response(b"missing url", 400, "text/plain; charset=utf-8")
        r = web.fetch(url)
        if not r.ok:
            return Response(r.error.encode("utf-8"), 502, "text/plain; charset=utf-8")
        ctype = r.content_type or "application/octet-stream"
        return Response(r.body, r.status, ctype,
                        [("X-Relay-Webproxy", "raw"), ("Cache-Control", "max-age=60")])

    def pac(c):
        addr = _proxy_addr()
        host, port = addr if addr else ("127.0.0.1", int((app.settings or {}).get("port") or 8888))
        return Response(core_web.pac_script(host, port).encode("utf-8"), 200,
                        "application/x-ns-proxy-autoconfig; charset=utf-8")

    def presets(c):
        """给前端的预设清单：地址要按「访问者此刻用的地址」生成。

        写死 127.0.0.1 的话，在别的机器/别的环境里复制出来的链接全都连不上。
        这里按访问来源生成，并带上凭据。
        """
        from console import publicurl

        addr = _proxy_addr()
        base = publicurl.public_base(c)
        cred = publicurl.credential_query(app)
        return json_res({
            "items": PRESETS,
            "gateway": f"{addr[0]}:{addr[1]}" if addr else None,
            "base": base,
            # 凭据接在路径之后：base?cred/pac 是错的（参数会被当成路径）
            "pac": f"{base}/pac{cred}",
            "go": f"{base}/go{cred}?url=",
        })

    def agent_fetch(c):
        """Agent 用：一条 GET 拿到正文；format=json|text|base64。"""
        url = _url(c) or (c["query"].get("q") or "")
        if not url:
            return json_res({"ok": False, "error": "缺少 url 参数"}, 400)
        if "://" not in url:
            url = "https://" + url
        fmt = (c["query"].get("format") or "json").lower()
        r = web.fetch(url, max_bytes=int(c["query"].get("max_bytes") or 2 * 1024 * 1024))
        if fmt == "text":
            if not r.ok:
                return Response(r.error.encode("utf-8"), 502, "text/plain; charset=utf-8")
            return Response(r.body, 200, r.content_type or "text/plain; charset=utf-8")
        if fmt == "base64":
            payload = {"ok": r.ok, "status": r.status, "content_type": r.content_type,
                       "error": r.error,
                       "base64": base64.b64encode(r.body).decode("ascii") if r.ok else ""}
            return json_res(payload, 200 if r.ok else 502)
        payload = web.fetch_text(url)
        return json_res(payload, 200 if r.ok else 502)

    # ---------- 出口体检：经当前出口逐个站点实测（给"到底能不能用"一个答案）----------
    def egress_check(args, c):
        import time as _t
        from concurrent.futures import ThreadPoolExecutor
        from core.concurrency import BUDGETS, bounded_workers

        urls = args.get("urls") or [p["url"] for p in PRESETS]
        if isinstance(urls, str):
            urls = [u for u in urls.split(",") if u]
        urls = [u if "://" in u else "https://" + u for u in urls][:12]
        limit = bounded_workers(args.get("workers"), 6, 1, 8)
        slot_budget = BUDGETS("web")

        def one(url):
            t0 = _t.time()
            slot = slot_budget.try_slot(3.0)
            if slot is None:
                return {"url": url, "ok": False, "ms": 0, "error": "出口配额已满"}
            try:
                r = web.fetch(url, timeout=args.get("timeout") or 15, max_bytes=256 * 1024)
                title, note = "", ""
                if r.ok and "html" in (r.content_type or ""):
                    import re as _re
                    m = _re.search(r"<title[^>]*>(.*?)</title>", r.text, _re.S | _re.I)
                    title = (m.group(1).strip()[:60] if m else "")
                # "连上了"不等于"站点可用"：网关拦截、5xx、空响应都要如实标出来
                usable = bool(r.ok) and (200 <= r.status < 400 or r.status in (401, 403))
                if r.ok and not usable:
                    if r.status >= 500:
                        note = "站点/网关拒绝（很可能被出口网络拦截）"
                    elif r.status == 429:
                        note = "被限流"
                    else:
                        note = f"HTTP {r.status}"
                return {"url": url, "ok": usable, "status": r.status,
                        "ms": int((_t.time() - t0) * 1000), "bytes": len(r.body),
                        "content_type": (r.content_type or "").split(";")[0],
                        "title": title, "note": note, "error": r.error}
            finally:
                slot.release()

        with ThreadPoolExecutor(max_workers=limit) as ex:
            rows = list(ex.map(one, urls))
        rows.sort(key=lambda r: (not r.get("ok"), r.get("ms") or 0))
        return {"checked": len(rows), "reachable": sum(1 for r in rows if r.get("ok")),
                "rows": rows}

    from core import capabilities as caps
    REGISTRY = caps.REGISTRY
    REGISTRY.add(caps.Capability(
        id="relay.egress.check", title="出口体检",
        desc="经当前出口逐个实测站点：GitHub / Google / YouTube / 交易所，给出状态与耗时",
        kind="query", handler=egress_check, surfaces=("http", "cli", "mcp", "ui"),
        annotations={"readOnlyHint": True, "openWorldHint": True},
        schema={"type": "object", "properties": {
            "urls": {"type": "array"}, "workers": {"type": "integer"},
            "timeout": {"type": "number"}}},
        ui=[{"type": "table", "source": "rows", "columns": [
            {"key": "url", "label": "站点"}, {"key": "status", "label": "状态"},
            {"key": "ms", "label": "耗时", "suffix": "ms"},
            {"key": "bytes", "label": "字节"},
            {"key": "title", "label": "标题"}]}],
    ))
    ctx.effect(lambda: None, lambda _=None: REGISTRY.remove("relay.egress.check"))

    ctx.effect(lambda: router.add("GET", "/go", go), lambda off: off())
    ctx.effect(lambda: router.add("GET", "/go/raw", go_raw), lambda off: off())
    ctx.effect(lambda: router.add("GET", "/pac", pac), lambda off: off())
    ctx.effect(lambda: router.add("GET", "/api/webproxy/presets", presets), lambda off: off())
    ctx.effect(lambda: router.add("GET", "/api/agent/fetch", agent_fetch), lambda off: off())


PLUGIN = {
    "id": "web",
    "name": "Web 端代理",
    "desc": "浏览器直接打开打不开的页面；同时给 Agent 提供取数接口与 PAC",
    "inject": ["router", "app"],
    "provides": ["web"],
    "apply": apply,
}
