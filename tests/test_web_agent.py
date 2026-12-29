# -*- coding: utf-8 -*-
"""Web 端代理 + 可验证节点包 + Agent 接口的测试。

不依赖外网：用一个本地桩代理冒充「上游节点」，验证真实的 HTTP 往返、
链接改写、SSRF 拦截、签名与篡改检测、MCP 工具调用。
"""
from __future__ import annotations

import base64
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from core import identity as ident
from core import webproxy as wp


# ---------------------------------------------------------------- 桩代理
class _Origin(BaseHTTPRequestHandler):
    """冒充目标站点：返回带相对/绝对链接的 HTML。"""
    protocol_version = "HTTP/1.1"

    def do_GET(self):  # noqa: N802
        body = (b"<html><head><title>t</title></head><body>"
                b"<a href=\"/next?a=1\">rel</a>"
                b"<a href=\"https://other.example/x\">abs</a>"
                b"<img src=\"pic.png\">"
                b"<a href=\"#top\">hash</a>"
                b"<a href=\"javascript:void(0)\">js</a>"
                b"</body></html>")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


class _Proxy(BaseHTTPRequestHandler):
    """冒充 Relay 的本地代理：把绝对 URI 转发给 origin，模拟节点转发。"""
    protocol_version = "HTTP/1.1"
    origin_port = 0

    def do_GET(self):  # noqa: N802
        import http.client
        from urllib.parse import urlsplit
        u = urlsplit(self.path)
        conn = http.client.HTTPConnection("127.0.0.1", self.origin_port, timeout=5)
        conn.request("GET", u.path or "/", headers={"Host": u.netloc})
        resp = conn.getresponse()
        body = resp.read()
        self.send_response(resp.status)
        self.send_header("Content-Type", resp.getheader("Content-Type", "text/html"))
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        conn.close()

    def log_message(self, *a):
        pass


@pytest.fixture()
def servers():
    origin = ThreadingHTTPServer(("127.0.0.1", 0), _Origin)
    threading.Thread(target=origin.serve_forever, daemon=True).start()
    proxy = ThreadingHTTPServer(("127.0.0.1", 0), _Proxy)
    _Proxy.origin_port = origin.server_address[1]
    threading.Thread(target=proxy.serve_forever, daemon=True).start()
    yield origin.server_address[1], proxy.server_address[1]
    origin.shutdown()
    proxy.shutdown()


def test_fetch_through_proxy(servers):
    origin_port, proxy_port = servers
    web = wp.WebProxy(proxy_addr=lambda: ("127.0.0.1", proxy_port),
                      allow_private=True)
    r = web.fetch(f"http://127.0.0.1:{origin_port}/")
    assert r.ok and r.status == 200
    assert "<html>" in r.text


def test_rewrite_links(servers):
    origin_port, proxy_port = servers
    web = wp.WebProxy(proxy_addr=lambda: ("127.0.0.1", proxy_port),
                      allow_private=True)
    url = f"http://127.0.0.1:{origin_port}/dir/page.html"
    r = web.fetch(url)
    html = web.rewrite_html(r.text, url, cred="sharecode=SC1&sub_key=K1")
    # 目标地址放路径里：发布平台网关会校验 query 里值为完整 URL 的参数，
    # 路径不校验，所以指向自己的链接不能带 url= query。
    assert "/go?url=" not in html
    assert "/go/raw?url=" not in html
    assert "/go/" in html
    assert "/go/raw/" in html
    # 凭据必须带上：浏览器加载每个资源是独立请求，网关对每个请求校验凭据
    assert "sharecode=SC1" in html
    assert "sub_key=K1" in html
    # 相对地址被解析成绝对地址后编码进路径，末尾能还原出来
    seg = html.split("/go/raw/", 1)[1].split('"', 1)[0].split("?", 1)[0]
    assert wp.decode_target(seg).endswith("/dir/pic.png")
    assert 'href="#top"' in html      # 锚点不动
    assert "javascript:void(0)" in html
    assert "<base href=" in html
    assert "经 Relay 代理" in html


def test_rewrite_links_roundtrip_to_original_url(servers):
    """路径末段必须能还原出原始地址，否则改写出来的链接点不动。"""
    origin_port, proxy_port = servers
    web = wp.WebProxy(proxy_addr=lambda: ("127.0.0.1", proxy_port),
                      allow_private=True)
    url = f"http://127.0.0.1:{origin_port}/dir/pic.png"
    r = web.fetch(url)
    html = web.rewrite_html(r.text, url)
    assert "/go/raw/" in html
    seg = html.split("/go/raw/", 1)[1].split('"', 1)[0].split("?", 1)[0]
    assert wp.decode_target(seg) == url


def test_ssrf_guard():
    web = wp.WebProxy()
    r = web.fetch("http://127.0.0.1:9/")
    assert not r.ok and "内网" in r.error
    r = web.fetch("http://10.0.0.1/")
    assert not r.ok
    r = web.fetch("ftp://example.com/")
    assert not r.ok and "http" in r.error


def test_decode_gbk():
    body = "<html>中文</html>".encode("gb18030")
    assert "中文" in wp.decode_body(body, "text/html; charset=gb2312")


def test_pac_script():
    pac = wp.pac_script("127.0.0.1", 8888)
    assert "PROXY 127.0.0.1:8888" in pac and "FindProxyForURL" in pac


# ---------------------------------------------------------------- 身份/签名
def test_ed25519_rfc8032_vectors():
    seed = bytes.fromhex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919"
                         "703bac031cae7f60")
    pub = ident.public_key(seed)
    assert pub.hex() == ("d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325a"
                         "f021a68f707511a")
    sig = ident.sign(seed, b"")
    assert sig.hex() == ("e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e0"
                         "65224901555fb8821590a33bacc61e39701cf9b46bd25bf5f059"
                         "5bbe24655141438e7a100b")
    assert ident.verify(pub, b"", sig)
    assert not ident.verify(pub, b"x", sig)


def test_bundle_sign_verify_and_tamper():
    seed = ident.new_seed()
    nodes = [{"ip": "1.1.1.1", "port": 443, "protocol": "vless", "alive": True,
              "latency_ms": 80, "config": {"id": "u"}},
             {"ip": "2.2.2.2", "port": 80, "protocol": "http", "alive": True,
              "latency_ms": 200}]
    b = ident.build_bundle(nodes, seed, name="tester")
    assert b["count"] == 2
    ok, reason = ident.verify_bundle(b)
    assert ok, reason

    b2 = json.loads(json.dumps(b))
    b2["nodes"][0]["ip"] = "9.9.9.9"
    ok, reason = ident.verify_bundle(b2)
    assert not ok and "哈希" in reason

    b3 = json.loads(json.dumps(b))
    b3["publisher"] = "evil"
    ok, reason = ident.verify_bundle(b3)
    assert not ok and "签名" in reason


def test_merge_bundle_dedup():
    seed = ident.new_seed()
    bundle = ident.build_bundle(
        [{"ip": "1.1.1.1", "port": 443, "protocol": "vless", "alive": True},
         {"ip": "3.3.3.3", "port": 80, "protocol": "http", "alive": True}], seed)
    local = [{"ip": "1.1.1.1", "port": 443, "protocol": "vless", "alive": True,
              "latency_ms": 10}]
    merged, stats = ident.merge_bundle(local, bundle)
    assert stats == {"added": 1, "dup": 1, "total": 2}
    assert merged[0]["latency_ms"] == 10          # 本机观测不被覆盖
    assert merged[1]["source"].startswith("peer:")


# ---------------------------------------------------------------- API/MCP
@pytest.fixture()
def app(tmp_path, monkeypatch):
    from console.api import build_default_app
    import config
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path), raising=False)
    a = build_default_app(demo=True)
    yield a
    a.dispose()


def call(app, method, path, query=None, body=None):
    data = b"" if body is None else (body if isinstance(body, bytes)
                                     else json.dumps(body).encode())
    return app.handle(method, path, query or {}, data, {})


def test_meta_lists_capabilities(app):
    d = json.loads(call(app, "GET", "/api/v1/meta").body)
    assert d["schema"] == "relay.api.v1"
    assert {"webproxy", "federation", "mcp"} <= set(d["capabilities"])
    assert d["fingerprint"]


def test_pac_and_presets(app):
    r = call(app, "GET", "/pac")
    assert r.status == 200 and b"FindProxyForURL" in r.body
    d = json.loads(call(app, "GET", "/api/webproxy/presets").body)
    assert len(d["items"]) >= 4 and d["pac"].endswith("/pac")


def test_federation_roundtrip(app):
    mine = call(app, "GET", "/api/v1/federation/bundle", {"limit": ["5"]})
    bundle = json.loads(mine.body)
    assert bundle["count"] == 5
    ok, _ = ident.verify_bundle(bundle)
    assert ok

    # 自己导自己：全部命中重复
    d = json.loads(call(app, "POST", "/api/v1/federation/exchange",
                        body={"bundle": bundle}).body)
    assert d["ok"] and d["added"] == 0 and d["dup"] == 5

    # 篡改包必须被拒
    bad = json.loads(mine.body)
    bad["nodes"][0]["port"] = 1
    r = call(app, "POST", "/api/v1/federation/exchange", body={"bundle": bad})
    assert r.status == 400 and "哈希" in json.loads(r.body)["error"]


def test_agent_fetch_rejects_private(app):
    d = json.loads(call(app, "GET", "/api/agent/fetch",
                        {"url": ["http://127.0.0.1:9/"]}).body)
    assert d["ok"] is False and "内网" in d["error"]


def test_skill_doc_served(app):
    r = call(app, "GET", "/api/skill")
    assert r.status == 200 and b"relay_fetch" in r.body


def test_mcp_tools_call_via_api(tmp_path, monkeypatch):
    """MCP 的工具实现走 HTTP；这里用内存 API 替身验证参数与输出格式。"""
    from relayctl import mcp
    import config
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path), raising=False)
    from console.api import build_default_app
    a = build_default_app(demo=True)
    payload = json.loads(a.handle("GET", "/api/state", {}, b"", {}).body)

    class FakeApi:
        def get(self, path, query=None):
            if path == "/api/state":
                return payload
            if path == "/api/nodes":
                return json.loads(a.handle("GET", "/api/nodes", {"limit": ["2"]},
                                           b"", {}).body)
            if path == "/api/agent/fetch":
                return {"ok": False, "error": "内网地址"}
            if path == "/api/sub/preview":
                return json.loads(a.handle("GET", "/api/sub/preview",
                                           {"target": ["clash"]}, b"", {}).body)
            raise AssertionError(path)

        def post(self, path, payload=None):
            if path == "/api/agent/fetch":
                return {"ok": False, "error": "内网地址"}
            raise AssertionError(path)

    text = mcp.call_tool(FakeApi(), "relay_status", {})
    assert "可用率" in text
    table = mcp.call_tool(FakeApi(), "relay_nodes", {"limit": 2})
    assert "| 节点 |" in table
    assert "取数失败" in mcp.call_tool(FakeApi(), "relay_fetch", {"url": "http://x/"})
    assert "订阅地址" in mcp.call_tool(FakeApi(), "relay_subscription_export", {"target": "clash"})
    a.dispose()


def test_mcp_protocol_smoke(tmp_path, monkeypatch):
    """stdio 协议层：initialize / tools/list / tools/call 的报文结构。"""
    from relayctl import mcp
    import io
    import sys
    import config
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path), raising=False)

    msgs = "\n".join([
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
    ]) + "\n"
    stdin, stdout = sys.stdin, sys.stdout
    sys.stdin = io.StringIO(msgs)
    sys.stdout = io.StringIO()
    try:
        mcp.serve_stdio("http://127.0.0.1:9")
        out = sys.stdout.getvalue().splitlines()
    finally:
        sys.stdin, sys.stdout = stdin, stdout
    parsed = [json.loads(x) for x in out]
    assert parsed[0]["result"]["protocolVersion"] == mcp.PROTOCOL_VERSION
    assert parsed[1]["result"]["tools"][0]["name"] == "relay_fetch"


def test_base64_import_of_links(app):
    """导入页面的 base64 订阅能力没被 web 改动破坏。"""
    links = "ss://YWVzLTI1Ni1nY206cHc@1.2.3.4:443#HK"
    enc = base64.b64encode(links.encode()).decode()
    d = json.loads(call(app, "POST", "/api/import", body={"text": enc}).body)
    assert d["count"] >= 1


def test_health_and_openapi(app):
    h = json.loads(call(app, "GET", "/api/v1/health").body)
    from config import APP_VERSION
    assert h["status"] == "ok" and h["version"] == APP_VERSION
    spec = json.loads(call(app, "GET", "/api/v1/openapi.json").body)
    assert spec["openapi"].startswith("3.")
    assert "/api/agent/fetch" in spec["paths"]
    assert "webproxy" in spec["x-relay-capabilities"]


def test_meta_etag_304(app):
    r = call(app, "GET", "/api/v1/meta")
    tag = dict(r.headers)["ETag"]
    r2 = app.handle("GET", "/api/v1/meta", {}, b"", {"if-none-match": tag})
    assert r2.status == 304 and not r2.body


def test_mcp_annotations_and_resources(app):
    from relayctl import mcp
    for tool in mcp.TOOLS:
        assert tool["title"]
        ann = tool["annotations"]
        assert ann["readOnlyHint"] is True and ann["destructiveHint"] is False
    assert {r["uri"] for r in mcp.RESOURCES} >= {"relay://status", "relay://nodes"}

    class FakeApi:
        def get(self, path, query=None):
            if path == "/api/state":
                return {"counts": {"total": 3, "alive": 2, "alive_rate": 66.7,
                                   "avg_latency": 100, "https": 2}}
            if path == "/api/nodes":
                return {"items": [{"ip": "1.1.1.1", "port": 443, "protocol": "ss",
                                   "country": "JP", "latency_ms": 40, "score": 99}]}
            if path == "/api/sub/preview":
                return {"content": "proxies:\n", "nodes": 1, "url": "http://x/sub"}
            raise AssertionError(path)

    text, struct = mcp.call_tool_structured(FakeApi(), "relay_status", {})
    assert struct["total"] == 3 and "可用率" in text
    text2, struct2 = mcp.call_tool_structured(FakeApi(), "relay_nodes", {"limit": 1})
    assert struct2["count"] == 1 and "| 节点 |" in text2
    assert "proxies" in mcp.read_resource(FakeApi(), "relay://subscription/clash")
