# -*- coding: utf-8 -*-
"""部署可迁移性：换域名、换平台，只改环境变量，代码一行不动。

这条性质值得钉死，因为它最容易在迭代中被悄悄破坏：
某天有人为了省事，在业务代码里写死一个域名或一个凭据参数名，
部署到别的平台时症状是「外部一律 401 / 生成的地址指向旧域名」，
排查方向却全在业务逻辑上。

所以这里从两个方向守住：
  · 源码里不许出现具体的部署域名（品牌署名 w3b.pub 除外，那是设计如此）；
  · 域名与凭据的通道都由环境变量声明，且声明什么就认什么。
"""
from __future__ import annotations

import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

# 地址派生链上的模块：这里决定「对外地址长什么样」，
# 一旦写死域名，部署到别处就会生成指向旧域名的链接。
_ADDRESS_MODULES = (
    "console/publicurl.py",
    "console/server.py",
    "console/api.py",
    "console/plugins/agent.py",
    "console/plugins/subscription.py",
    "console/plugins/web.py",
    "console/plugins/qr.py",
    "console/publicurl.py",
)

# 被代理的目标站点（产品的一部分，写死是对的）与品牌署名不是部署域名。
_ALLOWED_HOSTS = {
    "w3b.pub",          # 出品方署名（config.BRAND_URL）
    "example.com",      # 文档与测试里的示例域名
    "example.org",
    "localhost",
}
# TLD 用真实的公共后缀；不收 "host" 这类词（args.host、location.host 会误判）
_TLD = (r"com|net|org|cn|io|dev|app|pub|co|xyz|me|info|site|online|cloud"
        r"|tech|top|live|store|shop|vip|work|space|website|zone|team|pro|run")
# 非捕获组：findall 才返回整个域名而不是 TLD 那一段
_HOST_RE = re.compile(rf"\b[a-z0-9][a-z0-9-]*(?:\.[a-z0-9][a-z0-9-]*)+\.(?:{_TLD})\b")


def _source_files():
    for rel in ("console", "core", "relayctl"):
        base = os.path.join(ROOT, rel)
        for dirpath, _dirs, files in os.walk(base):
            for fn in files:
                if fn.endswith((".py", ".js", ".html", ".css")):
                    yield os.path.join(dirpath, fn)


def _allowed_hosts():
    """允许出现在源码里的域名。

    被代理的目标站点（控制台里的常用站点清单）是产品的一部分，
    写死是对的，不算部署域名。白名单从清单本身生成，不手工维护。
    """
    allowed = set(_ALLOWED_HOSTS)
    try:
        if ROOT not in sys.path:
            sys.path.insert(0, ROOT)
        from console.plugins.web import PRESETS
        for item in PRESETS:
            host = str(item.get("url") or "").split("//", 1)[-1].split("/")[0].lower()
            if host:
                allowed.add(host)
                if host.startswith("www."):
                    allowed.add(host[4:])
    except Exception:  # noqa: BLE001 - 清单读不到就不放宽，但也不误报
        pass
    return allowed


def test_address_derivation_has_no_hardcoded_host():
    """地址派生链上的模块里不许出现任何域名。

    这些模块决定「对外地址长什么样」：域名一旦写死，
    部署到别处时生成的订阅地址、Agent 接口地址会指向旧域名，
    而现象是「粘出去就 403」，很难往地址生成上想。
    """
    allowed = _allowed_hosts()
    bad = []
    for rel in _ADDRESS_MODULES:
        path = os.path.join(ROOT, rel)
        if not os.path.exists(path):
            continue
        text = open(path, encoding="utf-8").read()
        for host in set(_HOST_RE.findall(text)):
            if host in allowed:
                continue
            # 文档里的示例域名（example.com 家族）允许
            if host.endswith(".example.com") or host.endswith(".example.org"):
                continue
            bad.append((rel, host))
    assert not bad, f"地址派生链里出现了硬编码域名：{bad}"


def test_published_platform_host_appears_nowhere():
    """本次部署平台的域名不许出现在源码里。

    换个域名、换个平台，这个名字就该完全消失。
    """
    bad = []
    for path in _source_files():
        try:
            text = open(path, encoding="utf-8").read()
        except OSError:
            continue
        if "workbuddy.host" in text:
            bad.append(os.path.relpath(path, ROOT))
    assert not bad, f"源码里残留了本平台的域名：{bad}"


def test_public_host_comes_from_environment(monkeypatch):
    """换域名只改 RELAY_CLOUD_PUBLIC_HOST。"""
    from console import publicurl

    monkeypatch.setenv("RELAY_CLOUD_PUBLIC_HOST", "relay.example.net")
    base = publicurl.public_base({"headers": {"host": "127.0.0.1:3000"}})
    assert base == "https://relay.example.net", base


def test_declared_access_param_is_accepted(monkeypatch):
    """平台凭据的参数名由部署层自定，配了就生效。"""
    from console import publicurl

    monkeypatch.setenv("RELAY_PUBLIC_ACCESS_QUERY", "access_token=PLATFORMKEY")
    names = publicurl.access_param_names()
    assert "access_token" in names, "声明的参数名必须被认"
    assert "sharecode" in names, "sharecode 是通用叫法，始终保留"
    assert publicurl.access_values() == ["PLATFORMKEY"]
    cands = publicurl.access_candidates({"access_token": ["PLATFORMKEY"]}, {})
    assert "PLATFORMKEY" in cands


def test_declared_access_header_is_accepted(monkeypatch):
    """平台凭据的请求头名也可自定。"""
    from console import publicurl

    monkeypatch.setenv("RELAY_PUBLIC_ACCESS_HEADERS", "x-my-gateway-token")
    assert "x-my-gateway-token" in publicurl.access_header_names()
    cands = publicurl.access_candidates({}, {"x-my-gateway-token": "PLATFORMKEY"})
    assert "PLATFORMKEY" in cands


def test_custom_platform_credential_passes_auth(monkeypatch):
    """换平台后，声明的参数名真的能通过鉴权（端到端）。"""
    from console.api import build_default_app

    monkeypatch.setenv("RELAY_PUBLIC_ACCESS_QUERY", "access_token=PLATFORMKEY")
    app = build_default_app(demo=True)
    try:
        # 不带任何凭据 → 401
        r1 = app.handle("GET", "/api/v1/meta", {}, b"", {})
        assert r1.status in (401, 403), f"无凭据应被拒，实际 {r1.status}"
        # 带上部署层声明的参数名 → 放行
        r2 = app.handle("GET", "/api/v1/meta", {"access_token": ["PLATFORMKEY"]},
                        b"", {})
        assert r2.status == 200, f"自定义参数名未生效：{r2.status} {r2.body[:200]!r}"
        d = json.loads(r2.body)
        assert d.get("version")
    finally:
        app.dispose()


def test_custom_platform_header_passes_auth(monkeypatch):
    """自定义头名也能过。"""
    from console.api import build_default_app

    monkeypatch.setenv("RELAY_PUBLIC_ACCESS_QUERY", "access_token=PLATFORMKEY")
    monkeypatch.setenv("RELAY_PUBLIC_ACCESS_HEADERS", "x-my-gateway-token")
    app = build_default_app(demo=True)
    try:
        r = app.handle("GET", "/api/v1/meta", {}, b"",
                        {"x-my-gateway-token": "PLATFORMKEY"})
        assert r.status == 200, f"自定义头名未生效：{r.status} {r.body[:200]!r}"
    finally:
        app.dispose()


def test_generated_links_follow_declared_host(monkeypatch):
    """换域名后，控制台给出的对外地址要跟着换。

    这是迁移的最后一环：地址派生对了，但生成出去的链接还指着旧域名，
    粘给外部照样连不上——而且控制台里看着完全正常。
    """
    from console.api import build_default_app

    monkeypatch.setenv("RELAY_CLOUD_PUBLIC_HOST", "relay.mydomain.example")
    app = build_default_app(demo=True)
    try:
        r = app.handle("GET", "/api/sub/preview", {"target": ["clash"]}, b"", {})
        assert r.status == 200, r.status
        d = json.loads(r.body)
        url = str(d.get("url") or "")
        assert "relay.mydomain.example" in url, f"订阅地址仍指向旧域名：{url}"
        assert "127.0.0.1" not in url, f"订阅地址退回了本机地址：{url}"
    finally:
        app.dispose()


def test_declared_credential_travels_in_generated_links(monkeypatch):
    """部署层声明的参数名要出现在对外链接里，外部才带得进去。"""
    from console.api import build_default_app

    monkeypatch.setenv("RELAY_PUBLIC_ACCESS_QUERY", "access_token=PLATFORMKEY")
    app = build_default_app(demo=True)
    try:
        r = app.handle("GET", "/api/sub/preview",
                       {"target": ["clash"], "access_token": ["PLATFORMKEY"]},
                       b"", {})
        assert r.status == 200, r.status
        d = json.loads(r.body)
        url = str(d.get("url") or "")
        assert "access_token=PLATFORMKEY" in url, f"对外链接没带上声明的凭据：{url}"
    finally:
        app.dispose()
