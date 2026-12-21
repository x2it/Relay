# -*- coding: utf-8 -*-
"""免费节点画像：同时测 example.com 与 youtube.com，区分"节点死"和"挡 Google"。"""
from __future__ import annotations

import json
import os
import random
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

ROOT = "/home/user/Doubao/chats/38461416513358594/Relay"
sys.path.insert(0, ROOT)
os.chdir(ROOT)
from core import engine  # noqa: E402

OUT = f"{ROOT}/data/verify"


def probe(args):
    node, port = args
    path = f"{OUT}/m_{port}.json"
    json.dump(engine.build_config({**node, "alive": True}, port, "error"), open(path, "w"))
    p = subprocess.Popen(["./bin/sing-box", "run", "-c", path],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1.0)

    def hit(url, t="12"):
        r = subprocess.run(["curl", "-s", "-o", "/dev/null", "-w", "%{http_code} %{time_total}",
                            "-m", t, "--socks5-hostname", f"127.0.0.1:{port}", url],
                           capture_output=True, text=True)
        code, _, tt = (r.stdout or "000 0").partition(" ")
        return code, round(float(tt or 0), 2)

    ex = hit("http://example.com/")
    yt = hit("https://www.youtube.com/")
    gg = hit("https://www.google.com/")
    p.terminate()
    try:
        p.wait(timeout=3)
    except Exception:
        p.kill()
    try:
        os.remove(path)
    except OSError:
        pass
    return {"protocol": node.get("protocol"), "ip": node.get("ip"), "port": node.get("port"),
            "country": node.get("country", ""), "source": node.get("source", ""),
            "example": ex, "youtube": yt, "google": gg, "node": node}


def main():
    nodes = json.load(open(f"{OUT}/free_nodes.json", encoding="utf-8"))
    nodes = [n for n in nodes if n.get("protocol") in ("ss", "vmess", "vless", "trojan")]
    random.Random(7).shuffle(nodes)
    pick = nodes[:60]
    ports = iter(range(36000, 36000 + 2 * len(pick)))
    with ThreadPoolExecutor(max_workers=20) as ex:
        rows = list(ex.map(probe, [(n, next(ports)) for n in pick]))

    ok_ex = [r for r in rows if r["example"][0] == "200"]
    ok_yt = [r for r in rows if r["youtube"][0] == "200"]
    print(f"example 200: {len(ok_ex)}/{len(rows)}   youtube 200: {len(ok_yt)}", flush=True)
    for r in ok_yt:
        print(" ", r["protocol"], r["ip"], r["port"], r["country"], r["source"],
              "yt", r["youtube"], flush=True)
    json.dump(rows, open(f"{OUT}/profile.json", "w"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
