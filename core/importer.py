# -*- coding: utf-8 -*-
"""一键导入：自动识别用户粘贴/上传的内容，统一成 Relay 的节点结构。

支持识别（按探测顺序，命中即停）：
    clash      Clash / mihomo YAML（含 proxies: 段，ws-opts 等嵌套）
    singbox    sing-box / Hiddify JSON（{"outbounds": [...]}）
    relayjson  Relay 自己的 JSON 导出（[{ip, port, protocol}, ...]）
    surge      Surge 配置（[Proxy] 行 / [Proxy Group]）
    quanx      Quantumult X 配置（[server_local] 行）
    links      分享链接列表（ss:// vmess:// vless:// trojan:// http://）
    base64     以上链接列表的 base64（订阅最常见形态）
    csv        ip,port,protocol,... 带表头
    plain      ip:port 或 ip:port#备注

设计原则：**不猜错、要说话**。识别到什么都写进 ImportResult.format，
解析失败/跳过的条目计入 ImportResult.skipped 并带原因，前端直接展示。
"""
from __future__ import annotations

import base64
import binascii
import csv
import io
import json
import re
from typing import Any, Dict, List, Optional, Tuple

LINK_SCHEMES = ("ss://", "vmess://", "vless://", "trojan://", "http://", "https://", "socks://",
                "socks5://", "hysteria2://", "hy2://", "tuic://")

_IP_PORT_RE = re.compile(r"^(\d{1,3}(?:\.\d{1,3}){3}|[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}):(\d{2,5})")


class ImportResult:
    def __init__(self, fmt: str = "unknown"):
        self.format = fmt
        self.proxies: List[Dict[str, Any]] = []
        self.skipped: List[str] = []
        self.notes: List[str] = []

    def add(self, proxy: Optional[Dict]) -> None:
        if proxy:
            self.proxies.append(proxy)

    def skip(self, reason: str) -> None:
        if reason not in self.skipped:
            self.skipped.append(reason)

    @property
    def count(self) -> int:
        return len(self.proxies)

    def summary(self) -> str:
        parts = [f"识别为 {self.format}", f"解析出 {self.count} 个节点"]
        if self.skipped:
            parts.append("跳过 " + "、".join(self.skipped[:4]))
        return "，".join(parts)


def _proxy(ip: str, port: Any, protocol: str, config: Optional[Dict] = None,
           country: str = "", source: str = "import") -> Optional[Dict]:
    try:
        port_i = int(str(port).strip())
    except (TypeError, ValueError):
        return None
    host = str(ip).strip().strip("[]")
    if not host or not (0 < port_i < 65536):
        return None
    return {
        "ip": host, "port": port_i, "protocol": protocol.lower(),
        "country": country.upper(), "source": source, "anonymity": "",
        "config": config or {},
        "alive": False, "latency_ms": 0, "speed_kbps": 0.0,
        "https_ok": False, "cert": "", "cert_detail": "", "last_check": "",
    }


# ---------------------------------------------------------------- 分享链接

def _b64(text: str) -> str:
    s = text.strip().replace("-", "+").replace("_", "/")
    s += "=" * (-len(s) % 4)
    return base64.b64decode(s).decode("utf-8", "ignore")


def _from_link(link: str) -> Optional[Dict]:
    from core.protocols.links import parse_link
    try:
        return parse_link(link)
    except Exception:
        return None


def _parse_links(lines: List[str], res: ImportResult, source: str) -> int:
    ok = 0
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or line.startswith(";"):
            continue
        if not line.lower().startswith(LINK_SCHEMES):
            continue
        node = _from_link(line)
        if not node:
            scheme = line.split("://")[0]
            res.skip(f"{scheme} 解析失败")
            continue
        node["source"] = source
        node.setdefault("country", "")
        res.add(node)
        ok += 1
    return ok


# ---------------------------------------------------------------- Clash YAML

def _scalar(raw: str) -> Any:
    v = raw.strip()
    if not v:
        return ""
    if v[0] in "\"'" and v[-1] == v[0]:
        return v[1:-1]
    low = v.lower()
    if low in ("true", "false"):
        return low == "true"
    if low in ("null", "~"):
        return None
    if re.fullmatch(r"-?\d+", v):
        return int(v)
    if re.fullmatch(r"-?\d+\.\d+", v):
        return float(v)
    if v.startswith("[") and v.endswith("]"):
        inner = v[1:-1].strip()
        return [_scalar(x) for x in inner.split(",")] if inner else []
    return v


def _split_flow(body: str) -> List[str]:
    """按逗号切 flow 映射项，忽略引号、花括号、方括号内的逗号。"""
    parts, buf, depth, quote = [], [], 0, ""
    for ch in body:
        if quote:
            buf.append(ch)
            if ch == quote:
                quote = ""
            continue
        if ch in "\"'":
            quote = ch
            buf.append(ch)
            continue
        if ch in "{[":
            depth += 1
        elif ch in "}]":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append("".join(buf))
            buf = []
            continue
        buf.append(ch)
    if "".join(buf).strip():
        parts.append("".join(buf))
    return [x.strip() for x in parts if x.strip()]


def _parse_flow_mapping(body: str) -> Dict[str, Any]:
    """解析 `{ k: v, k2: { .. } }` 这种单行 flow 映射（机场订阅常见）。"""
    body = body.strip()
    if body.startswith("{"):
        body = body[1:]
    if body.endswith("}"):
        body = body[:-1]
    out: Dict[str, Any] = {}
    for part in _split_flow(body):
        k, sep, v = part.partition(":")
        if not sep:
            continue
        key = k.strip().strip("\"'")
        val = v.strip()
        if val.startswith("{") and val.endswith("}"):
            out[key] = _parse_flow_mapping(val)
        elif val.startswith("[") and val.endswith("]"):
            out[key] = [_scalar(x) for x in _split_flow(val[1:-1])]
        else:
            out[key] = _scalar(val)
    return out


def _parse_clash_blocks(text: str) -> List[Dict[str, Any]]:
    """把 proxies: 段解析成 list[dict]（不依赖 PyYAML），支持任意层嵌套。"""
    lines = text.splitlines()
    start = None
    for i, line in enumerate(lines):
        if re.match(r"^\s*proxies\s*:\s*$", line):
            start = i + 1
            break
    if start is None:
        return []

    items: List[Dict[str, Any]] = []
    cur: Optional[Dict[str, Any]] = None
    stack: List[Tuple[int, Dict[str, Any]]] = []   # (拥有者缩进, 目标字典)

    for line in lines[start:]:
        if not line.strip() or line.strip().startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        stripped = line.strip()

        if indent == 0 and not stripped.startswith("-"):
            break  # proxies 段结束

        if stripped.startswith("- "):
            body0 = stripped[2:].strip()
            if body0.startswith("{"):
                # flow 风格：- { name: A, type: ss, server: ..., reality-opts: { .. } }
                items.append(_parse_flow_mapping(body0))
                cur = None          # 后续缩进行不归属它
                stack = []
                continue
            cur = {}
            items.append(cur)
            stack = [(indent, cur)]
            body = stripped[2:]
            if ":" in body:
                k, _, v = body.partition(":")
                key = k.strip()
                if v.strip():
                    cur[key] = _scalar(v)
                else:
                    cur[key] = {}
                    stack.append((indent + 1, cur[key]))
            continue

        if cur is None:
            continue
        while stack and stack[-1][0] >= indent:
            stack.pop()
        target = stack[-1][1] if stack else cur
        k, _, v = stripped.partition(":")
        key = k.strip().strip("\"'")
        if v.strip():
            target[key] = _scalar(v)
        else:
            target[key] = {}
            stack.append((indent, target[key]))
    return items


def _clash_to_proxy(item: Dict[str, Any], res: ImportResult) -> Optional[Dict]:
    ptype = str(item.get("type", "")).lower()
    server = item.get("server") or item.get("address")
    port = item.get("port")
    if not server or not port:
        res.skip("Clash 条目缺 server/port")
        return None
    name = str(item.get("name") or "")
    country = _country_from_name(name)
    cfg: Dict[str, Any] = {}

    if ptype == "ss":
        cfg = {"method": item.get("cipher") or "aes-256-gcm",
               "password": item.get("password", "")}
    elif ptype == "vmess":
        ws = item.get("ws-opts") if isinstance(item.get("ws-opts"), dict) else {}
        headers = ws.get("headers") if isinstance(ws.get("headers"), dict) else {}
        cfg = {"id": item.get("uuid", ""), "aid": int(item.get("alterId") or 0),
               "security": item.get("cipher") or "auto",
               "tls": bool(item.get("tls")),
               "sni": item.get("servername") or item.get("sni") or "",
               "net": item.get("network") or "tcp",
               "path": ws.get("path", "/"), "host": headers.get("Host", "")}
    elif ptype == "vless":
        ws = item.get("ws-opts") if isinstance(item.get("ws-opts"), dict) else {}
        headers = ws.get("headers") if isinstance(ws.get("headers"), dict) else {}
        reality = item.get("reality-opts") if isinstance(item.get("reality-opts"), dict) else {}
        cfg = {"id": item.get("uuid", ""), "flow": item.get("flow", ""),
               "tls": bool(item.get("tls")) or bool(reality),
               "reality": bool(reality),
               "public_key": reality.get("public-key", ""),
               "short_id": reality.get("short-id", ""),
               "sni": item.get("servername") or item.get("sni") or "",
               "fingerprint": item.get("client-fingerprint", "chrome"),
               "net": item.get("network") or "tcp",
               "path": ws.get("path", "/"), "host": headers.get("Host", "")}
    elif ptype == "trojan":
        ws = item.get("ws-opts") if isinstance(item.get("ws-opts"), dict) else {}
        cfg = {"password": item.get("password", ""),
               "sni": item.get("sni") or item.get("servername") or "",
               "net": item.get("network") or "tcp", "path": ws.get("path", "/")}
    elif ptype in ("http", "https"):
        ptype = "https" if item.get("tls") else "http"
        cfg = {"username": item.get("username", ""), "password": item.get("password", "")}
    elif ptype == "socks5":
        cfg = {"username": item.get("username", ""), "password": item.get("password", "")}
    else:
        res.skip(f"Clash 协议 {ptype or '?'} 不支持")
        return None
    return _proxy(server, port, ptype, cfg, country=country)


_COUNTRY_HINTS = {
    "HK": ("香港", "hk", "hong", "hongkong"), "TW": ("台湾", "台北", "tw", "taiwan"),
    "JP": ("日本", "东京", "大阪", "jp", "japan", "tokyo"), "SG": ("新加坡", "狮城", "sg", "singapore"),
    "US": ("美国", "洛杉矶", "圣何塞", "us", "united", "america"), "KR": ("韩国", "首尔", "kr", "korea"),
    "GB": ("英国", "伦敦", "uk", "gb", "britain"), "DE": ("德国", "法兰克福", "de", "germany"),
    "FR": ("法国", "fr", "france"), "CA": ("加拿大", "ca", "canada"),
    "AU": ("澳大利亚", "澳洲", "au", "australia"), "RU": ("俄罗斯", "ru", "russia"),
    "IN": ("印度", "in", "india"), "TR": ("土耳其", "tr", "turkey"), "BR": ("巴西", "br", "brazil"),
}


def _country_from_name(name: str) -> str:
    low = name.lower()
    # 旗帜 emoji → ISO 两位码
    for ch in name:
        if "\U0001F1E6" <= ch <= "\U0001F1FF":
            try:
                idx = name.index(ch)
                a, b = name[idx], name[idx + 1]
                return chr(ord(a) - 0x1F1E6 + 65) + chr(ord(b) - 0x1F1E6 + 65)
            except Exception:
                break
    for code, hints in _COUNTRY_HINTS.items():
        if any(h in low for h in hints):
            return code
    return ""


def parse_clash(text: str) -> ImportResult:
    res = ImportResult("clash")
    items = _parse_clash_blocks(text)
    if not items:
        try:  # 有 PyYAML 时走正规解析，兼容手写不规范的 YAML
            import yaml  # type: ignore
            data = yaml.safe_load(text) or {}
            items = data.get("proxies") or []
        except Exception:
            items = []
    for item in items:
        if isinstance(item, dict):
            res.add(_clash_to_proxy(item, res))
    if not items:
        res.notes.append("没有找到 proxies 段")
    return res


# ---------------------------------------------------------------- sing-box JSON

def _singbox_outbound(o: Dict, res: ImportResult) -> Optional[Dict]:
    t = str(o.get("type", "")).lower()
    # 结构性出站（组/直连/黑洞）不是节点，静默跳过，不要计入"解析失败"
    if t in ("selector", "urltest", "direct", "block", "dns", "wireguard"):
        return None
    server = o.get("server")
    port = o.get("server_port") or o.get("port")
    if not server or not port:
        res.skip("sing-box 出站缺 server/port")
        return None
    tag = str(o.get("tag") or "")
    tls = o.get("tls") or {}
    transport = o.get("transport") or {}
    cfg: Dict[str, Any] = {}

    if t == "shadowsocks":
        t = "ss"
        cfg = {"method": o.get("method"), "password": o.get("password", "")}
    elif t == "vmess":
        cfg = {"id": o.get("uuid", ""), "aid": o.get("alter_id") or 0,
               "security": o.get("security") or "auto",
               "tls": bool(tls.get("enabled")), "sni": tls.get("server_name", ""),
               "net": transport.get("type") or "tcp", "path": transport.get("path", "/"),
               "host": (transport.get("headers") or {}).get("Host", "")}
    elif t == "vless":
        reality = tls.get("reality") or {}
        utls = tls.get("utls") or {}
        cfg = {"id": o.get("uuid", ""), "flow": o.get("flow", ""),
               "tls": bool(tls.get("enabled")), "reality": bool(reality.get("enabled")),
               "public_key": reality.get("public_key", ""), "short_id": reality.get("short_id", ""),
               "sni": tls.get("server_name", ""),
               "fingerprint": utls.get("fingerprint", "chrome"),
               "net": transport.get("type") or "tcp", "path": transport.get("path", "/"),
               "host": (transport.get("headers") or {}).get("Host", "")}
    elif t == "trojan":
        cfg = {"password": o.get("password", ""), "sni": tls.get("server_name", ""),
               "net": transport.get("type") or "tcp", "path": transport.get("path", "/")}
    elif t in ("http", "https"):
        t = "https" if tls.get("enabled") else "http"
        cfg = {"username": o.get("username", ""), "password": o.get("password", "")}
    elif t in ("socks", "socks5"):
        t = "socks5"
        cfg = {"username": o.get("username", ""), "password": o.get("password", "")}
    else:
        res.skip(f"sing-box 协议 {t or '?'} 不支持")
        return None
    return _proxy(server, port, t, cfg, country=_country_from_name(tag))


def parse_singbox(text: str) -> ImportResult:
    res = ImportResult("singbox")
    data = json.loads(text)
    outs = data.get("outbounds") if isinstance(data, dict) else None
    if not isinstance(outs, list):
        res.notes.append("没有 outbounds 段")
        return res
    for o in outs:
        if isinstance(o, dict):
            res.add(_singbox_outbound(o, res))
    return res


# ---------------------------------------------------------------- Surge / QX

_SURGE_LINE = re.compile(r"^\s*(?P<name>[^=]+?)\s*=\s*(?P<type>ss|vmess|trojan|http|https|socks5|snell|hysteria2)"
                         r"\s*,\s*(?P<host>[^,\s]+)\s*,\s*(?P<port>\d+)", re.I)


def parse_surge(text: str) -> ImportResult:
    res = ImportResult("surge")
    for line in text.splitlines():
        if line.strip().startswith("#") or line.strip().startswith("//"):
            continue
        m = _SURGE_LINE.match(line)
        if not m:
            continue
        name, ptype = m.group("name").strip(), m.group("type").lower()
        if ptype in ("snell", "hysteria2"):
            res.skip(f"Surge {ptype} 暂不支持导入")
            continue
        opts = {}
        for part in re.split(r",\s*(?=[a-z\-]+=)", line[m.end():]):
            if "=" in part:
                k, _, v = part.partition("=")
                opts[k.strip().lower()] = v.strip()
        cfg: Dict[str, Any] = {}
        if ptype == "ss":
            cfg = {"method": opts.get("encrypt-method", "aes-256-gcm"),
                   "password": opts.get("password", "")}
        elif ptype == "vmess":
            cfg = {"id": opts.get("username", ""), "tls": opts.get("tls") == "true",
                   "sni": opts.get("sni", ""),
                   "net": "ws" if opts.get("ws") == "true" else "tcp",
                   "path": opts.get("ws-path", "/"),
                   "host": (opts.get("ws-headers", "").split(":", 1)[-1]
                            if opts.get("ws-headers") else "")}
        elif ptype == "trojan":
            cfg = {"password": opts.get("password", ""), "sni": opts.get("sni", "")}
        elif ptype in ("http", "https"):
            cfg = {"username": opts.get("username", ""), "password": opts.get("password", "")}
        elif ptype == "socks5":
            cfg = {"username": opts.get("username", ""), "password": opts.get("password", "")}
        res.add(_proxy(m.group("host"), m.group("port"), ptype, cfg,
                       country=_country_from_name(name)))
    if not res.count:
        res.notes.append("没有匹配到 [Proxy] 行")
    return res


_QX_LINE = re.compile(r"^\s*(?P<type>shadowsocks|vmess|trojan|http|https|socks5)\s*=\s*"
                      r"(?P<host>[^:,\s]+):(?P<port>\d+)\s*,(?P<rest>.+)$", re.I)


def parse_quanx(text: str) -> ImportResult:
    res = ImportResult("quanx")
    for line in text.splitlines():
        if line.strip().startswith((";", "#", "//")):
            continue
        m = _QX_LINE.match(line)
        if not m:
            continue
        ptype = {"shadowsocks": "ss"}.get(m.group("type").lower(), m.group("type").lower())
        opts: Dict[str, str] = {}
        for part in m.group("rest").split(","):
            if "=" in part:
                k, _, v = part.partition("=")
                opts[k.strip().lower()] = v.strip()
        cfg: Dict[str, Any] = {}
        if ptype == "ss":
            cfg = {"method": opts.get("method", "aes-256-gcm"), "password": opts.get("password", "")}
        elif ptype == "vmess":
            obfs = opts.get("obfs", "none")
            cfg = {"id": opts.get("password", ""), "net": "ws" if "ws" in obfs else "tcp",
                   "tls": obfs.startswith("ws") or obfs == "over-tls",
                   "path": opts.get("obfs-uri", "/"), "host": opts.get("obfs-host", ""),
                   "sni": opts.get("tls-host", "")}
        elif ptype == "trojan":
            cfg = {"password": opts.get("password", ""), "sni": opts.get("tls-host", "")}
        elif ptype in ("http", "https"):
            cfg = {}
        elif ptype == "socks5":
            cfg = {}
        res.add(_proxy(m.group("host"), m.group("port"), ptype, cfg,
                       country=_country_from_name(opts.get("tag", ""))))
    if not res.count:
        res.notes.append("没有匹配到 [server_local] 行")
    return res


# ---------------------------------------------------------------- 其它

def parse_relay_json(text: str) -> ImportResult:
    res = ImportResult("relayjson")
    data = json.loads(text)
    if isinstance(data, dict):
        data = data.get("proxies") or data.get("nodes") or []
    for d in data if isinstance(data, list) else []:
        if not isinstance(d, dict) or "ip" not in d or "port" not in d:
            continue
        p = _proxy(d["ip"], d["port"], d.get("protocol", "http"),
                   d.get("config") if isinstance(d.get("config"), dict) else {},
                   country=d.get("country", ""), source="import")
        if p:
            for k in ("alive", "https_ok", "cert", "cert_detail",
                      "latency_ms", "speed_kbps", "last_check"):
                if k in d:
                    p[k] = d[k]
            res.add(p)
    return res


def parse_csv(text: str) -> ImportResult:
    res = ImportResult("csv")
    reader = csv.DictReader(io.StringIO(text))
    for row in reader:
        if not row:
            continue
        ip = row.get("ip") or row.get("host") or row.get("server")
        port = row.get("port")
        if not ip or not port:
            continue
        res.add(_proxy(ip, port, (row.get("protocol") or row.get("type") or "http"),
                       country=row.get("country", ""), source="import"))
    return res


def parse_plain(text: str) -> ImportResult:
    res = ImportResult("plain")
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        m = _IP_PORT_RE.match(line)
        if not m:
            continue
        rest = line[m.end():]
        proto = "http"
        for cand in ("socks5", "socks4", "https", "http"):
            if cand in rest.lower():
                proto = cand
                break
        res.add(_proxy(m.group(1), m.group(2), proto, source="import"))
    return res


# ---------------------------------------------------------------- 总入口

def _try_b64(text: str) -> Optional[str]:
    """判断是否 base64（含订阅常见的无 padding / urlsafe 形态）。"""
    compact = re.sub(r"\s+", "", text)
    if len(compact) < 16 or not re.fullmatch(r"[A-Za-z0-9+/=_\-]+", compact):
        return None
    try:
        decoded = _b64(compact)
    except (binascii.Error, ValueError):
        return None
    return decoded if "://" in decoded or decoded.count("\n") > 1 else None


def detect(text: str) -> str:
    """只做格式判定，不解析。前端用它显示"识别到 xxx"。"""
    t = (text or "").strip()
    if not t:
        return "empty"
    low = t.lower()
    if low.startswith(("<!doctype html", "<html")) or ("<html" in low[:400] and "</html>" in low):
        return "html"
    if re.search(r"^\s*proxies\s*:", t, re.M) or ("proxy-groups:" in low and "proxies:" in low):
        return "clash"
    if t.startswith("{") or t.startswith("["):
        try:
            data = json.loads(t)
        except Exception:
            data = None
        if isinstance(data, dict) and "outbounds" in data:
            return "singbox"
        if isinstance(data, list) and data and isinstance(data[0], dict) and "ip" in data[0]:
            return "relayjson"
        if isinstance(data, dict) and ("proxies" in data or "nodes" in data):
            return "relayjson"
    if re.search(r"^\s*\[Proxy\]\s*$", t, re.M):
        return "surge"
    if re.search(r"^\s*\[server_local\]\s*$", t, re.M) or re.search(
            r"^\s*(shadowsocks|vmess|trojan)\s*=\s*[^:\s]+:\d+", t, re.M):
        return "quanx"
    if any(line.strip().lower().startswith(LINK_SCHEMES) for line in t.splitlines()):
        return "links"
    if t.splitlines() and "," in t.splitlines()[0] and re.search(r"\bport\b", t.splitlines()[0], re.I):
        return "csv"
    if _IP_PORT_RE.match(t.splitlines()[0].strip()):
        return "plain"
    if _try_b64(t):
        return "base64"
    return "unknown"


PARSERS = {
    "clash": parse_clash,
    "singbox": parse_singbox,
    "relayjson": parse_relay_json,
    "surge": parse_surge,
    "quanx": parse_quanx,
    "csv": parse_csv,
    "plain": parse_plain,
}


def parse(text: str, source: str = "import") -> ImportResult:
    """自动识别并解析。base64 会先解码再递归识别。"""
    raw = (text or "").strip()
    fmt = detect(raw)
    if fmt == "empty":
        return ImportResult("empty")
    if fmt == "html":
        res = ImportResult("html")
        res.notes.append("拿到的是网页而不是订阅：多半是 token 失效、需要登录，或地址少了订阅路径")
        return res
    if fmt == "base64":
        decoded = _try_b64(raw) or ""
        inner = parse(decoded, source=source)
        inner.format = "base64 → " + inner.format
        return inner
    if fmt == "links":
        res = ImportResult("links")
        _parse_links(raw.splitlines(), res, source)
        return res
    if fmt in PARSERS:
        try:
            res = PARSERS[fmt](raw)
        except Exception as e:
            res = ImportResult(fmt)
            res.notes.append(f"解析失败：{type(e).__name__}: {e}")
        for p in res.proxies:
            p["source"] = source
        return res
    res = ImportResult("unknown")
    res.notes.append("无法识别的格式：请粘贴分享链接、订阅内容或 Clash / sing-box 配置")
    return res


def merge_dedup(existing: List[Dict], incoming: List[Dict]) -> Tuple[List[Dict], int, int]:
    """按 (host, port, protocol, config) 去重合并。返回 (合并后, 新增, 重复)。"""
    def key(p: Dict) -> Tuple:
        cfg = p.get("config") or {}
        return (p.get("ip"), int(p.get("port", 0)), p.get("protocol"),
                json.dumps(cfg, sort_keys=True, ensure_ascii=False))

    seen = {key(p) for p in existing}
    merged = list(existing)
    added = dup = 0
    for p in incoming:
        k = key(p)
        if k in seen:
            dup += 1
            continue
        seen.add(k)
        merged.append(p)
        added += 1
    return merged, added, dup
