# -*- coding: utf-8 -*-
"""数据源体检：逐个取源，记录可达性、新鲜度、产出量与可疑特征。

这是给人看的体检表，不参与运行；运行期只用 core/sourceguard.py 里那几条
稳定规则。用法：python3 tools/audit_sources.py [--out audit.json]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import config  # noqa: E402

UA = "curl/7.81.0"
IP_PORT = re.compile(r"(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}):(\d{2,5})")


def probe(src: dict) -> dict:
    import requests
    url = src["url"]
    row = {"name": src.get("name", ""), "url": url, "parser": src.get("parser", "plain")}
    t0 = time.time()
    try:
        r = requests.get(url, headers={"User-Agent": UA}, timeout=25)
        row["http"] = r.status_code
        row["ms"] = int((time.time() - t0) * 1000)
        row["bytes"] = len(r.content or b"")
        row["last_modified"] = r.headers.get("Last-Modified", "")
        row["age_days"] = _age_days(row["last_modified"])
        row["sha1"] = hashlib.sha1(r.content or b"").hexdigest()
        body = r.text or ""
        hits = IP_PORT.findall(body)
        row["ip_port"] = len(hits)
        row["hosts"] = len({h for h, _ in hits})
        row["max_ports_per_host"] = _max_ports(hits)
        row["ok"] = r.status_code == 200 and (row["ip_port"] > 0 or row["bytes"] > 200)
    except Exception as e:  # noqa: BLE001
        row["ok"] = False
        row["error"] = type(e).__name__
        row["ms"] = int((time.time() - t0) * 1000)
    return row


def _age_days(lm: str) -> float:
    if not lm:
        return -1.0
    from email.utils import parsedate_to_datetime
    try:
        dt = parsedate_to_datetime(lm)
        return round((time.time() - dt.timestamp()) / 86400, 1)
    except Exception:  # noqa: BLE001
        return -1.0


def _max_ports(hits) -> int:
    per = {}
    for host, _p in hits:
        per[host] = per.get(host, 0) + 1
    return max(per.values()) if per else 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    rows = []
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = {ex.submit(probe, s): s for s in config.DEFAULT_SOURCES}
        for f in as_completed(futs):
            rows.append(f.result())
    rows.sort(key=lambda r: (not r.get("ok"), r.get("name", "")))
    dead = [r for r in rows if not r.get("ok")]
    zero = [r for r in rows if r.get("ok") and r.get("parser") == "plain" and r.get("ip_port", 0) == 0]
    stale = [r for r in rows if r.get("age_days", -1) > 30]
    print(f"共 {len(rows)} 源：可达 {len(rows) - len(dead)} · 不可达 {len(dead)} · "
          f"零产出 {len(zero)} · 一个月未更新 {len(stale)}")
    for r in rows:
        flag = "OK " if r.get("ok") else "ERR"
        print(f"  {flag} {r['name']:<26} http={r.get('http', '-'):<4} "
              f"ms={r.get('ms', 0):<6} bytes={r.get('bytes', 0):<8} "
              f"节点={r.get('ip_port', 0):<6} 主机={r.get('hosts', 0):<5} "
              f"单机端口={r.get('max_ports_per_host', 0):<3} 陈旧={r.get('age_days', 0)}d "
              f"{r.get('error', '')}")
    if args.out:
        Path(args.out).write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"明细已写入 {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
