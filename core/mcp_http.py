# -*- coding: utf-8 -*-
"""MCP over HTTP（Streamable HTTP 传输）。

为什么需要：原来的 MCP 只有 stdio 传输——客户端必须能在本机跑
``python -m relayctl mcp`` 才能用。部署在服务器上的 Relay 就没法让
外部 Agent（Claude Desktop / Cursor / WorkBuddy）零依赖接进来：
配置里写的 cwd 指向服务端目录，对方机器上根本不存在。

HTTP 传输把这个限制去掉：MCP 端点就挂在 Relay 自己的 HTTP 服务上，
外部 Agent 填一个 URL 就能用，不需要装任何东西、不需要跑任何进程。

协议（2025-03-26 / 2024-11-05 通用形态）：
  POST /mcp           传 JSON-RPC 消息
      · body 是单个消息对象 → 直接回一个 JSON 响应
      · body 是消息数组   → 逐个处理，回数组
  GET  /mcp           开一条 SSE 流（心跳 + 服务端主动消息）
  DELETE /mcp         结束会话

鉴权：走 Relay 自己的那套（query token / Authorization / 平台凭据），
由调用方把凭据放在 URL 或请求头里——MCP 客户端普遍支持带 query 的 URL。
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

MCP_PATH = "/mcp"
MCP_SSE_PATH = "/mcp/sse"


def _json_rpc_result(mid: Any, result: Dict[str, Any]) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def _json_rpc_error(mid: Any, code: int, message: str) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": mid,
            "error": {"code": code, "message": message}}


class _InternalApi:
    """直接调同一进程里的 Relay API，不走网络。

    为什么要内部直调：HTTP 传输的 MCP 端点就在 Relay 自己身上，
    再用 HTTP 调回自己是绕一圈——既慢，又会把「协议猜错」变成
    「连不上 Relay（https://127.0.0.1:8820）：WRONG_VERSION_NUMBER」
    这种看着像服务挂了的怪错。

    内部直调没有这些问题，也没有 SSRF 面（目标 URL 由 Relay 自己校验）。
    """

    def __init__(self, app, query: Dict[str, List[str]],
                 headers: Dict[str, str]):
        self._app = app
        self._query = {k: (v[0] if isinstance(v, (list, tuple)) and v else "")
                       for k, v in (query or {}).items()}
        self._headers = dict(headers or {})

    def _call(self, method: str, path: str,
              query: Optional[Dict[str, str]] = None) -> Any:
        from console.api import json_res  # noqa: F401 - 确保模块可加载
        q = dict(self._query)
        for k, v in (query or {}).items():
            if v not in (None, ""):
                q[k] = str(v)
        # 内部调用统一按本机处理（peer 用回环），凭据仍走正常校验
        resp = self._app.handle(method, path, {k: [v] for k, v in q.items()},
                                b"", self._headers, peer="127.0.0.1")
        import json as _json
        body = resp.body or b""
        try:
            return _json.loads(body.decode("utf-8"))
        except Exception:  # noqa: BLE001
            return body.decode("utf-8", "replace")

    def get(self, path: str, query: Optional[Dict[str, str]] = None) -> Any:
        return self._call("GET", path, query)

    def post(self, path: str, payload: Optional[Dict[str, Any]] = None) -> Any:
        import json as _json
        body = _json.dumps(payload or {}, ensure_ascii=False).encode("utf-8")
        q = dict(self._query)
        resp = self._app.handle("POST", path, {k: [v] for k, v in q.items()},
                                body, {**self._headers, "content-type": "application/json"},
                                peer="127.0.0.1")
        try:
            return _json.loads((resp.body or b"").decode("utf-8"))
        except Exception:  # noqa: BLE001
            return (resp.body or b"").decode("utf-8", "replace")

    def delete(self, path: str, query: Optional[Dict[str, str]] = None) -> Any:
        return self._call("DELETE", path, query)


def handle_mcp_request(body: bytes, query: Dict[str, List[str]],
                       headers: Dict[str, str], app=None) -> Optional[tuple]:
    """处理一次 MCP HTTP 请求。

    返回 (status, content_type, payload_bytes, extra_headers)；
    payload 为 None 表示这是通知（无响应体）。
    """
    try:
        msg = json.loads(body.decode("utf-8") or "{}")
    except Exception:  # noqa: BLE001
        return (400, "application/json; charset=utf-8",
                json.dumps(_json_rpc_error(None, -32700, "parse error")).encode("utf-8"),
                [])

    from relayctl.mcp import handle_message

    if app is not None:
        api = _InternalApi(app, query, headers)
    else:
        from relayctl.mcp import Api
        api = Api(_api_base(query, headers))

    # 批量（JSON-RPC 数组）
    if isinstance(msg, list):
        if not msg:
            return (400, "application/json; charset=utf-8",
                    json.dumps(_json_rpc_error(None, -32600, "empty batch")).encode("utf-8"),
                    [])
        out: List[Dict[str, Any]] = []
        for one in msg:
            if not isinstance(one, dict):
                continue
            resp = handle_message(api, one)
            if resp is not None:
                out.append(resp)
        return (200, "application/json; charset=utf-8",
                json.dumps(out, ensure_ascii=False).encode("utf-8"), [])

    if not isinstance(msg, dict):
        return (400, "application/json; charset=utf-8",
                json.dumps(_json_rpc_error(None, -32600, "invalid request")).encode("utf-8"),
                [])

    resp = handle_message(api, msg)
    if resp is None:
        # 通知：202 Accepted，无响应体
        return (202, "application/json; charset=utf-8", b"", [])
    return (200, "application/json; charset=utf-8",
            json.dumps(resp, ensure_ascii=False).encode("utf-8"), [])


def _api_base(query: Dict[str, List[str]], headers: Dict[str, str]) -> str:
    """从请求里还原出调 Relay 自己 API 的基址（含凭据）。

    MCP 客户端拿到的 URL 形如 https://host/mcp?token=xxx，
    API 基址就是同一个 host 的根路径——凭据原样带过去。

    协议要跟 host 对得上：反代后面是 https，回环直连是 http。
    猜错协议的表现很怪——「连不上 Relay（https://127.0.0.1:8820）：
    WRONG_VERSION_NUMBER」，看着像服务挂了，其实是拿 https 去敲 http 端口。
    """
    def q(name: str) -> str:
        v = (query.get(name) or [""])[0]
        return str(v or "")

    proto = (headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    host = (headers.get("x-forwarded-host") or headers.get("host") or "").strip()
    if not host:
        host = "127.0.0.1"

    if proto in ("http", "https"):
        scheme = proto
    elif host.startswith("127.") or host.startswith("localhost") \
            or host.startswith("[::1]") or host.startswith("::1"):
        # 回环地址：一定是本机直连，用 http（反代不会把回环地址暴露出去）
        scheme = "http"
    else:
        scheme = "https"

    # 凭据：query 优先，其次 Authorization 头
    token = q("token")
    if not token:
        auth = headers.get("authorization") or ""
        token = auth.removeprefix("Bearer ").strip()
    share = q("sharecode")

    base = f"{scheme}://{host}"
    parts = []
    if share:
        parts.append(f"sharecode={share}")
    if token:
        parts.append(f"token={token}")
    if parts:
        base += "?" + "&".join(parts)
    return base


def mcp_manifest() -> Dict[str, Any]:
    """给客户端看的端点说明（MCP 配置生成器用得上）。"""
    return {
        "path": MCP_PATH,
        "transports": ["streamable-http", "sse"],
        "protocolVersion": "2024-11-05",
        "note": ("POST JSON-RPC 到此路径即可调用；凭据用 ?token= 或 Authorization 头，"
                 "平台部署也可用 ?sharecode="),
    }
