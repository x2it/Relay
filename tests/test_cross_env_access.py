# -*- coding: utf-8 -*-
"""跨环境可用性：交给别的机器/别的智能体的地址与凭据必须真的连得上。

背景（真实踩过的坑）：
- MCP 配置曾写死 http://127.0.0.1:8888，粘到另一台机器必然连不上，
  而配置本身看不出问题；
- Skill 文档同样写死回环地址；
- 云端部署时平台网关会剥离查询串，只把已校验过的凭据放进
  x-wb-share-code 头，订阅接口因此 403；
- 生成的地址只带一把钥匙（缺平台那一层或 Relay 那一层）同样连不上。

这里逐条钉住，避免再退回去。
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.fixture()
def cloud_env(monkeypatch):
    monkeypatch.setenv("RELAY_PUBLIC_ACCESS_QUERY", "sharecode=SHARE123")
    monkeypatch.setenv("RELAY_CLOUD_PUBLIC_HOST", "relay.app.workbuddy.host")
    yield


def _app(token="API-TOKEN", sub_key="SUB-KEY"):
    """带全部插件的完整控制台应用（路由都注册了）。"""
    from console.api import build_default_app
    app = build_default_app(demo=True)
    app.settings["token"] = token
    app.settings["sub_key"] = sub_key
    app.settings["auth_token"] = token
    return app


def test_public_base_uses_declared_public_host(cloud_env):
    """部署层声明了公网域名 → 地址用它，而不是请求头里的回环地址。"""
    from console import publicurl
    c = {"headers": {"host": "127.0.0.1:8765", "x-forwarded-proto": "https"}}
    assert publicurl.public_base(c) == "https://relay.app.workbuddy.host"


def test_public_base_falls_back_to_request_host():
    """没声明公网域名 → 用访问者此刻用的主机（他显然连得上）。"""
    from console import publicurl
    c = {"headers": {"host": "10.1.2.3:8765", "x-forwarded-proto": "https"}}
    assert publicurl.public_base(c) == "https://10.1.2.3"


def test_credential_query_carries_both_keys(cloud_env):
    """两类凭据都要有：平台那一层（sharecode）+ 对外供应钥匙（sub_key）。

    对外供应钥匙用独立参数名 sub_key=，与控制台口令 token= 分开——
    这样「轮换供应钥匙」才真的等于撤销对外链接，而控制台口令不必外发。
    """
    from console import publicurl
    app = _app()
    try:
        q = publicurl.credential_query(app)
        assert "sharecode=SHARE123" in q, "缺平台访问凭据"
        assert "sub_key=SUB-KEY" in q, f"缺对外供应钥匙：{q}"
        assert "token=" not in q, f"控制台口令不该出现在对外链接里：{q}"
    finally:
        app.dispose()


def test_with_credentials_does_not_duplicate():
    """已带同名的参数就不要重复追加。"""
    from console import publicurl
    url = "https://x.app/sub?target=clash&sharecode=SHARE123"
    out = publicurl.with_credentials(url, _app())
    assert out.count("sharecode=") == 1, f"凭据被重复追加：{out}"


def test_mcp_config_has_reachable_address_not_loopback(cloud_env):
    """MCP 配置不能写死回环地址，那份配置是要交给别的机器的。"""
    import json
    app = _app()
    try:
        hdr = {"host": "relay.app.workbuddy.host", "x-forwarded-proto": "https",
               "x-wb-share-code": "SHARE123"}
        r = app.handle("GET", "/api/mcp/config", {}, b"", hdr, peer="203.0.113.9")
        assert r.status == 200, r.body[:200]
        d = json.loads(r.body)
        # 主配置是 HTTP 直连（外部 Agent 零依赖接入，不需要跑本地进程）
        api = d["config"]["mcpServers"]["relay"]["url"]
        assert api.startswith("https://relay.app.workbuddy.host"), f"地址不可达：{api}"
        assert "127.0.0.1" not in api, f"配置里仍是回环地址：{api}"
        assert "sharecode=SHARE123" in api, f"缺平台凭据：{api}"
        assert "sub_key=SUB-KEY" in api, f"缺对外供应钥匙：{api}"
        # stdio 备选也要带凭据
        largs = d["config"]["mcpServers"]["relay-local"]["args"]
        lbase = largs[largs.index("--api") + 1]
        assert "sharecode=SHARE123" in lbase and "sub_key=" in lbase, \
            f"stdio 备选缺凭据：{lbase}"
    finally:
        app.dispose()


def test_skill_document_has_no_hardcoded_loopback(cloud_env):
    """Skill 文档里不能留死地址，否则对方照抄照用全都连不上。"""
    app = _app()
    try:
        hdr = {"host": "relay.app.workbuddy.host", "x-forwarded-proto": "https",
               "x-wb-share-code": "SHARE123"}
        r = app.handle("GET", "/api/skill", {}, b"", hdr, peer="203.0.113.9")
        body = r.body.decode("utf-8")
        assert "{{BASE}}" not in body, "占位符没被填上"
        assert "https://relay.app.workbuddy.host" in body, "Skill 里没有可达地址"
        # 除了「同机可改为」这句提示，不该再出现写死的 127.0.0.1 用法
        hits = [ln for ln in body.splitlines()
                if "127.0.0.1" in ln and "同机" not in ln and "本机" not in ln]
        assert not hits, f"Skill 里仍有写死的回环地址：{hits[:2]}"
    finally:
        app.dispose()


def test_subscription_via_gateway_header_works():
    """平台网关会剥离查询串，只下发 x-wb-share-code 头。

    订阅接口必须认这个头，否则经网关取订阅必然 403，这正是线上遇到的问题。
    """
    app = _app()
    try:
        hdr = {"host": "relay.app.workbuddy.host",
               "x-wb-share-code": "SHARE123"}
        r = app.handle("GET", "/sub", {"target": ["clash"]}, b"", hdr,
                       peer="127.0.0.1")
        assert r.status == 200, f"经网关取订阅失败：{r.status}"
        assert b"proxies" in r.body, "返回的不是订阅内容"
    finally:
        app.dispose()


def test_subscription_without_any_credential_is_rejected():
    """没凭据的外部请求仍必须被拒，不能因为放宽而漏成公开接口。"""
    app = _app()
    try:
        r = app.handle("GET", "/sub", {"target": ["clash"]}, b"", {},
                       peer="203.0.113.9")
        assert r.status == 403, f"无凭据应被拒绝，却返回 {r.status}"
    finally:
        app.dispose()


def test_presets_returns_reachable_pac(cloud_env):
    """Web 端预设里的 PAC/Go 地址要按访问来源生成。"""
    import json
    app = _app()
    try:
        hdr = {"host": "relay.app.workbuddy.host", "x-forwarded-proto": "https",
               "x-wb-share-code": "SHARE123"}
        r = app.handle("GET", "/api/webproxy/presets", {}, b"", hdr,
                       peer="203.0.113.9")
        assert r.status == 200, r.body[:200]
        d = json.loads(r.body)
        assert d["pac"].startswith("https://relay.app.workbuddy.host"), d["pac"]
        assert "sharecode=SHARE123" in d["pac"], "PAC 缺平台凭据"
    finally:
        app.dispose()


def test_share_urls_carry_credentials(cloud_env):
    """对外供应生成的订阅地址必须自带凭据，粘贴即用。"""
    import json
    app = _app()
    try:
        hdr = {"host": "relay.app.workbuddy.host", "x-forwarded-proto": "https",
               "x-wb-share-code": "SHARE123"}
        r = app.handle("GET", "/api/sub/share", {}, b"", hdr, peer="203.0.113.9")
        assert r.status == 200, r.body[:200]
        d = json.loads(r.body)
        for u in d.get("urls", []):
            assert "sharecode=SHARE123" in u["url"], f"缺平台凭据：{u['url']}"
            assert "token=" in u["url"], f"缺应用凭据：{u['url']}"
    finally:
        app.dispose()


def test_generated_urls_have_path_before_query(cloud_env):
    """拼出来的地址必须是「路径在前、查询串在后」。

    https://host?token=X/api/v1/meta  ← 参数被当成路径，一调就 404。
    这类错看起来完全正常，最难自己看出来，所以单独钉一条。
    """
    import json
    from urllib.parse import urlsplit
    app = _app()
    try:
        hdr = {"host": "relay.app.workbuddy.host", "x-forwarded-proto": "https",
               "x-wb-share-code": "SHARE123"}
        urls = []
        r = app.handle("GET", "/api/mcp/config", {}, b"", hdr, peer="203.0.113.9")
        d = json.loads(r.body)
        # MCP 主配置现在是 HTTP 直连（url 字段）；stdio 备选在 relay-local 里
        urls.append(d["config"]["mcpServers"]["relay"]["url"])
        local_args = d["config"]["mcpServers"]["relay-local"]["args"]
        urls.append(local_args[local_args.index("--api") + 1])
        r2 = app.handle("GET", "/api/webproxy/presets", {}, b"", hdr, peer="203.0.113.9")
        p2 = json.loads(r2.body)
        urls += [p2["pac"], p2["go"]]
        r3 = app.handle("GET", "/api/skill", {}, b"", hdr, peer="203.0.113.9")
        body = r3.body.decode("utf-8")
        import re
        urls += re.findall(r"https://relay\.app\.workbuddy\.host[^\s\`\"]+", body)
        assert urls, "没收集到任何地址"
        for u in urls:
            sp = urlsplit(u)
            # 凭据参数的值里若出现 /，说明凭据被插到了路径前面
            # （其它参数如 url=https://example.com 带 / 是正常的）
            if sp.query:
                for kv in sp.query.split("&"):
                    k, _, val = kv.partition("=")
                    if k in ("token", "sharecode"):
                        assert "/" not in val, f"凭据插到了路径前面：{u}"
            # 路径段里不许出现凭据（token/sharecode）
            for seg in sp.path.split("/"):
                assert "sharecode=" not in seg and "token=" not in seg, \
                    f"凭据混进了路径：{u}"
    finally:
        app.dispose()
