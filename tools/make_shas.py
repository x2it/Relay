#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""为一组发布文件生成 `sha256sum` 兼容的校验文件。

为什么要工具化：v3.17.6 的 `Relay-3.17.6-win64.zip.sha256` 里写的是 APK 的摘要，
因为那次是手工复制粘贴的，复制错了行。校验文件错了比没有更糟：用户照着校验会判「下载损坏」。
这里只做一件事：读哪个文件就写哪个文件的摘要，文件名一并写进去，`sha256sum -c` 可直接用。

    python3 tools/make_shas.py Relay-3.17.7-win64.zip Relay-3.17.7-android.apk
"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main(argv: list[str]) -> int:
    if not argv:
        print("用法：python3 tools/make_shas.py <文件> [文件…]")
        return 2
    for name in argv:
        p = Path(name)
        if not p.is_file():
            print(f"缺少文件：{name}")
            return 1
        line = f"{digest(p)}  {p.name}\n"
        out = p.with_name(p.name + ".sha256")
        out.write_text(line, encoding="utf-8")
        print(f"{out.name}: {line.split()[0][:12]}…")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
