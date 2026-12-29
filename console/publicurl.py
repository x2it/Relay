# -*- coding: utf-8 -*-
"""对外地址与凭据：生成「别的机器/别的智能体真的能连上」的地址。

## 为什么要单独一个模块

Relay 会把自己的能力以三种方式交出去：订阅、API/MCP、代理。这三种都要
回答同一个问题：**你把这个地址/配置交给对方，对方在自己的环境里连得上吗？**

以前每个地方各写各的，于是出现三类割裂：

1. **写死 127.0.0.1**，MCP 配置、Skill 文档、PAC 地址都写本机回环。
   粘到另一台电脑、另一个 Agent 运行时、另一台服务器上，必然连不上，
   而配置本身看不出问题（它看起来完全正常）。
2. **只带本机口令，不带平台凭据**，云端部署时对外访问由平台网关鉴权
   （sharecode），Relay 自己的 token 在网关后面根本传不到（网关会剥离
   查询串），于是「复制配置」复制出去的是一把在对方环境里无效的钥匙。
3. **地址与凭据不配套**，地址指向公网域名，凭据却是本机口令；
   或者地址是公网域名，凭据却漏了，两边都对不上。

## 这里的口径

**地址**：优先用「访问者此刻用的主机」（他显然能连上），其次部署层声明的
公网域名，最后本机局域网 IP。协议同理：有 https 就用 https。

**凭据**：一份地址可能需要两类钥匙，
- *访问凭据*（sharecode）：平台网关那一层的门票，由部署层注入；
- *应用凭据*（token/sub_key）：Relay 自己这一层的门票。

对外地址必须**两者都带**，缺一个都连不上。所以这里统一返回一个
「地址 + 全部需要的凭据」，由调用方直接拼进 URL。

## 用法

    from console.publicurl import public_base, access_query, credential_query

    url = public_base(c) + "/sub?target=clash" + credential_query(c, extra)
"""
from __future__ import annotations

import contextvars
import os
from typing import Any, Dict, Iterable, List, Optional
from urllib.parse import urlencode


# ---------------------------------------------------------------------------
# 部署层的访问凭据：单一权威来源
# ---------------------------------------------------------------------------
# 换部署平台时，只有这三个环境变量要动，代码一行不用改：
#   RELAY_CLOUD_PUBLIC_HOST      对外可达的域名（发布网关改写 Host 时靠它）
#   RELAY_PUBLIC_ACCESS_QUERY    访问凭据的 query，形如 access_token=XXX
#   RELAY_PUBLIC_ACCESS_HEADERS  访问凭据的请求头名，逗号分隔
#
# 这三段解析原先散在 api.py / server.py / agent.py 三处，各认各的参数名，
# 于是出现「配了却不生效」：部署层声明的参数名若不叫 sharecode，
# 生成出去的链接带着凭据，服务端却当没带，外部一律 401。
#
# 平台无关的凭据：控制台口令（?token= / Authorization: Bearer）与
# 对外供应钥匙（?sub_key=）由 Relay 自己校验，与平台无关；
# 平台凭据只是「让外部能进来」的第三把钥匙，名字可以自定。

def access_params() -> Dict[str, str]:
    """部署层声明的访问凭据：参数名 → 值。"""
    raw = os.environ.get("RELAY_PUBLIC_ACCESS_QUERY", "").strip().lstrip("?&")
    out: Dict[str, str] = {}
    for part in raw.split("&"):
        if "=" in part:
            k, _, v = part.partition("=")
            k, v = k.strip(), v.strip()
            if k and v:
                out[k] = v
    return out


def access_param_names() -> List[str]:
    """算作平台凭据的 query 参数名。

    ``sharecode`` 始终在内：它是「分享码」的通用叫法，与平台无关；
    部署层声明的其它名字一并认，于是换平台不必改代码。
    """
    names = list(access_params().keys())
    if "sharecode" not in names:
        names.insert(0, "sharecode")
    return names


def access_header_names() -> List[str]:
    """算作平台凭据的请求头名（小写比较）。"""
    raw = os.environ.get("RELAY_PUBLIC_ACCESS_HEADERS", "").strip()
    names = [h.strip().lower() for h in raw.split(",") if h.strip()]
    if "x-wb-share-code" not in names:
        names.append("x-wb-share-code")
    return names


def access_values() -> List[str]:
    """部署层声明的凭据值（可能不止一个：多个参数名指向同一把钥匙）。"""
    return list(access_params().values())


def access_candidates(query: Optional[Dict[str, Any]],
                      headers: Optional[Dict[str, Any]]) -> List[str]:
    """调用方实际递过来的凭据值（把所有认得的通道都收一遍）。

    query 的值有两种形态：HTTP 解析出来的是列表，插件上下文里已归一化成
    裸字符串。两种都收，否则换个调用点就少认一路。
    """
    out: List[str] = []
    q = query or {}
    for name in access_param_names():
        v = q.get(name)
        if isinstance(v, (list, tuple)):
            v = v[0] if v else ""
        if v:
            out.append(str(v).strip())
    h = headers or {}
    for name in access_header_names():
        v = str(h.get(name) or h.get(name.lower()) or "").strip()
        if v:
            out.append(v)
    return [v for v in out if v]


# ---------------------------------------------------------------------------
# 请求级上下文
# ---------------------------------------------------------------------------
# 为什么要这一层：部署在发布平台后面时，平台网关会把 Host 改写成内部地址
# （127.0.0.1:3000），并把访问凭据从查询串搬进请求头。于是「控制台里看到的
# 订阅地址」会变成 http://127.0.0.1:3000/sub?...——粘给外部就废了。
#
# 把「本次请求已经验证过的凭据」和「本次请求看到的对外主机」记在请求上下文里，
# 对外地址就能按「对方环境里能不能连上」来生成，而不是按容器内的视角。
_current_sharecode = contextvars.ContextVar("relay_sharecode", default="")
_current_public_host = contextvars.ContextVar("relay_public_host", default="")
_current_scheme = contextvars.ContextVar("relay_scheme", default="")


def bind_request_context(sharecode: str = "", public_host: str = "",
                         scheme: str = "") -> None:
    """登记本次请求的对外凭据与主机（由 HTTP 层在 dispatch 时调用）。"""
    _current_sharecode.set((sharecode or "").strip())
    _current_public_host.set((public_host or "").strip())
    _current_scheme.set((scheme or "").strip().lower())


def current_sharecode() -> str:
    return _current_sharecode.get()


def current_public_host() -> str:
    return _current_public_host.get()


def _hdr(headers: Optional[Dict[str, str]], name: str) -> str:
    if not headers:
        return ""
    return str(headers.get(name) or headers.get(name.lower()) or "").strip()


def public_base(c) -> str:
    """当前部署对外可达的基址（含协议与主机），不带路径。

    顺序：
    ① 部署层显式声明的公网域名（RELAY_CLOUD_PUBLIC_HOST），最权威
    ② 访问者此刻用的主机（X-Forwarded-Host / Host），他显然连得上
    ③ 本机局域网 IP，局域网内可用
    ④ 127.0.0.1，本机自用兜底
    """
    headers = (c.get("headers") or {}) if isinstance(c, dict) else {}
    cfg = getattr(c, "settings", None) or {}

    # ① 部署层声明的公网域名（发布平台注入）
    declared = os.environ.get("RELAY_CLOUD_PUBLIC_HOST", "").strip()
    if not declared:
        declared = str(cfg.get("public_host") or "").strip()
    host = declared
    scheme = "https" if declared else ""

    # ①b 本次请求推导出的对外主机（平台注入或网关透传）。
    # 网关会把 Host 改写成内部地址，只看 headers 会拿到 127.0.0.1；
    # 这一项来自 HTTP 层登记的请求上下文，是「对方环境里真正用的地址」。
    if not host:
        ctx_host = current_public_host()
        if ctx_host:
            host = ctx_host.split("://", 1)[-1].split("/")[0]
            if not scheme and _current_scheme.get() == "https":
                scheme = "https"

    # ② 反代透传的外部主机
    if not host:
        fwd = _hdr(headers, "x-forwarded-host")
        if fwd:
            host = fwd.split(",")[0].strip()
    if not host:
        host = _hdr(headers, "host")
    if host:
        host = host.split("://")[-1].split("/")[0]
        if host.startswith("["):
            host = host[1:].split("]")[0]
        elif host.count(":") == 1:
            host = host.rsplit(":", 1)[0]

    if not scheme:
        proto = _hdr(headers, "x-forwarded-proto").split(",")[0].strip().lower()
        scheme = proto if proto in ("http", "https") else ""

    # ③ 局域网 IP（仅当既没有部署域名、请求主机也是回环时）
    if not host or host.startswith("127.") or host in ("localhost", "::1"):
        try:
            from core import netinfo
            lan = netinfo.lan_ip()
        except Exception:
            lan = ""
        if lan and not declared:
            host = lan

    if not scheme:
        scheme = "https" if declared else "http"
    if not host:
        host = "127.0.0.1"
    return f"{scheme}://{host}"


def access_query(app=None) -> Dict[str, str]:
    """部署层（发布平台）的访问凭据，如 {'sharecode': 'XXXX'}。

    由平台网关校验；网关会剥离查询串，所以它同时会以请求头形式下发，
    服务端两处都认（console/api.py::_auth_ok）。

    来源有三处，按「实时性」排序：
      · **本次请求的请求头**：网关已校验过的那把（x-wb-share-code）。
        最实时——凭据轮换后不必改任何配置，对外链接自动跟着变。
      · 环境变量：部署层显式声明。
      · 应用设置里的快照：网关那次请求已把它记下来，
        于是**从服务器本地打开控制台**生成的链接同样带得上凭据。
    """
    raw = os.environ.get("RELAY_PUBLIC_ACCESS_QUERY", "").strip().lstrip("?&")
    out: Dict[str, str] = {}
    if raw:
        for part in raw.split("&"):
            if "=" in part:
                k, _, v = part.partition("=")
                k, v = k.strip(), v.strip()
                if k and v:
                    out[k] = v
    if not out.get("sharecode"):
        sc = current_sharecode()
        if not sc and app is not None:
            cfg = getattr(app, "settings", None) or {}
            sc = str(cfg.get("sharecode") or "").strip()
        if sc:
            out["sharecode"] = sc
    return out


def credential_query(app=None, extra: Optional[Iterable] = None) -> str:
    """拼出「这台部署在对方环境里也能用」的凭据查询串。

    三类凭据，职责不同，混在一起就会出「以为撤销了其实没撤销」的事：

    - ``sharecode``：平台网关的访问凭据。网关自己校验过，Relay 直接认。
    - ``sub_key``：**对外供应钥匙**。可轮换，轮换后旧链接立即失效。
      分发给第三方用的就是这把——所以它必须真的管用、也真的能被撤销。
    - 控制台口令（``auth_token``）：高权限，只给本机/受信方，
      **绝不进对外链接**（泄露等于交出控制台）。

    返回形如 ``?sharecode=XX&sub_key=YY``（已含前导 ?），无凭据时返回空串。
    """
    q: Dict[str, str] = {}
    q.update(access_query(app))
    if app is not None:
        cfg = getattr(app, "settings", None) or {}
        # 对外供应钥匙优先：它才是「可撤销」的那把
        sub_key = str(cfg.get("sub_key") or "")
        if not sub_key:
            try:
                from core import subserve
                sub_key = subserve.get_key_or_empty()
            except Exception:
                sub_key = ""
        if sub_key:
            q["sub_key"] = sub_key
        else:
            # 没有供应钥匙时才退回控制台口令——本机自用场景没有对外供应需求
            token = str(cfg.get("auth_token") or cfg.get("token") or "")
            if token:
                q["token"] = token
    if extra:
        for item in extra:
            if isinstance(item, (tuple, list)) and len(item) == 2:
                q[str(item[0])] = str(item[1])
            elif item:
                q[str(item)] = ""
    if not q:
        return ""
    return "?" + urlencode(q)


def with_credentials(url: str, app=None, extra: Optional[Iterable] = None) -> str:
    """给已有 URL 补上凭据（已带同名参数就不重复加）。

    注意凭据要接在**路径之后**：`https://h/p?a=1` 而不是 `https://h?a=1/p`。
    后者会被当成路径的一部分，多数服务端解析不出来，拼出来的链接看着
    正常，实际一调就 404。这类错最难自己看出来。
    """
    if not url:
        return url
    q = credential_query(app, extra)
    if not q:
        return url
    parts = q[1:].split("&")
    missing = []
    for p in parts:
        k = p.split("=", 1)[0]
        if f"{k}=" not in url:
            missing.append(p)
    if not missing:
        return url
    # 先拆出路径与已有查询串，凭据接在查询串后面
    base, sep, qs = url.partition("?")
    qs = qs + "&" + "&".join(missing) if qs else "&".join(missing)
    return f"{base}?{qs}"
