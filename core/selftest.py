# -*- coding: utf-8 -*-
"""自检：不依赖界面，直接跑通「内核 → 本地代理 → 真实站点」这一条链路。

用途
----
* 安装后想确认这台机器是否真的能出去：`Relay.exe --selftest`
* 想拿一份可留档的结果：`Relay.exe --selftest --json out.json`
* 想指定自己的节点文件：`Relay.exe --selftest --nodes my.json`

判定与界面上发起加速完全一致：任一目标返回 200 且页面有非空 <title> 才算通。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from typing import Any, Dict, List, Optional

from . import egress, store
from .engine import ENGINE, free_port
from .local_proxy import LocalProxyServer, ProxyRotator

# 目标清单与判定口径唯一来源：core/egress.py（禁止在此另写一套）
TARGETS = egress.TARGETS
_title = egress.title_of


def _socks_probe(socks: str, url: str, timeout: int = 15) -> str:
    """用 curl 穿过 socks 入站取 HTTP 状态码（引擎只开 socks，HTTP 客户端必须 socks5h）。"""
    try:
        r = subprocess.run(["curl", "-s", "-o", os.devnull, "-w", "%{http_code}",
                            "-m", str(timeout), "--socks5-hostname", socks, url],
                           capture_output=True, text=True)
        return (r.stdout or "").strip() or "000"
    except Exception as exc:  # 缺少 curl 等
        return f"ERR:{type(exc).__name__}"


def _pick_node(nodes: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """优先用最近一次确认可用、延迟低的节点，缺失时按原顺序尝试。"""
    if not nodes:
        return None
    alive = [n for n in nodes if n.get("alive") is not False]
    pool = alive or nodes
    return sorted(pool, key=lambda n: n.get("latency_ms") or 10 ** 6)[0]


def rank_nodes(nodes: List[Dict[str, Any]], limit: int = 8) -> List[Dict[str, Any]]:
    """按产品自己的选路口径排序：自备订阅优先，其次近期可用，再按延迟。"""
    def score(n: Dict[str, Any]):
        tier = 0 if str(n.get("tier") or "").lower() in ("own", "paid", "sub") else 1
        alive = 0 if n.get("alive") is not False else 1
        return (tier, alive, n.get("latency_ms") or 10 ** 6)

    return sorted(nodes, key=score)[:limit]


def _connect(node: Dict[str, Any], port: int = 0):
    """起内核 + 本地代理，并确认内核真的能转发；返回 (srv, status) 或 (None, 原因)。"""
    st = ENGINE.start(node)
    if not (st.running and st.socks):
        return None, (st.last_error or "内核未就绪")
    if _socks_probe(st.socks, "https://www.gstatic.com/generate_204", timeout=12) not in ("204", "200"):
        ENGINE.stop()
        return None, "节点无法转发（socks 探测未通）"
    listen_port = port or free_port()
    srv = LocalProxyServer(ProxyRotator([node]), "127.0.0.1", listen_port)
    srv.set_engine((st.socks.split(":")[0], int(st.socks.split(":")[1])))
    srv.start()
    time.sleep(0.3)
    return (srv, listen_port), ""


def run(nodes_path: str = "", port: int = 0, targets=None, timeout: int = 35,
        quiet: bool = False) -> Dict[str, Any]:
    """跑一次自检，返回结构化报告（同时打印到 stdout）。

    按选路口径依次试最多 8 个候选节点，第一个能真正转发的就用——和界面上"自动选路"一致，
    避免随机撞上一个死节点就判整机不可用。
    """
    say = (lambda *a: None) if quiet else print
    if nodes_path:
        with open(nodes_path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        nodes = raw.get("nodes", []) if isinstance(raw, dict) else raw
    else:
        nodes = store.load_proxies()
    report: Dict[str, Any] = {
        "engine": {"binary": ENGINE.binary, "version": ENGINE.version()},
        "node": "", "pool": len(nodes), "checks": [], "passed": "0/0", "tried": [],
    }
    say(f"[self-test] 内核 {report['engine'].get('version') or '未找到'}  节点池 {len(nodes)} 个")
    if not nodes:
        report["error"] = "节点池为空，请先导入订阅或刷新公开节点"
        say("[self-test] " + report["error"])
        return report

    node = None
    srv = listen_port = None
    for cand in rank_nodes(nodes, 8):
        got, why = _connect(cand, port)
        label = f"{cand.get('protocol')}://{cand.get('ip')}:{cand.get('port')}"
        report["tried"].append({"node": label, "ok": bool(got), "why": why})
        say(f"[self-test] 尝试 {label} → {'就绪' if got else why}")
        if got:
            (srv, listen_port), node = got, cand
            break
    if not srv:
        report["error"] = "候选节点都没能转发；请刷新节点或检查本机网络"
        say("[self-test] " + report["error"])
        return report

    report["node"] = f"{node.get('protocol')}://{node.get('ip')}:{node.get('port')}"
    proxy = f"http://127.0.0.1:{listen_port}"
    report["proxy"] = proxy

    def fetch(name: str, url: str) -> Dict[str, Any]:
        # 判定与取数都走 core/egress，CLI 与界面不可能再出现两套口径
        return egress._probe(proxy, name, url, timeout).to_dict()

    def ok_of(item: Dict[str, Any]) -> bool:
        return bool(item.get("ok"))

    for name, url in (targets or TARGETS):
        item = fetch(name, url)
        report["checks"].append(item)
        say(f"[self-test] {name:9s} {item.get('status')} "
            f"{item.get('bytes', 0)}B {item.get('seconds', '-')}s  {item.get('title', '')}"
            if item.get("status") else f"[self-test] {name:9s} 失败 {item.get('error')}")

    # 单个出口 IP 被目标站拦下（GitHub 常见 403/429）不等于本机不可用。
    # 对未通过的站点换下一个候选节点复测，最多再试 3 个。
    pending = [c for c in report["checks"] if not ok_of(c)]
    if pending:
        used = {t["node"] for t in report["tried"]}
        spare = [c for c in rank_nodes(nodes, 10)
                 if f"{c.get('protocol')}://{c.get('ip')}:{c.get('port')}" not in used]
        for cand in spare[:3]:
            label = f"{cand.get('protocol')}://{cand.get('ip')}:{cand.get('port')}"
            got, why = _connect(cand, port)
            report["tried"].append({"node": label, "ok": bool(got), "why": why, "fallback": True})
            if not got:
                say(f"[self-test] 备用节点 {label} → {why}")
                continue
            srv.stop()
            (srv, listen_port) = got
            proxy = f"http://127.0.0.1:{listen_port}"
            say(f"[self-test] 换用 {label} 复测未通过站点")
            rest = []
            for item in pending:
                again = fetch(item["site"], item["url"])
                if ok_of(again):
                    again["via"] = label
                    item.clear()
                    item.update(again)
                    say(f"[self-test]   {again['site']:9s} 200 {again.get('bytes', 0)}B "
                        f"{again.get('seconds', '-')}s  {again.get('title', '')}")
                else:
                    rest.append(item)
            pending = rest
            if not pending:
                break

    report["passed"] = (f"{sum(1 for c in report['checks'] if ok_of(c))}"
                        f"/{len(report['checks'])}")
    # 结论复用 egress.Report：CLI 与界面说的是同一句话（被站点拒绝 ≠ 链路故障）
    report["conclusion"] = egress.Report(
        proxy=proxy, items=[_as_result(c) for c in report["checks"]]).conclusion()
    srv.stop()
    ENGINE.stop()
    say(f"[self-test] 结果 {report['passed']} · {report['conclusion']}")
    return report


def _as_result(item: Dict[str, Any]) -> "egress.SiteResult":
    """把报告字典还原成 SiteResult，保证结论文案与界面同源。"""
    return egress.SiteResult(
        site=str(item.get("site") or ""), url=str(item.get("url") or ""),
        ok=bool(item.get("ok")), status=int(item.get("status") or 0),
        bytes=int(item.get("bytes") or 0), seconds=float(item.get("seconds") or 0),
        title=str(item.get("title") or ""), error=str(item.get("error") or ""),
        blocked=bool(item.get("blocked")))


def exit_code(rep: Dict) -> int:
    """退出码只看「出口到底能不能用」，与界面/Web/安卓同一把尺子。

    以前要求 4/4 全通过才返回 0：Facebook 这种按 IP 拒绝（400）的目标站即使
    链路完全正常也永远进不了 4/4，于是「出口可用」的命令行却返回 1，
    脚本和 CI 会当成故障。判定改为复用 Report.ok。
    """
    checks = rep.get("checks") or []
    return 0 if (rep.get("ok") if "ok" in rep else egress.is_usable(checks)) else 1


def main(argv: List[str]) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="Relay --selftest", description="链路自检")
    ap.add_argument("--nodes", default="", help="节点 JSON 路径（默认用本机节点池）")
    ap.add_argument("--port", type=int, default=0, help="本地代理端口（默认自动）")
    ap.add_argument("--json", default="", help="把结果写到这个文件")
    ap.add_argument("--timeout", type=int, default=35)
    a = ap.parse_args(argv)

    # 打包后的窗口程序没有控制台：把报告落到文件，并用对话框告知结论
    silent = sys.stdout is None
    rep = run(a.nodes, a.port, timeout=a.timeout, quiet=silent)

    out = a.json
    if not out:
        base = os.path.join(tempfile.gettempdir(), "relay-selftest")
        os.makedirs(base, exist_ok=True)
        out = os.path.join(base, time.strftime("selftest-%Y%m%d-%H%M%S.json"))
    try:
        with open(out, "w", encoding="utf-8") as f:
            json.dump(rep, f, ensure_ascii=False, indent=2)
        if not silent:
            print(f"[self-test] 报告写入 {out}")
    except OSError:
        pass

    if silent and not a.json:
        try:
            import ctypes
            ok = rep.get("passed", "0/0")
            lines = [f"{c['site']}: {c.get('status')} {c.get('seconds', '')}s"
                     for c in rep.get("checks", [])] or [rep.get("error", "未执行")]
            ctypes.windll.user32.MessageBoxW(
                None, "\n".join([f"链路自检 {ok}"] + lines + ["", f"报告：{out}"]),
                "Relay · 自检", 0x40)
        except Exception:
            pass

    return exit_code(rep)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))


# 兼容旧调用名（tests 与外部脚本仍引用 pick_node）
pick_node = _pick_node
