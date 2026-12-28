# -*- coding: utf-8 -*-
"""把真实订阅导入 Relay 的节点池。

用途：部署到新机器后，节点池是空的（.cloud-data/proxies.json 不存在或节点为 0），
需要用真实订阅重新灌一次，而不是让它落到 demo 演示池。

用法：
    python3 deploy/seed_real_nodes.py              # 检查并按需导入
    python3 deploy/seed_real_nodes.py --import     # 强制从 fixtures/sub_clash.yaml 重新导入
    python3 deploy/seed_real_nodes.py --path xxx.yaml

安全约定：
  · 只打印服务器地址与端口，绝不打印密码 / uuid；
  · 订阅原文与节点池都落在 .cloud-data/（已被 .gitignore 覆盖），不进版本库；
  · 脚本不会修改任何已跟踪的源码文件。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

os.environ.setdefault("RELAY_DATA_DIR", os.path.join(ROOT, ".cloud-data"))

from core import store  # noqa: E402


def _mask(value: str, keep: int = 4) -> str:
    """脱敏：只留末几位，用于确认「凭据确实存在」而不泄露。"""
    v = str(value or "")
    if not v:
        return "(空)"
    return "*" * max(0, len(v) - keep) + v[-keep:]


def show_pool() -> int:
    proxies = store.load_proxies()
    total = len(proxies)
    demo = [p for p in proxies if (p.get("source") or "") == "demo"]
    print(f"  节点池：{total} 个（其中演示节点 {len(demo)} 个）")
    if not total:
        return 0
    by_proto: dict = {}
    by_country: dict = {}
    for p in proxies:
        by_proto[p.get("protocol") or "?"] = by_proto.get(p.get("protocol") or "?", 0) + 1
        by_country[p.get("country") or "?"] = by_country.get(p.get("country") or "?", 0) + 1
    print("  协议分布：", by_proto)
    print("  国家分布：", by_country)
    print("  端点清单（不含凭据）：")
    for p in proxies[:12]:
        cfg = p.get("config") or {}
        secret = cfg.get("password") or cfg.get("id") or cfg.get("uuid") or ""
        print(f"    {p.get('protocol','?'):7} {p.get('ip','')}:{p.get('port','')}"
              f"  凭据={_mask(secret)}  可用={p.get('alive')}")
    if total > 12:
        print(f"    …… 其余 {total - 12} 个省略")
    return total


def import_from(path: str) -> int:
    """走正式的导入接口（与应用里「粘贴内容 → 一键导入」同一条路径）。"""
    from console.api import build_default_app
    with open(path, "r", encoding="utf-8") as f:
        text = f.read()
    app = build_default_app(demo=False)
    try:
        body = json.dumps({"text": text, "apply": True}).encode("utf-8")
        r = app.handle("POST", "/api/import", {}, body,
                       {"content-type": "application/json"}, peer="127.0.0.1")
        d = json.loads(r.body)
        print(f"  导入结果：HTTP {r.status} | 格式={d.get('format')} | "
              f"识别={d.get('count')} | 新增={d.get('added')} | 重复={d.get('dup')}")
        return int(d.get("added") or 0)
    finally:
        app.dispose()


def main() -> int:
    ap = argparse.ArgumentParser(description="导入真实订阅到 Relay 节点池")
    ap.add_argument("--path", default=os.path.join(ROOT, "fixtures", "sub_clash.yaml"),
                    help="订阅文件路径（默认 fixtures/sub_clash.yaml）")
    ap.add_argument("--import", dest="do_import", action="store_true",
                    help="强制重新导入（默认仅在节点池为空时导入）")
    args = ap.parse_args()

    print("═══ Relay 真实节点部署检查 ═══")
    print(f"  数据目录：{store.PROXY_DB}")
    total = show_pool()

    if args.do_import or total == 0:
        if not os.path.isfile(args.path):
            print(f"  ✗ 找不到订阅文件：{args.path}")
            print("    请把自己的订阅文件放到该路径，或用 --path 指定。")
            return 2
        print(f"\n  从 {args.path} 导入真实订阅……")
        added = import_from(args.path)
        print()
        show_pool()
        print(f"\n  ✓ 已导入 {added} 个真实节点")
    else:
        print(f"\n  ✓ 节点池已有 {total} 个真实节点，无需重新导入")

    print("\n  下一步：python3 cloud_serve.py  （或 python3 main.py 启动桌面端）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
