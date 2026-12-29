# -*- coding: utf-8 -*-
"""内置公开源结构校验：数量合理、字段完整、解析器/协议合法、无重名。"""
import config

REQUIRED_FIELDS = ("name", "url", "parser", "protocol", "mirrors",
                   "timeout", "enabled")
VALID_PARSERS = {"plain", "html_table", "geonode_json", "subscription", "auto"}
VALID_PROTOCOLS = {"http", "https", "socks4", "socks5", "auto"}


def test_builtin_sources_count():
    # 源数量按实测有效源维护：宁可少而可用，不堆失效源拖慢抓取与验证
    assert 30 <= len(config.DEFAULT_SOURCES) <= 50


def test_every_source_has_required_fields():
    for s in config.DEFAULT_SOURCES:
        for f in REQUIRED_FIELDS:
            assert f in s, f"源 {s.get('name')} 缺字段 {f}"
        # 不再保留无实际意义的 A/B/C/D/E 分级标签
        assert "category" not in s, f"源 {s['name']} 仍含冗余分类字段"


def test_source_values_valid():
    names = []
    for s in config.DEFAULT_SOURCES:
        assert s["url"].startswith(("http://", "https://")), s["name"]
        assert s["parser"] in VALID_PARSERS, s["name"]
        assert s["protocol"] in VALID_PROTOCOLS, s["name"]
        assert isinstance(s["mirrors"], list), s["name"]
        assert isinstance(s["enabled"], bool), s["name"]
        assert isinstance(s["timeout"], int) and s["timeout"] > 0
        names.append(s["name"])
    # 无重名
    assert len(names) == len(set(names))


def test_github_raw_sources_have_mirrors():
    """GitHub 源必须配镜像（国内直连常被拦），非 GitHub 源不强制。"""
    for s in config.DEFAULT_SOURCES:
        if s["url"].startswith("https://raw.githubusercontent.com/") and s["enabled"]:
            assert len(s["mirrors"]) == 2, s["name"]


def test_socks4_sources_present():
    # SOCKS4 在公开池里本就稀少，2026-12 实测只剩三个能稳定产出（TheSpeedX /
    # zloi-user / monosans）；凑数保留低产源只会让每次抓取多等一个超时。
    socks4 = [s for s in config.DEFAULT_SOURCES if s["protocol"] == "socks4"]
    assert len(socks4) >= 3
