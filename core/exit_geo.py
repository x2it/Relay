# -*- coding: utf-8 -*-
"""出口 IP 的归属核验。

为什么必须有：节点名里标的「美国01[直连]」只是订阅方的命名，不是事实。
真正决定「能不能打开境外站」的是**这个节点出去时用的哪个 IP**——
同一份订阅里，出口可能随机落在境内段（那样 Google 必然打不开），
也可能落在境外段（正常）。

面板上「12 国 25 节点、连通率 100%」如果不配出口核验，就是在骗人：
节点确实连得通，但连到的是境内出口。

做法：经节点问归属 API（节点在境外，问得动；本机问不到）。
查不到就留空——不猜，也不拿「节点名里的国家」冒充实测值。
"""
from __future__ import annotations

import json
from typing import Dict, List, Optional, Tuple

# 归属 API：互为备份。ipinfo.io 覆盖广、免费额度够用；
# ip-api.com 字段更全但走 http（隧道里可能被中间设备拦），放第二。
GEO_APIS = (
    ("ipinfo.io", "https://ipinfo.io/json"),
    ("ip-api.com", "http://ip-api.com/json/?fields=status,country,countryCode,isp,org,query"),
)

# 常见国家码 → 中文名（面板上要显示中文，机器字段保持 ISO 码）
COUNTRY_NAMES = {
    "HK": "香港", "TW": "台湾", "JP": "日本", "SG": "新加坡", "US": "美国",
    "KR": "韩国", "GB": "英国", "DE": "德国", "FR": "法国", "NL": "荷兰",
    "CA": "加拿大", "AU": "澳大利亚", "RU": "俄罗斯", "TR": "土耳其",
    "MY": "马来西亚", "PH": "菲律宾", "ID": "印尼", "TH": "泰国",
    "IN": "印度", "BR": "巴西", "AR": "阿根廷", "IT": "意大利", "ES": "西班牙",
    "SE": "瑞典", "NO": "挪威", "FI": "芬兰", "DK": "丹麦", "PL": "波兰",
    "CN": "中国", "VN": "越南", "AE": "阿联酋", "IL": "以色列", "ZA": "南非",
    "MX": "墨西哥", "CL": "智利", "IE": "爱尔兰", "AT": "奥地利", "BE": "比利时",
    "PT": "葡萄牙", "CZ": "捷克", "RO": "罗马尼亚", "UA": "乌克兰", "KZ": "哈萨克斯坦",
    "MO": "澳门", "NZ": "新西兰",
}


def country_name(code: str) -> str:
    """ISO 国家码 → 中文名；查不到就返回原样。"""
    return COUNTRY_NAMES.get((code or "").upper(), code or "")


def _parse_ipinfo(data: Dict) -> Tuple[str, str, str, str, str]:
    """ipinfo.io 的 JSON → (国家码, 国家名, 运营商/ASN, ASN 号, ASN 名)"""
    code = (data.get("country") or "").upper()
    org = data.get("org") or ""
    asn_obj = data.get("asn") or {}
    asn = ""
    as_name = ""
    if isinstance(asn_obj, dict):
        asn = str(asn_obj.get("asn") or "")
        as_name = str(asn_obj.get("name") or "")
    elif isinstance(asn_obj, str):
        asn = asn_obj
    return code, country_name(code), org, asn, as_name


def _parse_ip_api(data: Dict) -> Tuple[str, str, str, str, str]:
    """ip-api.com 的 JSON → (国家码, 国家名, 运营商/ASN, ASN 号, ASN 名)"""
    if str(data.get("status") or "").lower() != "success":
        return "", "", "", "", ""
    code = (data.get("countryCode") or "").upper()
    org = data.get("isp") or data.get("org") or ""
    asn = str(data.get("as") or "")
    return code, country_name(code), org, asn, ""


def lookup(node: Dict, timeout: float = 15.0) -> Optional[Dict]:
    """查这个节点的出口归属。

    返回 {"ip", "country", "country_name", "org", "asn", "as_name"}；查不到返回 None。

    走的是**取数用的同一条链路**（core.node_tunnel）：
    以前这里自己拼了一套 TLS + HTTP，和取数链路各走各的——
    于是 REALITY 这类内置栈做不了的节点在这里也是「查不到」，
    面板上出口一栏永远空白，看起来像「没测过」而不是「这条节点不支持」。
    """
    res = _lookup_via_tunnel(node, timeout)
    if res:
        return res
    return _lookup_via_builtin(node, timeout)


def _lookup_via_tunnel(node: Dict, timeout: float) -> Optional[Dict]:
    """经 core.node_tunnel 查（与取数同链路，支持内核回退的协议）。"""
    try:
        from core import node_tunnel
    except Exception:  # noqa: BLE001
        return None
    for _name, url in GEO_APIS:
        try:
            res = node_tunnel.fetch_via_node_full(
                node, url, timeout=timeout, max_bytes=16 * 1024)
        except Exception:  # noqa: BLE001
            continue
        if not res or res.status != 200 or not res.body:
            continue
        try:
            data = json.loads(res.body.decode("utf-8", "replace"))
        except Exception:  # noqa: BLE001
            continue
        if "ipinfo" in url:
            code, name, org, asn, as_name = _parse_ipinfo(data)
        else:
            code, name, org, asn, as_name = _parse_ip_api(data)
        ip = (data.get("ip") or data.get("query") or "").strip()
        if not (ip and code):
            continue
        return {"ip": ip, "country": code, "country_name": name,
                "org": org, "asn": asn, "as_name": as_name}
    return None


def _lookup_via_builtin(node: Dict, timeout: float) -> Optional[Dict]:
    """内置协议栈直查（老路径，保留作为隧道不可用时的兜底）。"""
    try:
        from core.protocols import connect_proxy, tls_over_stream
        raw = connect_proxy(node, "ipinfo.io", 443, timeout=timeout)
        tls = tls_over_stream(raw, "ipinfo.io", timeout=timeout, verify_cert=False)
        tls.sendall(b"GET /json HTTP/1.1\r\nHost: ipinfo.io\r\n"
                    b"Accept: application/json\r\nConnection: close\r\n\r\n")
        tls.settimeout(timeout)
        buf = b""
        while len(buf) < 8192:
            try:
                chunk = tls.recv(4096)
            except Exception:  # noqa: BLE001
                break
            if not chunk:
                break
            buf += chunk
            if b"\r\n\r\n" in buf and len(buf) > 200:
                break
        try:
            tls.close()
        except Exception:  # noqa: BLE001
            pass
        body = buf.split(b"\r\n\r\n", 1)[-1] if b"\r\n\r\n" in buf else buf
        data = json.loads(body.decode("utf-8", "replace"))
        code, name, org, asn, as_name = _parse_ipinfo(data)
        ip = (data.get("ip") or "").strip()
        if not (ip and code):
            return None
        return {"ip": ip, "country": code, "country_name": name,
                "org": org, "asn": asn, "as_name": as_name}
    except Exception:  # noqa: BLE001
        return None


def annotate(node: Dict, geo: Optional[Dict]) -> bool:
    """把实测归属写进节点，并判断「标注与实测是否对得上」。

    节点名里标的「美国01」「日本02」是订阅方的命名，不是事实。
    真正出去的是哪个 IP、落在哪个国家、哪家运营商，才是事实。
    对不上就打 geo_mismatch——面板上要显式提示「地域存疑」，
    不能让用户按标注的国家去做判断（换 IP 选地域、绕过地区限制、
    看广告投放地域，全都要按实测出口算）。

    返回是否对得上（查不到归属时算「对得上」，不制造假警报）。
    """
    if not geo:
        return True
    node["exit_ip"] = geo.get("ip") or ""
    node["exit_country"] = geo.get("country") or ""
    node["exit_country_name"] = geo.get("country_name") or ""
    node["exit_org"] = geo.get("org") or ""
    node["exit_asn"] = geo.get("asn") or ""
    node["exit_as_name"] = geo.get("as_name") or ""
    labeled = (node.get("country") or "").upper()
    actual = (geo.get("country") or "").upper()
    mismatch = bool(labeled and actual and labeled != actual)
    node["geo_mismatch"] = mismatch
    return not mismatch


def mark_duplicate_exits(nodes: List[Dict]) -> Dict[str, int]:
    """标出「出口 IP 相同」的节点，并给出每个出口的节点数。

    为什么要在意：一份订阅里 35 个节点可能只落在 2~3 个出口 IP 上。
    对用户来说这不是 35 条线路，而是 2~3 条——面板按 35 条报、
    用户按 35 条去试，浪费的全是自己的时间。标出来之后，
    订阅导出也可以按「一个出口留一条」收敛。
    """
    counter: Dict[str, int] = {}
    for n in nodes:
        ip = str(n.get("exit_ip") or "").strip()
        if ip:
            counter[ip] = counter.get(ip, 0) + 1
    for n in nodes:
        ip = str(n.get("exit_ip") or "").strip()
        n["exit_dup"] = bool(ip and counter.get(ip, 0) > 1)
        n["exit_dup_count"] = counter.get(ip, 0) if ip else 0
    return counter


def exit_country_of(ip: str) -> str:
    """给一个已知的出口 IP 判国家码。

    本地没有 geoip 库，刻意不猜：项目里 core/routes.py 明确写过
    「归属地不做本地猜测」——宁可空着让人去实测，也别给个假的国家。
    要国家码请用 lookup()（经节点问归属 API）。
    """
    return ""
