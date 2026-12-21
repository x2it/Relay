# -*- coding: utf-8 -*-
"""公开免费节点：抓取 -> TCP 预筛 -> 内核实测（只用公开源，不含任何个人订阅）。

    python3 tools/free_probe.py --top 120 --workers 10
结果：data/verify/free_probe.json（data/ 已在 .gitignore 中）
"""
from __future__ import annotations

import argparse
import json
import os
import socket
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

PUBLIC = [
    ("haiwanai/free-nodes", "https://raw.githubusercontent.com/haiwanai/free-nodes/main/sub.yaml"),
    ("free18/v2ray", "https://raw.githubusercontent.com/free18/v2ray/refs/heads/main/c.yaml"),
    ("v2rayfree.cc", "https://v2rayfree.cc/sub/clash.yaml"),
    ("Barabama/FreeNodes", "https://raw.githubusercontent.com/Barabama/FreeNodes/master/nodes/nodefree.yaml"),
    ("anaer/Sub", "https://raw.githubusercontent.com/anaer/Sub/main/clash.yaml"),
    ("ermaozi/get_subscribe", "https://raw.githubusercontent.com/ermaozi/get_subscribe/main/subscribe/v2ray.txt"),
    ("roosterkid/openproxylist", "https://raw.githubusercontent.com/roosterkid/openproxylist/main/V2RAY_RAW.txt"),
    ("ALIILAPRO/v2rayNG-Config", "https://raw.githubusercontent.com/ALIILAPRO/v2rayNG-Config/main/sub.txt"),
    ("mahdibland/ShadowsocksAggregator", "https://raw.githubusercontent.com/mahdibland/ShadowsocksAggregator/master/Eternity"),
    ("freefq/free", "https://raw.githubusercontent.com/freefq/free/master/v2"),
    ("Pawdroid/Free-servers", "https://raw.githubusercontent.com/Pawdroid/Free-servers/main/sub"),
]


def fetch(url, timeout=40):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    return urllib.request.urlopen(req, timeout=timeout).read()


def collect():
    nodes, stats = [], []
    for name, url in PUBLIC:
        try:
            raw = fetch(url)
            res = importer.parse(raw.decode("utf-8", "replace"), source=f"free:{name}")
            stats.append({"source": name, "url": url, "bytes": len(raw),
                          "format": res.format, "nodes": res.count})
            nodes.extend(res.proxies)
            print(f"{name:34s} {len(raw):>9d}B  {res.count:>4d}  {res.format}", flush=True)
        except Exception as e:
            stats.append({"source": name, "url": url, "error": str(e)[:120]})
            print(f"{name:34s} ERROR {e}", flush=True)
    merged, _, dup = importer.merge_dedup([], nodes)
    print(f"去重 {len(nodes)} -> {len(merged)}（重复 {dup}）", flush=True)
    return merged, stats


def tcp_ok(node, timeout=2.5):
    try:
        s = socket.create_connection((node["ip"], int(node["port"])), timeout=timeout)
        s.close()
        return True
    except Exception:
        return False


def probe(node, port, sites, timeout=15):
    cfg = f"{OUT}/p_{port}.json"
    json.dump(engine.build_config({**node, "alive": True}, port, "error"), open(cfg, "w"))
    p = subprocess.Popen(["./bin/sing-box", "run", "-c", cfg],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1.4)
    res = {}
    for label, url in sites:
        r = subprocess.run(["curl", "-s", "-o", "/dev/null", "-w", "%{http_code} %{time_total}",
                            "-m", str(timeout), "--socks5-hostname", f"127.0.0.1:{port}", url],
                           capture_output=True, text=True)
        code, _, t = (r.stdout or "000 0").partition(" ")
        res[label] = {"code": code, "t": round(float(t or 0), 2)}
    p.terminate()
    try:
        p.wait(timeout=5)
    except Exception:
        p.kill()
    try:
        os.remove(cfg)
    except OSError:
        pass
    return {"protocol": node.get("protocol"), "ip": node.get("ip"), "port": node.get("port"),
            "country": node.get("country", ""), "source": node.get("source", ""),
            "config": node.get("config", {}), "res": res}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--top", type=int, default=100)
    ap.add_argument("--workers", type=int, default=10)
    ap.add_argument("--quick", action="store_true", help="只测 YouTube 一项，用于快速筛选")
    ap.add_argument("--timeout", type=int, default=15)
    a = ap.parse_args()

    nodes, stats = collect()
    json.dump(stats, open(f"{OUT}/free_sources.json", "w"), ensure_ascii=False, indent=1)
    json.dump(nodes, open(f"{OUT}/free_nodes.json", "w"), ensure_ascii=False, indent=1)

    t0 = time.time()
    with ThreadPoolExecutor(max_workers=64) as ex:
        reach = [n for n, ok in zip(nodes, ex.map(tcp_ok, nodes)) if ok]
    print(f"TCP 可达 {len(reach)}/{len(nodes)}（{round(time.time()-t0,1)}s）", flush=True)

    # 按来源轮转取样，避免同一源占满配额
    by_src = {}
    for n in reach:
        by_src.setdefault(n.get("source", ""), []).append(n)
    pick, i = [], 0
    while len(pick) < a.top and any(len(v) > i for v in by_src.values()):
        for v in by_src.values():
            if len(v) > i and len(pick) < a.top:
                pick.append(v[i])
        i += 1

    print(f"内核实测 {len(pick)} 个（并发 {a.workers}）", flush=True)
    sites = ([("youtube", "https://www.youtube.com/")] if a.quick else
             [("youtube", "https://www.youtube.com/"), ("google", "https://www.google.com/"),
              ("github", "https://github.com/")])
    ports = iter(range(32000, 32000 + 3 * len(pick)))
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        results = list(ex.map(lambda n: probe(n, next(ports), sites, a.timeout), pick))

    ok = [r for r in results if r["res"].get("youtube", {}).get("code") == "200"]
    json.dump(results, open(f"{OUT}/free_probe.json", "w"), ensure_ascii=False, indent=1)
    print(f"YouTube 200：{len(ok)}/{len(results)}", flush=True)
    for r in sorted(ok, key=lambda x: x["res"]["youtube"]["t"])[:12]:
        print(" ", r["protocol"], r["ip"], r["port"], r["country"], r["source"],
              r["res"]["youtube"]["t"], flush=True)


if __name__ == "__main__":
    main()
