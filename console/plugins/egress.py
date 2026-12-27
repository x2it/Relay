# -*- coding: utf-8 -*-
"""egress：出口自检。经本软件真实打开网站，回答「现在到底能不能上网」。

与桌面「诊断」第 1 节、`Relay --selftest`、Android `LinkSelfTest` 同一份判定
（core/egress.py）。这里只做一层 HTTP：拿地址 → 跑自检 → 回结构化报告。

诚实边界：本进程自己不转发流量（独立 console 模式下没有本地代理）时，
接口返回 409 而不是编一个「通过」。要测其它进程的出口，用 ?proxy=host:port 指名。
"""
from __future__ import annotations

from console.api import error_res, json_res
from core import egress as egress_mod


def apply(ctx, config):
    router = ctx.require("router")
    app = ctx.require("app")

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
        if not proxy:
            return error_res("no_proxy", "本地代理未启动，没有可自检的出口",
                             "先点「启动本地代理」；或用 ?proxy=host:port 指明要测的出口", 409)
        try:
            timeout = float(c["query"].get("timeout") or 20)
        except ValueError:
            timeout = 20.0
        timeout = max(3.0, min(timeout, 60.0))
        wanted = [s.strip() for s in (c["query"].get("sites") or "").split(",") if s.strip()]
        targets = [t for t in egress_mod.SITES if not wanted or t[0] in wanted]
        if not targets:
            return error_res("bad_sites", "sites 参数不认识",
                             "只支持 " + ",".join(s for s, _ in egress_mod.SITES), 400)
        rep = egress_mod.verify(proxy, targets=targets, timeout=timeout)
        return json_res(rep.to_dict())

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
