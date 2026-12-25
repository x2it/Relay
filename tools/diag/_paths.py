# -*- coding: utf-8 -*-
"""诊断脚本的可移植路径解析。

背景：这些脚本原本硬编码了沙箱绝对路径（/workspace/relay、/root/.codebuddy/...），
换一台机器就跑不起来——而本项目的交付对象恰恰是「另一个环境里的 PC 端智能体」。
所以路径必须自解析：脚本位置 → 项目根 → 订阅/内核二进制。

约定：
    RELAY_ROOT      环境变量可覆盖项目根目录
    RELAY_SUB       环境变量可覆盖订阅快照路径
    RELAY_SINGBOX   环境变量可覆盖 sing-box 二进制路径
"""
import os
from pathlib import Path

# tools/diag/_paths.py → parents[2] == 项目根(relay/)
ROOT = Path(os.environ.get("RELAY_ROOT") or Path(__file__).resolve().parents[2]).resolve()


def find_singbox() -> str | None:
    """优先用环境变量指定的内核，其次项目内置 bin/sing-box，最后退回 PATH。"""
    env = os.environ.get("RELAY_SINGBOX")
    if env and Path(env).exists():
        return env
    bundled = ROOT / "bin" / "sing-box"
    if bundled.exists():
        return str(bundled)
    from shutil import which
    return which("sing-box")


def find_subscription() -> str | None:
    """订阅快照：环境变量 > 包内 fixtures > 常见沙箱路径。"""
    env = os.environ.get("RELAY_SUB")
    if env and Path(env).exists():
        return env
    cand = ROOT / "fixtures" / "sub_clash.yaml"
    if cand.exists():
        return str(cand)
    # 沙箱兜底：扫 ~/.codebuddy/artifact 下的 e2e 快照（会话目录名是随机 UUID，
    # 不能硬编码——换一台机器必然失效）。仅取第一个命中项。
    import glob as _glob
    for pat in ("/root/.codebuddy/artifact/*/e2e/sub_clash.yaml",
                "~/.codebuddy/artifact/*/e2e/sub_clash.yaml"):
        hits = sorted(_glob.glob(os.path.expanduser(pat)))
        if hits:
            return hits[0]
    return None
