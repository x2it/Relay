# -*- coding: utf-8 -*-
"""qr：二维码服务。依赖 `subs` 服务，所以订阅插件被卸载时二维码也自动下线。"""
from __future__ import annotations

from console.api import Response, json_res


def _fit(svg: str) -> str:
    """给 SVG 补 viewBox，让它能被 CSS 等比缩放而不是被裁掉。

    这一条是「二维码显示不全、手机扫不出来」的根因：segno 输出的是
    `width=328 height=328` 的固定尺寸 SVG，没有 viewBox。前端把它塞进
    248px 的白卡片，浏览器按「无 viewBox = 不缩放」处理，右下角直接被裁掉；
    手机上看到的就是缺一角的码，自然扫不动。补上 viewBox 后 100% 宽高
    才是等比缩放，同时加 crispEdges 避免缩放出灰边。
    """
    import re

    m = re.search(r'<svg[^>]*width="(\d+)"[^>]*height="(\d+)"', svg)
    if not m:
        return svg.replace("<svg ", '<svg shape-rendering="crispEdges" ', 1)
    w, h = m.group(1), m.group(2)
    head = svg[:m.start()]
    rest = svg[m.start():]
    rest = rest.replace("<svg ", '<svg viewBox="0 0 %s %s" shape-rendering="crispEdges" ' % (w, h), 1)
    return head + rest


class QRService:
    def __init__(self):
        self.available = True
        try:
            import segno  # noqa: F401
        except Exception:
            self.available = False

    def svg(self, text: str, scale: int = 8, dark: str = "#000000",
            light: str = "#ffffff") -> str:
        if not self.available:
            raise RuntimeError("缺少 segno，无法生成二维码")
        import io
        import segno
        qr = segno.make(text, error="m")
        buf = io.BytesIO()
        # 深色主题下二维码必须是「白底黑块」才扫得出来；透明底会在深色卡片上糊成一片
        # border=4 是规范的静区宽度，缺了它很多手机扫不出来
        qr.save(buf, kind="svg", scale=scale, dark=dark, light=light, border=4,
                xmldecl=False, svgns=True, nl=False)
        return _fit(svg=buf.getvalue().decode("utf-8"))


def apply(ctx, config):
    router = ctx.require("router")
    subs = ctx.require("subs")
    qr = ctx.set_service("qr", QRService())

    def generic(c):
        data = c["query"].get("data") or ""
        if not data:
            return json_res({"error": "missing_data"}, 400)
        if not qr.available:
            return json_res({"error": "unavailable",
                             "detail": "未安装 segno，二维码不可用（pip install segno）"}, 503)
        try:
            scale = max(2, min(12, int(c["query"].get("scale") or 5)))
        except ValueError:
            scale = 5
        return Response(qr.svg(data, scale).encode("utf-8"), 200, "image/svg+xml; charset=utf-8")

    def _sub_params(c):
        def _int(key, default=0):
            try:
                return int(c["query"].get(key) or default)
            except (TypeError, ValueError):
                return default

        def _float(key, default=0.0):
            try:
                return float(c["query"].get(key) or default)
            except (TypeError, ValueError):
                return default

        return {
            "target": c["query"].get("target") or "clash",
            "only_alive": True,
            "require_https": str(c["query"].get("https", "")) in ("1", "true"),
            "max_latency_ms": _int("max_latency"),
            "min_speed_kbps": _float("min_speed"),
            "top": _int("top"),
            "smart": str(c["query"].get("smart", "1")) not in ("0", "false"),
            "mixed_port": _int("port"),
        }

    def _req_host(c) -> str:
        hdrs = c.get("headers") or {}
        return hdrs.get("host") or hdrs.get("Host") or ""

    def sub_url(c):
        """订阅地址的可用性信息（前端据此显示/提示，不再让用户自己猜）。"""
        ep = subs.endpoint(_sub_params(c), _req_host(c), c.get("headers"))
        return json_res(ep)

    def sub_qr(c):
        if not qr.available:
            return json_res({"error": "unavailable",
                             "detail": "未安装 segno，二维码不可用（pip install segno）"}, 503)
        ep = subs.endpoint(_sub_params(c), _req_host(c), c.get("headers"))
        return Response(qr.svg(ep["url"]).encode("utf-8"), 200,
                        "image/svg+xml; charset=utf-8",
                        [("X-Relay-Scan-Ok", "1" if ep["scan_ok"] else "0")])

    ctx.effect(lambda: router.add("GET", "/api/qr", generic), lambda off: off())
    ctx.effect(lambda: router.add("GET", "/api/sub/qr", sub_qr), lambda off: off())
    ctx.effect(lambda: router.add("GET", "/api/sub/url", sub_url), lambda off: off())


PLUGIN = {
    "id": "qr",
    "name": "订阅二维码",
    "version": "1.0.0",
    "description": "订阅地址转成二维码，手机扫码即导入",
    "inject": ["router", "subs", "app"],
    "provides": ["qr"],
    "apply": apply,
}
