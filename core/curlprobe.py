# -*- coding: utf-8 -*-
"""经内核的 socks 入站，用 curl 取一次真实数据（状态码 / 字节数 / 速度 / 证书校验码）。

为什么这层要用 curl：
    内核路径上「这条隧道通不通」本来就一直是 curl 判的（`core.selftest._socks_probe`），
    这套在 Windows 冻结包里已经稳定跑通。测速再走一套自研的 SOCKS5 + TLS 代码，
    等于同一个动作有两个实现：坏的那一份没人发现，症状就是「网络明明能用，
    速度一列全是未测得」。
    curl 还能顺手给出 `%{ssl_verify_result}`（0 = 证书链可信、域名对得上），
    证书结论和速度结论出自同一次真实访问，不用另开一条链路去猜。

口径：
    0 字节就是 0 字节。拿不到数据时返回空值，由调用方写「未测得」，
    绝不编一个看起来合理的数字。
"""
from __future__ import annotations

import os
import shutil
from typing import Any, Dict, List, Optional, Tuple

from core import proc as procmod

# 一次访问能拿到的全部信息，用 curl 的 write-out 变量拼成一行空格分隔。
# 末尾带上首字节时间：curl 的 speed_download 是「总字节 ÷ 全过程耗时」，
# 把 TLS 握手和首字节等待也算进分母，慢启动的节点会被算低一个量级。
# 真正的吞吐要拿「总字节 ÷ 首字节之后的耗时」。
_WRITE_OUT = ("%{http_code} %{size_download} %{speed_download} %{ssl_verify_result} "
              "%{time_total} %{time_starttransfer}")

# 探针页：Google 边缘节点上的 204，TLS 握手成功就说明隧道真的到了目标
PROBE_204 = "https://www.gstatic.com/generate_204"

# 测速源：按顺序试，第一个读到字节的算数
SPEED_URLS = (
    "https://speed.cloudflare.com/__down?bytes=262144",
    "https://proof.ovh.net/files/1Mb.dat",
)

WANT_BYTES = 262144

# curl 自己会按 --max-time 收手；Python 侧再兜一层，防止子进程卡在 DNS 之类的地方
_PAD = 4.0


def curl_path() -> str:
    """系统里的 curl 绝对路径；没有就返回空串（调用方回退内置实现）。"""
    found = shutil.which("curl")
    if found:
        return found
    # Windows 上 Path 里偶尔查不到 System32\curl.exe，补一次常见位置
    for cand in (r"C:\Windows\System32\curl.exe", r"C:\Windows\SysWOW64\curl.exe"):
        if os.path.isfile(cand):
            return cand
    return ""


def available() -> bool:
    return bool(curl_path())


def _parse(text: str) -> Optional[Dict[str, Any]]:
    parts = (text or "").split()
    if len(parts) < 5:
        return None
    try:
        code = parts[0].strip()
        size = int(float(parts[1]))
        raw_bps = float(parts[2])
        ssl = int(float(parts[3]))
        total = float(parts[4])
        ttfb = float(parts[5]) if len(parts) > 5 else 0.0
    except (TypeError, ValueError):
        return None
    # 吞吐只算首字节之后的传输期：把握手和等待算进分母会把慢节点算低一个量级
    span = total - ttfb
    bps = (size / span) if (size > 0 and span > 0.05) else raw_bps
    return {"code": code, "size": size, "bps": bps, "ssl": ssl,
            "total": total, "ttfb": ttfb}


def probe(socks: str, url: str, timeout: float = 12.0) -> Optional[Dict[str, Any]]:
    """经 socks 取一次 url。返回 {'code','size','bps','ssl','total'}，失败返回 None。

    curl 出错（超时、被 reset）也会照常打印 write-out，所以只要那一行能解析出来
    就返回结果，由调用方按 code 判断通不通；解析不出来才算这次探测没有结论。
    """
    exe = curl_path()
    if not exe or not socks:
        return None
    args = [
        exe, "-sS", "--socks5-hostname", str(socks),
        "-o", os.devnull,
        "--max-time", str(max(1, int(round(timeout)))),
        "-w", _WRITE_OUT,
        url,
    ]
    try:
        proc = procmod.run(args, capture_output=True, text=True,
                           timeout=timeout + _PAD)
    except Exception:
        return None
    return _parse(proc.stdout)


def cert_verdict(result: Optional[Dict[str, Any]]) -> Tuple[str, str]:
    """把 curl 的 ssl_verify_result 翻译成四端统一的证书结论（ok / bad / 空）。"""
    from core.checker import CERT_BAD, CERT_OK
    if not result:
        return "", ""
    ssl = result.get("ssl")
    if ssl is None:
        return "", ""
    if not ssl:
        return CERT_OK, ""
    return CERT_BAD, _SSL_REASONS.get(int(ssl), f"证书校验未通过（curl 校验码 {ssl}）")


# curl 的常见校验证实码 → 给人看的一句话
_SSL_REASONS = {
    10: "证书已过期或尚未生效",
    18: "证书链不完整",
    19: "证书链的根证书不受信任",
    20: "证书签发者不受信任（多为中间人换了证书）",
    60: "证书不受信任（自签或签发者不明）",
    62: "证书与访问的域名不符",
    77: "证书撤销状态无法确认",
}


def speed_kbps(socks: str, timeout: float = 12.0,
               urls: Optional[List[str]] = None) -> Tuple[float, str]:
    """经 socks 下载一小段数据算速度，返回 (KB/s, 用了哪个源)。

    读到 0 字节就换下一个源；第一个源给出偏低的数（跨境链路刚起步常见）
    也会再试一个，取更高的那个。全都不行返回 (0.0, "")，调用方据此写「未测得」。
    """
    best, used = 0.0, ""
    for url in (urls or SPEED_URLS):
        res = probe(socks, url, timeout=timeout)
        if not res or res["size"] <= 0 or res["bps"] <= 0:
            continue
        kbps = res["bps"] / 1024.0
        if kbps > best:
            best, used = kbps, url
        if best >= 100.0:
            break
    return best, used
