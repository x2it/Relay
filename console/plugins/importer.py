# -*- coding: utf-8 -*-
"""importer：一键导入。先给预览（识别格式/数量/重复数），确认后再落库。"""
from __future__ import annotations

import json

from console.api import json_res
from core import importer as core_importer


def apply(ctx, config):
    router = ctx.require("router")
    pool = ctx.require("pool")

    def do_import(c):
        payload: dict = {}
        ctype = (c["headers"].get("content-type") or "").lower()
        raw = c["body"] or b""
        if "application/json" in ctype or raw.strip().startswith(b"{"):
            payload = json.loads(raw or b"{}")
            text = payload.get("text") or ""
        elif raw:
            text = raw.decode("utf-8", "ignore")   # 直接贴文件内容/纯文本
        else:
            text = (c["query"].get("text") or "")
        source = payload.get("source") or c["query"].get("source") or "import"
        apply_now = bool(payload.get("apply")) or c["query"].get("apply") in ("1", "true")

        res = core_importer.parse(text, source=source)
        existing = pool.all()
        _, added, dup = core_importer.merge_dedup(existing, res.proxies)
        out = {
            "format": res.format,
            "count": res.count,
            "added": added,
            "dup": dup,
            "skipped": res.skipped,
            "notes": res.notes,
            "preview": [
                {"protocol": p["protocol"], "ip": p["ip"], "port": p["port"],
                 "country": p.get("country", "")}
                for p in res.proxies[:12]
            ],
            "applied": False,
        }
        if apply_now and res.count:
            real_added, real_dup = pool.add(res.proxies)
            out.update({"applied": True, "added": real_added, "dup": real_dup,
                        "counts": pool.stats()})
        return json_res(out)

    def detect(c):
        text = (c["body"] or b"").decode("utf-8", "ignore")
        return json_res({"format": core_importer.detect(text)})

    ctx.effect(lambda: router.add("POST", "/api/import", do_import), lambda off: off())
    ctx.effect(lambda: router.add("POST", "/api/import/detect", detect), lambda off: off())


PLUGIN = {
    "id": "importer",
    "name": "一键导入",
    "version": "1.0.0",
    "description": "自动识别 Clash / sing-box / Surge / QuantumultX / 链接 / base64 / CSV / 纯 IP 列表",
    "inject": ["router", "pool"],
    "provides": ["importer"],
    "apply": apply,
}
