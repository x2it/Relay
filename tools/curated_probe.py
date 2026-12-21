# -*- coding: utf-8 -*-
"""只测"每日实测型"免费源：单站点、短超时、高并发，快速找出能开 YouTube 的节点。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

ROOT = "/home/user/Doubao/chats/38461416513358594/Relay"
sys.path.insert(0, ROOT)
os.chdir(ROOT)
from core import engine, importer  # noqa: E402

OUT = f"{ROOT}/data/verify"
os.makedirs(OUT, exist_ok=True)
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")

SOURCES = [
    ("haiwanai", "https://raw.githubusercontent.com/haiwanai/free-nodes/main/sub.yaml"),
    ("free18", "https://raw.githubusercontent.com/free18/v2ray/refs/heads/main/c.yaml"),
    ("v2rayfree.cc", "https://v2rayfree.cc/sub/clash.yaml"),
    ("freefq", "https://raw.githubusercontent.com/freefq/free/master/v2"),
]


def collect():
    nodes = []
    for name, url in SOURCES:
        try:
            raw = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}),
                                         timeout=30).read()
            res = importer.parse(raw.decode("utf-8", "replace"), source=f"free:{name}")
            print(f"{name:14s} {len(raw):>8d}B  {res.count:>4d} nodes", flush=True)
            nodes.extend(res.proxies)
        except Exception as e:
            print(f"{name:14s} ERROR {e}", flush=True)
    merged, _, dup = importer.merge_dedup([], nodes)
    print(f"去重 {len(nodes)} -> {len(merged)} (dup {dup})", flush=True)
    return merged


def probe(node, port):
    cfg = f"{OUT}/q_{port}.json"
    json.dump(engine.build_config({**node, "alive": True}, port, "error"), open(cfg, "w"))
    p = subprocess.Popen(["./bin/sing-box", "run", "-c", cfg],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1.2)
    r = subprocess.run(["curl", "-s", "-o", "/dev/null", "-w", "%{http_code} %{time_total}",
                        "-m", "10", "--socks5-hostname", f"127.0.0.1:{port}",
                        "https://www.youtube.com/"], capture_output=True, text=True)
    code, _, t = (r.stdout or "000 0").partition(" ")
    p.terminate()
    try:
        p.wait(timeout=4)
    except Exception:
        p.kill()
    for path in (cfg,):
        try:
            os.remove(path)
        except OSError:
            pass
    return {"protocol": node.get("protocol"), "ip": node.get("ip"), "port": node.get("port"),
            "country": node.get("country", ""), "source": node.get("source", ""),
            "node": node, "code": code, "t": round(float(t or 0), 2)}


def main():
    nodes = collect()
    json.dump(nodes, open(f"{OUT}/curated_nodes.json", "w"), ensure_ascii=False, indent=1)
    cap = min(len(nodes), 80)
    pick = nodes[:cap]
    print(f"测 {cap} 个（并发 20，单站 10s）", flush=True)
    t0 = time.time()
    ports = iter(range(33000, 33000 + 2 * cap))
    with ThreadPoolExecutor(max_workers=20) as ex:
        rows = list(ex.map(lambda n: probe(n, next(ports)), pick))
    print("耗时", round(time.time() - t0, 1), "s", flush=True)
    ok = [r for r in rows if r["code"] == "200"]
    json.dump(rows, open(f"{OUT}/curated_probe.json", "w"), ensure_ascii=False, indent=1)
    print(f"YouTube 200: {len(ok)}/{len(rows)}", flush=True)
    for r in sorted(ok, key=lambda x: x["t"])[:10]:
        print(" ", r["protocol"], r["ip"], r["port"], r["country"], r["source"], r["t"], flush=True)


if __name__ == "__main__":
    main()
