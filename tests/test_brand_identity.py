# -*- coding: utf-8 -*-
"""出品方身份只允许有一个来源，并且三端都指向它。

以前「谁做的」这件事在窗口标题、Web 页脚、安卓关于页各写一套，
改一处漏两处。现在统一从 config.BRAND_* 取，本文件把它钉住：
一旦有人把品牌名写死回字符串、或者改回功能描述式标题，测试就会红。
"""
from __future__ import annotations

import re
from pathlib import Path

import config

ROOT = Path(__file__).resolve().parents[1]


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def test_brand_constants_are_single_source():
    assert config.BRAND_NAME == "知行工作室"
    assert config.BRAND_SITE == "w3b.pub"
    assert config.BRAND_URL.startswith("https://")
    assert config.BRAND_URL.rstrip("/").endswith(config.BRAND_SITE)
    assert config.BRAND_REPO.startswith("github.com/")


def test_desktop_title_and_about_use_brand_constants():
    src = _read("ui/main_window.py")
    # 标题栏必须是「产品名 · 出品方（域名）」，不再是单纯的功能描述
    assert "root.title(" in src
    assert "BRAND_SITE" in src and "BRAND_NAME" in src
    assert "节点加速控制台" not in re.sub(r"#.*", "", src), "标题不应再退回功能描述"
    # 关于卡：版权年 + 出品方 + 许可证 + 源码，四个要素都在
    assert "BRAND_URL" in src and "GPL-3.0" in src and "BRAND_REPO" in src


def test_tagline_is_short_honest_and_single_source():
    """定位语只准有一句，且短到能塞进顶栏（超过 14 字会在窄窗口被截）。"""
    assert config.BRAND_TAGLINE and len(config.BRAND_TAGLINE) <= 14
    src = _read("ui/main_window.py")
    assert src.count("BRAND_TAGLINE") >= 2, "顶栏与关于卡应共用同一句"
    assert "！" not in config.BRAND_TAGLINE and "!" not in config.BRAND_TAGLINE


def test_desktop_does_not_repeat_brand_in_top_bar():
    """标题栏已经写了出品方，顶栏再写一遍就是同一行字连着出现两次。"""
    src = _read("ui/main_window.py")
    assert "BRAND_TAGLINE" in src, "顶栏应改成一句定位语"
    assert 'f"{BRAND_NAME} · {BRAND_SITE}"' not in src, "顶栏不要再复读品牌"


def test_web_console_carries_same_identity():
    html = _read("console/web/index.html")
    css = _read("console/web/style.css")
    assert config.BRAND_NAME in html and config.BRAND_SITE in html
    assert config.BRAND_URL in html
    assert ".brand-sign" in css, "署名要有点击态样式，否则看不出可点"


def test_android_about_and_filters_aligned():
    settings = _read(
        "android/app/src/main/java/com/freeproxy/app/ui/screens/SettingsScreen.kt")
    assert "知行工作室" in settings and "w3b.pub" in settings
    assert "https://w3b.pub/" in settings
    # 匿名度筛选已对齐桌面端移除（数据源里没有该字段）
    proxy_list = _read(
        "android/app/src/main/java/com/freeproxy/app/ui/screens/ProxyListScreen.kt")
    body = "\n".join(
        line for line in proxy_list.splitlines() if not line.strip().startswith("//"))
    assert "AnonChip(state.anon" not in body


def test_desktop_table_has_no_empty_anonymity_column():
    src = _read("ui/main_window.py")
    assert '"anonymity"' not in src, "匿名度列已删除，别再放回来"
