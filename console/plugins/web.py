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





def _visible_text(html: str) -> str:
    """把 HTML 里「人能看到的文字」抠出来（去掉脚本、样式与标签）。"""
    import re as _re
    t = _re.sub(r"<(script|style|noscript)\b.*?</\1>", " ", html or "",
                _re.I | _re.S)
    t = _re.sub(r"<!--.*?-->", " ", t, _re.S)
    t = _re.sub(r"<[^>]+>", " ", t)
    t = _re.sub(r"\s+", " ", t).strip()
    return t


def _readonly_banner(r, url: str) -> str:
    """只读模式的顶部说明块。

    为什么必须有它：Google、X.com 这类站点首页靠 JS 渲染，
    服务端返回的 HTML 里几乎没有正文（实测 Google 220KB、X 29KB，
    但可见文字只有几十个字）。用户打开是一片空白，
    极易误判成「还是打不开」——其实内容已经取回来了，只是浏览器
    没有执行脚本。这里明确写出「已取回多少字节 / 最终地址是什么 /
    正文为什么看不见」，把「取到了」和「看得见」两件事分开。
    """
    from html import escape as _esc
    text = _visible_text(r.text if r.ok else "")
    bits = []
    if r.redirected and r.final_url and r.final_url != url:
        bits.append("最终地址：<code>" + _esc(r.final_url[:200]) + "</code>")
    bits.append("已取回 <b>" + str(len(r.body)) + "</b> 字节")
    if not r.ok:
        state = "取数失败：" + _esc(r.error or "未知原因")
    elif len(text) < 120:
        state = ("正文由脚本在浏览器里生成，这里只拿到了页面骨架，"
                 "看不到渲染后的内容（不是没取到）")
    else:
        state = "下面是服务端返回的正文"
    preview = ""
    if text:
        preview = ("<div style='margin-top:8px;padding-top:8px;"
                   "border-top:1px solid rgba(255,255,255,.12);"
                   "max-height:32vh;overflow:auto;color:#b9bfd0'>"
                   + _esc(text[:1200]) + "</div>")
    return (
        "<div style='font:12.5px/1.7 -apple-system,Segoe UI,Roboto,"
        "'PingFang SC','Microsoft YaHei',sans-serif;background:#1b1f2a;"
        "color:#e8e8ee;padding:10px 14px;border-bottom:1px solid "
        "rgba(255,255,255,.12)'>"
        "<div><b style='color:#a596ff'>只读模式</b> · "
        + " · ".join(bits) + "</div>"
        "<div style='color:#A0A8B3;margin-top:4px'>" + state + "</div>"
        + preview + "</div>"
    )


def _inject_after_body(html: str, snippet: str) -> str:
    """把一段说明块插到 <body> 之后（页面没有 <body> 就插在最前面）。"""
    import re as _re
    m = _re.search(r"(<body\b[^>]*>)", html or "", _re.I)
    if not m:
        return (snippet or "") + (html or "")
    return html[:m.end()] + (snippet or "") + html[m.end():]


def _shell_page(url: str, inner: str, hint: str = "", fetched: int = 0,
                cred: str = "") -> str:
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
        + (f"<span class=note>已取回 {fetched} 字节</span>" if fetched else "")
        + (f"<span class=note>{_esc(hint)}</span>" if hint else "")
        + "<a class=sp href='" + _esc(url) + "' target=_blank rel=noreferrer>打开原站</a>"
        "<a href='/ui/" + _esc(cred) + "'>控制台</a></header>"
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
    pool = ctx.require("pool")

    def _proxy_addr():
        srv = getattr(app, "proxy_server", None)
        if not srv:
            return None
        host = getattr(srv, "host", "127.0.0.1")
        if host in ("0.0.0.0", "::"):
            host = "127.0.0.1"
        return (host, int(getattr(srv, "port", 8888)))

    def _locked_node():
        """用户手动锁定的节点（没有锁定就返回 None）。

        锁定必须真的生效：以前取数一律「按延迟挑一个可用的」，
        锁了也没人管——面板写着「已锁定 A」，实际出口是 B。
        换 IP、排查反爬、验证地域全都建立在错误的前提上。
        """
        try:
            nid = pool.locked()
            if not nid:
                return None
            node = pool.find(nid)
            if node and node.get("alive"):
                return node
        except Exception:  # noqa: BLE001
            return None
        return None

    web = ctx.set_service("web", core_web.WebProxy(
        proxy_addr=_proxy_addr,
        # 云端部署没有本地代理进程，取数要走节点池里的节点建隧道；
        # 不给的话只能直连，而直连的 DNS 在境内必然被污染。
        node_pool=lambda: pool.all(),
        node_prefer=_locked_node,
    ))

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
        from console import publicurl
        cred = publicurl.credential_query(app)
        text_url = "/go?url=" + quote(url, safe="") + "&mode=text"
        if cred:
            text_url += "&" + cred.lstrip("?&")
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
                from console import publicurl
                cred = publicurl.credential_query(app)
                loc = "/go?url=" + quote(target, safe="") + "&mode=text"
                if cred:
                    loc += "&" + cred.lstrip("?&")
                return Response(b"", 302, "text/plain; charset=utf-8",
                                [("Location", loc)])
            if core_web._is_html(r.content_type):
                # 基准地址用最终地址：跟随过重定向时，相对路径要按最终页面解析
                html = web.rewrite_html(r.text, r.final_url or url)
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
            # 基准地址用最终地址：跟随过重定向时，相对路径要按最终页面解析，
            # 否则改写出来的链接全指向跳转前的地址。
            base = r.final_url or url
            # iframe 里不挂浮标：外壳页顶部已经写了域名、原站与控制台入口
            html = web.rewrite_html(r.text, base, chrome=not frame)
            if frame:
                # 内容层：站点自己的 HTML + 我们自己的一条说明块。
                # 说明块不能省：Google / X 这类站点首页靠 JS 渲染，
                # 服务端返回的几乎是空骨架，用户打开是一片空白，
                # 极易误判成「还是打不开」。写清楚「已取回多少字节、
                # 正文为什么看不见」，把两件事分开。
                banner = _readonly_banner(r, url)
                html = _inject_after_body(html, banner)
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
            # 外壳页里的 iframe 地址必须带凭据：发布平台网关会对每一个请求
            # 校验 sharecode，iframe 是不带 Referer 的独立请求，
            # 没凭据就 403 —— 表现就是「外壳出来了、正文一片空白」，
            # 用户只会以为站点没取回来。
            from console import publicurl
            cred = publicurl.credential_query(app)
            inner = "/go?url=" + _quote(url, safe="") + "&frame=1"
            if cred:
                inner += ("&" if "?" in inner else "?") + cred.lstrip("?&")
            shell = _shell_page(url, inner, hint, fetched=len(r.body),
                                cred=cred)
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
        """PAC 脚本。

        端口必须取「本地代理的实际监听端口」，不能拿设置里的 port
        ——后者是控制台的 HTTP 端口。端口写错的表现极隐蔽：浏览器
        显示「已配置代理」，但请求全发到一个没有代理监听的端口，
        于是「配了却完全走不出去」。
        """
        addr = _proxy_addr()
        if addr:
            host, port = addr
        else:
            srv = getattr(app, "proxy_server", None)
            host = "127.0.0.1"
            port = int(getattr(srv, "port", 0) or 0) if srv else 0
            if not port:
                port = int((app.settings or {}).get("proxy_port")
                           or (app.settings or {}).get("local_proxy_port") or 8888)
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
        """Agent 用：一条 GET 拿到正文；format=json|text|base64。

        状态码语义（这条曾让大量集成方误判）：
          · **链路通了**（拿到了一个 HTTP 响应）→ HTTP 200。
            目标站自己回 4xx/5xx 也属于「取到了」——真正的上游状态码放在
            body 的 status 字段里，同时用 failure_kind=upstream_status 标明
            「是网站拒绝了我，不是代理坏了」。
          · **链路没通**（DNS 失败、连接不通、超时、被 SSRF 拦）→ HTTP 502，
            body 里 failure_kind=proxy_failure。

        这两类失败必须分开：以前 Facebook 对非浏览器 UA 回 400（正文 1557 字节）
        被包装成 502「代理失败」，调用方无法区分「网站拒绝了我」与「代理挂了」，
        于是重试策略全被带偏——该换节点的重试，该改 UA 的改 UA，分不出来。

        另外取数只做一次：以前 JSON 分支会再 fetch 一遍（第二次的 ok 口径
        与第一次不同），于是同一请求出现「第一次拿到内容、第二次说失败」。
        """
        from core.concurrency import BUDGETS
        url = _url(c) or (c["query"].get("q") or "")
        if not url:
            return json_res({"ok": False, "error": "缺少 url 参数",
                             "failure_kind": "bad_request"}, 400)
        if "://" not in url:
            url = "https://" + url
        fmt = (c["query"].get("format") or "json").lower()

        # 配额：拿不到槽位就是超限，直接拒（不排队——排着会让调用方以为卡住）
        slot = BUDGETS("fetch").try_slot(2.0)
        if slot is None:
            return json_res(
                {"ok": False, "error": "取数并发已满，请稍后重试",
                 "failure_kind": "rate_limited",
                 "limit": BUDGETS("fetch").stats().get("limit")},
                429, headers=[("Retry-After", "2"),
                             ("X-Relay-Result", "rate-limited")])
        try:
            r = web.fetch(url, max_bytes=int(c["query"].get("max_bytes") or 2 * 1024 * 1024))
        finally:
            slot.release()

        # 链路通了没有：拿到 HTTP 响应就算通了（哪怕上游回了 400/500）
        got = bool(r.ok)
        result_header = (f"upstream-{r.status}" if got else
                         (r.failure_kind or "proxy-failure"))
        extra_headers = [("X-Relay-Result", result_header)]
        if r.final_url and r.final_url != url:
            extra_headers.append(("X-Relay-Final-URL", r.final_url[:400]))
        if r.redirected:
            extra_headers.append(("X-Relay-Redirected", "1"))

        if fmt == "text":
            if not got:
                return Response((r.error or "取数失败").encode("utf-8"), 502,
                                "text/plain; charset=utf-8", extra_headers)
            return Response(r.body, 200, r.content_type or "text/plain; charset=utf-8",
                            extra_headers)
        if fmt == "base64":
            payload = {"ok": got, "upstream_ok": r.upstream_ok, "status": r.status,
                       "content_type": r.content_type, "error": r.error,
                       "failure_kind": r.failure_kind,
                       "redirected": r.redirected,
                       "final_url": r.final_url or url,
                       "base64": base64.b64encode(r.body).decode("ascii") if got else ""}
            return json_res(payload, 200 if got else 502, headers=extra_headers)

        payload = {
            "ok": got,
            "upstream_ok": r.upstream_ok,
            "url": url,
            "status": r.status,
            "content_type": r.content_type,
            "bytes": len(r.body),
            "redirected": r.redirected,
            "final_url": r.final_url or url,
        }
        if r.failure_kind:
            payload["failure_kind"] = r.failure_kind
        if r.redirected:
            payload["hops"] = r.hops
        if r.error:
            payload["error"] = r.error
        if got:
            payload["text"] = (r.text if len(r.body) <= 512 * 1024
                               else r.text[:512 * 1024])
            payload["truncated"] = len(r.body) > 512 * 1024
            if not r.body:
                payload["empty"] = True
        return json_res(payload, 200 if got else 502, headers=extra_headers)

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
