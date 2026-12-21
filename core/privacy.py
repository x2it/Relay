# -*- coding: utf-8 -*-
"""隐私模式：路由器/宽带能看到什么，取决于走哪条路、DNS 在哪解析。

三个事实（不夸张、不承诺做不到的事）：

1. **访问 HTTPS 站点，路径本来就不明文**（TLS 在手），但**域名**会通过 DNS 查询
   和 TLS 握手里的 SNI 暴露给链路。所以"网址"要不要藏，关键在两点：
   域名是否在本地解析、流量是否进入加密隧道。
2. **走加密节点（ss/vmess/vless/trojan/REALITY/Hysteria2/TUIC）时**，出本机之后
   到落地节点之间是密文，链路上只能看到"你在连某个 IP:端口"，看不到域名与路径。
3. **走明文 HTTP 上游代理时**，代理会看到完整 URL（`GET http://a.com/x?q=1`），
   链路上也能看到你在连这个代理；这就不算加密。

于是模式不是"加密强度"，而是"你愿意为隐私付出多少绕路"：

| 模式 | 路由器能看到 | DNS 在哪解析 | 速度 |
|---|---|---|---|
| `encrypt-all`（默认） | 只有到节点的密文连接 | 落地节点（远端） | 多一跳，跨境站点几乎无感 |
| `smart` | 国内站点：域名 + 明文；境外站点：密文 | 国内直连 / 境外远端 | 国内最快 |
| `direct` | 域名 + 明文（全靠站点自己的 TLS） | 本地 | 最快，但没有隐藏 |

默认 `encrypt-all`：所有请求（含 HTTP 明文站点）都进隧道，域名与路径都不出本机。
怕影响速度时切 `smart`：国内站点直连、境外走节点，代价是国内域名对链路可见。
"""
from __future__ import annotations

from typing import Any, Dict, List

MODE_ENCRYPT_ALL = "encrypt-all"
MODE_SMART = "smart"
MODE_DIRECT = "direct"

MODES: List[str] = [MODE_ENCRYPT_ALL, MODE_SMART, MODE_DIRECT]

# 与 core/local_proxy.py 的 RuleEngine 模式常量对应
_RULE_MODE = {
    MODE_ENCRYPT_ALL: "global",
    MODE_SMART: "smart",
    MODE_DIRECT: "direct",
}

_CATALOG: Dict[str, Dict[str, Any]] = {
    MODE_ENCRYPT_ALL: {
        "title": "全局加密",
        "desc": "所有请求都经加密节点，域名与路径不出本机；DNS 由节点侧解析",
        "router_sees": "到节点的密文连接（IP 与端口）",
        "dns": "远端（节点侧）",
        "speed": "跨境站点几乎无感；国内站点多一跳",
        "recommended": True,
    },
    MODE_SMART: {
        "title": "智能分流",
        "desc": "境外站点走加密节点，国内站点直连",
        "router_sees": "国内站点：域名（及 HTTP 路径）；境外站点：密文",
        "dns": "国内直连解析 / 境外远端解析",
        "speed": "国内最快，境外取决于节点",
        "recommended": False,
    },
    MODE_DIRECT: {
        "title": "直连",
        "desc": "不经节点，完全依赖站点自身的 HTTPS",
        "router_sees": "域名（SNI/DNS）；HTTP 站点连路径也可见",
        "dns": "本地",
        "speed": "最快，但没有任何隐藏",
        "recommended": False,
    },
}


def normalize(mode: str) -> str:
    m = (mode or "").strip().lower().replace("_", "-")
    alias = {"encryptall": MODE_ENCRYPT_ALL, "encrypt": MODE_ENCRYPT_ALL,
             "global": MODE_ENCRYPT_ALL, "all": MODE_ENCRYPT_ALL,
             "smart": MODE_SMART, "auto": MODE_SMART,
             "direct": MODE_DIRECT, "none": MODE_DIRECT}
    if m in MODES:
        return m
    return alias.get(m, MODE_ENCRYPT_ALL)


def rule_mode(mode: str) -> str:
    return _RULE_MODE[normalize(mode)]


def catalog() -> List[Dict[str, Any]]:
    return [dict(id=m, **_CATALOG[m]) for m in MODES]


def describe(mode: str) -> Dict[str, Any]:
    m = normalize(mode)
    return dict(id=m, **_CATALOG[m])


def exposure_hint(mode: str) -> str:
    """一句话说明当前模式下"路由器能看到什么"，给界面直接用。"""
    d = describe(mode)
    return f"{d['title']}：链路可见 {d['router_sees']}；DNS {d['dns']}"
