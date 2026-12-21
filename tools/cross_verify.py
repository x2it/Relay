# -*- coding: utf-8 -*-
"""交叉验证：同一批常用站点，分别走「直连」与「经 Relay（付费节点）」。
产出 data/verify/cross_matrix.json 与 Markdown 片段。
"""
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

ROOT = "/home/user/Doubao/chats/38461416513358594/Relay"
sys.path.insert(0, ROOT)
os.chdir(ROOT)
from core import engine  # noqa: E402
from core.local_proxy import LocalProxyServer, ProxyRotator  # noqa: E402

OUT = f"{ROOT}/data/verify"
os.makedirs(OUT, exist_ok=True)
nodes = json.load(open(f"{OUT}/paid_nodes.json", encoding="utf-8"))
sweep = json.load(open(f"{OUT}/paid_sweep.json", encoding="utf-8"))

best = sorted([r for r in sweep if r["res"]["https://www.youtube.com/"]["code"] == "200"],
              key=lambda x: x["res"]["https://www.youtube.com/"]["t"])[0]
node = [n for n in nodes if n["protocol"] == best["protocol"]
        and int(n["port"]) == int(best["port"])
        and (n.get("config") or {}).get("name", "") == best["name"]][0]
print("picked node:", node["protocol"], node["port"], best["country"], "yt", best["res"]["https://www.youtube.com/"]["t"], "s")

SITES = [
    ("Google", "https://www.google.com/"),
    ("YouTube", "https://www.youtube.com/"),
    ("Facebook", "https://www.facebook.com/"),
    ("GitHub", "https://github.com/"),
    ("X (Twitter)", "https://x.com/"),
    ("Instagram", "https://www.instagram.com/"),
    ("ChatGPT", "https://chatgpt.com/"),
    ("Wikipedia", "https://en.wikipedia.org/wiki/Main_Page"),
    ("Binance", "https://www.binance.com/en"),
    ("Coinbase", "https://www.coinbase.com/"),
    ("Telegram Web", "https://web.telegram.org/"),
    ("Reddit", "https://www.reddit.com/"),
    ("Baidu 对照", "https://www.baidu.com/"),
]


def curl(url, proxy=None, t="20"):
    cmd = ["curl", "-s", "-o", "/dev/null", "-w", "%{http_code} %{time_total}", "-m", t,
           "-A", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                 "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"]
    if proxy:
        cmd += ["-x", proxy]
    cmd.append(url)
    r = subprocess.run(cmd, capture_output=True, text=True)
    code, _, tt = (r.stdout or "000 0").partition(" ")
    return code, round(float(tt or 0), 2)


st = engine.ENGINE.start({**node, "alive": True})
print("engine", st.running, st.socks, st.last_error)
host, port = st.socks.split(":")
srv = LocalProxyServer(ProxyRotator(lambda: [node]), "127.0.0.1", 0, privacy_mode="encrypt-all")
srv.set_engine((host, int(port)))
srv.start()
proxy = f"http://127.0.0.1:{srv.port}"
print("relay proxy", proxy)
time.sleep(0.5)

rows = []
with ThreadPoolExecutor(max_workers=4) as ex:
    futs = {name: ex.submit(lambda u=url: (curl(u), curl(u, proxy))) for name, url in SITES}
    for name, fu in futs.items():
        (dc, dt), (pc, pt) = fu.result()
        rows.append({"site": name, "direct": dc, "relay": pc, "t": pt,
                     "relay_ok": pc in ("200", "301", "302", "204", "403")})
        print(f"{name:14s} direct={dc:4s} relay={pc:4s} {pt}s", flush=True)

json.dump({"node": {"protocol": node["protocol"], "port": node["port"],
                    "country": best["country"], "name": best["name"]},
           "rows": rows}, open(f"{OUT}/cross_matrix.json", "w"), ensure_ascii=False, indent=1)

srv.stop()
engine.ENGINE.stop()
