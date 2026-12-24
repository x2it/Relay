# -*- coding: utf-8 -*-
"""污染对照实验 v2：**选择性**污染（只污染境外目标域名，节点域名正常解析）。

精确模拟国内运营商 DNS 污染：
    www.google.com / httpbin.org / facebook.com ... → 黑洞 IP 203.0.113.9
    节点服务器域名（未污染）→ 转发真实上游，正常解析

A 组（现状：dns 只有 local）→ 节点出站连得上，但目标域名被污染 → L2/L3 全灭
B 组（修复：目标域名经隧道到远端 DNS 解析）→ 目标域名由境外解析 → 通
"""
import json
import os
import socket
import struct
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _paths import find_singbox  # noqa: E402

SB = find_singbox() or "/workspace/sing-box-1.14.3-linux-amd64/sing-box"
# 实测节点从环境变量注入（含凭据，绝不入库）：
#   RELAY_LAB_NODE='{"server":"...","server_port":8388,"method":"...","password":"..."}'
_lab_node = os.environ.get("RELAY_LAB_NODE", "")
if not _lab_node:
    raise SystemExit("需要 RELAY_LAB_NODE：把一条真实 SS 节点的 JSON 放进环境变量后再跑（凭据不要写进仓库）")
NODE = dict(type="shadowsocks", tag="node", **json.loads(_lab_node))
POISON_IP = "203.0.113.9"
UPSTREAM = ("183.60.83.19", 53)
POLLUTED = ("google.com", "gstatic.com", "googleapis.com", "httpbin.org",
            "facebook.com", "youtube.com", "github.com", "googlevideo.com")


def parse_qname(data):
    i = 12
    parts = []
    while i < len(data) and data[i] != 0:
        ln = data[i]
        parts.append(data[i + 1:i + 1 + ln].decode("latin1", "replace"))
        i += 1 + ln
    return ".".join(parts), i


def dns_server(port, stop_evt):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("127.0.0.1", port))
    s.settimeout(0.4)
    up = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    up.settimeout(4.0)
    while not stop_evt.is_set():
        try:
            data, addr = s.recvfrom(2048)
        except socket.timeout:
            continue
        try:
            qname, i = parse_qname(data)
            qtype = struct.unpack(">H", data[i + 1:i + 3])[0]
            qend = i + 5
            hit = any(qname.endswith(d) for d in POLLUTED)
            if hit and qtype == 1:
                ans = struct.pack(">HHIH", 0x8180, 1, 1, 5, 4) + socket.inet_aton(POISON_IP)
                resp = data[:2] + b"\x81\x80" + struct.pack(">HHHH", 1, 1, 0, 0) + data[12:qend] + ans
                s.sendto(resp, addr)
                print(f"    [假DNS] {qname} -> 污染 {POISON_IP}")
                continue
            # 正常转发
            try:
                up.sendto(data, UPSTREAM)
                r, _ = up.recvfrom(2048)
                s.sendto(r, addr)
            except Exception:
                s.sendto(data[:2] + b"\x81\x82" + struct.pack(">HHHH", 1, 0, 0, 0) + data[12:qend], addr)
        except Exception:
            pass
    s.close(); up.close()


def cfg_current(port, fake_port):
    """现状：dns 只有 local（=被选择性污染的本地 DNS），目标域名也走 local"""
    return {
        "log": {"level": "info", "timestamp": True},
        "dns": {"servers": [{"type": "udp", "tag": "dns-local",
                              "server": "127.0.0.1", "server_port": fake_port}],
                "final": "dns-local", "strategy": "prefer_ipv4"},
        "inbounds": [{"type": "mixed", "tag": "in", "listen": "127.0.0.1", "listen_port": port}],
        "outbounds": [NODE, {"type": "direct", "tag": "direct"}],
        "route": {"default_domain_resolver": "dns-local", "final": "node"},
    }


def cfg_fixed(port, fake_port):
    """修复：节点域名走 local（不能污染，否则出站连不上）；目标域名经隧道到远端 DNS"""
    return {
        "log": {"level": "info", "timestamp": True},
        "dns": {"servers": [
                    {"type": "udp", "tag": "dns-local", "server": "127.0.0.1", "server_port": fake_port},
                    {"type": "https", "tag": "dns-remote", "server": "1.1.1.1", "detour": "node"},
                ],
                "rules": [{"domain_suffix": [".cn"], "server": "dns-local"}],
                "final": "dns-remote", "strategy": "prefer_ipv4"},
        "inbounds": [{"type": "mixed", "tag": "in", "listen": "127.0.0.1", "listen_port": port}],
        "outbounds": [NODE, {"type": "direct", "tag": "direct"}],
        "route": {"default_domain_resolver": "dns-local", "final": "node"},
    }


def run_case(name, cfg, port):
    path = f"/tmp/poison2_{name}.json"
    open(path, "w").write(json.dumps(cfg))
    p = subprocess.Popen([SB, "run", "-c", path], stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, text=True)
    time.sleep(2.0)
    rows = []
    for url in ("http://httpbin.org/ip", "https://www.google.com/generate_204"):
        t0 = time.time()
        r = subprocess.run(["curl", "-s", "-o", "/tmp/body.out", "-w", "%{http_code}",
                            "--max-time", "12", "-x", f"http://127.0.0.1:{port}", url],
                           capture_output=True, text=True)
        body = ""
        try:
            body = open("/tmp/body.out").read().strip()[:60].replace("\n", " ")
        except Exception:
            pass
        rows.append(f"{url.split('//')[1][:26]:<26} code={r.stdout or '000':<4} "
                    f"{(time.time()-t0)*1000:>6.0f}ms  {body}")
    p.terminate()
    try:
        log = p.communicate(timeout=5)[0]
    except Exception:
        p.kill(); log = p.communicate()[0]
    print(f"\n===== {name} =====")
    for l in rows:
        print("   ", l)
    for l in [x for x in log.splitlines() if "ERROR" in x][:3]:
        print("    LOG:", l[:165])
    return rows


def main():
    stop = threading.Event()
    threading.Thread(target=dns_server, args=(5354, stop), daemon=True).start()
    time.sleep(0.5)
    print("[假 DNS] 127.0.0.1:5354 —— 污染名单:", ", ".join(POLLUTED[:5]), "…")
    try:
        run_case("A_现状_目标域名走本地DNS", cfg_current(2092, 5354), 2092)
        run_case("B_修复_目标域名走隧道远端DNS", cfg_fixed(2093, 5354), 2093)
    finally:
        stop.set()


if __name__ == "__main__":
    main()
