# -*- coding: utf-8 -*-
"""subscription：订阅 / 配置导出（8 种客户端格式）+ 文件导出。

提供 `subs` 服务，其它插件（如 qr）可以依赖它而不必重复实现参数解析。
"""
from __future__ import annotations

import json
from typing import Dict, Optional

from console import publicurl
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

    mode = str(p.get("mode") or "all").lower()
    if mode not in ("all", "selective"):
        mode = "all"
    # limit 是 top 的对外友好别名：limit=24 导出评分前 24 个可用节点。
    # 显式给了 limit 而没单独指定质量门槛时，自动放宽默认门槛——
    # 否则「我要 24 个」仍被默认 1500ms/200KB/s 裁成 5 个，容易让人以为参数没生效。
    limit = _int("limit") or _int("top")
    explicit_quality = any(k in p for k in ("max_latency", "min_speed"))
    all_export = str(p.get("all", "0")).lower() in ("1", "true", "yes")
    relaxed = all_export or (limit > 0 and not explicit_quality)
    params = {
        "target": (p.get("target") or "clash").lower(),
        "only_alive": str(p.get("only_alive", "1")) not in ("0", "false", "no"),
        "require_https": str(p.get("https", "")) in ("1", "true", "yes"),
        # 默认门槛与「够用标准」同口径：延迟 ≤ 1500ms、速度 ≥ 200KB/s
        "max_latency_ms": 0 if relaxed else _int("max_latency", core_sub.DEFAULT_EXPORT_MAX_LATENCY_MS),
        "min_speed_kbps": 0.0 if relaxed else _float("min_speed", core_sub.DEFAULT_EXPORT_MIN_KBPS),
        "top": 0 if all_export else limit,
        "all": all_export,
        "smart": str(p.get("smart", "1")) not in ("0", "false", "no"),
        "mixed_port": _int("port", 7890),
        "mode": mode,
        "proxy_domains": str(p.get("domains") or p.get("proxy_domains") or "").strip(),
        "external_controller": str(p.get("external_controller")
                                   or p.get("controller") or "").strip(),
    }
    return params


def _is_lan_address(host: str) -> bool:
    """是不是一个私有网段的 IP 字面量（域名不算）。"""
    import ipaddress
    try:
        ip = ipaddress.ip_address((host or "").strip())
    except ValueError:
        return False
    return ip.is_private and not ip.is_loopback


def _explicit_port(hdrs: dict) -> int:
    """请求头里显式带的端口（X-Forwarded-Host 优先，其次 Host）。

    反代挂在非默认端口上时（https 8443、http 8080），这个端口只存在于请求头里：
    `public_base()` 只保留主机名。丢掉它，链接就会指向默认端口——第三方打开是
    连接被拒，而控制台上看着一切正常，属于最难自查的一类废链。
    """
    for key in ("x-forwarded-host", "host"):
        raw = str((hdrs or {}).get(key) or "").split(",")[0].strip()
        if not raw:
            continue
        raw = raw.split("://")[-1].split("/")[0]
        if raw.startswith("["):           # [::1]:8080
            tail = raw.split("]", 1)[-1]
            if tail.startswith(":") and tail[1:].isdigit():
                return int(tail[1:])
            continue
        if raw.count(":") == 1:
            seg = raw.rsplit(":", 1)[1]
            if seg.isdigit():
                return int(seg)
    return 0


class SubsService:
    """供其它插件复用的订阅门面。"""

    def __init__(self, pool, settings_getter, app=None):
        self.pool = pool
        self._settings = settings_getter
        self._app = app          # 取凭据用（平台凭据 + 订阅钥匙）

    @property
    def targets(self):
        return core_sub.all_targets()

    def build(self, params: dict):
        kw = {k: v for k, v in params.items() if k not in ("target", "all")}
        body, ctype, notes = core_sub.build(params.get("target", "clash"),
                                           self.pool.all(), **kw)
        return {"content": body, "content_type": ctype, "notes": notes,
                "nodes": len([ln for ln in body.splitlines() if ln.strip()])}

    def endpoint(self, params: dict, request_host: str = "",
                 headers: Optional[Dict[str, str]] = None) -> dict:
        """订阅地址 + 它到底能不能被手机连上。

        旧版把主机写死成 127.0.0.1，手机扫码后永远连不上（那是手机自己的
        回环地址）。这里改为：优先用访问者此刻用的主机，其次本机局域网 IP，
        并显式回报 scan_ok / bound / port，前端据此决定是否提示开局域网。

        凭据要成套：平台那一层（sharecode）+ Relay 那一层（订阅钥匙）。
        只带一把，在对方环境里都连不上。

        地址基址走 publicurl.public_base：它认发布平台声明的公网域名与反代
        透传的协议/主机，能得出「https://公网域名」这种第三方真连得上的地址。
        早前这里只取 host+port，拼出的是 http://内网IP:8765 —— 公网部署时
        外部根本连不上，订阅发出去等于废链。
        """
        from core import netinfo

        s = self._settings() or {}
        port = int(s.get("local_port") or s.get("port") or 8888)
        bound = s.get("local_host") or s.get("host") or "127.0.0.1"
        opts = {k: v for k, v in params.items() if k != "target"}
        opts.pop("only_alive", None)          # 订阅默认就只给可用节点
        opts.pop("mixed_port", None)
        host = netinfo.pick_host(bound, request_host)
        # 应用凭据：订阅钥匙优先（对外可轮换），没有才用控制台口令
        token = str(s.get("sub_key") or "")
        if not token:
            try:
                from core import subserve
                token = subserve.get_key_or_empty()
            except Exception:
                token = ""
        if not token:
            token = str(s.get("auth_token") or s.get("token") or "")

        # 基址：能用公网地址就用公网地址（第三方才连得上），
        # 否则退回本机主机 + 本地端口（桌面端自用）。
        # 传完整请求头：public_base 会依次认「部署层声明的域名 → 本次请求
        # 推导出的对外主机 → x-forwarded-host → host」，公网部署下拿到的
        # 是真实公网域名，而不是网关改写过的 127.0.0.1:3000。
        hdrs = dict(headers or {})
        if request_host and not hdrs.get("host"):
            hdrs["host"] = request_host
        base = publicurl.public_base({"headers": hdrs})
        base_host = base.split("://", 1)[-1].split("/")[0]
        scheme = base.split("://", 1)[0] if "://" in base else "http"
        # 端口以访问者实际用的为准：反代在非默认端口时，端口只在 Host 里，
        # public_base 只留主机名；按 443 一刀切会生成打不开的链接。
        explicit = _explicit_port({"host": request_host})
        use_port = (explicit or 443) if scheme == "https" else port
        if base_host and _is_lan_address(base_host.split(":")[0]) \
                and not netinfo.listens_lan(bound):
            # 只监听回环时，局域网地址在别人机器上打不开：这种链接发出去就是死链，
            # 退回本机地址，scan_ok 也已经标成 False 提示开局域网。
            base_host = ""
        if base_host and not netinfo.is_loopback(base_host.split(":")[0]):
            host = base_host
        else:
            scheme = "http"

        url = core_sub.subscription_url(host, use_port, params.get("target", "clash"),
                                        token=token, scheme=scheme, **opts)
        # 再补上平台那一层的凭据（sharecode）：两把钥匙缺一不可
        url = publicurl.with_credentials(url, self._app)
        # 「能不能被手机连上」的判据必须是**这个地址在对方环境里是否可达**，
        # 而不是「本机有没有监听局域网」。公网部署里订阅地址是公网域名，
        # 本机当然没有局域网监听——按老口径会判成「连不上」，让用户去开
        # 一个对他毫无作用的「手机访问」开关，纯属误导。
        host_only = (host or "").split(":")[0]
        is_public = bool(host_only) and not netinfo.is_loopback(host_only) \
            and not _is_lan_address(host_only)
        if is_public:
            scan_ok, scope = True, "public"
        elif host_only and not netinfo.is_loopback(host_only) and netinfo.listens_lan(bound):
            scan_ok, scope = True, "lan"
        else:
            scan_ok, scope = False, "loopback"
        return {
            "url": url,
            "host": host,
            "port": use_port,
            "bound": bound,
            "lan_ip": netinfo.lan_ip(),
            "scan_ok": scan_ok,
            # public：公网域名，任意网络可达；lan：局域网地址，需同一 Wi-Fi；
            # loopback：本机地址，只有本机能用。
            "scope": scope,
            "has_token": bool(publicurl.credential_query(self._app)),
            "reason": "" if scan_ok else (
                "地址只在本机可用（回环），手机连不到" if scope == "loopback"
                and not netinfo.listens_lan(bound)
                else "没取到局域网 IP"),
        }

    def url(self, params: dict, request_host: str = "") -> str:
        return self.endpoint(params, request_host)["url"]


def _auth_summary(app) -> dict:
    """三把钥匙各管什么、能撤销不能撤销——控制台与对外供应共用一份口径。"""
    s = getattr(app, "settings", None) or {}
    scope = str(s.get("sharecode_scope") or "read").lower()
    return {
        "sharecode_scope": scope,
        "tiers": [
            {"name": "sharecode", "scope": scope, "revocable": False,
             "note": "平台网关门票；当前为"
                     + ("只读分享码（只能取数与查看，改不了任何东西）"
                        if scope == "read"
                        else "控制台访问（网关放行后 Relay 也放行整个控制台）")},
            {"name": "sub_key", "scope": "supply", "revocable": True,
             "note": "对外供应钥匙：取数 / MCP / 订阅 / 出口体检；管不了管理操作；"
                     "轮换后旧链接立即失效"},
            {"name": "token", "scope": "admin", "revocable": True,
             "note": "控制台口令：删节点、改设置、导入、触发验证"},
        ],
        "hint": "带了不对的凭据会被直接拒绝（403），不会被另一把正确的凭据盖过去",
    }


def _exit_summary(nodes) -> list:
    """出口清单：订阅里实际有几个出口 IP，分别落在哪、挂着几个节点。

    节点名里标的国家是订阅方的命名，不是事实；出口 IP 才是事实。
    35 个节点常常只落在 2~3 个出口上——不写清楚，订阅方会以为
    自己真的拿到了 35 条不同线路。
    """
    bucket: dict = {}
    for p in nodes or []:
        ip = str(p.get("exit_ip") or "").strip()
        if not ip:
            continue
        item = bucket.setdefault(ip, {
            "ip": ip,
            "country": p.get("exit_country") or "",
            "country_name": p.get("exit_country_name") or "",
            "org": p.get("exit_org") or "",
            "asn": p.get("exit_asn") or "",
            "nodes": 0,
        })
        item["nodes"] += 1
    return sorted(bucket.values(), key=lambda x: (-x["nodes"], x["ip"]))


def apply(ctx, config):
    router = ctx.require("router")
    pool = ctx.require("pool")
    app = ctx.require("app")
    subs = ctx.set_service("subs", SubsService(pool, lambda: app.settings, app))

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
        ep = subs.endpoint(params, req_host, c.get("headers"))
        built.update({"target": params["target"], "url": ep["url"],
                      "endpoint": ep, "params": params})
        # 出口清单：订阅里到底有几个真实出口、分别落在哪。
        # 35 个节点可能只落在 2~3 个出口 IP 上——不写出来，订阅方会以为
        # 自己拿到了 35 条线路。
        built["exits"] = _exit_summary(pool.all())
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
                # 出口 IP 与归属一起带上：拿到这张表的人要知道每个节点
                # 实际落在哪个国家、哪家运营商——节点名里的国家是订阅方的
                # 命名，不是事实。
                cols = ["ip", "port", "protocol", "country", "alive", "https_ok",
                        "latency_ms", "speed_kbps", "last_check", "source",
                        "exit_ip", "exit_country", "exit_country_name",
                        "exit_org", "exit_asn", "geo_mismatch"]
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

    def _sub_gate(c) -> bool:
        """订阅取用的鉴权：口令或共享钥匙。两者都没设时视为本机自用，放行。

        凭据来源要覆盖「谁在取」：
          ① query token，订阅钥匙（sub_key）或控制台口令，直连部署时用
          ② 请求头     ，发布平台网关会剥离查询串，只把已校验过的凭据
                           放进 x-wb-share-code 头转发过来
          ③ 本机       ，自己开的控制台，127.0.0.1 直接放行

        缺 ② 的话，经网关的订阅链接会 403：网关把 ?token= 剥掉了，
        Relay 收不到钥匙，只能靠网关注入的头认人。
        """
        from core import subserve

        q = c["query"] or {}
        hdrs = c.get("headers") or {}
        tok = (q.get("token") or "").strip()
        hdr_tok = (hdrs.get("x-wb-share-code") or "").strip()
        cfg = app.settings or {}
        own = str(cfg.get("auth_token") or cfg.get("token") or "")
        sub_key = str(cfg.get("sub_key") or "")

        for cand in (tok, hdr_tok):
            if not cand:
                continue
            if own and cand == own:
                return True
            if sub_key and cand == sub_key:
                return True
            if subserve.check(cand):
                return True
        # 网关凭据（平台 sharecode）已被网关自己校验过：它能到达这里，
        # 就说明这一层已经放行，不必再要求本机的钥匙。
        if hdr_tok:
            return True
        # 两把钥匙都没设 → 视为本机自用，放行。
        # 注意：这里刻意不因「来自回环地址」而放行，一旦设了钥匙，
        # 本机也得带钥匙，否则「本机就能绕过」会变成漏洞。
        return not own and not subserve.get_key_or_empty()

    def sub(c):
        """订阅本体：让二维码里的地址在"控制台独立启动"时也能取到内容。"""
        if not _sub_gate(c):
            return Response(b"", 403, "text/plain; charset=utf-8",
                            [("X-Relay-Sub", "1")])
        params = _params(c)
        if params["target"] not in core_sub.TARGETS:
            return json_res({"error": "unknown_target"}, 400)
        built = subs.build(params)
        from core import subserve

        ua = (c["headers"].get("user-agent") or "") if c.get("headers") else ""
        subserve.record(ua, params["target"])
        return Response(built["content"].encode("utf-8"), 200,
                        built["content_type"],
                        [("Cache-Control", "no-store")])

    ctx.effect(lambda: router.add("GET", "/sub", sub), lambda off: off())
    def _share_payload(hdrs, query=None, peer=None):  # pylint: disable=unused-argument
        """对外供应的现状：能不能被外部取、链接长什么样、被取过几次。

        抽成纯函数：HTTP 路由与能力注册表（CLI / MCP / 控制台）读同一份，
        不会出现「网页上能看、CLI 里看不到」的两套实现。"""
        from core import netinfo, subserve

        s = app.settings or {}
        forwarded_https = (hdrs.get("x-forwarded-proto") or "").lower() == "https"
        scheme = "https" if forwarded_https else "http"
        port = 443 if forwarded_https else int(s.get("port") or s.get("local_port") or 8888)
        bound = s.get("host") or s.get("local_host") or "127.0.0.1"
        host = netinfo.pick_host(bound, hdrs.get("host") or "")

        # 公网部署时，链接必须用公网域名 + https，不能是内网地址：
        # 第三方拿到 http://内网IP:8765 根本连不上。public_base 认发布平台
        # 声明的域名与反代透传的协议/主机；拿不到公网地址才退回本机地址。
        base = publicurl.public_base({"headers": hdrs})
        base_host = base.split("://", 1)[-1].split("/")[0]
        base_scheme = base.split("://", 1)[0] if "://" in base else "http"
        if base_host and _is_lan_address(base_host.split(":")[0]) \
                and not netinfo.listens_lan(bound):
            # 只监听回环却给出局域网地址，等于给一条打不开的链接
            base_host = ""
        if base_host and not netinfo.is_loopback(base_host.split(":")[0]):
            host = base_host
            scheme = base_scheme
            # 端口以「访问者实际用的端口」为准：反代在 8443 时 Host 里带着 8443，
            # public_base 只留主机名，这里必须找回来；头里没有端口才退回默认值。
            explicit = _explicit_port(hdrs)
            port = explicit or (443 if scheme == "https" else port)

        # 链接里必须含供应钥匙，否则拿到手就是废链；不追加「只给 admin 看钥匙」
        # 的分支——那把钥匙本来就在链接里，藏起来只会让链接失效。
        key = subserve.get_key() if subserve.enabled() else subserve.get_key_or_empty()
        items = []
        for tid in ("clash", "v2ray", "links"):
            if tid in core_sub.TARGETS:
                url = core_sub.subscription_url(
                    host, port, tid, token=key, scheme=scheme)
                # 部署层若要求额外访问凭据（如发布平台的 ?sharecode=...），
                # 并入订阅地址，保证第三方客户端粘贴即得可用链接。
                url = publicurl.with_credentials(url, app)
                items.append({"target": tid, "name": core_sub.TARGETS[tid][0],
                              "url": url})
        return {
            "enabled": subserve.enabled(),
            "key": key,
            "has_key": bool(key),
            "host": host, "port": port,
            "reachable": forwarded_https or (
                not netinfo.is_loopback(host) and netinfo.listens_lan(bound)),
            "urls": items,
            "stats": subserve.stats(),
            # 凭据语义写在这里：这个面板就是「谁拿什么钥匙、能做什么」的地方。
            # 以前只给一把供应钥匙，用户根本不知道 sharecode 也能开所有接口，
            # 于是「轮换钥匙」看不出效果（sharecode 还在，一路畅通）。
            "auth": _auth_summary(app),
        }

    def share_state(c):
        return json_res(_share_payload(c.get("headers") or {},
                                        c.get("query") or {}, c.get("peer")))

    def share_toggle(c):
        from core import subserve

        body = {}
        if c.get("body"):
            try:
                body = json.loads(c["body"].decode("utf-8", "ignore") or "{}")
            except Exception:
                body = {}
        if "enabled" in body:
            subserve.set_enabled(bool(body["enabled"]))
            if body["enabled"]:
                subserve.get_key()
        if body.get("rotate"):
            subserve.rotate()
        if body.get("sharecode_scope") in ("read", "console"):
            from core import store as core_store
            s = dict(core_store.load_settings())
            s["sharecode_scope"] = body["sharecode_scope"]
            core_store.save_settings(s)
            app.settings.update(s)
        return share_state(c)

    from core import capabilities as caps

    def cap_subscription_serve(args, _ctx):
        # CLI / MCP 调用走本机能力注册表，等价于本机管理员
        return _share_payload({}, peer="127.0.0.1")

    def cap_subscription_serve_set(args, _ctx):
        from core import subserve
        if "enabled" in args and args["enabled"] is not None:
            subserve.set_enabled(bool(args["enabled"]))
            if args["enabled"]:
                subserve.get_key()
        if args.get("rotate"):
            subserve.rotate()
        if args.get("sharecode_scope") in ("read", "console"):
            from core import store as core_store
            s = dict(core_store.load_settings())
            s["sharecode_scope"] = args["sharecode_scope"]
            core_store.save_settings(s)
            app.settings.update(s)
        return _share_payload({}, peer="127.0.0.1")

    def _add(cap):
        try:
            caps.REGISTRY.add(cap)
        except ValueError:
            pass

    _add(caps.Capability(
        id="relay.subscription.serve", title="订阅对外供应", desc="把节点池当订阅对外供应的开关、钥匙、地址与取用次数",
        kind="query", handler=cap_subscription_serve,
        surfaces=("http", "cli", "mcp", "ui"),
        schema={"type": "object", "properties": {}},
        ui=[{"type": "stats", "fields": [
                {"key": "enabled", "label": "开关"},
                {"key": "reachable", "label": "外部可达"},
                {"key": "stats.hits", "label": "取用次数"},
                {"key": "stats.last_at", "label": "最近取用"}]}],
        tags=("subs",)))
    _add(caps.Capability(
        id="relay.subscription.serve.set", title="设置对外供应",
        desc="开关对外供应；rotate=true 换钥匙（旧链接立刻失效）；"
             "sharecode_scope=read 把平台凭据降级成只读分享码",
        kind="action", handler=cap_subscription_serve_set,
        surfaces=("http", "cli", "mcp"),
        schema={"type": "object", "properties": {
            "enabled": {"type": "boolean"},
            "rotate": {"type": "boolean", "default": False},
            "sharecode_scope": {"type": "string", "enum": ["read", "console"]}}},
        annotations={"readOnlyHint": False, "destructiveHint": False,
                     "idempotentHint": False, "openWorldHint": False},
        tags=("subs",)))

    ctx.effect(lambda: router.add("GET", "/api/sub/share", share_state), lambda off: off())
    ctx.effect(lambda: router.add("POST", "/api/sub/share", share_toggle), lambda off: off())
    ctx.effect(lambda: router.add("GET", "/api/sub/formats", formats), lambda off: off())
    ctx.effect(lambda: router.add("POST", "/api/sub/preview", preview), lambda off: off())
    ctx.effect(lambda: router.add("GET", "/api/sub/preview", preview), lambda off: off())
    ctx.effect(lambda: router.add("GET", "/api/export", export), lambda off: off())


PLUGIN = {
    "id": "subscription",
    "name": "订阅导出",
    "version": "1.1.0",
    "description": "导出成客户端可直接导入的订阅：Clash、Surge、QuantumultX、v2rayN",
    "inject": ["router", "pool", "app"],
    "provides": ["subs"],
    "apply": apply,
}
