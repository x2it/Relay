# -*- coding: utf-8 -*-
"""数据源卫生规则：保留地址、端口越界、单主机端口爆炸、源的停用与陈旧判定。

这些规则决定「抓回来的东西该不该进池子」，所以每条都钉死在这里：
改了阈值或漏掉一条，测试先红，而不是等用户看到节点库里几千条连不通的扫描产物。
"""
import time
from pathlib import Path

import config
from core import fetcher, sourceguard, store

ROOT = Path(__file__).resolve().parent.parent


def _p(ip, port=8080, proto="http"):
    return store.new_proxy(ip, port, proto)


def test_reserved_addresses_are_dropped():
    items = [_p("10.1.2.3"), _p("192.168.0.9"), _p("127.0.0.1"), _p("100.64.3.4"),
             _p("169.254.1.1"), _p("1.1.1.1"), _p("8.8.8.8")]
    kept, reasons, counts = sourceguard.screen(items)
    assert [k["ip"] for k in kept] == ["1.1.1.1", "8.8.8.8"]
    assert counts["reserved"] == 5
    assert any("保留地址" in r for r in reasons)


def test_domain_hosts_and_public_v6_pass():
    # 订阅节点常常是域名，不能当成非法地址丢掉
    assert sourceguard.is_public_ip("node.example.com")
    assert sourceguard.is_public_ip("2001:4860:4860::8888")
    assert not sourceguard.is_public_ip("::1")


def test_single_host_port_scan_is_rejected_whole():
    # 一台主机 3963 个端口（zloi-user HTTPS 的实测形态）：整台剔除，不留半截
    items = [_p("9.9.9.9", 8000 + i) for i in range(sourceguard.MAX_PORTS_PER_HOST + 5)]
    items.append(_p("1.1.1.1", 8080))
    kept, reasons, counts = sourceguard.screen(items)
    assert [k["ip"] for k in kept] == ["1.1.1.1"]
    assert counts["fanout"] == 1
    assert any("单主机端口过多" in r for r in reasons)


def test_port_out_of_range():
    kept, _, counts = sourceguard.screen([_p("1.1.1.1", 0), _p("1.1.1.1", 70000),
                                         _p("1.1.1.1", 443)])
    assert counts["bad_port"] == 2
    assert len(kept) == 1


def test_source_state_transitions():
    now = time.time()
    assert sourceguard.source_state({"err_streak": 0}) == "ok"
    assert sourceguard.source_state({"err_streak": sourceguard.MAX_CONSECUTIVE_ERRORS}) == "quarantined"
    assert sourceguard.source_state({"last_status": "SUSPECT"}) == "quarantined"
    assert sourceguard.source_state(
        {"content_changed_at": now - (sourceguard.STALE_DAYS + 1) * 86400}) == "stale"
    assert sourceguard.source_state(
        {"content_changed_at": now - 3600}) == "ok"


def test_fetch_records_streaks_and_digest():
    src = {"name": "t", "url": "https://example.invalid/x", "parser": "plain",
           "protocol": "http", "enabled": True}
    fetcher._write_status(src, "ERR", 0, "超时")
    assert src["err_streak"] == 1 and not src.get("last_ok_at")
    fetcher._write_status(src, "ERR", 0, "超时")
    assert src["err_streak"] == 2
    assert sourceguard.source_state(src) == "ok"      # 还没到上限
    fetcher._write_status(src, "ERR", 0, "超时")
    assert sourceguard.source_state(src) == "quarantined"
    fetcher._write_status(src, "OK", 5, digest="abc")
    assert src["err_streak"] == 0 and src["content_sha1"] == "abc"
    assert src["content_changed_at"] > 0
    first = src["content_changed_at"]
    fetcher._write_status(src, "OK", 5, digest="abc")  # 内容没变，变化时间不动
    assert src["content_changed_at"] == first
    fetcher._write_status(src, "OK", 6, digest="def")
    assert src["content_changed_at"] >= first


def test_quarantined_sources_skip_bulk_fetch(monkeypatch):
    called = []

    def fake_fetch(src):
        called.append(src["name"])
        return [_p("1.1.1.1")]

    monkeypatch.setattr(fetcher, "fetch_source", fake_fetch)
    good = {"name": "good", "url": "https://a", "enabled": True}
    bad = {"name": "bad", "url": "https://b", "enabled": True, "err_streak": 9}
    stats = {}
    out = fetcher.fetch_all([good, bad], stats=stats)
    assert called == ["good"]
    assert stats["skipped_quarantined"] == 1
    assert len(out) == 1


def test_stats_partition_includes_suspect():
    items = [
        {"url": "https://a", "last_status": "OK"},
        {"url": "https://b", "last_status": "ERR"},
        {"url": "https://c", "last_status": "SUSPECT"},
        {"url": "https://d"},
    ]
    st = store.source_stats(items)
    assert st["ok"] == 1 and st["err"] == 1 and st["suspect"] == 1 and st["untested"] == 1
    assert st["ok"] + st["err"] + st["suspect"] + st["untested"] == st["total"]


def test_builtin_sources_have_no_scanner_like_host():
    """内置源里不许再有「一台主机上千个端口」这种源。"""
    banned = {s["name"] for s in config.DEFAULT_SOURCES
              if "zloi-user HTTPS" in s["name"]}
    assert not banned


def test_android_uses_same_fanout_limit():
    kotlin = (ROOT / "android/app/src/main/java/com/freeproxy/app/discover/"
              "ProxyDiscoverer.kt").read_text(encoding="utf-8")
    assert f"MAX_PORTS_PER_HOST = {sourceguard.MAX_PORTS_PER_HOST}" in kotlin
    assert "IpFilter.isBogon" in kotlin
