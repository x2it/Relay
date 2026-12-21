# -*- coding: utf-8 -*-
"""取回协议内核（sing-box）到 bin/，供桌面端与打包使用。

为什么需要这个脚本
------------------
内核是 30MB 级的平台二进制，不进版本库（`bin/` 被 .gitignore 忽略）。克隆仓库后
要么用本脚本取一份，要么把已有的二进制放到 `bin/sing-box(.exe)`，二选一。
Android 不用这里的东西：它用 `libbox.aar`（同一份 sing-box 源码编出的 AAR）。

用法
----
    python tools/fetch_engine.py                 # 按当前平台取 1.14.10
    python tools/fetch_engine.py --version 1.14.10 --mirror https://gh-proxy.com

诚实说明
--------
- 下载后立刻 `sing-box version` 实跑一次，跑不通就删掉并报错——不假装成功。
- 走镜像时无法校验官方 sha256（镜像页不提供清单），所以只做"能执行 + 版本号"校验；
  需要严格校验请直接从官方 Release 下载后自己比对 checksums。
"""
from __future__ import annotations

import argparse
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BIN = os.path.join(ROOT, "bin")

OFFICIAL = "https://github.com/SagerNet/sing-box/releases/download"
MIRRORS = ("https://gh-proxy.com/", "https://cdn.jsdelivr.net/gh-proxy/", "")


def asset_name(ver: str) -> str:
    """按当前平台拼 Release 资产名。"""
    sysname = platform.system().lower()
    machine = platform.machine().lower()
    if sysname == "windows":
        osname = "windows"
        ext = "zip"
    elif sysname == "darwin":
        osname = "darwin"
        ext = "tar.gz"
    else:
        osname = "linux"
        ext = "tar.gz"
    if machine in ("x86_64", "amd64"):
        arch = "amd64"
    elif machine in ("aarch64", "arm64"):
        arch = "arm64"
    elif machine.startswith("armv7") or machine == "armv7l":
        arch = "armv7"
    else:
        arch = machine
    return f"sing-box-{ver}-{osname}-{arch}.{ext}"


def download(url: str, dest: str, timeout: int = 120) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": "relay-fetch-engine"})
    with urllib.request.urlopen(req, timeout=timeout) as r, open(dest, "wb") as f:
        shutil.copyfileobj(r, f)


def extract(archive: str, outdir: str) -> None:
    if archive.endswith(".zip"):
        with zipfile.ZipFile(archive) as z:
            z.extractall(outdir)
    else:
        import tarfile
        with tarfile.open(archive) as t:
            t.extractall(outdir)


def find_binary_in(dirpath: str) -> str:
    for root, _dirs, files in os.walk(dirpath):
        for f in files:
            if f in ("sing-box", "sing-box.exe"):
                return os.path.join(root, f)
    raise SystemExit("压缩包里没找到 sing-box 可执行文件")


def main() -> int:
    ap = argparse.ArgumentParser(description="下载协议内核到 bin/")
    ap.add_argument("--version", default="1.14.10")
    ap.add_argument("--mirror", default="", help="自定义镜像前缀，如 https://gh-proxy.com/")
    args = ap.parse_args()

    ver = args.version
    name = asset_name(ver)
    os.makedirs(BIN, exist_ok=True)
    target = os.path.join(BIN, "sing-box.exe" if os.name == "nt" else "sing-box")

    prefixes = [args.mirror] if args.mirror else list(MIRRORS)
    tmp = tempfile.mkdtemp(prefix="relay-engine-")
    archive = os.path.join(tmp, name)
    last_err = ""
    for pre in prefixes:
        url = f"{pre}{OFFICIAL}/v{ver}/{name}" if pre else f"{OFFICIAL}/v{ver}/{name}"
        try:
            print(f"[engine] 下载 {url}")
            download(url, archive)
            break
        except Exception as e:  # 换下一个镜像
            last_err = f"{type(e).__name__}: {e}"
            print(f"[engine] 失败 {last_err}")
    else:
        print(f"[engine] 所有镜像都失败：{last_err}")
        return 1

    unpacked = os.path.join(tmp, "x")
    extract(archive, unpacked)
    src = find_binary_in(unpacked)
    if os.path.exists(target):
        os.remove(target)
    shutil.copy2(src, target)
    os.chmod(target, 0o755)

    try:
        out = subprocess.run([target, "version"], capture_output=True, text=True, timeout=20)
    except Exception as e:
        os.remove(target)
        print(f"[engine] 取到的文件跑不起来：{type(e).__name__}: {e}")
        return 2
    first = (out.stdout or "").strip().splitlines()
    if out.returncode != 0 or not first:
        os.remove(target)
        print(f"[engine] 版本自检失败：{(out.stderr or '')[:200]}")
        return 3

    print(f"[engine] 就绪：{target}")
    print(f"[engine] {first[0]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
