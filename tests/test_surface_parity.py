# -*- coding: utf-8 -*-
"""四端一致：一条能力必须在它声明的每个界面上真的存在。

真实故障：`relay.subscription.export` 在 CLI 和 MCP 里能调，控制台上却没有入口；
`relay.sources` 声明了 `ui` 却没有任何面板块（manifest 里永远不出现）；
「对外供应」整块能力只有一条 HTTP 路由，CLI / MCP / 控制台都摸不到。

这里把「声明」和「实现」钉死，以后加能力时漏一端就会红。
"""
from __future__ import annotations

import argparse
import json
import os

import pytest

from console.api import build_default_app

# 少数能力按设计不铺满四端，理由必须写在这里（不是「忘了」）
EXEMPT = {
    # PAC 是一个 JS 文本，控制台里没有面板形态
    "relay.pac": "文本产物，控制台无面板语义",
    # 导入/锁定/开关这类写操作不暴露给 MCP 之外的 UI 生成器
    "relay.nodes.import": "写操作，控制台走专用导入面板",
    "relay.egress.lock": "写操作，控制台走选路面板",
}


@pytest.fixture()
def app():
    a = build_default_app(demo=True)
    yield a
    a.dispose()


def _items(app):
    data = b""
    r = app.handle("GET", "/api/v1/capabilities", {}, data, {})
    return json.loads(r.body)["items"]


def test_every_declared_ui_surface_has_blocks(app):
    for c in _items(app):
        if "ui" in c["surfaces"]:
            assert c.get("ui"), f"{c['id']} 声明了 ui 却没有任何面板块"


def test_manifest_only_lists_real_panels(app):
    r = app.handle("GET", "/api/v1/ui/manifest", {}, b"", {})
    manifest = json.loads(r.body)
    panels = {p["capability"] for p in manifest["panels"]}
    for c in _items(app):
        if "ui" in c["surfaces"]:
            assert c["id"] in panels, f"{c['id']} 声明 ui 但没进 manifest"
        if c.get("ui"):
            assert c["id"] in panels


def test_read_only_capabilities_reach_all_four_surfaces(app):
    """只读能力是「一个功能、四处可用」的主体，缺一端就是没做完。"""
    for c in _items(app):
        if c["id"] in EXEMPT or c["kind"] == "action":
            continue
        missing = {"http", "cli", "mcp", "ui"} - set(c["surfaces"])
        assert not missing, f"{c['id']} 缺界面：{sorted(missing)}"


def test_actions_are_at_least_scriptable(app):
    """写操作必须能被脚本调用（http+cli），否则自动化无从下手。"""
    for c in _items(app):
        if c["kind"] != "action":
            continue
        missing = {"http", "cli"} - set(c["surfaces"])
        assert not missing, f"{c['id']} 缺界面：{sorted(missing)}"
        assert c["annotations"]["readOnlyHint"] is False, f"{c['id']} 写操作却标成只读"


def test_ids_and_cli_names_are_unique_and_namespaced(app):
    seen_id, seen_cli = set(), {}
    for c in _items(app):
        assert c["id"].startswith("relay."), f"{c['id']} 必须以 relay. 起头"
        assert c["id"] not in seen_id, f"能力 id 重复：{c['id']}"
        seen_id.add(c["id"])
        cli = c["id"].split(".", 1)[-1].replace(".", "-")
        assert cli not in seen_cli, f"CLI 名冲突：{cli} ← {c['id']} 与 {seen_cli[cli]}"
        seen_cli[cli] = c["id"]


def test_subscription_family_is_complete(app):
    """订阅这条线四件事都要在：导入、导出、对外供应、二维码。"""
    ids = {c["id"] for c in _items(app)}
    for want in ("relay.subscription.export", "relay.subscription.serve", "relay.subscription.serve.set"):
        assert want in ids, f"订阅能力缺失：{want}"


def test_subscription_serve_callable_and_honest(app):
    r = app.handle("POST", "/api/v1/call/relay.subscription.serve", {}, b"{}", {})
    d = json.loads(r.body)
    assert d["ok"], d
    data = d["data"]
    # 字段必须是真的：开关、地址、取用统计
    assert set(data) >= {"enabled", "urls", "stats"}
    for url in data["urls"]:
        assert url["url"].startswith("http")


def test_split_mode_settable_from_all_surfaces(app):
    """分流模式：桌面顶栏能切，CLI / Web / MCP 过去完全摸不到。

    现在统一成 `relay.route`（查）+ `relay.route.set`（改），一次补齐三面。
    """
    ids = {c["id"] for c in _items(app)}
    assert {"relay.route", "relay.route.set"} <= ids

    d = json.loads(app.handle("GET", "/api/v1/call/relay.route", {}, b"", {}).body)
    assert d["ok"], d
    assert [c["mode"] for c in d["data"]["choices"]] == ["global", "smart", "direct"]

    r = json.loads(app.handle("POST", "/api/v1/call/relay.route.set", {},
                              json.dumps({"mode": "direct"}).encode(), {}).body)
    assert r["ok"], r
    assert r["data"]["mode"] == "direct"

    raw = app.handle("POST", "/api/v1/call/relay.route.set", {},
                     json.dumps({"mode": "turbo"}).encode(), {})
    bad = json.loads(raw.body)
    assert raw.status >= 400, ("分流模式写错值必须报错，不能静默当智能", bad)
    # 校验发生在 schema 层：只要报错并指出合法取值即可，不另设错误码
    assert "smart" in json.dumps(bad, ensure_ascii=False)


def test_cli_has_lock_and_route_shortcuts():
    """锁定出口与分流模式在 CLI 里必须是**命令**，不能只剩 `cap call <id> -d '{...}'`。"""
    from relayctl.__main__ import build_parser

    sub = next(a for a in build_parser()._actions
               if isinstance(a, argparse._SubParsersAction))
    table = dict(sub.choices)
    assert "lock" in table, "缺 relayctl lock"
    assert "route" in table, "缺 relayctl route"
    assert "unlock" in table, "缺 relayctl unlock（锁定与解锁必须成对，不能靠 --off 兼着）"
    lock_opts = {s.dest for s in table["lock"]._actions}
    assert "node" in lock_opts
    route_opts = {s.dest for s in table["route"]._actions}
    assert "set" in route_opts


def test_console_server_implements_patch():
    """独立控制台必须实现 PATCH / PUT。

    BaseHTTPRequestHandler 对没写 do_* 的方法一律 501，而网页「编辑订阅」
    「编辑公开源」发的正是 PATCH，少了它，界面上点保存就是 501，
    桌面端因为走 local_proxy 转发反而看不出问题。
    """
    src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            "console/server.py"), encoding="utf-8").read()
    for method in ("GET", "POST", "PATCH", "PUT", "DELETE"):
        assert f"do_{method}" in src, f"控制台服务缺 do_{method}，该方法会 501"
