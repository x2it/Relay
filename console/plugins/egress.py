# -*- coding: utf-8 -*-
"""egress：出口自检。经本软件真实打开网站，回答「现在到底能不能上网」。

与桌面「诊断」第 1 节、`Relay --selftest`、Android `LinkSelfTest` 同一份判定
（core/egress.py）。这里只做一层 HTTP：拿地址 → 跑自检 → 回结构化报告。

诚实边界：本进程自己不转发流量（独立 console 模式下没有本地代理）时，
接口返回 409 而不是编一个「通过」。要测其它进程的出口，用 ?proxy=host:port 指名。
"""
from __future__ import annotations

import time

from console.api import error_res, json_res
from core import egress as egress_mod


def apply(ctx, config):
    router = ctx.require("router")
    app = ctx.require("app")
    pool = ctx.require("pool")

    def _target(c) -> str:
        """自检对象：显式 ?proxy= 优先，其次本进程内嵌的本地代理。"""
        given = (c["query"].get("proxy") or "").strip()
        if given:
            if "://" not in given:
                given = "http://" + given
            return given
        srv = getattr(app, "proxy_server", None)
        # 只有真的在监听才拿来测：桌面端「已挂控制台但未启动本地代理」时
        # server 对象存在却没 accept 循环，拿它当出口只会得到一串连不上的假失败。
        running = bool(getattr(srv, "_running", False)) if srv else False
        # 监听在通配地址（开了局域网访问）时，本机自检仍要连 127.0.0.1
        from core import netinfo
        host = netinfo.connect_host(getattr(srv, "host", "")) if (srv and running) else ""
        port = getattr(srv, "port", 0) if (srv and running) else 0
        if host and port:
            return egress_mod.proxy_url(host, port,
                                        getattr(srv, "auth_token", "") or "")
        return ""

    def run(c):
        proxy = _target(c)
        timeout = 20.0
        try:
            timeout = float(c["query"].get("timeout") or 20)
        except ValueError:
            pass
        timeout = max(3.0, min(timeout, 60.0))
        wanted = [s.strip() for s in (c["query"].get("sites") or "").split(",") if s.strip()]

        # 站点选择：请求了不在候选里的站点要说清楚，不能静默丢掉。
        # 以前 ?sites=google,facebook,twitter 只会返回 2 个 item，
        # 没有任何提示说 twitter 被丢了——调用方以为测过了。
        known = {s for s, _ in egress_mod.SITES}
        unknown = [w for w in wanted if w not in known]
        targets = [t for t in egress_mod.SITES if not wanted or t[0] in wanted]
        if wanted and not targets:
            return error_res("bad_sites", "sites 参数不认识",
                             "只支持 " + ",".join(sorted(known)), 400)

        # 没有本地代理（云端部署）时，改走节点池里的节点自检——
        # 跨机器接入者最需要的恰恰是「我现在这个出口到底能不能用」，
        # 以前一律 409，等于远程接入者永远无法自检。
        if not proxy:
            node = _pick_node()
            if node is None:
                return error_res("no_proxy", "没有可用出口：本地代理未启动，节点池里也没有可用节点",
                                 "先点「启动本地代理」或「验证全部」；或用 ?proxy=host:port 指明要测的出口",
                                 409)
            payload = _verify_via_node(node, targets, timeout)
            if unknown:
                payload["ignored_sites"] = unknown
                payload["notice"] = ("这些站点不在自检清单里，已忽略：" + ",".join(unknown)
                                     + "；可用清单：" + ",".join(sorted(known)))
            return json_res(payload)

        if unknown:
            pass
        rep = egress_mod.verify(proxy, targets=targets, timeout=timeout)
        payload = rep.to_dict()
        if unknown:
            payload["ignored_sites"] = unknown
            payload["notice"] = ("这些站点不在自检清单里，已忽略：" + ",".join(unknown)
                                 + "；可用清单：" + ",".join(sorted(known)))
        return json_res(payload)

    def _pick_node():
        """从节点池挑一个可用节点（跨机自检用）。

        演示模式一律不参与：那些节点是假的（IP 形如 10.x.x.x、
        密码 pw0），拿它们做真实自检会「测出一个假结果」——
        比明确报 409 更糟。
        """
        if getattr(app, "demo", False):
            return None
        try:
            from core import node_tunnel
            return node_tunnel.pick_node(lambda: pool.all())
        except Exception:  # noqa: BLE001
            return None

    def _verify_via_node(node, targets, timeout):
        """经节点做出口自检。

        曾经有两个错叠加，把「节点池能用」报成「出口全挂」：

        ① 7 个目标串行压在同一个节点上。节点抖一下，7 个站一起失败，
           报出来是 1/7 甚至 0/7——实际是节点抖，不是出口不通。
        ② 每个站只试一次。同一台入口服务器上的其它端口此时可能是好的，
           但没人去试。

        现在改成每个目标独立选路：复用 web 服务的取数链路，它自带
        「按评分梯队换节点重试」与「同入口端口兜底」。一次自检里，
        不同目标可以落在不同节点上——这如实反映了「我现在能不能上网」，
        也如实反映了节点池的实际可用面。
        """
        from core import node_tunnel

        web = ctx.get("web")

        def one(site, url):
            t0 = time.time()
            try:
                if web is not None:
                    res = web.fetch(url, timeout=timeout, max_bytes=256 * 1024,
                                    node=None)
                    body = res.body.decode("utf-8", "replace")
                    status = res.status
                    title = egress_mod.title_of(body)
                    ok = egress_mod.is_pass(status, body)
                    exit_node = res.exit_node or ""
                else:
                    # 没有 web 服务（理论上不会发生）时退回单节点直连
                    status, headers, raw = node_tunnel.fetch_via_node(
                        node, url, timeout=timeout, max_bytes=256 * 1024)
                    body = raw.decode("utf-8", "replace")
                    title = egress_mod.title_of(body)
                    ok = egress_mod.is_pass(status, body)
                    exit_node = node_tunnel.node_key(node)
                blocked = (not ok) and status in egress_mod.BLOCKED_STATUS
                return {"site": site, "url": url, "ok": ok, "status": status,
                        "bytes": len(body), "seconds": round(time.time() - t0, 2),
                        "title": title, "blocked": blocked, "error": "",
                        "exit_node": exit_node}
            except Exception as exc:  # noqa: BLE001
                return {"site": site, "url": url, "ok": False, "status": 0,
                        "bytes": 0, "seconds": round(time.time() - t0, 2),
                        "title": "", "blocked": False,
                        "error": f"{type(exc).__name__}: {exc}"[:160]}

        items = [one(site, url) for site, url in targets]
        passed = sum(1 for i in items if i["ok"])
        # 报告用的出口节点：取第一个成功目标的出口，其余目标可能落在别的节点上。
        used = next((i.get("exit_node") for i in items if i.get("ok")), "")
        used_node = None
        if used:
            try:
                used_node = pool.find(used) or next(
                    (p for p in pool.all() if node_tunnel.node_key(p) == used), None)
            except Exception:  # noqa: BLE001
                used_node = None
        out = {"proxy": "", "ok": passed > 0, "passed": f"{passed}/{len(items)}",
               "items": items, "via": "node",
               "node": f"{(used_node or node).get('ip')}:{(used_node or node).get('port')}",
               "conclusion": (f"出口可用（{passed}/{len(items)} 个目标通过）" if passed
                              else "出口不可用（没有任何目标能打开）"),
               "advice": ("浏览器代理指向本软件地址即可直接使用" if passed
                          else "换一个可用节点或导入自备订阅后重试"),
               "elapsed": 0}
        # 出口 IP：远程接入者最想看的就是「我现在是什么 IP」
        try:
            ip = node_tunnel.node_exit_ip(used_node or node, timeout=12.0)
            if ip:
                out["exit_ip"] = ip
        except Exception:  # noqa: BLE001
            pass
        return out

    # 出口自检会真的去打开网站，属于写操作：只认 POST，
    # 免得浏览器预取、刷新、链接预览顺手触发一次几十秒的扫描。
    ctx.effect(lambda: router.add("POST", "/api/v1/egress", run), lambda off: off())


PLUGIN = {
    "id": "egress",
    "name": "出口自检",
    "version": "1.0.0",
    "description": "用当前出口真实打开网站，结论可复核",
    "inject": ["router", "app"],
    "apply": apply,
}
