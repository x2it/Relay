# -*- coding: utf-8 -*-
"""订阅导出：把 Relay 的节点池转换成第三方客户端可用的订阅。

设计目标
--------
1. 一份节点数据，输出多种客户端格式，避免各自格式细节散落在 UI 里。
2. 只导出「验证过 + 可用」的节点，并按 Relay 的评分排序，这就是 Relay 的
   "最优线路" 能被第三方客户端继承的部分（客户端自己重新测速则无法复用）。
3. 不引入第三方 YAML 依赖：Clash 配置用内置的极简 dumper 生成，产物是合法 YAML。

支持的目标格式（target）
------------------------
- clash        Clash / mihomo（Clash Verge Rev、FlClash、Karing、Clash Meta…）
- surge        Surge 4/5
- surfboard    Surfboard（Surge 风格的独立格式）
- quantumultx  Quantumult X
- shadowrocket Shadowrocket / 小火箭（base64 分享链接）
- v2ray        v2rayN / v2rayNG / NekoBox（base64 分享链接）
- hiddify      Hiddify / sing-box（JSON 配置）
- links        纯分享链接文本（便于人工检查或再喂给别的转换器）

各客户端的协议支持差异是客观存在的（例如 Surge / Quantumult X 不支持 VLESS、
均不支持 Hysteria2），不支持的节点会被跳过并在返回的 notes 里说明，不做静默丢弃。
"""
import base64
import json
import re
import time
from typing import Dict, Iterable, List, Optional, Tuple

# 目标格式 → (显示名, Content-Type)
TARGETS: Dict[str, Tuple[str, str]] = {
    "clash": ("Clash / mihomo", "text/yaml; charset=utf-8"),
    "surge": ("Surge 4/5", "text/plain; charset=utf-8"),
    "surfboard": ("Surfboard", "text/plain; charset=utf-8"),
    "quantumultx": ("Quantumult X", "text/plain; charset=utf-8"),
    "shadowrocket": ("Shadowrocket", "text/plain; charset=utf-8"),
    "v2ray": ("v2rayN / v2rayNG", "text/plain; charset=utf-8"),
    "hiddify": ("Hiddify / sing-box", "application/json; charset=utf-8"),
    "links": ("分享链接", "text/plain; charset=utf-8"),
}

# 各客户端能表达的协议
CAPABILITY = {
    "clash": {"ss", "vmess", "vless", "trojan", "http", "https", "socks5"},
    "surge": {"ss", "vmess", "trojan", "http", "https", "socks5"},
    # Surfboard 消费 Surge 风格的 [Proxy] 段，语法上没有 vless 行
    "surfboard": {"ss", "vmess", "trojan", "http", "https", "socks5"},
    "quantumultx": {"ss", "vmess", "trojan", "http", "https", "socks5"},
    # Shadowrocket / v2rayN 走 base64 分享链接，只包含能用 URI 表达的加密协议；
    # HTTP/SOCKS 节点没有标准 URI 形式，会跳过并提示（可在 Relay 内直接用）
    "shadowrocket": {"ss", "vmess", "vless", "trojan"},
    "v2ray": {"ss", "vmess", "vless", "trojan"},
    "hiddify": {"ss", "vmess", "vless", "trojan", "http", "https", "socks5"},
    "links": {"ss", "vmess", "vless", "trojan"},
}

# 探测地址：与桌面端验证器保持一致，第三方客户端的 url-test 才能近似等价
PROBE_URL = "https://www.gstatic.com/generate_204"

# 策略组用纯文本命名：与各家客户端的默认分组保持同一语义，不带装饰符号
GROUP_MANUAL = "节点选择"
GROUP_AUTO = "自动选择"
GROUP_DIRECT = "直连"


# ---------------------------------------------------------------- 基础工具

def _cfg(p: Dict) -> Dict:
    return p.get("config") or {}


def _bool(v) -> bool:
    return bool(v)


def _sni(p: Dict) -> str:
    c = _cfg(p)
    return c.get("sni") or c.get("servername") or ""


def _net(p: Dict) -> str:
    return (_cfg(p).get("net") or "tcp").lower()


def _ws_path(p: Dict) -> str:
    return _cfg(p).get("path") or "/"


def _ws_host(p: Dict) -> str:
    c = _cfg(p)
    return c.get("host") or c.get("sni") or ""


def node_name(p: Dict, idx: int) -> str:
    """稳定的节点名：序号 + 国家 + 协议 + 延迟。第三方客户端按名字排序/记忆选择。"""
    country = (p.get("country") or "").strip().upper() or "--"
    proto = (p.get("protocol") or "http").upper()
    lat = p.get("latency_ms") or 0
    tail = f"{lat}ms" if lat else "未测"
    return f"Relay {idx:02d} | {country} | {proto} | {tail}"


def score(p: Dict) -> Tuple:
    """导出排序键。与 Relay 内的调度偏好保持一致：能用 > HTTPS 可用 > 低延迟 > 高速度。"""
    return (
        0 if p.get("alive") else 1,
        0 if p.get("https_ok") else 1,
        p.get("latency_ms") or 99999,
        -(p.get("speed_kbps") or 0.0),
    )


def select_nodes(proxies: Iterable[Dict], target: str = "clash",
                 only_alive: bool = True, require_https: bool = False,
                 max_latency_ms: int = 0, min_speed_kbps: float = 0.0,
                 top: int = 0) -> Tuple[List[Dict], List[str]]:
    """按质量门槛筛选 + 排序 + 截断，返回 (节点列表, 说明)。

    说明里记录被过滤掉的原因统计，方便 UI 告诉用户「为什么只有 12 个节点」。
    """
    allowed = CAPABILITY.get(target, set())
    notes: List[str] = []
    skipped_proto: Dict[str, int] = {}
    skipped_slow = 0
    skipped_no_speed = 0
    kept: List[Dict] = []

    for p in proxies:
        proto = (p.get("protocol") or "http").lower()
        if proto not in allowed:
            skipped_proto[proto] = skipped_proto.get(proto, 0) + 1
            continue
        if only_alive and not p.get("alive"):
            continue
        if require_https and not p.get("https_ok"):
            continue
        if max_latency_ms and (p.get("latency_ms") or 99999) > max_latency_ms:
            continue
        spd = p.get("speed_kbps") or 0.0
        if min_speed_kbps > 0:
            # 速度是硬门槛：没测过速度（0 / None）的节点一律不导出。
            # 旧逻辑的 `spd > 0` 条件会把「从未测速」的节点当成合格放行，
            # 第三方客户端拿到后大概率连不上，白白浪费用户的信任。
            if spd < min_speed_kbps:
                if spd <= 0:
                    skipped_no_speed += 1
                else:
                    skipped_slow += 1
                continue
        kept.append(p)

    kept.sort(key=score)
    if skipped_proto:
        detail = "、".join(f"{k.upper()}×{v}" for k, v in sorted(skipped_proto.items()))
        notes.append(f"{TARGETS.get(target, (target,))[0]} 不支持以下协议，已跳过：{detail}")
    if skipped_no_speed:
        notes.append(f"{skipped_no_speed} 个节点尚未测速，已跳过"
                     f"（先在 Relay 里测速，可用后才导出）")
    if skipped_slow:
        notes.append(f"{skipped_slow} 个节点速度低于 {min_speed_kbps:g} KB/s，已跳过")
    if top and len(kept) > top:
        notes.append(f"共 {len(kept)} 个可用节点，按 Relay 评分只导出前 {top} 个")
        kept = kept[:top]
    return kept, notes


# ---------------------------------------------------------------- Clash YAML

def _yaml_scalar(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    if v is None:
        return "null"
    s = str(v)
    # JSON 字符串本身就是合法的 YAML 双引号标量，能安全处理 emoji / 冒号 / 引号
    return json.dumps(s, ensure_ascii=False)


def _yaml_dump(obj, indent: int = 0) -> str:
    """极简 YAML 输出：只覆盖 dict / list / 标量，够 Clash 配置用。"""
    pad = "  " * indent
    lines: List[str] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            key = k if str(k).replace("-", "").replace("_", "").isalnum() else _yaml_scalar(k)
            if isinstance(v, (dict, list)) and v:
                lines.append(f"{pad}{key}:")
                lines.append(_yaml_dump(v, indent + 1))
            elif isinstance(v, (dict, list)):
                lines.append(f"{pad}{key}: {'{}' if isinstance(v, dict) else '[]'}")
            else:
                lines.append(f"{pad}{key}: {_yaml_scalar(v)}")
    elif isinstance(obj, list):
        for item in obj:
            if isinstance(item, dict):
                body = _yaml_dump(item, indent + 1).split("\n")
                first = body[0].strip()
                lines.append(f"{pad}- {first}")
                lines.extend(body[1:])
            elif isinstance(item, list):
                lines.append(f"{pad}-")
                lines.append(_yaml_dump(item, indent + 1))
            else:
                lines.append(f"{pad}- {_yaml_scalar(item)}")
    else:
        lines.append(f"{pad}{_yaml_scalar(obj)}")
    return "\n".join(lines)


def clash_proxy(p: Dict, name: str) -> Optional[Dict]:
    """单个节点 → mihomo proxies 条目。不支持的协议返回 None。"""
    proto = (p.get("protocol") or "").lower()
    c = _cfg(p)
    base = {"name": name, "type": proto, "server": p.get("ip"), "port": int(p.get("port", 0))}

    if proto == "ss":
        base.update({"cipher": c.get("method", "aes-256-gcm"),
                     "password": c.get("password", ""), "udp": True})
        return base
    if proto == "vmess":
        base.update({"uuid": c.get("id", ""), "alterId": int(c.get("aid", 0) or 0),
                     "cipher": "auto", "udp": True})
        if c.get("tls"):
            base.update({"tls": True, "skip-cert-verify": not _bool(c.get("verify_cert"))})
            if _sni(p):
                base["servername"] = _sni(p)
        if _net(p) == "ws":
            opts = {"path": _ws_path(p)}
            if _ws_host(p):
                opts["headers"] = {"Host": _ws_host(p)}
            base.update({"network": "ws", "ws-opts": opts})
        return base
    if proto == "vless":
        base.update({"uuid": c.get("id", ""), "udp": True})
        if c.get("flow"):
            base["flow"] = c["flow"]
        if c.get("tls") or c.get("reality"):
            base.update({"tls": True,
                         "skip-cert-verify": not _bool(c.get("verify_cert")),
                         "client-fingerprint": c.get("fingerprint") or "chrome"})
            if _sni(p):
                base["servername"] = _sni(p)
        if c.get("reality"):
            base["reality-opts"] = {"public-key": c.get("public_key", ""),
                                    "short-id": c.get("short_id", "")}
        if _net(p) == "ws":
            opts = {"path": _ws_path(p)}
            if _ws_host(p):
                opts["headers"] = {"Host": _ws_host(p)}
            base.update({"network": "ws", "ws-opts": opts})
        return base
    if proto == "trojan":
        base.update({"password": c.get("password", ""), "udp": True,
                     "skip-cert-verify": not _bool(c.get("verify_cert"))})
        if _sni(p):
            base["sni"] = _sni(p)
        if _net(p) == "ws":
            opts = {"path": _ws_path(p)}
            if _ws_host(p):
                opts["headers"] = {"Host": _ws_host(p)}
            base.update({"network": "ws", "ws-opts": opts})
        return base
    if proto in ("http", "https"):
        base["type"] = "http"
        if proto == "https":
            base["tls"] = True
        if c.get("username"):
            base["username"] = c["username"]
            base["password"] = c.get("password", "")
        return base
    if proto == "socks5":
        base["type"] = "socks5"
        base["udp"] = True
        if c.get("username"):
            base["username"] = c["username"]
            base["password"] = c.get("password", "")
        return base
    return None


# selective 分流的默认代理域名：只把实测必须经节点的站点送进代理，
# 其余（含国内流量、以及经节点反而 SSL 失败的交易所）保持直连最优路径。
# 可用 domains= 参数覆盖或追加。
SELECTIVE_DEFAULT_DOMAINS = ("okx.com",)


def normalize_proxy_domains(raw) -> List[Tuple[str, str]]:
    """把域名白名单归一成 Clash 规则 (类型, 值) 列表。

    写法约定：
      · ``okx.com`` / ``*.okx.com`` → DOMAIN-SUFFIX（含自身及所有子域）
      · ``@api.okx.com``            → DOMAIN（精确匹配）
      · ``~okx``                    → DOMAIN-KEYWORD（关键字匹配）
    """
    if raw is None:
        items = list(SELECTIVE_DEFAULT_DOMAINS)
    elif isinstance(raw, str):
        items = [x.strip() for x in re.split(r"[,\s]+", raw) if x.strip()]
    else:
        items = [str(x).strip() for x in raw if str(x).strip()]
    # 空串（订阅参数默认没填）视同未指定，回退默认白名单
    if not items:
        items = list(SELECTIVE_DEFAULT_DOMAINS)
    out: List[Tuple[str, str]] = []
    seen = set()
    for it in items:
        if it.startswith("@"):
            kind, val = "DOMAIN", it[1:].lstrip(".")
        elif it.startswith("~"):
            kind, val = "DOMAIN-KEYWORD", it[1:]
        elif it.startswith("*."):
            kind, val = "DOMAIN-SUFFIX", it[2:]
        else:
            kind, val = "DOMAIN-SUFFIX", it
        if not val or (kind, val) in seen:
            continue
        seen.add((kind, val))
        out.append((kind, val))
    return out


def normalize_controller(value: object) -> str:
    """external-controller 归一化：只给端口时补 127.0.0.1，默认 9090。"""
    s = str(value or "").strip()
    if not s:
        return "127.0.0.1:9090"
    if s.isdigit():
        return f"127.0.0.1:{s}"
    return s


def build_clash(proxies: List[Dict], mixed_port: int = 7890, smart: bool = True,
                mode: str = "all", proxy_domains=None,
                external_controller: str = "127.0.0.1:9090") -> str:
    """生成 mihomo 配置。节点全量进两个组：手动 select + url-test 自动。

    mode=all（默认）沿用「国内直连、其余走节点」的全局分流；
    mode=selective 仅把白名单域名送进节点，其余 MATCH DIRECT，
    避免国内流量绕道、以及 HTX/Gate 这类经节点反而握手失败的站点被误代理。
    """
    items = [clash_proxy(p, node_name(p, i)) for i, p in enumerate(proxies, 1)]
    items = [x for x in items if x]
    names = [x["name"] for x in items]

    groups = [
        {"name": GROUP_MANUAL, "type": "select",
         "proxies": [GROUP_AUTO, GROUP_DIRECT] + names},
        {"name": GROUP_AUTO, "type": "url-test", "proxies": names or [GROUP_DIRECT],
         "url": PROBE_URL, "interval": 300, "tolerance": 50,
         "lazy": True},
        {"name": GROUP_DIRECT, "type": "select", "proxies": ["DIRECT"]},
    ]

    if mode == "selective":
        rules = [f"{kind},{val},{GROUP_MANUAL}"
                 for kind, val in normalize_proxy_domains(proxy_domains)]
        if smart:
            rules.append(f"GEOIP,CN,{GROUP_DIRECT}")
        rules.append(f"MATCH,{GROUP_DIRECT}")
    else:
        rules = ([f"GEOIP,CN,{GROUP_DIRECT}"] if smart else []) + [f"MATCH,{GROUP_MANUAL}"]

    cfg = {
        "mixed-port": int(mixed_port),
        "allow-lan": False,
        "mode": "rule",
        "log-level": "warning",
        "ipv6": False,
        "external-controller": normalize_controller(external_controller),
        "dns": {"enable": True, "ipv6": False, "enhanced-mode": "fake-ip",
                "nameserver": ["223.5.5.5", "119.29.29.29"]},
        "proxies": items,
        "proxy-groups": groups,
        "rules": rules,
    }
    return _yaml_dump(cfg) + "\n"


# ---------------------------------------------------------------- Surge / Surfboard

def _surge_proxy_line(p: Dict, name: str) -> Optional[str]:
    proto = (p.get("protocol") or "").lower()
    c = _cfg(p)
    host, port = p.get("ip"), int(p.get("port", 0))
    if proto == "ss":
        parts = [f"{name} = ss, {host}, {port}",
                 f"encrypt-method={c.get('method', 'aes-256-gcm')}",
                 f"password={c.get('password', '')}", "udp-relay=true"]
        return ", ".join(parts)
    if proto == "vmess":
        parts = [f"{name} = vmess, {host}, {port}", f"username={c.get('id', '')}"]
        if _net(p) == "ws":
            parts += ["ws=true", f"ws-path={_ws_path(p)}"]
            if _ws_host(p):
                parts.append(f"ws-headers=Host:{_ws_host(p)}")
        if c.get("tls"):
            parts += ["tls=true", f"sni={_sni(p) or host}", "skip-cert-verify=true"]
        return ", ".join(parts)
    if proto == "trojan":
        parts = [f"{name} = trojan, {host}, {port}",
                 f"password={c.get('password', '')}",
                 f"sni={_sni(p) or host}", "skip-cert-verify=true"]
        return ", ".join(parts)
    if proto in ("http", "https"):
        line = f"{name} = {proto}, {host}, {port}"
        if c.get("username"):
            line += f", {c['username']}, {c.get('password', '')}"
        if proto == "https":
            line += ", skip-cert-verify=true"
        return line
    if proto == "socks5":
        line = f"{name} = socks5, {host}, {port}"
        if c.get("username"):
            line += f", {c['username']}, {c.get('password', '')}"
        return line
    return None


def build_surge_like(proxies: List[Dict], smart: bool = True,
                     surge: bool = True) -> str:
    """Surge 与 Surfboard 共用同一套行式语法（Surfboard 兼容 Surge 的 Proxy 段）。"""
    names, lines, skipped = [], [], {}
    for i, p in enumerate(proxies, 1):
        name = node_name(p, i)
        line = _surge_proxy_line(p, name)
        if line:
            names.append(name)
            lines.append(line)
        else:
            proto = (p.get("protocol") or "?").upper()
            skipped[proto] = skipped.get(proto, 0) + 1

    out = ["#!MANAGED-CONFIG interval=86400", ""]
    out.append("[General]")
    out.append("loglevel = notify")
    out.append("skip-proxy = 127.0.0.1, 192.168.0.0/16, 10.0.0.0/8, 172.16.0.0/12, localhost, *.local")
    out.append("dns-server = 223.5.5.5, 119.29.29.29")
    out.append("")
    out.append("[Proxy]")
    out += lines or ["# 没有可导出的节点"]
    out.append("")
    out.append("[Proxy Group]")
    out.append(f"{GROUP_MANUAL} = select, {GROUP_AUTO}, {GROUP_DIRECT}"
               + (", " + ", ".join(names) if names else ""))
    out.append(f"{GROUP_AUTO} = url-test, " + (", ".join(names) if names else GROUP_DIRECT)
               + f", url = {PROBE_URL}, interval = 300, tolerance = 50")
    out.append(f"{GROUP_DIRECT} = select, DIRECT")
    out.append("")
    out.append("[Rule]")
    if smart:
        out.append(f"GEOIP,CN,{GROUP_DIRECT}")
    out.append(f"FINAL,{GROUP_MANUAL},dns-failed")
    out.append("")
    if skipped:
        detail = "、".join(f"{k}×{v}" for k, v in sorted(skipped.items()))
        out.append(f"# 已跳过不支持的协议：{detail}")
    out.append("# 由 Relay 导出 · 第三方客户端无法复用 Relay 的实时选优，仅继承导出时的排序")
    return "\n".join(out) + "\n"


def build_surge(proxies: List[Dict], smart: bool = True) -> str:
    return build_surge_like(proxies, smart=smart, surge=True)


def build_surfboard(proxies: List[Dict], smart: bool = True) -> str:
    return build_surge_like(proxies, smart=smart, surge=False)


# ---------------------------------------------------------------- Quantumult X

def _qx_line(p: Dict, name: str) -> Optional[str]:
    proto = (p.get("protocol") or "").lower()
    c = _cfg(p)
    host, port = p.get("ip"), int(p.get("port", 0))
    if proto == "ss":
        s = (f"shadowsocks={host}:{port}, method={c.get('method', 'aes-256-gcm')}, "
             f"password={c.get('password', '')}, fast-open=false, udp-relay=true, tag={name}")
        return s
    if proto == "vmess":
        obfs = "wss" if (c.get("tls") and _net(p) == "ws") else (
            "ws" if _net(p) == "ws" else ("over-tls" if c.get("tls") else "none"))
        s = (f"vmess={host}:{port}, method=none, password={c.get('id', '')}, "
             f"obfs={obfs}")
        if _net(p) == "ws":
            s += f", obfs-uri={_ws_path(p)}"
            if _ws_host(p):
                s += f", obfs-host={_ws_host(p)}"
        elif c.get("tls") and _sni(p):
            s += f", tls-host={_sni(p)}"
        s += f", tls-verification=false, fast-open=false, udp-relay=true, tag={name}"
        return s
    if proto == "trojan":
        s = (f"trojan={host}:{port}, password={c.get('password', '')}, over-tls=true, "
             f"tls-host={_sni(p) or host}, tls-verification=false, "
             f"fast-open=false, udp-relay=true, tag={name}")
        return s
    if proto in ("http", "https"):
        s = f"{proto}={host}:{port}"
        if c.get("username"):
            s += f", {c['username']}, {c.get('password', '')}"
        s += f", over-tls={'true' if proto == 'https' else 'false'}, tag={name}"
        return s
    if proto == "socks5":
        s = f"socks5={host}:{port}"
        if c.get("username"):
            s += f", {c['username']}, {c.get('password', '')}"
        s += f", tag={name}"
        return s
    return None


def build_quantumultx(proxies: List[Dict], smart: bool = True) -> str:
    names, lines = [], []
    for i, p in enumerate(proxies, 1):
        name = node_name(p, i)
        line = _qx_line(p, name)
        if line:
            names.append(name)
            lines.append(line)

    out = ["; 由 Relay 导出 · 仅含导出时可用节点", ""]
    out.append("[general]")
    out.append("server_check_url=http://www.gstatic.com/generate_204")
    out.append("")
    out.append("[server_local]")
    out += lines or ["; 没有可导出的节点"]
    out.append("")
    out.append("[policy]")
    out.append(f"static={GROUP_MANUAL}, {GROUP_AUTO}, {GROUP_DIRECT}"
               + (", " + ", ".join(names) if names else ""))
    out.append(f"url-latency-benchmark={GROUP_AUTO}, "
               + (", ".join(names) if names else GROUP_DIRECT)
               + ", check-interval=300, tolerance=50")
    out.append(f"static={GROUP_DIRECT}, direct")
    out.append("")
    out.append("[filter_local]")
    if smart:
        out.append("geoip, cn, direct")
    out.append(f"final, {GROUP_MANUAL}")
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------- 分享链接 / base64

def _link_ss(p: Dict, name: str) -> str:
    c = _cfg(p)
    userinfo = base64.urlsafe_b64encode(
        f"{c.get('method', 'aes-256-gcm')}:{c.get('password', '')}".encode()
    ).decode().rstrip("=")
    return f"ss://{userinfo}@{p['ip']}:{p['port']}#{_q(name)}"


def _link_vmess(p: Dict, name: str) -> str:
    c = _cfg(p)
    d = {"v": "2", "ps": name, "add": p["ip"], "port": str(p["port"]),
         "id": c.get("id", ""), "aid": str(c.get("aid", 0) or 0),
         "scy": c.get("security", "auto"), "net": _net(p),
         "type": "none", "host": _ws_host(p), "path": _ws_path(p),
         "tls": "tls" if c.get("tls") else "", "sni": _sni(p)}
    return "vmess://" + base64.b64encode(
        json.dumps(d, ensure_ascii=False).encode()).decode()


def _link_vless(p: Dict, name: str) -> str:
    c = _cfg(p)
    q = {"encryption": "none", "type": _net(p),
         "security": ("reality" if c.get("reality") else
                      ("tls" if c.get("tls") else "none"))}
    if _sni(p):
        q["sni"] = _sni(p)
    if _net(p) == "ws":
        q["path"] = _ws_path(p)
        if _ws_host(p):
            q["host"] = _ws_host(p)
    if c.get("flow"):
        q["flow"] = c["flow"]
    if c.get("reality"):
        q["pbk"] = c.get("public_key", "")
        q["sid"] = c.get("short_id", "")
        q["fp"] = c.get("fingerprint", "chrome")
    return f"vless://{c.get('id', '')}@{p['ip']}:{p['port']}?{urlencode(q)}#{_q(name)}"


def _link_trojan(p: Dict, name: str) -> str:
    c = _cfg(p)
    q = {}
    if _sni(p):
        q["sni"] = _sni(p)
    if _net(p) == "ws":
        q["type"] = "ws"
        q["path"] = _ws_path(p)
        if _ws_host(p):
            q["host"] = _ws_host(p)
    qs = ("?" + urlencode(q)) if q else ""
    return f"trojan://{c.get('password', '')}@{p['ip']}:{p['port']}{qs}#{_q(name)}"


def _q(s: str) -> str:
    from urllib.parse import quote
    return quote(s, safe="")


def urlencode(d: Dict) -> str:
    from urllib.parse import urlencode as _ue
    return _ue(d, quote_via=lambda x, *a: _q(x))


def build_links(proxies: List[Dict]) -> List[str]:
    out = []
    for i, p in enumerate(proxies, 1):
        name = node_name(p, i)
        proto = (p.get("protocol") or "").lower()
        fn = {"ss": _link_ss, "vmess": _link_vmess,
              "vless": _link_vless, "trojan": _link_trojan}.get(proto)
        if fn:
            try:
                out.append(fn(p, name))
            except Exception as e:  # 单个节点字段残缺不能拖垮整份导出，但要留痕
                from core import errlog
                errlog.record(e, "subscription.build_links",
                              f"{proto}://{p.get('ip')}:{p.get('port')}")
                continue
    return out


def build_links_text(proxies: List[Dict]) -> str:
    return "\n".join(build_links(proxies)) + "\n"


def build_base64_links(proxies: List[Dict]) -> str:
    """Shadowrocket / v2rayN 订阅：整个链接列表 base64（无换行、标准表）。"""
    body = "\n".join(build_links(proxies))
    return base64.b64encode(body.encode("utf-8")).decode()


# ---------------------------------------------------------------- sing-box / Hiddify

def singbox_outbound(p: Dict, tag: str) -> Optional[Dict]:
    proto = (p.get("protocol") or "").lower()
    c = _cfg(p)
    tls = {}
    if c.get("tls") or c.get("reality"):
        tls = {"enabled": True, "server_name": _sni(p) or p["ip"],
               "insecure": not _bool(c.get("verify_cert"))}
        if proto in ("vmess", "vless"):
            tls["utls"] = {"enabled": True, "fingerprint": c.get("fingerprint") or "chrome"}
        if c.get("reality"):
            tls["reality"] = {"enabled": True,
                              "public_key": c.get("public_key", ""),
                              "short_id": c.get("short_id", "")}
    transport = None
    if _net(p) == "ws":
        transport = {"type": "ws", "path": _ws_path(p),
                     "headers": {"Host": _ws_host(p)} if _ws_host(p) else {},
                     "max_early_data": 2048, "early_data_header_name": "Sec-WebSocket-Protocol"}

    if proto == "ss":
        o = {"type": "shadowsocks", "tag": tag, "server": p["ip"],
             "server_port": int(p["port"]), "method": c.get("method", "aes-256-gcm"),
             "password": c.get("password", "")}
        return o
    if proto == "vmess":
        o = {"type": "vmess", "tag": tag, "server": p["ip"], "server_port": int(p["port"]),
             "uuid": c.get("id", ""), "security": c.get("security", "auto"),
             "alter_id": int(c.get("aid", 0) or 0)}
        if tls:
            o["tls"] = tls
        if transport:
            o["transport"] = transport
        return o
    if proto == "vless":
        o = {"type": "vless", "tag": tag, "server": p["ip"], "server_port": int(p["port"]),
             "uuid": c.get("id", "")}
        if c.get("flow"):
            o["flow"] = c["flow"]
        if tls:
            o["tls"] = tls
        if transport:
            o["transport"] = transport
        return o
    if proto == "trojan":
        o = {"type": "trojan", "tag": tag, "server": p["ip"], "server_port": int(p["port"]),
             "password": c.get("password", "")}
        if tls:
            o["tls"] = tls
        if transport:
            o["transport"] = transport
        return o
    if proto in ("http", "https"):
        o = {"type": "http", "tag": tag, "server": p["ip"], "server_port": int(p["port"])}
        if c.get("username"):
            o["username"] = c["username"]
            o["password"] = c.get("password", "")
        if proto == "https":
            o["tls"] = {"enabled": True, "server_name": p["ip"], "insecure": True}
        return o
    if proto == "socks5":
        o = {"type": "socks", "tag": tag, "server": p["ip"], "server_port": int(p["port"]),
             "version": "5"}
        if c.get("username"):
            o["username"] = c["username"]
            o["password"] = c.get("password", "")
        return o
    return None


def build_singbox(proxies: List[Dict], mixed_port: int = 2080, smart: bool = True) -> str:
    tags, nodes = [], []
    for i, p in enumerate(proxies, 1):
        tag = node_name(p, i)
        o = singbox_outbound(p, tag)
        if o:
            tags.append(tag)
            nodes.append(o)

    proxy_group = {
        "type": "selector", "tag": "proxy", "outbounds": ["auto", "direct"] + tags,
        "default": "auto",
    }
    auto = {"type": "urltest", "tag": "auto", "outbounds": tags or ["direct"],
            "url": PROBE_URL, "interval": "5m", "tolerance": 50}
    direct = {"type": "direct", "tag": "direct"}

    route_rules = [
        {"action": "sniff"},
        {"protocol": "dns", "action": "hijack-dns"},
    ]
    if smart:
        route_rules += [
            {"ip_is_private": True, "outbound": "direct"},
            {"geoip": ["cn"], "outbound": "direct"},
            {"geosite": ["cn"], "outbound": "direct"},
        ]

    cfg = {
        "log": {"level": "warn", "timestamp": True},
        "dns": {"servers": [{"tag": "dns_proxy", "address": "https://1.1.1.1/dns-query"},
                            {"tag": "dns_direct", "address": "https://223.5.5.5/dns-query",
                             "detour": "direct"}],
                "final": "dns_proxy"},
        "inbounds": [{"type": "mixed", "tag": "mixed-in",
                      "listen": "127.0.0.1", "listen_port": int(mixed_port)}],
        "outbounds": [proxy_group, auto, direct] + nodes,
        "route": {"rules": route_rules, "final": "proxy",
                  "auto_detect_interface": True},
    }
    return json.dumps(cfg, ensure_ascii=False, indent=2)


# ---------------------------------------------------------------- 统一入口

# 导出给第三方客户端时的默认质量门槛。
# 必须与选路口径（core/ready.py）一致：能连通但网速不达标的节点对用户没有价值，
# 导出去只会让 Clash Verge / Shadowrocket 里一堆「测速 0」的节点，
# 用户会以为是导出功能坏了。默认不留空。
DEFAULT_EXPORT_MAX_LATENCY_MS = 1500
DEFAULT_EXPORT_MIN_KBPS = 200.0


def build(target: str, proxies: List[Dict], *, only_alive: bool = True,
          require_https: bool = False,
          max_latency_ms: int = DEFAULT_EXPORT_MAX_LATENCY_MS,
          min_speed_kbps: float = DEFAULT_EXPORT_MIN_KBPS, top: int = 0,
          smart: bool = True, mixed_port: int = 7890,
          mode: str = "all", proxy_domains=None,
          external_controller: str = "127.0.0.1:9090") -> Tuple[str, str, List[str]]:
    """生成订阅内容。

    默认门槛与「够用标准」同口径：延迟 ≤ 1500ms、速度 ≥ 200 KB/s，
    保证第三方客户端继承到的就是 Relay 判定为「够用」的线路。
    调用方显式传 0 表示「不设限」，或用 all=1 / limit=N 放宽门槛与数量。

    返回 (正文, Content-Type, 说明列表)。target 非法时抛 ValueError。
    """
    if target not in TARGETS:
        raise ValueError(f"不支持的订阅格式: {target}")
    if mode not in ("all", "selective"):
        raise ValueError(f"不支持的分流模式: {mode}")

    nodes, notes = select_nodes(
        proxies, target=target, only_alive=only_alive, require_https=require_https,
        max_latency_ms=max_latency_ms, min_speed_kbps=min_speed_kbps, top=top)

    if not nodes:
        notes.append("当前节点池没有满足条件的节点；请先在 Relay 里「抓取代理 → 验证全部」")

    if target == "clash":
        body = build_clash(nodes, mixed_port=mixed_port, smart=smart,
                           mode=mode, proxy_domains=proxy_domains,
                           external_controller=external_controller)
        if mode == "selective":
            domains = ", ".join(v for _, v in normalize_proxy_domains(proxy_domains))
            notes.append(f"selective 分流：仅 {domains} 走节点，其余直连")
    elif mode == "selective":
        notes.append("selective 分流目前仅作用于 Clash / mihomo 格式，本格式仍按默认规则导出")
    elif target == "surge":
        body = build_surge(nodes, smart=smart)
    elif target == "surfboard":
        body = build_surfboard(nodes, smart=smart)
    elif target == "quantumultx":
        body = build_quantumultx(nodes, smart=smart)
    elif target == "shadowrocket" or target == "v2ray":
        body = build_base64_links(nodes)
    elif target == "hiddify":
        body = build_singbox(nodes, mixed_port=mixed_port, smart=smart)
    elif target == "links":
        body = build_links_text(nodes)
    else:  # pragma: no cover
        raise ValueError(target)

    if target in ("shadowrocket", "v2ray"):
        notes.append("已按 base64 分享链接导出，客户端会自行测速排序，不继承 Relay 评分")
    return body, TARGETS[target][1], notes


def subscription_url(host: str, port: int, target: str, token: str = "",
                     scheme: str = "http", **opts) -> str:
    """拼出可直接粘贴进第三方客户端的订阅地址（参数名对客户端友好）。"""
    q = {"target": target}
    if token:
        q["token"] = token
    mapping = {
        "mixed_port": "port", "max_latency_ms": "max_latency",
        "min_speed_kbps": "min_speed", "require_https": "https",
        "external_controller": "controller",
    }
    for key, value in opts.items():
        if value in (None, "", 0, False):
            continue
        name = mapping.get(key, key)
        if isinstance(value, bool):
            value = 1 if value else 0
        q[name] = value
    try:
        port_num = int(port)
    except (TypeError, ValueError):
        port_num = 0
    authority = f"{host}:{port_num}" if port_num and port_num not in (80, 443) else host
    return f"{scheme}://{authority}/sub?{urlencode(q)}"


def all_targets() -> List[Dict[str, str]]:
    return [{"id": k, "name": v[0]} for k, v in TARGETS.items()]


def stamp() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")
