# -*- coding: utf-8 -*-
"""独立运行 Console：`python -m console --demo --port 8765`

- 普通模式：读写 Relay 的本地数据（data/proxies.json），可直接当控制台用
- --demo：使用稳定的演示数据，方便截图 / 界面验收，不写入磁盘
"""
from __future__ import annotations

import argparse
import sys
import webbrowser

from console.api import build_default_app
from console.server import serve


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="relay-console", description="Relay 控制台")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--demo", action="store_true", help="用演示数据启动")
    ap.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    args = ap.parse_args(argv)

    app = build_default_app(demo=args.demo)
    httpd = serve(app, args.host, args.port)
    url = f"http://{args.host}:{args.port}/"
    print(f"Relay Console 已启动：{url}")
    print(f"插件：{', '.join(h.id for h in app.kernel.plugins())}")
    if not args.no_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n再见")
    finally:
        app.dispose()
        httpd.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
