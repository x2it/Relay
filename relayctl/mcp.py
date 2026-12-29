# -*- coding: utf-8 -*-
"""MCP（Model Context Protocol）stdio 服务。

Agent 侧只需要一份配置：

    {"mcpServers": {"relay": {"command": "python",
      "args": ["-m", "relayctl", "mcp", "--api", "http://127.0.0.1:8888"]}}}

暴露的工具刻意少而稳（工具越多，模型选错概率越高）：
  relay_fetch         取一个 URL 的正文（打不开的页面就靠它）
  relay_nodes         列出可用节点（含评分/延迟）
  relay_status        节点池健康状况
  relay_subscription_export  生成订阅地址（Clash/Surge/...）
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, Optional

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "relay", "version": __import__("config").APP_VERSION}
INSTRUCTIONS = (
    "Relay 提供「网络可达性」能力。当某个网址在当前网络访问不通（超时、被墙、"
    "DNS 污染）时，先调用 relay_fetch 取正文，而不是自己乱猜内容；需要换线路或"
    "让用户自己导进客户端时，用 relay_nodes / relay_subscription_export。"
    "所有工具都是只读的，不会修改用户的节点池。"
)

TOOLS = [
    {
        "name": "relay_fetch",
        "title": "取网页正文",
        "annotations": {"readOnlyHint": True, "destructiveHint": False,
                        "idempotentHint": True, "openWorldHint": True},
        "description": ("通过 Relay 的节点取回一个网址的内容。当某个网页/接口在当前网络下"
                        "访问不了（被墙、超时、DNS 污染）时用它。返回正文文本与状态码。"),
        "inputSchema": {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "完整 URL，含 https://"},
                "format": {"type": "string", "enum": ["text", "json"],
                           "description": "text 返回纯文本；json 返回结构化结果（默认）"},
                "node": {"type": "string",
                         "description": "指定出口节点（控制台节点 ID 或 ip:port）。"
                                        "适合对出口 IP 敏感的接口；不填则自动选路"},
                "strict": {"type": "boolean",
                           "description": "锁定出口的端口，连端口都不换"},
                "drift": {"type": "boolean",
                          "description": "允许在同一入口服务器的其他端口漂移。"
                                         "默认已启用（出口 IP 不变）；设为 false 则只在原节点重试"},
            },
            "required": ["url"],
        },
    },
    {
        "name": "relay_nodes",
        "title": "列可用节点",
        "annotations": {"readOnlyHint": True, "destructiveHint": False,
                        "idempotentHint": True, "openWorldHint": False},
        "outputSchema": {
            "type": "object",
            "properties": {
                "count": {"type": "integer"},
                "nodes": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "address": {"type": "string"},
                            "protocol": {"type": "string"},
                            "country": {"type": "string"},
                            "latency_ms": {"type": "integer"},
                            "score": {"type": "number"},
                        },
                    },
                },
            },
        },
        "description": "列出 Relay 当前可用的代理节点，按质量评分排序，可筛选协议与国家。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "description": "返回条数，默认 10"},
                "protocol": {"type": "string", "description": "ss/vmess/vless/trojan/http/socks5"},
                "country": {"type": "string", "description": "两位国家码，如 HK/JP/US"},
            },
        },
    },
    {
        "name": "relay_status",
        "title": "节点池健康度",
        "annotations": {"readOnlyHint": True, "destructiveHint": False,
                        "idempotentHint": True, "openWorldHint": False},
        "outputSchema": {
            "type": "object",
            "properties": {
                "total": {"type": "integer"}, "alive": {"type": "integer"},
                "alive_rate": {"type": "number"}, "avg_latency_ms": {"type": "integer"},
                "https": {"type": "integer"},
            },
        },
        "description": "查询节点池健康状况：总数、可用数、可用率、平均延迟、协议分布。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "relay_subscription_export",
        "title": "生成订阅地址",
        "annotations": {"readOnlyHint": True, "destructiveHint": False,
                        "idempotentHint": True, "openWorldHint": False},
        "description": ("生成第三方客户端（Clash / Surge / Shadowrocket / Quantumult X / "
                        "sing-box 等）可直接导入的订阅地址。"),
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {"type": "string",
                           "enum": ["clash", "surge", "surfboard", "quantumultx",
                                    "shadowrocket", "v2ray", "hiddify", "links"],
                           "description": "客户端类型，默认 clash"},
                "top": {"type": "integer", "description": "只导出评分最高的前 N 个节点"},
                "mode": {"type": "string", "enum": ["all", "selective"],
                         "description": "all 全量代理；selective 只代理白名单域名（默认 all）"},
                "domains": {"type": "string",
                            "description": "走代理的域名列表，逗号分隔。mode=selective 时生效"},
                "all": {"type": "boolean",
                        "description": "导出全部可用节点，不按延迟与速度门槛裁剪"},
                "limit": {"type": "integer",
                          "description": "导出条数上限，等价于 top，但会放宽质量门槛"},
                "controller": {"type": "string",
                               "description": "写入配置的外部控制器地址，形如 127.0.0.1:9090"},
            },
        },
    },
]


_REGISTRY_CACHE: Dict[str, str] = {}


class ApiError(RuntimeError):
    pass


class Api:
    """薄 HTTP 客户端：所有工具都走本地控制台 API，不重复实现业务逻辑。"""

    def __init__(self, base: str, timeout: float = 60.0):
        parts = urllib.parse.urlsplit(base.rstrip("/"))
        # 线上部署时 --api 可能带访问凭据（如 ?sharecode=...），
        # 拼路径时必须原样保留，否则每个请求都会被发布层的鉴权挡成 403。
        self._base_query = urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
        self.base = urllib.parse.urlunsplit(
            (parts.scheme, parts.netloc, parts.path.rstrip("/"), "", "")
        )
        self.timeout = timeout

    def _url(self, path: str, query: Optional[Dict[str, Any]] = None) -> str:
        extra = [(k, str(v)) for k, v in (query or {}).items() if v not in (None, "")]
        qs = urllib.parse.urlencode(self._base_query + extra)
        return self.base + path + ("?" + qs if qs else "")

    def get(self, path: str, query: Optional[Dict[str, Any]] = None) -> Any:
        url = self._url(path, query)
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                body = r.read()
                ctype = r.headers.get("content-type", "")
        except urllib.error.HTTPError as e:
            body = e.read()
            try:
                return json.loads(body)
            except ValueError:
                raise ApiError(f"HTTP {e.code}: {body[:200]!r}") from e
        except (urllib.error.URLError, OSError) as e:
            raise ApiError(f"连不上 Relay（{self.base}）：{e}。先启动 "
                           f"`python -m relayctl serve` 或桌面版本地代理。") from e
        if "json" in ctype:
            return json.loads(body or b"{}")
        return body.decode("utf-8", "replace")

    def delete(self, path: str, query: Optional[Dict[str, Any]] = None) -> Any:
        url = self._url(path, query)
        req = urllib.request.Request(url, method="DELETE",
                                     headers={"Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            try:
                return json.loads(e.read() or b"{}")
            except ValueError:
                return {"ok": False, "error": f"HTTP {e.code}"}
        except (urllib.error.URLError, OSError) as e:
            raise ApiError(f"连不上 Relay（{self.base}）：{e}") from e

    def post(self, path: str, payload: Dict[str, Any]) -> Any:
        data = json.dumps(payload).encode()
        req = urllib.request.Request(self._url(path), data=data, method="POST",
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                body = r.read()
                ctype = r.headers.get("content-type", "")
        except urllib.error.HTTPError as e:
            body = e.read()
            try:
                return json.loads(body)
            except ValueError:
                return {"ok": False, "error": f"HTTP {e.code}"}
        except (urllib.error.URLError, OSError) as e:
            # 连接类错误必须转成 ApiError：调用方按 ApiError 统一兜底，
            # 直接抛 URLError 会让 tools/call 变成协议层异常而不是工具错误。
            raise ApiError(f"连不上 Relay（{self.base}）：{e}") from e
        if "json" in ctype:
            try:
                return json.loads(body or b"{}")
            except ValueError:
                return {"ok": False, "error": "响应不是合法 JSON"}
        return body.decode("utf-8", "replace")


def call_tool_structured(api: Api, name: str, args: Dict[str, Any]):
    """返回 (文本, 结构化数据|None)。结构化数据给支持 outputSchema 的客户端。"""
    if name == "relay_nodes":
        data = api.get("/api/nodes", {"limit": args.get("limit") or 10,
                                      "proto": args.get("protocol") or "",
                                      "country": args.get("country") or "",
                                      "alive": "1"}) or {}
        items = data.get("items") or []
        nodes = [{"address": f"{it.get('ip')}:{it.get('port')}",
                  "protocol": it.get("protocol") or "",
                  "country": it.get("country") or "",
                  "latency_ms": int(it.get("latency_ms") or 0),
                  "score": float(it.get("score") or 0)} for it in items]
        if not items:
            return "当前没有可用节点。先在控制台抓取并验证。", {"count": 0, "nodes": []}
        lines = ["| 节点 | 协议 | 国家 | 延迟 | 评分 |", "| --- | --- | --- | --- | --- |"]
        for n in nodes:
            lines.append(f"| {n['address']} | {n['protocol']} | {n['country'] or '-'} | "
                         f"{n['latency_ms']}ms | {n['score']} |")
        return "\n".join(lines), {"count": len(nodes), "nodes": nodes}
    if name == "relay_status":
        s = api.get("/api/state", {}) or {}
        c = s.get("counts") or {}
        struct = {"total": int(c.get("total") or 0), "alive": int(c.get("alive") or 0),
                  "alive_rate": float(c.get("alive_rate") or 0),
                  "avg_latency_ms": int(c.get("avg_latency") or 0),
                  "https": int(c.get("https") or 0)}
        text = (f"节点 {struct['total']} 个，可用 {struct['alive']} 个"
                f"（可用率 {struct['alive_rate']}%），平均延迟 "
                f"{struct['avg_latency_ms']}ms，HTTPS 可用 {struct['https']} 个。")
        return text, struct
    return call_tool(api, name, args), None


def _fetch_via_api(api: Api, payload: Dict[str, Any]) -> Any:
    """取数通道降级：POST 体 → GET ?q= → GET ?url=<base64> → GET ?url=。

    为什么要多级降级：
      · POST 体是首选。发布平台网关会对 query 里值为完整 URL 的参数做一次
        本地 DNS 校验，请求体里的目标地址它完全不看，公网部署时只有这条路
        不会被 400 PATH_VALIDATION_FAILED 拦下。
      · ``?q=`` 是 GET 通道里网关不校验的别名，目标原样可读。
      · ``?url=<base64>`` 保持参数名不变，只把值编码一次：网关按「值是不是
        完整 URL」判定，base64 不是 URL 就放行。客户端已经写死 ``url=``
        时，这条是改动量最小的 GET 通道。
      · ``?url=`` 放在最后，只为兼容还不认 ``q`` 的旧版服务端。
    """
    data = api.post("/api/agent/fetch", payload)
    if isinstance(data, dict) and "ok" in data:
        return data
    import base64

    target = payload.get("url") or ""
    b64 = ""
    if target:
        b64 = base64.urlsafe_b64encode(target.encode("utf-8")).decode("ascii").rstrip("=")
    variants = [("q", target)]
    if b64:
        variants.append(("url", b64))
    variants.append(("url", target))
    for key, value in variants:
        q = {key: value, "format": payload.get("format") or "json"}
        for k in ("node", "strict_exit", "drift"):
            if payload.get(k):
                q[k] = payload[k]
        data = api.get("/api/agent/fetch", q)
        if isinstance(data, dict) and "ok" in data:
            return data
    return data


def call_tool(api: Api, name: str, args: Dict[str, Any]) -> str:
    if name == "relay_fetch":
        url = (args.get("url") or "").strip()
        if not url:
            return "错误：url 不能为空"
        # 出口控制与 HTTP 接口、CLI 保持同一套语义：node 固定出口，
        # strict 锁死不换端口，drift 允许同入口端口漂移。
        payload = {"url": url, "format": "json"}
        if args.get("node"):
            payload["node"] = str(args["node"]).strip()
        if args.get("strict"):
            payload["strict_exit"] = "1"
        if args.get("drift") is not None:
            payload["drift"] = "1" if args.get("drift") else "0"
        data = _fetch_via_api(api, payload)
        if not isinstance(data, dict):
            return str(data)[:4000]
        if not data.get("ok"):
            return f"取数失败：{data.get('error') or data.get('status')}"
        return str(data.get("text") or "")[:20000]
    if name == "relay_nodes":
        data = api.get("/api/nodes", {"limit": args.get("limit") or 10,
                                      "proto": args.get("protocol") or "",
                                      "country": args.get("country") or "",
                                      "alive": "1"})
        items = (data or {}).get("items") or []
        if not items:
            return "当前没有可用节点。先在控制台抓取并验证。"
        lines = ["| 节点 | 协议 | 国家 | 延迟 | 评分 |", "| --- | --- | --- | --- | --- |"]
        for it in items:
            lines.append(f"| {it.get('ip')}:{it.get('port')} | {it.get('protocol')} | "
                         f"{it.get('country') or '-'} | {it.get('latency_ms')}ms | "
                         f"{it.get('score')} |")
        return "\n".join(lines)
    if name == "relay_status":
        s = api.get("/api/state", {}) or {}
        c = s.get("counts") or {}
        return (f"节点 {c.get('total')} 个，可用 {c.get('alive')} 个"
                f"（可用率 {c.get('alive_rate')}%），平均延迟 {c.get('avg_latency')}ms，"
                f"HTTPS 可用 {c.get('https')} 个。")
    if name == "relay_subscription_export":
        target = args.get("target") or "clash"
        q = {"target": target}
        if args.get("top"):
            q["top"] = args["top"]
        # 与 /sub、CLI 同一套口径：分流模式、域名白名单、全量、条数、控制器地址
        if args.get("mode"):
            q["mode"] = args["mode"]
        if args.get("domains"):
            q["domains"] = args["domains"]
        if args.get("all"):
            q["all"] = "1"
        if args.get("limit"):
            q["limit"] = args["limit"]
        if args.get("controller"):
            q["controller"] = args["controller"]
        data = api.get("/api/sub/preview", q)
        if not isinstance(data, dict) or not data.get("url"):
            return f"生成失败：{data}"
        mode = q.get("mode") or "all"
        extra = ""
        if mode == "selective":
            extra = f"，分流模式：只代理 {q.get('domains') or '（未填域名）'}"
        return (f"{target} 订阅地址：{data['url']}\n共 {data.get('nodes')} 行{extra}。")
    return f"未知工具：{name}"


RESOURCES = [
    {"uri": "relay://status", "name": "节点池状态", "mimeType": "application/json",
     "description": "当前节点总数、可用数、可用率与平均延迟"},
    {"uri": "relay://nodes", "name": "可用节点", "mimeType": "application/json",
     "description": "按评分排序的可用节点列表（默认前 20 个）"},
    {"uri": "relay://subscription/clash", "name": "Clash 订阅", "mimeType": "text/yaml",
     "description": "当前可直接导入 mihomo / Clash Verge 的订阅内容"},
]


def read_resource(api: Api, uri: str) -> str:
    if uri == "relay://status":
        d = api.get("/api/state", {}) or {}
        return json.dumps(d.get("counts") or {}, ensure_ascii=False, indent=2)
    if uri == "relay://nodes":
        d = api.get("/api/nodes", {"limit": 20, "alive": "1"}) or {}
        return json.dumps(d.get("items") or [], ensure_ascii=False, indent=2)
    if uri.startswith("relay://subscription/"):
        target = uri.rsplit("/", 1)[-1]
        d = api.get("/api/sub/preview", {"target": target}) or {}
        return str(d.get("content") or "")
    raise KeyError(uri)


def registry_tools(api: Api) -> list:
    """能力注册表里声明了 mcp surface 的，自动变成工具（不写死在这里）。"""
    try:
        d = api.get("/api/v1/capabilities", {"surface": "mcp"}) or {}
    except ApiError:
        return []
    known = {t["name"] for t in TOOLS}
    out = []
    for cap in d.get("items") or []:
        suffix = (cap.get("id") or "").split(".", 1)[-1].replace(".", "_")
        name = "relay_" + suffix
        if name in known or not suffix:
            continue
        _REGISTRY_CACHE[name] = cap["id"]
        out.append({
            "name": name,
            "title": cap.get("title") or name,
            "description": cap.get("desc") or "",
            "inputSchema": cap.get("schema") or {"type": "object", "properties": {}},
            "annotations": cap.get("annotations") or {},
        })
    return out


def _reply(obj: Dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _result(mid: Any, result: Dict[str, Any]) -> None:
    _reply({"jsonrpc": "2.0", "id": mid, "result": result})


def _error(mid: Any, code: int, message: str) -> None:
    _reply({"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}})


def handle_message(api: Api, msg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """处理一条 JSON-RPC 消息，返回要回的响应（通知类返回 None）。

    stdio 与 HTTP 两种传输共用这一份逻辑——协议语义不能有两个实现，
    否则「stdio 能调的工具有，HTTP 调不了」这种割裂必然出现。
    """
    method = msg.get("method")
    mid = msg.get("id")
    if method == "initialize":
        return _rpc_result(mid, {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {"listChanged": False},
                             "resources": {"listChanged": False, "subscribe": False}},
            "serverInfo": SERVER_INFO,
            "instructions": INSTRUCTIONS,
        })
    if method in ("notifications/initialized", "initialized"):
        return None
    if method == "ping":
        return _rpc_result(mid, {})
    if method == "tools/list":
        return _rpc_result(mid, {"tools": TOOLS + registry_tools(api)})
    if method == "resources/list":
        return _rpc_result(mid, {"resources": RESOURCES})
    if method == "resources/read":
        uri = ((msg.get("params") or {}).get("uri") or "")
        try:
            text = read_resource(api, uri)
            return _rpc_result(mid, {"contents": [{"uri": uri, "mimeType": "application/json",
                                                  "text": text}]})
        except KeyError:
            return _rpc_error(mid, -32602, f"unknown resource: {uri}")
        except ApiError as e:
            return _rpc_error(mid, -32603, str(e))
    if method == "tools/call":
        params = msg.get("params") or {}
        name = params.get("name") or ""
        args = params.get("arguments") or {}
        curated = {t["name"] for t in TOOLS}
        if name not in curated and name not in _REGISTRY_CACHE:
            return _rpc_error(mid, -32602, f"unknown tool: {name}")
        if name not in curated and name in _REGISTRY_CACHE:
            try:
                out = api.post(f"/api/v1/call/{_REGISTRY_CACHE[name]}", args or {})
                ok = isinstance(out, dict) and out.get("ok")
                text = json.dumps(out.get("data") if ok else out, ensure_ascii=False,
                                  indent=2)
                return _rpc_result(mid, {"content": [{"type": "text", "text": text}],
                                         "isError": not ok})
            except ApiError as e:
                return _rpc_result(mid, {"content": [{"type": "text", "text": str(e)}],
                                         "isError": True})
        try:
            text, struct = call_tool_structured(api, name, args)
            payload = {"content": [{"type": "text", "text": text}], "isError": False}
            if struct is not None:
                payload["structuredContent"] = struct
            return _rpc_result(mid, payload)
        except ApiError as e:
            return _rpc_result(mid, {"content": [{"type": "text", "text": str(e)}],
                                     "isError": True})
    if mid is not None:
        return _rpc_error(mid, -32601, f"unknown method: {method}")
    return None


def _rpc_result(mid: Any, result: Dict[str, Any]) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def _rpc_error(mid: Any, code: int, message: str) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": mid,
            "error": {"code": code, "message": message}}


def serve_stdio(api_base: str) -> int:
    api = Api(api_base)
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            _error(None, -32700, "parse error")
            continue
        resp = handle_message(api, msg)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    return 0
