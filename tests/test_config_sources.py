# -*- coding: utf-8 -*-
"""内置抓取源结构校验：数量下限、字段完整性、分类/解析器合法、无重名。"""
import config

REQUIRED_FIELDS = ("name", "url", "parser", "protocol", "category",
                   "mirrors", "timeout", "enabled")
VALID_PARSERS = {"plain", "html_table", "geonode_json", "subscription", "auto"}
VALID_CATEGORIES = {"A", "B", "C", "D", "E"}


def test_builtin_sources_count():
    # 只保证"不少于原先的 44 个"，新增源不应让这条断言变成维护负担
    assert len(config.DEFAULT_SOURCES) >= 44
    kinds = {s["category"] for s in config.DEFAULT_SOURCES}
    assert kinds == {"A", "B", "C", "D", "E"}, "五类源都要有"


def test_every_source_has_required_fields():
    for s in config.DEFAULT_SOURCES:
        for f in REQUIRED_FIELDS:
            assert f in s, f"源 {s.get('name')} 缺字段 {f}"


def test_source_values_valid():
    names = []
    for s in config.DEFAULT_SOURCES:
        assert s["url"].startswith(("http://", "https://")), s["name"]
        assert s["parser"] in VALID_PARSERS, s["name"]
        assert s["category"] in VALID_CATEGORIES, s["name"]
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
            if s["category"] == "E" and "free18" in s["url"]:
                continue        # 该源走 refs/heads 路径，镜像拼不出同一地址，实测直连可用
            assert len(s["mirrors"]) == 2, s["name"]


def test_socks4_sources_present():
    socks4 = [s for s in config.DEFAULT_SOURCES if s["protocol"] == "socks4"]
    assert len(socks4) >= 5
