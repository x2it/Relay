# -*- coding: utf-8 -*-
"""品牌与图标的同源不变量。

用户看到的「不同终端」其实是四套渲染：Windows .ico、Android 自适应图标、
网页 favicon、以及散落在各处的功能图标。它们一旦各写一份，就会像 3.8.0 之前
那样，PC 是粗环、Android 是细环、网页是一段折线，同一个产品三个符号。

这里把「同源」做成断言：所有产物必须能由 tools/gen_brand.py 与
tools/gen_tokens.py 从同一份几何/同一份 svg 源原样重建；任何手改都会在这里失败。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import gen_brand  # noqa: E402
import gen_tokens  # noqa: E402

AND_RES = ROOT / "android" / "app" / "src" / "main" / "res"
ICON_SRC = ROOT / "assets" / "icons"
WEB = ROOT / "console" / "web"


def _names() -> list:
    return sorted(p.stem for p in ICON_SRC.glob("*.svg"))


def test_brand_artifacts_are_generated_not_edited():
    """图标/母版/favicon 必须与生成器一致（手改会漂移）。"""
    assert gen_brand.build(check=True) == 0, "品牌产物与 tools/gen_brand.py 不一致"


def test_icon_artifacts_are_generated_not_edited():
    assert gen_tokens.build(check=True) == 0, "图标产物与 tools/gen_tokens.py 不一致"


def test_every_glyph_exists_on_every_surface():
    """功能图标：源 svg → Android VectorDrawable / Web sprite / 桌面清单，一个都不能少。"""
    names = _names()
    assert names
    android = {p.stem[3:].replace("_", "-")
               for p in (AND_RES / "drawable").glob("ic_*.xml")
               if not p.stem.startswith("ic_launcher")}
    sprite = set(re.findall(r'id="i-([^"]+)"', (WEB / "icons.svg").read_text(encoding="utf-8")))
    desktop = (ROOT / "ui" / "icons.py").read_text(encoding="utf-8")

    missing_android = [n for n in names if n not in android]
    missing_web = [n for n in names if n not in sprite]
    assert not missing_android, f"Android 缺这些图标：{missing_android}"
    assert not missing_web, f"Web sprite 缺这些图标：{missing_web}"
    # 桌面是运行时按目录渲染，只要清单里带了目录即视为同源
    assert "ICON_SRC" in desktop and "assets" in desktop


def test_no_hand_written_android_icon_left():
    """Android 里不许再出现生成器之外的 ic_*（那是四端漂移的老来源）。"""
    names = set(_names())
    allowed = {"launcher_background", "launcher_foreground", "launcher_monochrome"}
    extra = []
    for p in (AND_RES / "drawable").glob("ic_*.xml"):
        stem = p.stem[3:]
        if stem in allowed:
            continue
        if stem.replace("_", "-") not in names:
            extra.append(p.name)
    assert not extra, f"这些 Android 图标不在源目录里（手写图标）：{sorted(extra)}"


def test_glyph_style_is_uniform():
    """同一套字号/描边/网格，否则不同图标摆一起粗细不一。"""
    tokens = json.loads((ROOT / "assets" / "design" / "tokens.json").read_text(encoding="utf-8"))
    stroke = tokens["icon"]["stroke"]
    bad = []
    for p in ICON_SRC.glob("*.svg"):
        s = p.read_text(encoding="utf-8")
        if 'viewBox="0 0 24 24"' not in s:
            bad.append(f"{p.name}: viewBox")
        if f'stroke-width="{stroke}"' not in s:
            # 纯填充图标（如 more-vert）没有描边，允许
            if "fill=\"currentColor\"" not in s or "stroke=" in s:
                bad.append(f"{p.name}: stroke-width")
    assert not bad, f"图标规格不一致：{bad}"


def test_web_page_uses_the_brand_file():
    html = (WEB / "index.html").read_text(encoding="utf-8")
    # 必须挂到 /ui 绝对路径：页面可能以 /ui（无尾斜杠）打开，相对路径会 404 成破图
    assert '"/ui/favicon.svg"' in html
    assert "data:image/svg+xml" not in html.split("<head>")[1].split("</head>")[0], \
        "favicon 还是内联 data URI，会和品牌母版漂移"
    assert (WEB / "favicon.svg").is_file() and (WEB / "favicon-32.png").is_file()


def test_android_launcher_is_three_layers():
    """Android 13 主题图标要 monochrome 层，缺了会被系统拉成灰块。"""
    manifest = (ROOT / "android" / "app" / "src" / "main" / "AndroidManifest.xml").read_text(encoding="utf-8")
    assert '@mipmap/ic_launcher' in manifest
    assert '@mipmap/ic_launcher_round' in manifest

    adaptive = (AND_RES / "mipmap-anydpi-v26" / "ic_launcher.xml").read_text(encoding="utf-8")
    for layer in ("ic_launcher_background", "ic_launcher_foreground", "ic_launcher_monochrome"):
        assert layer in adaptive, f"自适应图标缺 {layer}"

    # <API26 的位图必须存在，否则旧机会显示空白图标
    for dpi in ("mdpi", "hdpi", "xhdpi", "xxhdpi", "xxxhdpi"):
        for f in ("ic_launcher.png", "ic_launcher_round.png"):
            assert (AND_RES / f"mipmap-{dpi}" / f).is_file(), f"缺 mipmap-{dpi}/{f}"


def test_ico_has_all_sizes_windows_asks_for():
    from PIL import Image
    ico = Image.open(ROOT / "assets" / "Relay.ico")
    have = {s for s in ico.info.get("sizes", set())}
    for need in (16, 32, 48, 256):
        assert (need, need) in have, f"ico 缺 {need}px"


def test_release_shas_are_generated_not_pasted():
    """v3.17.6 的 Windows 校验文件里写的是 APK 的摘要，手工复制错行。

    校验文件错了比没有更糟：用户照着校验会判「下载损坏」。
    现在由 tools/make_shas.py 逐文件计算，文件名一并写进去，`sha256sum -c` 可直接用。
    """
    src = (ROOT / "tools/make_shas.py").read_text(encoding="utf-8")
    assert "hashlib.sha256" in src
    assert 'f"{digest(p)}  {p.name}\\n"' in src, "摘要要与文件名成对写出"
