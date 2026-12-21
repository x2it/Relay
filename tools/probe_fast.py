# -*- coding: utf-8 -*-
"""快速筛出"能开 YouTube 的公开免费节点"：TCP 预筛 -> 单站 8s 并发实测。

    python3 tools/probe_fast.py --n 600 --workers 32
产物：data/verify/free_ok.json（可用节点，含延迟）
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

ROOT = "/home/user/Doubao/chats/38461416513358594/Relay"
sys.path.insert(0, ROOT)
os.chdir(ROOT)
from core import engine  # noqa: E402

OUT = f"{ROOT}/data/verify"


def tcp_ok(n, timeout=1.8):
    try:
        socket.create_connection((n["ip"], int(n["port"])), timeout=timeout).close()
        return True
    except Exception:
        return False


def probe(node, port):
    path = f"{OUT}/f_{port}.json"
    json.dump(engine.build_config({**node, "alive": True}, port, "error"), open(path, "w"))
    p = subprocess.Popen(["./bin/sing-box", "run", "-c", path],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1.0)
    r = subprocess.run(["curl", "-s", "-o", "/dev/null", "-w", "%{http_code} %{time_total}",
                        "-m", "8", "--socks5-hostname", f"127.0.0.1:{port}",
                        "https://www.youtube.com/"], capture_output=True, text=True)
    code, _, t = (r.stdout or "000 0").partition(" ")
    p.terminate()
    try:
        p.wait(timeout=3)
    except Exception:
        p.kill()
    try:
        os.remove(path)
    except OSError:
        pass
    return {"node": node, "code": code, "t": round(float(t or 0), 2)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=600)
    ap.add_argument("--workers", type=int, default=32)
    a = ap.parse_args()

    nodes = json.load(open(f"{OUT}/free_nodes.json", encoding="utf-8"))
    nodes = [n for n in nodes if n.get("protocol") in ("ss", "vmess", "vless", "trojan")
             and not (n.get("config") or {}).get("plugin")]
    print("候选（加密协议、无插件）", len(nodes), flush=True)

    with ThreadPoolExecutor(max_workers=96) as ex:
        reach = [n for n, ok in zip(nodes, ex.map(tcp_ok, nodes)) if ok]
    print("TCP 可达", len(reach), flush=True)

    pick = reach[: a.n]
    print(f"实测 {len(pick)} 个（并发 {a.workers}）", flush=True)
    t0 = time.time()
    ports = iter(range(35000, 35000 + 2 * len(pick)))
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        rows = list(ex.map(lambda n: probe(n, next(ports)), pick))
    print("耗时", round(time.time() - t0, 1), "s", flush=True)

    ok = [r for r in rows if r["code"] == "200"]
    json.dump(ok, open(f"{OUT}/free_ok.json", "w"), ensure_ascii=False, indent=1)
    json.dump(rows, open(f"{OUT}/free_all.json", "w"), ensure_ascii=False, indent=1)
    print(f"YouTube 200: {len(ok)}/{len(rows)}", flush=True)
    for r in sorted(ok, key=lambda x: x["t"])[:12]:
        print(" ", r["node"]["protocol"], r["node"]["ip"], r["node"]["port"],
              r["node"].get("country"), r["node"].get("source"), r["t"], flush=True)


if __name__ == "__main__":
    main()
