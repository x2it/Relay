# -*- coding: utf-8 -*-
"""真实订阅：抓取 -> 解析 -> 并发健康扫描（结果落盘到项目目录，/tmp 会被清空）。"""
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, "/home/user/Doubao/chats/38461416513358594/Relay")
os.chdir("/home/user/Doubao/chats/38461416513358594/Relay")

import urllib.request  # noqa: E402

from core import engine, importer  # noqa: E402

OUT = "/home/user/Doubao/chats/38461416513358594/Relay/data/verify"
os.makedirs(OUT, exist_ok=True)

# 订阅地址只从环境变量读，绝不写进仓库（以免分享项目时把自己的节点带出去）
SUB = os.environ.get("RELAY_TEST_SUB", "").strip()
if not SUB:
    sys.exit("请先设置 RELAY_TEST_SUB=<订阅地址>，再运行本脚本")
req = urllib.request.Request(SUB, headers={"User-Agent": "ClashforWindows/0.20.39"})
raw = urllib.request.urlopen(req, timeout=60).read()
open(f"{OUT}/paid_sub.yaml", "wb").write(raw)
print("subscription bytes", len(raw))

text = raw.decode("utf-8", "replace")
res = importer.parse(text, source="sub:paid")
print("parsed", res.summary())
nodes = res.proxies

# importer 返回的可能是 Proxy 对象或 dict，统一成 dict
norm = []
for n in nodes:
    d = n.to_dict() if hasattr(n, "to_dict") else dict(n)
    d.setdefault("source", "sub:paid")
    d["tier"] = "paid"
    norm.append(d)
json.dump(norm, open(f"{OUT}/paid_nodes.json", "w"), ensure_ascii=False, indent=1)

free_port = iter(range(21000, 21000 + 400))


def probe(node, sites=("https://www.youtube.com/",)):
    port = next(free_port)
    path = f"{OUT}/cfg_{port}.json"
    cfg = engine.build_config({**node, "alive": True}, port, "error")
    json.dump(cfg, open(path, "w"))
    import subprocess
    p = subprocess.Popen(["./bin/sing-box", "run", "-c", path],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1.6)
    out = {}
    for url in sites:
        r = subprocess.run(["curl", "-s", "-o", "/dev/null", "-w", "%{http_code} %{time_total}",
                            "-m", "18", "--socks5-hostname", f"127.0.0.1:{port}", url],
                           capture_output=True, text=True)
        code, _, t = (r.stdout or "000 0").partition(" ")
        out[url] = {"code": code, "t": round(float(t or 0), 2)}
    p.terminate()
    try:
        p.wait(timeout=5)
    except Exception:
        p.kill()
    try:
        os.remove(path)
    except OSError:
        pass
    return {**{k: node.get(k) for k in ("protocol", "ip", "port", "country")},
            "name": (node.get("config") or {}).get("name", ""),
            "res": out}


t0 = time.time()
with ThreadPoolExecutor(max_workers=6) as ex:
    results = list(ex.map(probe, norm))
print("sweep seconds", round(time.time() - t0, 1))

json.dump(results, open(f"{OUT}/paid_sweep.json", "w"), ensure_ascii=False, indent=1)
ok = [r for r in results if r["res"]["https://www.youtube.com/"]["code"] == "200"]
print("youtube ok", len(ok), "/", len(results))
for r in sorted(ok, key=lambda x: x["res"]["https://www.youtube.com/"]["t"])[:8]:
    print(" ", r["protocol"], r["port"], r["country"], r["res"]["https://www.youtube.com/"]["t"])
