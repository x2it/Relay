#!/usr/bin/env python3
"""复现 Android 端 L2/L3 探测链路：HTTP 客户端 → sing-box mixed 入站 → 真实 SS 出站。

PC 基线 tools/diag/pc_baseline.py 走的是内核 Clash API（内核自己发请求），
而 Android 端走的是 OkHttp → mixed 入站 → 出站。两者路径不同，
本脚本专门验证 Android 独有路径，确保 L2/L3 请求格式与出站在真实订阅下正确。

运行：python3 tools/diag/mixed_inbound_verify.py
"""
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request

sys.path.insert(0, str(_ROOT := os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
from core.importer import parse_clash          # noqa: E402
from core.engine import find_binary               # noqa: E402
from _paths import find_singbox                   # noqa: E402
from core.batch_probe import BatchProber, outbound_for, _free_port  # noqa: E402

SUB = os.path.join(_ROOT, "fixtures", "sub_clash.yaml")
URLS = ["http://httpbin.org/ip", "https://www.google.com/"]


def main() -> int:
    if not os.path.isfile(SUB):
        print(f"[缺失] 订阅快照 {SUB}")
        return 2
    nodes = parse_clash(open(SUB, encoding="utf-8", errors="replace").read()).proxies
    ss = [n for n in nodes if (n.get("protocol") or "").lower() == "ss"]
    if not ss:
        print("[缺失] 订阅中没有 SS 节点")
        return 2

    binary = find_binary("sing-box") or find_singbox()
    if not binary:
        print("[缺失] 未找到 sing-box 内核")
        return 2

    # 先快速挑出当前最快可用节点（单节点偶发 502 不代表链路有问题）
    delays = [0] * len(ss)
    BatchProber(binary=binary, chunk=300, concurrency=24, timeout_ms=6000).probe(
        ss, lambda i, d: delays.__setitem__(i, d)
    )
    ranked = sorted((d, i) for i, d in enumerate(delays) if d > 0)
    if not ranked:
        print("[失败] 当前无可用 SS 节点，无法验证 mixed 链路")
        return 1
    idx = ranked[0][1]
    print(f"[优选] {ranked[0][0]} ms 节点 #{idx} {ss[idx].get('name')}")
    ob = outbound_for(ss[idx], tag="n0")
    port = _free_port()
    cfg = {
        "log": {"level": "warn"},
        "dns": {"servers": [{"type": "local", "tag": "dns-local"}]},
        "inbounds": [{"type": "mixed", "tag": "probe0", "listen": "127.0.0.1", "listen_port": port}],
        "outbounds": [ob, {"type": "direct", "tag": "direct"}],
        "route": {"final": "n0"},
    }
    path = os.path.join("/tmp", f"relay-mixed-verify-{os.getpid()}-{port}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cfg, f)

    print(f"[节点] {ss[idx].get('name')} -> {ob['type']} {ob.get('server')}")
    print(f"[入站] mixed 127.0.0.1:{port} (与 Android OkHttp 探测同路径)")
    proc = subprocess.Popen(
        [binary, "run", "-c", path],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    failed = False
    try:
        for _ in range(30):
            try:
                with socket.create_connection(("127.0.0.1", port), 0.3):
                    break
            except OSError:
                time.sleep(0.2)
        proxy = f"http://127.0.0.1:{port}"
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": proxy, "https": proxy})
        )
        for url in URLS:
            try:
                r = opener.open(url, timeout=12)
                body = r.read(300).decode("utf-8", "replace").replace("\n", " ")
                print(f"[{r.status}] {url} -> {body[:120]}")
                if r.status not in range(200, 300):
                    failed = True
            except Exception as e:
                print(f"[ERR] {url} -> {type(e).__name__}: {e}")
                failed = True
        time.sleep(0.3)
        if proc.poll() is None:
            proc.terminate()
        log = proc.communicate(timeout=5)[0].strip()
        print("[内核日志]", log[-600:] if log else "(无 ERROR)")
    finally:
        if proc.poll() is None:
            proc.kill()
        if os.path.exists(path):
            os.remove(path)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
