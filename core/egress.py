# -*- coding: utf-8 -*-
"""出口自检（egress probe）：回答「现在的出口能不能真的打开这些站」。

「节点能不能连」和「浏览器能不能打开网页」是两件事。前者是 TCP/TLS 握手，
后者是完整 HTTP 响应 + 页面真的渲染了（有 <title>）。用户抱怨「显示可用却打不开」
的根因，就是把前者当成了后者。

本模块是全仓唯一的「出口可用性判定」实现：
- 桌面「诊断」弹窗第 1 节、`Relay.exe --selftest`、Web `/api/v1/egress`、
  Android `LinkSelfTest` 都按这里的目标清单与判定口径走（docs/05 §14）；
- 只测 **经代理** 的路径，绝不直连，杜绝「本机能直连却报代理可用」的假阳性。

判定口径（与 core/ready.py 的节点级口径区分）
--------------------------------------------
一次探测算通过需同时满足：HTTP 200 + 响应体里存在非空 <title>。
只有状态码没有页面（例如被中间设备回的空 200）不算通过。
"""
from __future__ import annotations

import re
import socket
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

# 目标清单：桌面 / Web / CLI / 安卓共用这一份，不允许各端各写一套。
#
# 清单按「用户真正会打开的站」排，不按「技术上能不能测」排：
# twitter / x / wikipedia 以前不在清单里，于是 ?sites=twitter 被静默丢掉
# （返回的 items 里没有这一项，却没有任何提示），调用方以为测过了。
SITES: Tuple[Tuple[str, str], ...] = (
    ("google", "https://www.google.com/"),
    ("youtube", "https://www.youtube.com/"),
    ("facebook", "https://www.facebook.com/"),
    ("github", "https://github.com/"),
    ("twitter", "https://twitter.com/"),
    ("x", "https://x.com/"),
    ("wikipedia", "https://www.wikipedia.org/"),
)

# 兼容旧名（core/selftest.py 的历史调用与测试引用过 TARGETS）
TARGETS: List[Tuple[str, str]] = list(SITES)

# 「出口可用」只看这两个站点：用户真正想打开的 Google 与 Facebook
CORE_SITES = frozenset({"google", "facebook"})

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/122.0 Safari/537.36 Relay/1.0")

# 判定为「页面真的渲染了」的最小字节数：目的是挡住空 200 / 探针页。
MIN_BYTES = 512

# 目标站按出口 IP 拒绝的典型状态码：链路是通的，换出口即可，不算出口故障。
BLOCKED_STATUS = (400, 401, 403, 429, 451)

# 查出口公网 IP 的源：多个源互为备份，任一成功即可。
# 为什么需要它：用户关心三件事——「我现在是什么 IP」「这个 IP 是不是被
# 站点拉黑了」「能不能换一个」。前两件都要先知道 IP 是什么才谈得上。
IP_SOURCES: Tuple[Tuple[str, str], ...] = (
    ("api.ipify.org", "https://api.ipify.org/"),
    ("ifconfig.me", "https://ifconfig.me/ip"),
    ("icanhazip.com", "https://icanhazip.com/"),
)
_IP_RE = re.compile(r"\b(\d{1,3}(?:\.\d{1,3}){3})\b")


def detect_exit_ip(session_proxy: str, timeout: float = 10.0,
                   token: str = "") -> Tuple[str, str]:
    """查当前出口的公网 IP。返回 (ip, error)。

    查不到不算失败——出口体检的主要结论不依赖它；但查不到本身就是信息
    （比如某些出口只放行特定域名），所以把原因带回去，不静默吞掉。
    """
    try:
        import requests
    except Exception:  # noqa: BLE001
        return "", "requests 不可用"
    headers = {"User-Agent": UA}
    if token:
        headers["Proxy-Authorization"] = "Basic " + _basic(token)
    # 代理地址为空 = 直连（云端部署没有本地代理时就是这种情况）。
    # 传空串给 requests 会被当成无效代理，必须整个 proxies 参数省掉。
    proxies = {"http": session_proxy, "https": session_proxy} if session_proxy else None
    last = ""
    for host, url in IP_SOURCES:
        try:
            r = requests.get(url, timeout=timeout, proxies=proxies,
                             headers=headers, allow_redirects=True)
            body = (r.text or "").strip()
            m = _IP_RE.search(body)
            if m:
                return m.group(1), ""
            last = f"{host} 返回了无法解析的内容"
        except Exception as exc:  # noqa: BLE001
            last = f"{host}: {type(exc).__name__}"
    return "", last or "所有出口 IP 查询源都失败"


def title_of(body: str) -> str:
    """取 <title> 文本；没有就返回空串（比抛异常更有用：调用方要的是判断）。"""
    low = (body or "").lower()
    i = low.find("<title")
    if i < 0:
        return ""
    # 闭合标签也必须在小写副本里找：真实页面会出现 <TITLE>…</TITLE>，
    # 用原串大小写敏感查找会漏判成「没有标题」（曾被自检测试抓到）。
    j = low.find("</title>", i)
    if j <= i:
        return ""
    return body[i:j].split(">", 1)[-1].strip()[:90]


def is_pass(status: int, body: str) -> bool:
    """统一判定：200 + 有 <title + 非空标题。"""
    if status != 200:
        return False
    return bool(title_of(body)) if body else False


@dataclass
class SiteResult:
    site: str
    url: str
    ok: bool = False
    status: int = 0
    bytes: int = 0
    seconds: float = 0.0
    title: str = ""
    error: str = ""
    # 目标站拒绝（400/403/429）：链路是通的，是站点按 IP 拦人。
    # 真实浏览器带 cookie 往往能进（实测 Facebook 就是这样），所以不能当「出口不可用」。
    blocked: bool = False

    def to_dict(self) -> Dict[str, object]:
        d: Dict[str, object] = {"site": self.site, "url": self.url, "ok": self.ok,
                                "status": self.status, "bytes": self.bytes,
                                "seconds": self.seconds}
        if self.title:
            d["title"] = self.title
        if self.error:
            d["error"] = self.error
        if self.blocked:
            d["blocked"] = True
        return d

    def line(self) -> str:
        """一行白话，桌面弹窗 / CLI / Web 日志共用，避免三处各写一套文案。"""
        if self.ok:
            return f"{self.site:9s} 200 {self.bytes}B {self.seconds:.2f}s  {self.title}"
        if self.error:
            return f"{self.site:9s} 失败 {self.error}"
        if self.blocked:
            return (f"{self.site:9s} HTTP {self.status} 被目标站拒绝"
                    f"（链路通，换出口再试）")
        return f"{self.site:9s} {self.status or '-'} {self.bytes}B {self.seconds:.2f}s"


@dataclass
class Report:
    proxy: str
    items: List[SiteResult] = field(default_factory=list)
    error: str = ""
    elapsed: float = 0.0
    exit_ip: str = ""          # 当前出口的公网 IP
    exit_ip_error: str = ""    # 查不到时的原因（不掩盖：查不到本身是信息）

    @property
    def total(self) -> int:
        return len(self.items)

    @property
    def passed(self) -> int:
        return sum(1 for i in self.items if i.ok)

    @property
    def ok(self) -> bool:
        """至少 Google 或 Facebook 通，就算「出口可用」，这是用户真正在意的目标。"""
        return is_usable([{"site": i.site, "ok": i.ok} for i in self.items])

    @property
    def passed_text(self) -> str:
        return f"{self.passed}/{self.total}"

    def conclusion(self) -> str:
        """结论只允许这几种说法，不允许「已连接」这类没有证据的表述。"""
        if self.error:
            return self.error
        if self.ok:
            others = [i for i in self.items if not i.ok]
            if not others:
                return "出口可用（全部目标通过）"
            failed = [i.site for i in others if not i.blocked]
            blocked = [i.site for i in others if i.blocked]
            if failed:
                return f"出口可用（{'、'.join(failed)} 未通过）"
            return f"出口可用（{'、'.join(blocked)} 被目标站拒绝，非链路问题）"
        if self.passed:
            return "出口不稳定（仅有部分目标通过）"
        return "出口不可用（没有任何目标能打开）"

    def advice(self) -> str:
        # 有站点被按 IP 拒绝时，明确指向「换出口」而不是泛泛的「重试」——
        # 这两件事的处置完全不同：前者要换节点，后者要等。
        # 注意判定放在最前：即使核心站点都没过，只要有一站是「被拒绝」，
        # 那也是「换个出口就好」，不是「出口彻底不可用」。
        blocked = [i.site for i in self.items if i.blocked]
        if blocked:
            return (f"{'、'.join(blocked)} 按当前出口 IP 拒绝了请求，"
                    f"换一个出口节点再试")
        if self.ok:
            return "浏览器代理指向本软件地址即可直接使用"
        if self.error:
            return "先启动本地代理，再点一次自检"
        return "换一个可用节点或导入自备订阅后重试"

    def lines(self) -> List[str]:
        out = [i.line() for i in self.items]
        if self.exit_ip:
            out.append(f"出口 IP     {self.exit_ip}")
        elif self.exit_ip_error:
            out.append(f"出口 IP     查不到（{self.exit_ip_error}）")
        out.append(self.conclusion())
        return out

    def to_dict(self) -> Dict[str, object]:
        d: Dict[str, object] = {
            "proxy": self.proxy, "ok": self.ok, "passed": self.passed_text,
            "conclusion": self.conclusion(), "advice": self.advice(),
            "elapsed": round(self.elapsed, 2),
            "items": [i.to_dict() for i in self.items],
        }
        if self.exit_ip:
            d["exit_ip"] = self.exit_ip
        if self.exit_ip_error:
            d["exit_ip_error"] = self.exit_ip_error
        if self.error:
            d["error"] = self.error
        return d


def proxy_url(host: str, port: int, token: str = "") -> str:
    """把监听地址拼成 requests 认识的代理 URL（带访问口令时内联到 URL）。

    监听地址可能是通配地址（开了局域网访问就是 0.0.0.0），拿它当代理地址在
    Windows 上会直接 WinError 10049，所以这里统一换成本机可连地址。
    """
    from core import netinfo
    auth = f"{token}@" if token else ""
    return f"http://{auth}{netinfo.connect_host(host)}:{port}"


def _probe(session_proxy: str, site: str, url: str, timeout: float,
           token: str = "") -> SiteResult:
    res = SiteResult(site=site, url=url)
    t0 = time.time()
    try:
        import requests

        headers = {"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"}
        if token:
            headers["Proxy-Authorization"] = "Basic " + _basic(token)
        r = requests.get(url, timeout=timeout,
                         proxies={"http": session_proxy, "https": session_proxy},
                         headers=headers, allow_redirects=True)
        body = r.text or ""
        res.status = r.status_code
        res.bytes = len(r.content or b"")
        res.title = title_of(body)
        res.ok = is_pass(res.status, body)
        if not res.ok and res.status in BLOCKED_STATUS:
            # 有响应、只是站点按 IP 拒绝：证据留着，结论里单独说明
            res.blocked = True
            res.error = ""
        elif not res.ok and res.status == 200 and not res.title:
            res.error = "响应无标题（疑似拦截页/空响应）"
    except Exception as exc:  # 网络异常不吞：原文落到结果里给用户看
        res.error = _explain(exc, _proxy_verdict(session_proxy, site_and_host(url)[0],
                                                 site_and_host(url)[1], timeout, token))
    res.seconds = round(time.time() - t0, 2)
    return res


def _explain(exc: BaseException, proxy_status: int = 0) -> str:
    """把底层异常翻成一眼能看懂的原因（保留原始类型，方便排查）。"""
    text = f"{type(exc).__name__}: {exc}"
    low = str(exc).lower()
    if "unable to connect to proxy" in low or "proxyerror" in low:
        if proxy_status == 502:
            return "本地代理回 502：没有可用出口节点（先抓节点或验证）"
        if proxy_status == 407:
            return "本地代理要求访问口令（Token），检查设置里的 Token"
        if proxy_status == 403:
            return "本地代理拒绝了这次转发（隐私模式或分流规则拦下）"
        if proxy_status:
            return f"本地代理拒绝建立隧道（HTTP {proxy_status}）"
        return "连不上本地代理（未启动 / 端口被占用）"
    if "timed out" in low or "timeout" in low:
        return "超时（出口太慢或站点不可达）"
    if "sslerror" in low or "certificate" in low:
        return "TLS 握手失败（节点被中间设备干扰）"
    if "name or service" in low or "getaddrinfo" in low or "nodename" in low:
        return "域名解析失败（隧道内 DNS 不可用）"
    return text[:160]


def is_usable(checks: Iterable[dict]) -> bool:
    """「出口可用」的唯一判据：核心站点（Google / Facebook）任一通过。

    命令行退出码、桌面结论、Web 接口、安卓自检全部调它，避免一处说可用、
    另一处说失败，4/4 全通才叫成功是错的：Facebook 会按 IP 拒绝（400），
    链路完全正常也永远到不了 4/4。
    """
    return any(bool(c.get("ok")) and c.get("site") in CORE_SITES for c in checks)


def site_and_host(url: str) -> Tuple[str, int]:
    """从 URL 里取 host 与端口，用于自己发起 CONNECT 探测。"""
    from urllib.parse import urlparse
    p = urlparse(url)
    return (p.hostname or "", p.port or (443 if p.scheme == "https" else 80))


def _proxy_verdict(proxy: str, host: str, port: int, timeout: float,
                   token: str = "") -> int:
    """亲自发一次 CONNECT，读代理回的状态码（失败返回 0）。

    为什么需要它：requests 把「代理明确回了 502」和「代理根本没在听」都报成
    ProxyError('Unable to connect to proxy')，照抄这句话会把「没有可用出口」
    说成「代理没启动」，用户照着错的提示去修，永远修不好。
    """
    from urllib.parse import urlparse
    p = urlparse(proxy)
    phost, pport = p.hostname or "127.0.0.1", p.port or 80
    sock = None
    try:
        sock = socket.create_connection((phost, pport), timeout=min(timeout, 8))
        sock.settimeout(min(timeout, 8))
        lines = [f"CONNECT {host}:{port} HTTP/1.1", f"Host: {host}:{port}",
                 "Proxy-Connection: keep-alive"]
        if token:
            lines.append("Proxy-Authorization: Basic " + _basic(token))
        sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1"))
        head = sock.recv(128).decode("latin-1", "ignore").split("\r\n", 1)[0]
        parts = head.split()
        return int(parts[1]) if len(parts) >= 2 and parts[1].isdigit() else 0
    except Exception:
        return 0
    finally:
        try:
            sock.close()
        except Exception:
            pass


def advice_for(alive: int, speed_kbps: float = 0.0, proxy_running: bool = True,
               proxy_addr: str = "") -> List[str]:
    """按当前状态列出修复步骤（不带序号、不带写死地址，由界面按 1..n 连排）。

    两个必须遵守的点，都是被真实截图验出来的毛病：
    1. 序号不能写进文案。建议是按条件拼的，写死序号就会出现「1、2、4、5」跳号，
       用户以为漏了一条。
    2. 地址不能写死 127.0.0.1:8888。用户改过端口后，建议还教他去设旧端口，
       照着做只会更乱。
    """
    steps: List[str] = []
    if alive <= 0:
        steps.append("「抓取节点」再「验证全部」，先拿到可用节点")
    if not proxy_running:
        steps.append("点「启动本地代理」")
    if alive > 0 and speed_kbps < 10:
        steps.append("右键该节点解锁，让自动切换挑快节点")
    addr = proxy_addr or "本地代理地址"
    steps.append(f"浏览器代理设为 {addr}（HTTP 和 HTTPS 都要）")
    steps.append("如仍不通，重新抓取验证（公开节点易失效）")
    return steps


def _basic(token: str) -> str:
    import base64
    return base64.b64encode(f"relay:{token}".encode()).decode()


def verify(proxy: str, targets: Optional[Iterable[Tuple[str, str]]] = None,
           timeout: float = 20, parallel: bool = True,
           token: str = "") -> Report:
    """经 `proxy`（http://host:port）真实拉取各目标首页，返回结构化报告。

    四个站点并发跑，最坏等待 = 单个 timeout，而不是 4×timeout。
    """
    t0 = time.time()
    rep = Report(proxy=proxy)
    if not proxy:
        rep.error = "没有可用的代理地址"
        rep.elapsed = round(time.time() - t0, 2)
        return rep
    items = list(targets or SITES)
    if parallel and len(items) > 1:
        with ThreadPoolExecutor(max_workers=min(4, len(items))) as ex:
            rep.items = list(ex.map(
                lambda t: _probe(proxy, t[0], t[1], timeout, token), items))
    else:
        rep.items = [_probe(proxy, s, u, timeout, token) for s, u in items]
    # 出口公网 IP：与站点探测并发跑，不额外拖时间。
    # 拿它是因为用户真正要判断的是「我现在是哪个 IP、这个 IP 被站点拉黑没有」。
    try:
        with ThreadPoolExecutor(max_workers=1) as ex:
            fut = ex.submit(detect_exit_ip, proxy, min(timeout, 10.0), token)
            rep.exit_ip, rep.exit_ip_error = fut.result(timeout=timeout + 2)
    except Exception as exc:  # noqa: BLE001
        rep.exit_ip, rep.exit_ip_error = "", f"查询失败：{type(exc).__name__}"
    rep.elapsed = round(time.time() - t0, 2)
    return rep


def verify_live(server, timeout: float = 20, targets: Optional[Sequence] = None) -> Report:
    """对正在运行的 LocalProxyServer 做自检（桌面弹窗用这个）。

    直接读 server 的真实监听地址，测的是「用户此刻的出口」，
    而不是另起一个代理另测一遍，否则测通了自己也说不清和界面是不是一回事。
    """
    host = getattr(server, "client_host", lambda: getattr(server, "host", "127.0.0.1"))()
    port = getattr(server, "port", 0)
    token = getattr(server, "auth_token", "") or ""
    if not port:
        return Report(proxy="", error="本地代理未运行")
    return verify(proxy_url(host, port), targets=targets, timeout=timeout, token=token)
