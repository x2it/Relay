# -*- coding: utf-8 -*-
"""PC 端基线实测：用真实订阅跑 core.importer.parse_clash + core.batch_probe.BatchProber。

目的：给 PC 端接手方一个「同一批节点在这台机器上到底测出什么」的确定基线，
      并输出每个节点的协议类型 / 延迟，便于对照 Android 端「打标 0 / 可用 0」。
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _paths import ROOT, find_singbox, find_subscription  # noqa: E402

sys.path.insert(0, str(ROOT))
os.chdir(str(ROOT))

from core.importer import parse_clash           # noqa: E402
from core.batch_probe import BatchProber        # noqa: E402
from core.engine import find_binary             # noqa: E402

SUB = find_subscription()
if not SUB:
    print("[错误] 找不到订阅快照。请设置环境变量 RELAY_SUB=<clash.yaml 路径>，"
          "或把文件放到 relay/fixtures/sub_clash.yaml")
    raise SystemExit(2)
print(f"[订阅] {SUB}")

text = open(SUB, encoding="utf-8", errors="replace").read()
res = parse_clash(text)
nodes = res.proxies
print(f"[解析] 共 {len(nodes)} 条; 跳过 {len(getattr(res, 'skipped', []) or [])} 条")

by_proto = {}
for n in nodes:
    by_proto.setdefault((n.get("protocol") or "?").lower(), []).append(n)
for k, v in sorted(by_proto.items()):
    print(f"  - {k}: {len(v)}")

binary = find_binary("sing-box") or find_singbox()
print(f"[内核] {binary}")
if binary:
    import subprocess
    try:
        out = subprocess.run([binary, "version"], capture_output=True, text=True, timeout=10)
        print("  ", (out.stdout or out.stderr).strip().splitlines()[0])
    except Exception as e:
        print("   version 失败:", e)

results = [0] * len(nodes)
t0 = time.time()
prober = BatchProber(binary=binary, chunk=300, concurrency=32, timeout_ms=8000)
alive = prober.probe(nodes, lambda i, d: results.__setitem__(i, d))
dt = time.time() - t0

ok = [(i, d) for i, d in enumerate(results) if d]
print(f"\n[探测] 用时 {dt:.1f}s，可用 {alive}/{len(nodes)}")
print("-" * 78)
for i, d in enumerate(results):
    n = nodes[i]
    name = (n.get("name") or n.get("ip") or "?")[:34]
    proto = (n.get("protocol") or "?").lower()
    mark = f"{d:>6} ms" if d else "   FAIL"
    print(f"  {mark}  {proto:<8} {name:<34} {n.get('ip')}:{n.get('port')}")

if ok:
    best = sorted(ok, key=lambda x: x[1])[:5]
    print("\n[最快 5 个]")
    for i, d in best:
        n = nodes[i]
        print(f"  {d} ms  {(n.get('protocol') or '').lower():<8} {(n.get('name') or '')[:40]}")

proto_ok = {}
for i, d in enumerate(results):
    if d:
        p = (nodes[i].get("protocol") or "?").lower()
        proto_ok[p] = proto_ok.get(p, 0) + 1
print("\n[按协议统计可用]", proto_ok or "无")
