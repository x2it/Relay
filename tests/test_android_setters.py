# -*- coding: utf-8 -*-
"""安卓设置写入方的交叉校验：调用的 setter 必须真的定义过。

真实故障：重构 `UserPreferences` 时顺手删掉一个 setter（`setAutoPickBeforeConnect`），
调用方还在，只有 CI 编译才会红。这里在 pytest 阶段就把这类「调了一个不存在的方法」挡下来。
"""
from __future__ import annotations

import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
JAVA = ROOT / "android/app/src/main/java/com/freeproxy/app"
PREFS = JAVA / "data/UserPreferences.kt"


def _kt_files():
    return [p for p in JAVA.rglob("*.kt") if p != PREFS]


def _defined_setters() -> set:
    src = PREFS.read_text(encoding="utf-8")
    return set(re.findall(r"\bfun\s+(set[A-Z]\w*)\s*\(", src)) | set(
        re.findall(r"\bfun\s+(toggle\w*)\s*\(", src))


def test_every_referenced_setter_is_defined():
    defined = _defined_setters()
    missing = []
    for path in _kt_files():
        src = path.read_text(encoding="utf-8")
        for name in re.findall(r"(?:prefs|userPrefs|preferences)\.(set[A-Z]\w*|toggle\w*)\s*\(", src):
            if name not in defined:
                missing.append(f"{path.relative_to(ROOT)} -> {name}")
    assert not missing, "调用了不存在的设置写入方法：\n" + "\n".join(sorted(set(missing)))


def test_every_pref_flow_is_read_somewhere():
    """反向：定义了一堆 Flow 却没人读，就是「设置了不生效」的另一种长相"""
    src = PREFS.read_text(encoding="utf-8")
    flows = set(re.findall(r"\bval\s+(\w+):\s*Flow<", src))
    others = "\n".join(p.read_text(encoding="utf-8") for p in _kt_files())
    orphan = [f for f in flows if f"prefs.{f}" not in others and f"userPrefs.{f}" not in others
              and f"preferences.{f}" not in others]
    assert not orphan, f"这些偏好流没有任何读取方：{orphan}"
