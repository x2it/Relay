# -*- coding: utf-8 -*-
"""端到端验证：内核 → 本地代理 → 真实站点（可选浏览器截图）。

和桌面端界面走完全相同的代码路径：
    core.engine.SingBoxEngine  →  core.local_proxy.LocalProxyServer.set_engine()

用法
----
    python tools/verify_e2e.py --nodes data/proxies.json
    python tools/verify_e2e.py --nodes my.json --port 8899 --browser "C:\\Path\\msedge.exe"

判定：每个目标返回 200 且页面有非空 <title> 才算通；任一失败就以非零码退出，
不写"通过"。输出 JSON 到 --json 指定路径，便于留档。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core.engine import ENGINE                                   # noqa: E402
from core.local_proxy import LocalProxyServer, ProxyRotator      # noqa: E402

TARGETS = [("youtube", "https://www.youtube.com/"),
           ("google", "https://www.google.com/"),
           ("facebook", "https://www.facebook.com/"),
           ("github", "https://github.com/x2it/Relay")]


def _title(body: str) -> str:
    low = body.lower()
    if "<title" not in low:
        return ""
    i = low.index("<title")
    j = body.find("</title>", i)
    return body[i:j].split(">", 1)[-1].strip()[:90] if j > i else ""


def main() -> int:
    ap = argparse.ArgumentParser(description="Relay 端到端验证")
    ap.add_argument("--nodes", required=True, help="节点 JSON（数组，含 protocol/ip/port/config）")
    ap.add_argument("--port", type=int, default=8899)
    ap.add_argument("--json", default="", help="结果写到这个文件")
    ap.add_argument("--browser", default="", help="可选：浏览器可执行文件，用于截图取证")
    ap.add_argument("--shots", default="", help="截图目录（默认 ./verify-shots）")
    args = ap.parse_args()

    import requests

    nodes = json.load(open(args.nodes, encoding="utf-8"))
    if isinstance(nodes, dict):
        nodes = nodes.get("nodes") or []
    report = {"engine": {"binary": ENGINE.binary, "version": ENGINE.version()}, "tried": []}
    print("[verify] 内核:", report["engine"])

    chosen = None
    for n in nodes:
        st = ENGINE.start(n)
        code: object = st.last_error
        if st.running and st.socks:
            # 引擎只开 socks 入站，HTTP 客户端必须用 socks5h 才能穿过它
            try:
                r = subprocess.run(["curl", "-s", "-o", os.devnull, "-w", "%{http_code}",
                                    "-m", "15", "--socks5-hostname", st.socks,
                                    "https://www.google.com/generate_204"],
                                   capture_output=True, text=True)
                code = (r.stdout or "").strip() or "000"
                if code in ("200", "204"):
                    chosen = st
            except Exception as e:
                code = f"{type(e).__name__}"
        report["tried"].append({"node": f"{n.get('protocol')}://{n.get('ip')}:{n.get('port')}",
                                "socks": st.socks, "probe": code})
        print("[verify] 尝试", report["tried"][-1])
        if chosen:
            node = n
            break

    if not chosen:
        print("[verify] 没有能转发的节点")
        if args.json:
            json.dump(report, open(args.json, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        return 2

    srv = LocalProxyServer(ProxyRotator([node]), "127.0.0.1", args.port)
    srv.set_engine((chosen.socks.split(":")[0], int(chosen.socks.split(":")[1])))
    srv.start()
    time.sleep(0.4)
    report["node"] = f"{node.get('protocol')}://{node.get('ip')}:{node.get('port')}"
    proxy = f"http://127.0.0.1:{args.port}"
    px = {"http": proxy, "https": proxy}

    results, ok = [], 0
    for name, url in TARGETS:
        t0 = time.time()
        try:
            r = requests.get(url, proxies=px, timeout=35,
                             headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
            item = {"site": name, "url": url, "status": r.status_code, "bytes": len(r.content),
                    "seconds": round(time.time() - t0, 2), "title": _title(r.text or "")}
            if r.status_code == 200 and item["title"]:
                ok += 1
        except Exception as e:
            item = {"site": name, "url": url, "status": 0,
                    "error": f"{type(e).__name__}: {e}"[:160]}
        results.append(item)
        print("[verify]", item)
    report["http"] = results

    shots = []
    if args.browser and os.path.exists(args.browser):
        outdir = args.shots or os.path.join(os.getcwd(), "verify-shots")
        os.makedirs(outdir, exist_ok=True)
        for name, url in TARGETS[:3]:
            png = os.path.join(outdir, f"{name}.png")
            if os.path.exists(png):
                os.remove(png)
            cmd = [args.browser, "--headless=new", "--disable-gpu", "--hide-scrollbars",
                   f"--proxy-server={proxy}", "--proxy-bypass-list=<-loopback>",
                   "--window-size=1440,900", "--timeout=45000",
                   "--user-data-dir=" + os.path.join(outdir, ".profile"),
                   f"--screenshot={png}", url]
            try:
                subprocess.run(cmd, timeout=120, capture_output=True)
                shots.append({"site": name, "png": png,
                              "bytes": os.path.getsize(png) if os.path.exists(png) else 0})
            except Exception as e:
                shots.append({"site": name, "error": str(e)[:120]})
            print("[verify] 截图", shots[-1])
    report["shots"] = shots
    report["passed"] = f"{ok}/{len(TARGETS)}"

    srv.stop()
    if args.json:
        json.dump(report, open(args.json, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("[verify] 结果", report["passed"])
    return 0 if ok == len(TARGETS) else 1


if __name__ == "__main__":
    sys.exit(main())
