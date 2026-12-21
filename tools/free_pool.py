# -*- coding: utf-8 -*-
"""两段式筛选免费节点池：先看"是否真能转发"（example.com），再验目标站点。

公开池里大量节点只是 TCP 能连、实际不转发流量。两段式的好处是把
90% 的无效探测压在便宜的一步，用有限时间筛出真正可用的少数。

    python3 tools/free_pool.py --stage1 1500 --workers 48
产物：data/verify/free_pool.json（可进池的节点，带实测延迟）
"""
from __future__ import annotations

import argparse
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
TARGETS = [("youtube", "https://www.youtube.com/"),
           ("google", "https://www.google.com/"),
           ("github", "https://github.com/")]


def _run(node, port, probes):
    path = f"{OUT}/p{port}.json"
    json.dump(engine.build_config({**node, "alive": True}, port, "error"), open(path, "w"))
    p = subprocess.Popen(["./bin/sing-box", "run", "-c", path],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(0.9)
    out = {}
    for label, url, t in probes:
        r = subprocess.run(["curl", "-s", "-o", "/dev/null", "-w", "%{http_code} %{time_total}",
                            "-m", str(t), "--socks5-hostname", f"127.0.0.1:{port}", url],
                           capture_output=True, text=True)
        code, _, tt = (r.stdout or "000 0").partition(" ")
        out[label] = (code, round(float(tt or 0), 2))
        if code != "200":
            break                     # 首个目标不通就不再浪费下一个超时
    p.terminate()
    try:
        p.wait(timeout=3)
    except Exception:
        p.kill()
    try:
        os.remove(path)
    except OSError:
        pass
    return node, out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage1", type=int, default=1200)
    ap.add_argument("--workers", type=int, default=48)
    a = ap.parse_args()

    nodes = json.load(open(f"{OUT}/free_nodes.json", encoding="utf-8"))
    nodes = [n for n in nodes if n.get("protocol") in ("ss", "vmess", "vless", "trojan")]
    random.Random(20261222).shuffle(nodes)
    pick = nodes[: a.stage1]
    print(f"第一段：{len(pick)} 个节点验 example.com（并发 {a.workers}）", flush=True)

    t0 = time.time()
    ports = iter(range(37000, 37000 + 2 * len(pick)))
    stage1 = []
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        futs = [ex.submit(_run, n, next(ports), [("example", "http://example.com/", 6)])
                for n in pick]
        for i, f in enumerate(futs, 1):
            node, res = f.result()
            if res["example"][0] == "200":
                stage1.append((node, res["example"][1]))
            if i % 200 == 0:
                print(f"  {i}/{len(pick)}，通过 {len(stage1)}", flush=True)
    print(f"第一段通过 {len(stage1)} 个（{round(time.time()-t0,1)}s）", flush=True)

    print("第二段：验 YouTube / Google / GitHub", flush=True)
    ports = iter(range(38000, 38000 + 3 * max(len(stage1), 1)))
    ok = []
    with ThreadPoolExecutor(max_workers=12) as ex:
        futs = [ex.submit(_run, n, next(ports), [(l, u, 12) for l, u in TARGETS])
                for n, _ in stage1]
        for f in futs:
            node, res = f.result()
            good = {k: v for k, v in res.items() if v[0] == "200"}
            if good:
                node = dict(node)
                node["_probe"] = {k: v[1] for k, v in good.items()}
                node["latency_ms"] = int(min(v[1] for v in good.values()) * 1000)
                ok.append(node)
                print("  ✔", node["protocol"], node["ip"], node["port"],
                      node.get("country"), good.keys(), flush=True)

    json.dump(ok, open(f"{OUT}/free_pool.json", "w"), ensure_ascii=False, indent=1)
    print(f"可用节点 {len(ok)} 个，已写入 data/verify/free_pool.json", flush=True)


if __name__ == "__main__":
    main()
