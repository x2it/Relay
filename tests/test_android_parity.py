# -*- coding: utf-8 -*-
"""安卓端与桌面端的口径对齐守卫（不依赖 Kotlin 编译器）。

CI 在 Ubuntu 上跑 Gradle 才知道 Kotlin 编不过，一次要等几分钟；而「加了枚举忘了补
分支」这类错误在源码层面就能抓出来。这里检查：`TargetSite` 每加一个站点，
`reaches()` 的分支必须同步跟上——上一轮就是这样漏了 X，CI 直接红。
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KT = ROOT / "android/app/src/main/java/com/freeproxy/app"


def _read(rel: str) -> str:
    return (KT / rel).read_text(encoding="utf-8")


def _enum_names(src: str, enum: str) -> list:
    """抽出 Kotlin 枚举的成员名（形如 `GOOGLE("google", ...)`）。"""
    body = re.search(rf"enum class {enum}\([^)]*\)\s*\{{(.*?)\n\}}", src, re.S)
    assert body, f"找不到 enum class {enum}"
    return re.findall(r"^\s{4}([A-Z][A-Z0-9_]*)\(", body.group(1), re.M)


def test_every_target_site_has_a_reaches_branch():
    src = _read("net/ReadyCriteria.kt")
    members = _enum_names(src, "TargetSite")
    assert "X" in members, "X 应该在 TargetSite 里（与桌面快捷站点一致）"
    reaches = re.search(r"fun ProxyInfo\.reaches\(.*?\n\}", src, re.S).group(0)
    missing = [m for m in members if f"TargetSite.{m} ->" not in reaches]
    assert not missing, f"reaches() 缺少分支：{missing}（Kotlin 的 when 会因此编译失败）"


def test_probe_key_of_x_is_persisted():
    """X 没有独立布尔列，验证结果要落进 lastSitesOk，否则下次还得重测。"""
    src = _read("data/ProxyRepository.kt")
    assert 'if (r.targetKey == "x") add("x")' in src
    assert '"x" in keys' in _read("net/ReadyCriteria.kt")
