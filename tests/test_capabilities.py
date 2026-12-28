# -*- coding: utf-8 -*-
"""能力注册表：一次注册，四处生效的契约测试。"""
from __future__ import annotations

import json

import pytest

from core import capabilities as caps
from console.api import StreamResponse, build_default_app


@pytest.fixture()
def app():
    a = build_default_app(demo=True)
    yield a
    a.dispose()


def call(app, method, path, query=None, body=None):
    data = b"" if body is None else (body if isinstance(body, bytes)
                                     else json.dumps(body).encode())
    return app.handle(method, path, query or {}, data, {})


def test_builtin_capabilities_registered(app):
    d = json.loads(call(app, "GET", "/api/v1/capabilities").body)
    ids = {c["id"] for c in d["items"]}
    assert {"relay.status", "relay.nodes", "relay.fetch", "relay.subscription.export",
            "relay.bundle", "relay.pac", "relay.countries"} <= ids
    for c in d["items"]:
        assert c["title"] and c["kind"] in caps.KINDS
        assert isinstance(c["annotations"], dict)


def test_call_by_post_and_get(app):
    r = call(app, "POST", "/api/v1/call/relay.status", body={})
    d = json.loads(r.body)
    assert d["ok"] and d["data"]["counts"]["total"] == 48

    r = call(app, "GET", "/api/v1/call/relay.nodes", {"limit": ["3"]})
    d = json.loads(r.body)
    assert len(d["data"]["items"]) == 3
    assert {"address", "protocol", "score"} <= set(d["data"]["items"][0])

    r = call(app, "GET", "/api/v1/call/relay.countries")
    assert json.loads(r.body)["data"]["total"] == 48


def test_call_unknown_capability_404(app):
    r = call(app, "POST", "/api/v1/call/relay.nope", body={})
    assert r.status == 404
    assert json.loads(r.body)["error"]["code"] == "unknown_capability"


def test_call_bad_json_and_validation(app):
    r = call(app, "POST", "/api/v1/call/relay.status", body=b"{oops")
    assert r.status == 400 and json.loads(r.body)["error"]["code"] == "bad_json"

    r = call(app, "POST", "/api/v1/call/relay.subscription.export", body={"target": "v2rayx"})
    assert r.status == 400
    assert json.loads(r.body)["error"]["code"] == "bad_value"

    r = call(app, "POST", "/api/v1/call/relay.fetch", body={})
    assert r.status == 400
    assert json.loads(r.body)["error"]["code"] == "missing_arg"


def test_ui_manifest_panels(app):
    d = json.loads(call(app, "GET", "/api/v1/ui/manifest").body)
    assert d["schema"] == "relay.ui.v1"
    panels = {p["capability"]: p for p in d["panels"]}
    assert {"relay.nodes", "relay.status", "relay.countries"} <= set(panels)
    for p in d["panels"]:
        assert p["blocks"], "面板必须有可渲染的 block"


def test_sse_stream_frames(app):
    resp = call(app, "GET", "/api/v1/events", {"n": ["2"], "interval": ["0.2"]})
    assert isinstance(resp, StreamResponse)
    frames = []
    for chunk in resp.chunks:
        frames.append(chunk)
    assert frames[0].startswith("event: hello")
    ticks = [f for f in frames if f.startswith("event: tick")]
    assert len(ticks) == 2
    payload = json.loads(ticks[0].split("data: ", 1)[1])
    assert payload["counts"]["total"] == 48


# ---------------------------------------------------------------- 注册表单元
def test_registry_validation_and_stats():
    reg = caps.Registry()

    def echo(args, _ctx):
        return {"got": args}

    reg.add(caps.Capability(
        id="demo.echo", title="回声", desc="原样返回", handler=echo,
        schema={"type": "object", "required": ["n"],
                "properties": {"n": {"type": "integer"},
                               "mode": {"type": "string", "enum": ["a", "b"]}}},
    ))
    assert reg.call("demo.echo", {"n": "3", "mode": "a"}) == {"got": {"n": 3, "mode": "a"}}
    with pytest.raises(caps.CapabilityError) as e:
        reg.call("demo.echo", {})
    assert e.value.code == "missing_arg"
    with pytest.raises(caps.CapabilityError):
        reg.call("demo.echo", {"n": 1, "mode": "z"})
    with pytest.raises(caps.CapabilityError):
        reg.call("demo.missing", {})
    assert reg.stats["demo.echo"]["calls"] == 1
    assert reg.manifest("ui")["panels"] == []
    assert reg.get("demo.echo").cli_name() == "echo"
    assert reg.get("demo.echo").mcp_name() == "relay_echo"


def test_duplicate_capability_rejected():
    reg = caps.Registry()
    cap = caps.Capability(id="x.y", title="t", desc="d", handler=lambda a, c: 1)
    reg.add(cap)
    with pytest.raises(ValueError):
        reg.add(cap)


# ---------------------------------------------------------------- MCP 动态工具
def test_mcp_registry_tools_from_manifest():
    from relayctl import mcp

    class FakeApi:
        def get(self, path, query=None):
            assert path == "/api/v1/capabilities"
            return {"items": [
                {"id": "relay.countries", "title": "国家分布", "desc": "按国家聚合",
                 "schema": {"type": "object", "properties": {}},
                 "annotations": {"readOnlyHint": True}},
                {"id": "relay.status", "title": "状态", "desc": "x",
                 "schema": {}, "annotations": {}},
            ]}

    tools = mcp.registry_tools(FakeApi())
    names = [t["name"] for t in tools]
    assert "relay_countries" in names
    assert "relay_status" not in names          # 已由精选工具覆盖，不重复
    assert mcp._REGISTRY_CACHE["relay_countries"] == "relay.countries"
