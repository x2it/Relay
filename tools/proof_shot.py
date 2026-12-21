# -*- coding: utf-8 -*-
"""端到端截图：指定节点 -> Relay 内核 -> 本地代理 -> Chromium -> 多个站点。

用法：python3 tools/proof_shot.py --node data/verify/free_pool.json --out 验证截图
产物：每站一张 png，附带 status 与耗时记录（proof.json）。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

ROOT = "/home/user/Doubao/chats/38461416513358594/Relay"
sys.path.insert(0, ROOT)
os.chdir(ROOT)
from core import engine  # noqa: E402
from core.local_proxy import LocalProxyServer, ProxyRotator  # noqa: E402

SITES = [("youtube", "https://www.youtube.com/"),
         ("google", "https://www.google.com/"),
         ("github", "https://github.com/x2it/Relay"),
         ("facebook", "https://www.facebook.com/")]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--node", default="data/verify/free_pool.json")
    ap.add_argument("--out", default="验证截图")
    ap.add_argument("--only", default="")
    a = ap.parse_args()

    nodes = json.load(open(a.node, encoding="utf-8"))
    if isinstance(nodes, dict):
        nodes = [nodes]
    node = nodes[0]
    os.makedirs(a.out, exist_ok=True)
    print("节点:", node.get("protocol"), node.get("ip"), node.get("port"),
          node.get("country"), node.get("source"))

    st = engine.ENGINE.start({**node, "alive": True})
    if not st.running:
        raise SystemExit(f"内核启动失败: {st.last_error}")
    host, port = st.socks.split(":")
    srv = LocalProxyServer(ProxyRotator(lambda: [node]), "127.0.0.1", 0,
                           privacy_mode="encrypt-all")
    srv.set_engine((host, int(port)))
    srv.start()
    proxy = f"http://127.0.0.1:{srv.port}"
    print("Relay 本地代理:", proxy, "隐私模式:", srv.privacy_mode)

    from playwright.sync_api import sync_playwright
    report = {}
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path="/usr/local/bin/chromium", headless=True,
                              proxy={"server": proxy},
                              args=["--no-sandbox", "--disable-dev-shm-usage",
                                    "--ignore-certificate-errors"])
        for label, url in SITES:
            if a.only and label not in a.only.split(","):
                continue
            pg = b.new_page(viewport={"width": 1440, "height": 900})
            t0 = time.time()
            try:
                r = pg.goto(url, wait_until="domcontentloaded", timeout=90000)
                code = r.status if r else None
            except Exception as e:
                code = f"error: {type(e).__name__}"
            ms = int((time.time() - t0) * 1000)
            pg.wait_for_timeout(5000)
            path = os.path.join(a.out, f"relay-{label}.png")
            pg.screenshot(path=path)
            report[label] = {"url": url, "status": code, "ms": ms, "title": pg.title(),
                             "shot": path}
            print(f"{label:10s} status={code} {ms}ms title={pg.title()[:40]}")
            pg.close()
        b.close()

    srv.stop()
    engine.ENGINE.stop()
    json.dump(report, open(os.path.join(a.out, "proof.json"), "w"),
              ensure_ascii=False, indent=1)
    print("完成，写入", a.out)


if __name__ == "__main__":
    main()
