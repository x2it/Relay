# -*- coding: utf-8 -*-
"""web：Web 端代理（浏览器直接打开打不开的页面）+ Agent 取数接口。

路由：
  GET /go?url=...        默认：302 到原站，让浏览器自己经 Relay 代理取全部资源
  GET /go?url=...&mode=text   文本模式：取回 HTML 并改写（样式/脚本基本丢失，只保证能读）
  GET /go/raw?url=...    静态资源原样透传（文本模式下的图片/CSS/JS）
  GET /pac               浏览器 PAC，配一次整站走 Relay
  GET /api/webproxy/presets   常用站点 + 本地代理/PAC 地址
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


def _error_page(msg: str, url: str, hint: str = "") -> Response:
    """取数失败时的独立页面。

    以前这里一开口就是「回控制台」，用户在网页页里点「最近打开」，
    结果被送回了控制台首页，看起来像链接写错，其实是"没接通"。
    现在说清是哪个环节不通，并把返回做成浏览器上一页/控制台两个真链接。
    """
    html = f"""<!doctype html><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Relay · 这个页面没取回来</title>
<style>body{{margin:0;min-height:100vh;display:grid;place-items:center;padding:20px;
background:#0f1117;color:#e8e8ee;font:14px/1.7 -apple-system,Segoe UI,Roboto,sans-serif}}
.card{{max-width:560px;padding:26px 28px;border:1px solid rgba(255,255,255,.1);
border-radius:16px;background:rgba(255,255,255,.03)}}
h1{{font-size:16px;margin:0 0 10px;color:#ff8f8f}}
code{{color:#a596ff;word-break:break-all}}
a{{color:#8ab4ff;text-decoration:none}}
p{{margin:8px 0;color:#b9bfd0}}
.row{{margin-top:16px;display:flex;gap:14px;flex-wrap:wrap}}</style>
<div class="card"><h1>这个页面没取回来</h1>
<p><code>{core_web._attr_escape(url)}</code></p>
<p>{core_web._attr_escape(msg)}</p>
{f'<p style="opacity:.75">{core_web._attr_escape(hint)}</p>' if hint else ''}
<div class="row"><a href="/ui/">回控制台</a>
<a href="javascript:history.back()">返回上一页</a></div></div>"""
    return Response(html.encode("utf-8"), 502, "text/html; charset=utf-8")





def _shell_page(url: str, inner: str, hint: str = "") -> str:
    """只读模式的外壳：一条自己的横幅 + 一个 iframe 装站点内容。

    这样做的好处是三方互不打扰：横幅不受站点 CSS 影响，站点也拿不到我们的样式，
    而且刷新/返回都只影响 iframe 内的文档。
    """
    from html import escape as _esc
    from urllib.parse import urlsplit as _us
    host = _us(url).netloc or url
    return (
        "<!doctype html><html lang=zh-CN><head><meta charset=utf-8>"
        "<meta name=viewport content='width=device-width,initial-scale=1'>"
        "<title>" + _esc(host) + " · 只读模式</title>"
        "<style>"
        # 用 flex 纵向布局而不是给 iframe 算 calc(100% - 44px)：手机上
        # 顶条会折成两行，算出来的高度必然差一截，底部就露黑边。
        "html,body{margin:0;height:100%;background:#0C0E12;color:#EDEFF2;"
        "font:13.5px/1.5 -apple-system,Segoe UI,Roboto,'PingFang SC','Microsoft YaHei',sans-serif}"
        "body{display:flex;flex-direction:column}"
        "header{flex:none;display:flex;gap:10px;align-items:center;flex-wrap:wrap;"
        "padding:9px 14px;background:#1b1f2a;border-bottom:1px solid rgba(255,255,255,.12)}"
        ".dot{width:7px;height:7px;border-radius:50%;background:#E0A03E;flex:none}"
        ".who{color:#A0A8B3;font-size:12.5px;max-width:46vw;overflow:hidden;"
        "text-overflow:ellipsis;white-space:nowrap}"
        "a{color:#8ab4ff;text-decoration:none}"
        "a:hover{text-decoration:underline}"
        ".sp{margin-left:auto}"
        "iframe{flex:1;min-height:0;display:block;width:100%;border:0;background:#fff}"
        ".note{color:#A0A8B3}"
        ".note-long{display:inline;}.note-short{display:none}"
        "@media (max-width:560px){"
        ".who{max-width:32vw}header{gap:8px;padding:8px 12px}"
        ".note-long{display:none}.note-short{display:inline}"
        "iframe{min-height:0}}"
        "@media (max-width:380px){.who{max-width:24vw}}"
        "</style></head><body>"
        "<header><span class=dot></span>"
        "<span class=who title='" + _esc(url) + "'>" + _esc(host) + "</span>"
        "<span class=note><span class=note-long>只读模式：样式与脚本已简化</span>"
        "<span class=note-short>只读模式</span></span>"
        + (f"<span class=note>{_esc(hint)}</span>" if hint else "")
        + "<a class=sp href='" + _esc(url) + "' target=_blank rel=noreferrer>打开原站</a>"
        "<a href='/ui/'>控制台</a></header>"
        "<iframe src='" + _esc(inner) + "' referrerpolicy=no-referrer "
        "sandbox='allow-same-origin allow-popups'></iframe>"
        "</body></html>"
    )


def _current_exit_ip(app) -> tuple:
    """查当前出口的公网 IP，返回 (ip, error)。

    走 core/egress 的多源查询（任一成功即可）。查不到不算失败——
    出口体检的主要结论不依赖它——但原因要带回去：某些出口只放行
    特定域名，这时「查不到 IP」本身就是有用的信息。

    云端部署没有本地代理（proxy_server 为 None），此时 web.fetch 走的是
    直连，出口 IP 就是这台服务器自己的——照样要报出来，否则用户看到的
    是「本地代理未运行」，误以为出口坏了。
    """
    try:
        from core import egress as egress_mod
        srv = getattr(app, "proxy_server", None)
        if srv is None:
            # 无本地代理：直连出口（空代理串 = 不走代理）
            return egress_mod.detect_exit_ip("", timeout=10.0)
        host = getattr(srv, "client_host", lambda: getattr(srv, "host", "127.0.0.1"))()
        port = getattr(srv, "port", 0)
        if not port:
            return "", "本地代理未运行"
        token = getattr(srv, "auth_token", "") or ""
        return egress_mod.detect_exit_ip(
            egress_mod.proxy_url(host, port, token), timeout=10.0, token=token)
    except Exception as exc:  # noqa: BLE001
        return "", f"查询失败：{type(exc).__name__}"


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

    def _ready(via_proxy: bool = False) -> bool:
        """能不能把浏览器直接放回原站。

        三个条件缺一不可：本地代理在跑、已经选定出口、而且浏览器确实会走
        这个出口。第三个条件以前漏了，于是「系统代理关着、只开了本地端口」
        时点开链接会 302 到目标站，浏览器自己直连去打不开的域名，落在运营商
        或站点自己的错误页上，看起来像链接写错了。判断依据两条任一成立：
        请求本身是经代理到达的，或者系统代理正被接管。
        """
        srv = getattr(app, "proxy_server", None)
        if srv is None or not getattr(srv, "_running", False):
            return False
        rot = getattr(srv, "rotator", None)
        if not (getattr(rot, "current", None) or getattr(rot, "locked", None)):
            return False
        if via_proxy:
            return True
        mgr = getattr(app, "system_proxy", None)
        try:
            return bool(mgr is not None and mgr.is_applied())
        except Exception:
            return False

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
        via_proxy = str(c["headers"].get("x-relay-via") or "").lower() == "proxy"
        if _ready(via_proxy):
            return Response(b"", 302, "text/plain; charset=utf-8",
                            [("Location", url), ("X-Relay-Webproxy", "redirect"),
                             ("Cache-Control", "no-store")])

        # 浏览器没有经 Relay（系统代理没开 / 没接管）时，302 到原站等于把用户
        # 送到一个打不开的地址，还会让人以为链接坏了。这里改成"服务端代取"：
        # 由 Relay 经出口把页面取回来，能读就先读，读不到才如实说没接通。
        r = web.fetch(url)
        if not r.ok:
            return _error_page(
                r.error or "取不到内容", url,
                "这个页面需要经节点取回：先在控制台「节点」里验证出一批可用节点，"
                "或在桌面端接上系统代理后再打开。")
        if 300 <= r.status < 400 and r.headers.get("location"):
            from urllib.parse import quote as _q, urljoin
            target = urljoin(url, r.headers["location"])
            return Response(b"", 302, "text/plain; charset=utf-8",
                            [("Location", "/go?url=" + _q(target, safe=""),
                              ("Cache-Control", "no-store"))])
        if core_web._is_html(r.content_type):
            frame = (c["query"].get("frame") or [""])[0] == "1"
            # iframe 里不挂浮标：外壳页顶部已经写了域名、原站与控制台入口
            html = web.rewrite_html(r.text, url, chrome=not frame)
            if frame:
                # 内容层：只有站点自己的 HTML，不再往别人的 DOM 里塞任何东西
                return Response(html.encode("utf-8"), 200, "text/html; charset=utf-8",
                                [("X-Relay-Webproxy", "rewrite-readonly")])
            # 外壳层：横幅是我们自己的界面，放在 iframe 外面。
            # 之前把横幅注入站点 DOM，被站点 `div{width:600px;margin:8% auto}`
            # 一类全局规则套成一张居中的白卡，跑到正文中间（example.com 就是），
            # 换自定义标签、加 !important 都只是和对方的 CSS 打架，不划算。
            from urllib.parse import quote as _quote
            hint = ""
            if _ready(False):
                # 代理在跑也有出口，但请求是直连来的：浏览器大概没指向本地代理。
                # 这时把完整页面的条件写在页面上，比让用户以为「只用能读」要清楚。
                hint = "浏览器代理指向本地代理后，点「打开原站」即完整页面"
            shell = _shell_page(url, "/go?url=" + _quote(url, safe="") + "&frame=1", hint)
            return Response(shell.encode("utf-8"), 200, "text/html; charset=utf-8",
                            [("X-Relay-Webproxy", "rewrite-readonly")])
        ctype = r.content_type or "application/octet-stream"
        return Response(r.body, r.status, ctype, [("X-Relay-Webproxy", "raw")])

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

        # 出口公网 IP：用户判断「我现在是哪个 IP」「这个 IP 是不是被拉黑了」
        # 「能不能换一个」都得先知道 IP 是什么。与站点探测并发跑，不额外拖时间。
        exit_ip, ip_err = _current_exit_ip(app)

        out = {"checked": len(rows), "reachable": sum(1 for r in rows if r.get("ok")),
               "rows": rows}
        if exit_ip:
            out["exit_ip"] = exit_ip
        if ip_err:
            out["exit_ip_error"] = ip_err
        # 有站点按当前出口拒绝时，明确指向「换出口」而不是泛泛的「重试」
        blocked = [r for r in rows if r.get("status") in (401, 403, 429)]
        if blocked:
            out["advice"] = ("有站点按当前出口拒绝了请求（"
                             + "、".join(str(r.get("url")) for r in blocked[:3])
                             + "）；链路是通的，换一个出口节点再试")
        return out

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
        ui=[{"type": "stats", "fields": [
                {"key": "exit_ip", "label": "出口 IP"},
                {"key": "reachable", "label": "可达站点"},
                {"key": "checked", "label": "已检站点"}]},
            {"type": "table", "source": "rows", "columns": [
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
