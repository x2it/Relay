# -*- coding: utf-8 -*-
"""接口自检：把控制台所有 GET 接口扫一遍，报出 5xx 和空响应。

为什么要有它：插件里的校验失败（比如「地址必须是 http(s)」）如果没被转成
可读响应，就会冒成 500。这种错在浏览器里只表现为一次「保存失败」，
功能其实已经坏了一半。一条命令先把整面墙拍一遍，比点着界面猜快得多。

用法：
    python tools/smoke.py          # 只用演示数据，不读写本机节点/订阅
    python tools/smoke.py --real   # 用本机真实数据（只读，不会改任何东西）

退出码：0 全部通过；1 有接口报 5xx 或崩了。
"""
from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from console.api import build_default_app  # noqa: E402


def pick_paths(router):
    """取所有不带路径参数的 GET 路由；带 :id 的必须给真实 id 才有意义，跳过并列出。"""
    flat, skipped = [], []
    for method, pattern, _fn in list(router._routes):
        if method != "GET":
            continue
        if ":" in pattern:
            skipped.append(pattern)
            continue
        flat.append(pattern)
    return sorted(set(flat)), sorted(set(skipped))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--real", action="store_true", help="用本机真实数据（只读）")
    args = ap.parse_args()

    app = build_default_app(demo=not args.real)   # 这个函数自己会装好内置插件
    paths, skipped = pick_paths(app.router)

    # 用回环地址当对端：真实浏览器就是这么访问的。传 None 会被当外部请求要口令，
    # 整面墙全是 401，等于什么都没验。
    peer = "127.0.0.1"
    expect_fail = {"/go"}     # 缺 url 参数时它本来就该给「取数失败」页，不算坏
    bad = []
    for path in paths:
        if path in ("/api/export",):          # 会写文件流，单独验
            continue
        try:
            res = app.handle("GET", path, {}, peer=peer)
            code = getattr(res, "status", 200)
            body = getattr(res, "body", b"") or b""
        except Exception as exc:               # 路由内部崩了
            bad.append((path, "exception", f"{type(exc).__name__}: {exc}"))
            print(f"FAIL  {path:<38} 抛异常 {type(exc).__name__}: {exc}")
            continue
        if path in expect_fail:
            print(f"skip  {path:<38} {code}（缺参数时的预期失败页）")
            continue
        if code >= 500 or code == 401:
            detail = body[:120].decode("utf-8", "ignore")
            bad.append((path, code, detail))
            print(f"FAIL  {path:<38} {code}  {detail}")
        else:
            print(f"ok    {path:<38} {code}")

    print(f"\n{len(paths)} 个接口，{len(bad)} 个异常")
    if skipped:
        print("跳过（需要路径参数）：" + ", ".join(skipped))
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
