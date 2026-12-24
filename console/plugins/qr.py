# -*- coding: utf-8 -*-
"""qr：二维码服务。依赖 `subs` 服务，所以订阅插件被卸载时二维码也自动下线。"""
from __future__ import annotations

from console.api import Response, json_res


class QRService:
    def __init__(self):
        self.available = True
        try:
            import segno  # noqa: F401
        except Exception:
            self.available = False

    def svg(self, text: str, scale: int = 5, dark: str = "#000000",
            light: str = "#ffffff") -> str:
        if not self.available:
            raise RuntimeError("缺少 segno，无法生成二维码")
        import io
        import segno
        qr = segno.make(text, error="m")
        buf = io.BytesIO()
        # 深色主题下二维码必须是「白底黑块」才扫得出来；透明底会在深色卡片上糊成一片
        qr.save(buf, kind="svg", scale=scale, dark=dark, light=light, border=2,
                xmldecl=False, svgns=True, nl=False)
        return buf.getvalue().decode("utf-8")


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

    def sub_qr(c):
        if not qr.available:
            return json_res({"error": "unavailable",
                             "detail": "未安装 segno，二维码不可用（pip install segno）"}, 503)
        params = {
            "target": c["query"].get("target") or "clash",
            "only_alive": True,
            "require_https": str(c["query"].get("https", "")) in ("1", "true"),
            "max_latency_ms": int(c["query"].get("max_latency") or 0),
            "min_speed_kbps": float(c["query"].get("min_speed") or 0),
            "top": int(c["query"].get("top") or 0),
            "smart": str(c["query"].get("smart", "1")) not in ("0", "false"),
            "mixed_port": int(c["query"].get("port") or 7890),
        }
        url = subs.url(params)
        return Response(qr.svg(url, 5).encode("utf-8"), 200, "image/svg+xml; charset=utf-8")

    ctx.effect(lambda: router.add("GET", "/api/qr", generic), lambda off: off())
    ctx.effect(lambda: router.add("GET", "/api/sub/qr", sub_qr), lambda off: off())


PLUGIN = {
    "id": "qr",
    "name": "订阅二维码",
    "version": "1.0.0",
    "description": "把订阅地址生成二维码，手机客户端扫码导入；依赖订阅服务",
    "inject": ["router", "subs", "app"],
    "provides": ["qr"],
    "apply": apply,
}
