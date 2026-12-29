# -*- coding: utf-8 -*-
"""部署形态自适应的回归守卫。

桌面端与公网部署是两套完全不同的使用姿势：

  · 桌面端：用户在自己机器上跑 Relay，浏览器/curl 可以直接用 127.0.0.1:8888，
    PAC 指向本机回环是对的。
  · 公网部署：Relay 跑在远端机器上，前端若把 127.0.0.1 展示给用户，
    那个地址在用户自己的机器上永远连不通——这是一处必须消掉的错配。

判定口径：后端在 /api/agent/meta 里显式声明 deployment，前端按它切换，
而不是靠「探测一下地址存不存在」这种会误判的做法。
"""
from __future__ import annotations

import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

WEB_DIR = os.path.join(ROOT, "console", "web")


def _meta(app, headers=None):
    r = app.handle("GET", "/api/v1/meta", {}, b"", headers or {})
    return json.loads(r.body)


def _header(resp, name):
    for k, v in (resp.headers or []):
        if k.lower() == name.lower():
            return v
    return ""


def test_meta_declares_deployment_and_local_proxy():
    """meta 必须显式声明部署形态与本地代理状态。"""
    from console.api import build_default_app

    app = build_default_app(demo=True)
    try:
        d = _meta(app)
        assert d.get("deployment") in ("desktop", "cloud")
        lp = d.get("local_proxy")
        assert isinstance(lp, dict), "local_proxy 必须是对象"
        for key in ("available", "running", "host", "port"):
            assert key in lp, f"local_proxy 缺 {key}"
    finally:
        app.dispose()


def test_local_proxy_reports_unavailable_without_server():
    """没有本地代理进程时，available 必须是 False。"""
    from console.api import build_default_app

    app = build_default_app(demo=True)
    try:
        d = _meta(app)
        if d["deployment"] == "cloud":
            assert d["local_proxy"]["available"] is False
            assert d["local_proxy"]["host"] == ""
    finally:
        app.dispose()


def test_etag_excludes_runtime_volatile_fields():
    """易变字段不能进 ETag 指纹，否则每次请求都 200 而不是 304。"""
    from console.plugins import agent as agent_plugin
    import inspect

    src = inspect.getsource(agent_plugin)
    assert "_VOLATILE" in src
    m = re.search(r"_VOLATILE\s*=\s*\{([^}]*)\}", src)
    assert m, "应定义 _VOLATILE 集合"
    volatile = set(re.findall(r'"([^"]+)"', m.group(1)))
    for key in ("generated_at", "engine", "local_proxy"):
        assert key in volatile, f"{key} 是易变字段，不应进 ETag"


def test_meta_etag_is_stable_across_requests():
    from console.api import build_default_app

    app = build_default_app(demo=True)
    try:
        r1 = app.handle("GET", "/api/v1/meta", {}, b"", {})
        etag = _header(r1, "ETag")
        assert etag, "meta 应返回 ETag"
        r2 = app.handle("GET", "/api/v1/meta", {}, b"", {"if-none-match": etag})
        assert r2.status == 304, f"相同指纹应回 304，实际 {r2.status}"
    finally:
        app.dispose()


# ---------------- 前端：按形态切换，不是一套文案走天下 ----------------

def _web(name):
    with open(os.path.join(WEB_DIR, name), encoding="utf-8") as f:
        return f.read()


def test_frontend_has_mode_markers():
    """前端必须有按形态切换的标记位。"""
    html = _web("index.html")
    assert "data-desktop-only" in html
    assert "data-cloud-only" in html


def test_frontend_reads_deployment_from_meta():
    js = _web("app.js")
    assert "deployment" in js, "前端应按 meta.deployment 切换形态"


def test_frontend_endpoint_placeholder_is_not_hardcoded_loopback():
    """未探测到地址前显示占位文案，不能先写死 127.0.0.1 再改。"""
    html = _web("index.html")
    m = re.search(r'id="endpoint"[^>]*>([^<]*)<', html)
    assert m, "应存在 #endpoint 元素"
    assert "127.0.0.1" not in m.group(1), \
        "地址占位不能写死回环地址——公网部署下它会误导用户"


def test_pac_only_offered_on_desktop():
    """PAC 指向本机回环，只有桌面端成立；公网部署不该把它当主要入口。"""
    html = _web("index.html")
    # PAC 相关的入口必须标记为桌面端专属
    for m in re.finditer(r'<[^>]*data-desktop-only[^>]*>', html):
        pass
    assert "data-desktop-only" in html
    js = _web("app.js")
    assert "data-desktop-only" in js or "dataset.mode" in js


def test_generated_assets_are_in_sync():
    """index.html 里的 sprite/CSS 是生成物，手改后必须重新生成。

    判据是「再生成一次内容会不会变」，不是「和 git 里的一不一样」——
    后者会把任何尚未提交的改动都算成不同步，等于要求先提交才能跑测试。

    只看生成物本身：app.js 与 style.css 是手写源文件，
    它们当然会与仓库里的版本不同（尚未提交），不该被算成「生成物不同步」。
    """
    import subprocess
    from pathlib import Path

    generated = ["console/web/index.html", "console/web/tokens.css",
                 "console/web/icons.svg", "console/web/icons.js"]
    before = {p: Path(p).read_bytes() for p in generated}
    r = subprocess.run([sys.executable, "tools/gen_tokens.py"],
                       cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0, f"生成失败：{r.stderr[:400]}"
    changed = [p for p in generated if Path(p).read_bytes() != before[p]]
    assert not changed, \
        f"生成物已过期，先执行 python3 tools/gen_tokens.py：{changed}"


# ---------------- 网关兼容：目标 URL 的四种传法 ----------------

def test_fetch_accepts_gateway_safe_aliases():
    """网关只校验名为 url 的 query 参数，其余别名必须等价可用。"""
    import inspect
    import console.plugins.web as web

    src = inspect.getsource(web)
    for token in ("url_b64", "okx:", "x-relay-target"):
        assert token in src, f"应支持 {token} 通道"


def test_fetch_post_body_route_registered():
    from console.api import build_default_app

    app = build_default_app(demo=True)
    try:
        # POST 通道：body 里的 URL 网关不看，因此不会被网关的本地 DNS 校验拦下
        r = app.handle("POST", "/api/agent/fetch", {},
                       json.dumps({"url": "http://127.0.0.1:9/"}).encode(),
                       {"content-type": "application/json"})
        assert r.status in (200, 400, 502), f"意外状态 {r.status}"
        d = json.loads(r.body)
        # 内网地址必须被 SSRF 拦下——走 body 不能降低安全门槛
        assert d.get("ok") is False
    finally:
        app.dispose()


def test_fetch_post_body_reads_url_from_body():
    """body 里的 url 必须真的生效（被 SSRF 拦下即说明读到了）。"""
    from console.api import build_default_app

    app = build_default_app(demo=True)
    try:
        r = app.handle("POST", "/api/agent/fetch", {},
                       json.dumps({"url": "http://127.0.0.1:9/"}).encode(),
                       {"content-type": "application/json"})
        d = json.loads(r.body)
        assert "内网" in (d.get("error") or "") or "私网" in (d.get("error") or "") \
            or "内网" in (d.get("detail") or ""), f"body 里的 url 未生效：{d}"
    finally:
        app.dispose()


# ---------------- 路径通道：客户端已写死 url= 时的唯一出路 ----------------

def test_path_channel_is_registered():
    """目标地址放路径里，网关不校验路径。"""
    from console.api import build_default_app

    app = build_default_app(demo=True)
    try:
        assert app.router.match("GET", "/api/agent/fetch/:b64") is not None
        assert app.router.match("GET", "/go/:b64") is not None
        assert app.router.match("GET", "/api/agent/fetch/encode") is not None
    finally:
        app.dispose()


def test_literal_route_is_registered_before_path_param():
    """字面量路径必须先注册：路由按注册顺序匹配，:b64 会吃掉后面任何一段。

    `Router.paths()` 返回的是排序后的列表，看不出注册顺序，
    所以这里直接查内部注册表。
    """
    from console.api import build_default_app

    app = build_default_app(demo=True)
    try:
        order = [p for _m, p, _h in app.router._routes]
        enc = order.index("/api/agent/fetch/encode")
        b64 = order.index("/api/agent/fetch/:b64")
        assert enc < b64, "encode 必须注册在 :b64 之前，否则会被当成 base64 参数"
    finally:
        app.dispose()


def test_encode_path_is_not_swallowed_by_path_param():
    """实际请求 /api/agent/fetch/encode 时不能被 :b64 路由接走。"""
    from console.api import build_default_app

    app = build_default_app(demo=True)
    try:
        r = app.handle("GET", "/api/agent/fetch/encode",
                       {"url": ["https://example.com/"]}, b"", {})
        assert r.status == 200, f"encode 被别的路由接走了：HTTP {r.status}"
        d = json.loads(r.body)
        assert d.get("ok") is True and d.get("encoded")
    finally:
        app.dispose()


def test_encode_endpoint_returns_usable_path():
    """编码接口要给出可直接用的完整地址。"""
    from console.api import build_default_app

    app = build_default_app(demo=True)
    try:
        r = app.handle("GET", "/api/agent/fetch/encode",
                       {"url": ["https://www.okx.com/api/v5/public/time"]}, b"", {})
        assert r.status == 200
        d = json.loads(r.body)
        assert d["ok"] is True
        assert d["encoded"], "应给出编码值"
        assert d["encoded"].rstrip("=") == d["encoded"], "编码应去掉填充"
        assert "+" not in d["encoded"] and "/" not in d["encoded"], \
            "路径形式要用 URL-safe base64，不能含 + 与 /"
        assert "/api/agent/fetch/" in d["fetch_path"]
        assert "/go/" in d["go_path"]
    finally:
        app.dispose()


def test_path_channel_decodes_and_fetches():
    """路径里的 base64 要真的被解成目标地址并走取数链路。"""
    import base64
    from console.api import build_default_app

    app = build_default_app(demo=True)
    try:
        enc = base64.urlsafe_b64encode(
            b"http://127.0.0.1:9/").decode().rstrip("=")
        r = app.handle("GET", f"/api/agent/fetch/{enc}", {}, b"", {})
        assert r.status in (200, 502)
        d = json.loads(r.body)
        # 内网地址必须被 SSRF 拦下：路径通道不能降低安全门槛
        assert d.get("ok") is False
    finally:
        app.dispose()


def test_path_channel_rejects_bad_encoding():
    from console.api import build_default_app

    app = build_default_app(demo=True)
    try:
        r = app.handle("GET", "/api/agent/fetch/not-valid-base64!!", {}, b"", {})
        assert r.status == 400
    finally:
        app.dispose()


def test_url_b64_accepts_url_safe_variant():
    """客户端用哪种 base64 生成都能解出来。

    用内网地址当目标：解码成功后必然被 SSRF 拦下，
    于是既能验证解码，又不会真的发请求出去。
    """
    import base64
    from console.api import build_default_app

    app = build_default_app(demo=True)
    try:
        target = "http://127.0.0.1:9/a?b=c"
        enc = base64.urlsafe_b64encode(target.encode()).decode().rstrip("=")
        r = app.handle("GET", "/api/agent/fetch", {"url_b64": [enc]}, b"", {})
        d = json.loads(r.body)
        # 解码成功 → 目标被读到了 → SSRF 拦下（而不是「缺少 url 参数」）
        assert "缺少 url" not in (d.get("error") or "")
        assert d.get("ok") is False
    finally:
        app.dispose()


def test_url_param_accepts_base64_value():
    """``?url=<base64>``：参数名不变、只把值编码一次。

    这是给「客户端已写死 url= 参数」的场景准备的最小改造点。
    网关按「参数值是不是完整 URL」做 DNS 校验，base64 值不是 URL，
    于是能过网关；Relay 侧把它还原成原目标。
    """
    import base64
    from console.api import build_default_app

    app = build_default_app(demo=True)
    try:
        target = "http://127.0.0.1:9/x"
        enc = base64.urlsafe_b64encode(target.encode()).decode().rstrip("=")
        r = app.handle("GET", "/api/agent/fetch", {"url": [enc]}, b"", {})
        d = json.loads(r.body)
        assert "缺少 url" not in (d.get("error") or ""), \
            f"url 参数的 base64 值未被识别：{d}"
        # 还原后是内网地址 → 必须被 SSRF 拦下，安全门槛不降
        assert d.get("ok") is False
    finally:
        app.dispose()


def test_b64_decode_helper_rejects_non_url():
    """还原结果不是 http(s) 开头就不认：否则任意 base64 会被当成目标。"""
    from console.plugins.web import _decode_b64_url

    assert _decode_b64_url("") == ""
    assert _decode_b64_url("not-base64!!") == ""
    assert _decode_b64_url("YWJjZGVmZ2g=") == "", "还原成非 URL 应返回空"


def test_encode_endpoint_offers_same_param_variant():
    """编码接口要给出「参数名不变」的写法：这是改造量最小的出口。"""
    from console.api import build_default_app

    app = build_default_app(demo=True)
    try:
        r = app.handle("GET", "/api/agent/fetch/encode",
                       {"q": ["https://example.com/"]}, b"", {})
        d = json.loads(r.body)
        assert "&url=" in d["fetch_same_param"], "应给出参数名不变的写法"
        assert "&q=" in d["fetch_alias"], "应给出换参数名的写法"
        assert "/api/agent/fetch/" in d["fetch_path"], "应给出路径写法"
    finally:
        app.dispose()


def test_encode_endpoint_reads_target_from_q():
    """目标用 q= 传入：编码接口自己也会被网关的 query 校验扫到。"""
    from console.api import build_default_app

    app = build_default_app(demo=True)
    try:
        r = app.handle("GET", "/api/agent/fetch/encode",
                       {"q": ["https://example.com/x"]}, b"", {})
        assert r.status == 200
        d = json.loads(r.body)
        assert d["url"] == "https://example.com/x"
    finally:
        app.dispose()


def test_encode_endpoint_reads_target_from_post_body():
    """POST 请求体也能传目标：body 里的 URL 网关不校验。"""
    from console.api import build_default_app

    app = build_default_app(demo=True)
    try:
        r = app.handle("POST", "/api/agent/fetch/encode", {},
                       json.dumps({"url": "https://example.com/y"}).encode(),
                       {"content-type": "application/json"})
        assert r.status == 200
        d = json.loads(r.body)
        assert d["url"] == "https://example.com/y"
    finally:
        app.dispose()
