# -*- coding: utf-8 -*-
"""控制台 API 层测试：路由分发、演示池、订阅/导入、插件热插拔。

全部走 ConsoleApp.handle()（与 HTTP 服务同一入口），不启真实端口。
"""
from __future__ import annotations

import json

import pytest

from console.api import build_default_app

CLASH_YAML = """
proxies:
  - name: "HK 01"
    type: ss
    server: hk1.example.com
    port: 443
    cipher: aes-256-gcm
    password: pw
  - name: "JP 02"
    type: vmess
    server: jp2.example.com
    port: 8443
    uuid: 11111111-2222-3333-4444-555555555555
    alterId: 0
    cipher: auto
    tls: true
    network: ws
    ws-opts:
      path: /ray
      headers:
        Host: cdn.example.com
"""


@pytest.fixture()
def app():
    a = build_default_app(demo=True)
    yield a
    a.dispose()


def call(app, method, path, query=None, body=None):
    data = b"" if body is None else (
        body if isinstance(body, bytes) else json.dumps(body).encode())
    return app.handle(method, path, query or {}, data, {})


def test_state_counts(app):
    r = call(app, "GET", "/api/state")
    assert r.status == 200
    s = json.loads(r.body)
    c = s["counts"]
    assert c["total"] == 48 and c["alive"] == 36
    assert c["by_proto"] and c["by_country"]
    assert len(s["top"]) <= 5


def test_nodes_paging_and_filter(app):
    r = call(app, "GET", "/api/nodes", {"limit": ["10"]})
    d = json.loads(r.body)
    assert d["total"] == 48 and len(d["items"]) == 10
    assert {"id", "score", "protocol", "country"} <= set(d["items"][0])

    r = call(app, "GET", "/api/nodes", {"q": ["10.0."]})
    d = json.loads(r.body)
    assert d["total"] < 48 and all("10.0." in it["ip"] for it in d["items"])

    r = call(app, "GET", "/api/nodes", {"proto": ["ss"]})
    assert {it["protocol"] for it in json.loads(r.body)["items"]} == {"ss"}


def test_node_lock_and_delete(app):
    nid = json.loads(call(app, "GET", "/api/nodes", {"limit": ["1"]}).body)["items"][0]["id"]
    r = call(app, "POST", "/api/nodes/lock", body={"id": nid})
    assert r.status == 200
    assert json.loads(r.body)["locked"] == nid
    r = call(app, "POST", "/api/nodes/delete", body={"ids": [nid]})
    assert json.loads(r.body)["removed"] == 1


def test_sub_formats_and_preview(app):
    fmts = json.loads(call(app, "GET", "/api/sub/formats").body)["items"]
    assert len(fmts) == 8
    assert {f["id"] for f in fmts} >= {"clash", "surge", "shadowrocket", "links"}

    r = call(app, "POST", "/api/sub/preview", body={"target": "clash", "top": 3})
    assert r.status == 200
    d = json.loads(r.body)
    assert "proxies:" in d["content"] and d["nodes"] > 0
    assert d["url"].startswith("http://")


def test_sub_preview_v2ray_is_base64(app):
    d = json.loads(call(app, "POST", "/api/sub/preview", body={"target": "v2ray"}).body)
    import base64
    decoded = base64.b64decode(d["content"].strip() + "==").decode("utf-8", "ignore")
    assert decoded.count("://") >= 1


def test_import_detect_and_apply(app):
    d = json.loads(call(app, "POST", "/api/import/detect", body=CLASH_YAML.encode()).body)
    assert d["format"] == "clash"

    r = call(app, "POST", "/api/import", body={"text": CLASH_YAML})
    assert json.loads(r.body)["count"] == 2

    before = json.loads(call(app, "GET", "/api/state").body)["counts"]["total"]
    r = call(app, "POST", "/api/import", body={"text": CLASH_YAML, "apply": True})
    d = json.loads(r.body)
    assert d["added"] == 2 and d["dup"] == 0 and d["applied"] is True
    after = json.loads(call(app, "GET", "/api/state").body)["counts"]["total"]
    assert after == before + 2

    # 再导一次全部命中重复
    d = json.loads(call(app, "POST", "/api/import", body={"text": CLASH_YAML, "apply": True}).body)
    assert d["added"] == 0 and d["dup"] == 2


def test_export_csv(app):
    r = call(app, "GET", "/api/export", {"format": ["csv"]})
    assert r.status == 200 and b"ip,port,protocol" in r.body
    r = call(app, "GET", "/api/export", {"target": ["links"]})
    assert r.status == 200 and b"://" in r.body


def test_qr_svg(app):
    r = call(app, "GET", "/api/sub/qr", {"target": ["clash"]})
    assert r.status == 200
    assert b"<svg" in r.body


def test_plugin_hot_swap_removes_routes(app):
    assert call(app, "GET", "/api/sub/formats").status == 200
    assert call(app, "POST", "/api/plugins/subscription/toggle", body={"enabled": False}).status == 200
    assert call(app, "GET", "/api/sub/formats").status == 404
    # 依赖 subs 的二维码插件应自动下线
    assert app.kernel.get_plugin("qr").state != "loaded"
    assert call(app, "POST", "/api/plugins/subscription/toggle", body={"enabled": True}).status == 200
    assert call(app, "GET", "/api/sub/formats").status == 200
    assert app.kernel.get_plugin("qr").state == "loaded"


def test_unknown_route_404(app):
    assert call(app, "GET", "/api/nope").status == 404


def test_static_index_served(app):
    r = call(app, "GET", "/")
    assert r.status == 200 and b"<!doctype html>" in r.body.lower()


def test_ops_without_hooks_returns_409(app):
    r = call(app, "POST", "/api/fetch", body={})
    assert r.status == 409 and json.loads(r.body)["error"] == "unavailable"
