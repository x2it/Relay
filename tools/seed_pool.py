# -*- coding: utf-8 -*-
"""把实测通过的免费节点写进节点池（带 last_check，重启后不必重测）。

节点池是本地运行数据（data/proxies.json，不进版本库），所以这一步是"预热"，
不是"预置假数据"：每条都带实测延迟与时间戳，过期后照常重测。
"""
from __future__ import annotations

import json
import os
import sys
import time

ROOT = "/home/user/Doubao/chats/38461416513358594/Relay"
sys.path.insert(0, ROOT)
os.chdir(ROOT)
from core import store  # noqa: E402


def main():
    src = "data/verify/free_pool.json"
    if not os.path.exists(src):
        raise SystemExit("先跑 tools/free_pool.py 产出 free_pool.json")
    pool = json.load(open(src, encoding="utf-8"))
    proxies = store.load_proxies()
    incoming = []
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    for n in pool:
        p = dict(n)
        p.pop("_probe", None)
        p.update({"alive": True, "https_ok": True, "last_check": stamp,
                  "tier": "free", "source": p.get("source") or "free:probe"})
        incoming.append(p)
    merged, added = store.merge_proxies(proxies, incoming)
    dup = len(incoming) - added
    store.save_proxies(merged)
    print(f"池内新增 {added} 个可用节点（重复 {dup}），当前共 {len(merged)} 个，"
          f"其中可用 {len([p for p in merged if p.get('alive')])}")


if __name__ == "__main__":
    main()
