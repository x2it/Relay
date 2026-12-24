# -*- coding: utf-8 -*-
"""数据源治理交叉验证：双端清单一致、失效源已剔除、抓取限量生效。"""
import os
import re

import config
from core import fetcher

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ANDROID_SOURCES = os.path.join(
    ROOT, "android", "app", "src", "main", "java",
    "com", "freeproxy", "app", "discover", "BuiltinSources.kt",
)
GH = "https://raw.githubusercontent.com/"

# 2026-12 实测完全超时 / 404 / 零产出 / 极低产的域名与源名
DEAD_DOMAINS = (
    "proxylist.geonode.com",
    "api.proxyscrape.com",
    "free-proxy-list.net",
    "sslproxies.org",
    "spys.me",
)
DEAD_NAMES = {
    "PubProxy API", "github/officialputuid HTTP", "github/zuoxiaodongai 聚合",
    "github/roosterkid SOCKS5", "sub/free18", "sub/freefq", "sub/Pawdroid",
    "sub/aiboboxx", "sub/mfuu",
}


def _android_sources():
    text = open(ANDROID_SOURCES, encoding="utf-8").read()
    found = {}
    for name, suffix in re.findall(r'ghPlain\("([^"]+)",\s*"([^"]+)"', text):
        found[name] = GH + suffix
    for name, suffix in re.findall(r'ghSub\("([^"]+)",\s*"([^"]+)"', text):
        found[name] = GH + suffix
    for name, url in re.findall(
        r'ProxySource\(\s*name = "([^"]+)",\s*url = "([^"]+)"', text
    ):
        found[name] = url
    return found


def test_desktop_and_android_sources_match():
    desktop = {s["name"]: s["url"] for s in config.DEFAULT_SOURCES}
    android = _android_sources()
    assert desktop == android, (
        f"双端数据源不一致：桌面独有 {set(desktop) - set(android)}，"
        f"Android 独有 {set(android) - set(desktop)}，"
        f"URL 不同 {[k for k in desktop.keys() & android.keys() if desktop[k] != android[k]]}"
    )


def test_dead_sources_removed():
    for s in config.DEFAULT_SOURCES:
        assert s["name"] not in DEAD_NAMES, s["name"]
        assert not any(d in s["url"] for d in DEAD_DOMAINS), s["name"]


def test_no_duplicate_urls():
    urls = [s["url"] for s in config.DEFAULT_SOURCES]
    assert len(urls) == len(set(urls))


def test_fetch_caps_are_bounded():
    assert 0 < fetcher.MAX_PER_SOURCE <= 500
    assert 0 < fetcher.MAX_FETCH_RESULTS <= 3000
