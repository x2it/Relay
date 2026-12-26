# -*- coding: utf-8 -*-
"""免费池快筛：抽样、结论、预算、文案，以及四端是否同一份实现。

锁的是产品承诺：
1. 60 秒内能给出结论，不让用户等 40 分钟全量验证；
2. 结论口径与验证器一致（只有真能开 HTTPS 才算可用）；
3. 「没戏」必须给出可执行的下一步，不能只说"失败"；
4. 桌面 / 网页 / 命令行 / 文档说的是同一句话。
"""
import io
import os
import time

from core import quickscan as qs
from core import store

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _n(ip, port, proto="http"):
    return store.new_proxy(ip, port, proto)


def test_sample_excludes_encrypted_and_dedups():
    nodes = [_n("1.1.1.1", 80), _n("1.1.1.1", 80), _n("2.2.2.2", 1080, "socks5"),
             _n("3.3.3.3", 443, "vmess"), _n("4.4.4.4", 443, "ss")]
    picked = qs.sample(nodes)
    keys = {(p["ip"], p["port"], p["protocol"]) for p in picked}
    assert ("1.1.1.1", 80, "http") in keys
    assert ("2.2.2.2", 1080, "socks5") in keys
    assert all(p["protocol"] in qs.QUICK_PROTOCOLS for p in picked)
    assert len(picked) == 2                     # 重复项只算一次
    assert qs.encrypted_count(nodes) == 2


def test_sample_is_stratified_across_protocols():
    """一种协议再多也不能把其它协议挤出样本（分层轮转）。"""
    nodes = [_n(f"10.0.0.{i}", 8080, "http") for i in range(200)]
    nodes += [_n("20.0.0.1", 1080, "socks5"), _n("20.0.0.2", 1080, "socks5")]
    picked = qs.sample(nodes, limit=10)
    protos = [p["protocol"] for p in picked]
    assert "socks5" in protos


def test_scan_ok_when_probe_passes():
    nodes = [_n(f"1.1.1.{i}", 8000 + i) for i in range(6)]
    rep = qs.scan(nodes, probe=lambda n: True)
    assert rep["verdict"] == qs.VERDICT_OK
    assert rep["https_ok"] == rep["probed"] == 6
    assert "继续全量验证" in rep["advice"]


def test_scan_none_when_all_probes_fail():
    nodes = [_n(f"2.2.2.{i}", 9000 + i) for i in range(5)]
    rep = qs.scan(nodes, probe=lambda n: False)
    assert rep["verdict"] == qs.VERDICT_NONE
    assert rep["https_ok"] == 0 and rep["probed"] == 5
    # 没戏时必须给下一步，不能只说"失败"
    assert "导入订阅" in rep["advice"]


def test_scan_http_only_is_not_reported_as_ok():
    """只能过明文 HTTP 的节点，绝不能算"能用"。"""
    assert store.usable({"https_ok": False, "alive": True}) is False
    nodes = [_n("3.3.3.3", 3128)]
    rep = qs.scan(nodes, probe=lambda n: False)
    assert rep["verdict"] != qs.VERDICT_OK


def test_scan_empty_pool():
    rep = qs.scan([])
    assert rep["verdict"] == qs.VERDICT_EMPTY
    assert rep["probed"] == 0
    assert "抓取" in rep["advice"] or "导入" in rep["advice"]


def test_scan_empty_when_only_encrypted():
    nodes = [_n("5.5.5.5", 443, "vless"), _n("6.6.6.6", 443, "trojan")]
    rep = qs.scan(nodes)
    assert rep["verdict"] == qs.VERDICT_EMPTY
    assert rep["encrypted_skipped"] == 2
    assert "内核" in rep["advice"]


def test_scan_respects_budget():
    """预算到点必须返回，不能无限等探测。"""
    nodes = [_n(f"7.7.7.{i}", 7000 + i) for i in range(20)]

    def slow(_n):
        time.sleep(0.4)
        return True

    t0 = time.time()
    rep = qs.scan(nodes, budget_s=0.3, limit=20, concurrency=2, probe=slow)
    elapsed = time.time() - t0
    assert elapsed < 2.0, elapsed
    assert rep["partial"] is True
    assert rep["elapsed_s"] <= 2.0


def test_advice_never_mentions_payment():
    """产品定位：不卖订阅，文案里不许出现"付费/购买"。"""
    for verdict in (qs.VERDICT_OK, qs.VERDICT_HTTP_ONLY, qs.VERDICT_NONE, qs.VERDICT_EMPTY):
        text = qs.advice_for(verdict, {"sampled": 10, "probed": 10, "https_ok": 1,
                                       "encrypted_skipped": 3})
        assert "付费" not in text and "购买" not in text


def test_summary_text_shape():
    rep = qs.scan([_n("8.8.8.8", 8080)], probe=lambda n: True)
    line = qs.summary_text(rep)
    # 池子里的节点全都测了就说「全量」，还有没测的才说「抽样」——说事实，不说套话
    assert ("抽样" in line or "全量" in line) and "可用" in line
    assert rep["sampled_all"] is True

    many = [_n(f"8.8.8.{i}", 8080) for i in range(1, 40)]
    part = qs.scan(many, limit=5, probe=lambda n: True)
    assert part["sampled_all"] is False
    assert "抽样" in qs.summary_text(part)


def test_all_ends_use_same_implementation():
    """桌面 / 网页 / 命令行都引用 core.quickscan，禁止各写一套判定。"""
    src = io.open(os.path.join(ROOT, "ui", "main_window.py"), encoding="utf-8").read()
    assert "_quick_scan_async" in src and "quickscan.scan" in src
    cli = io.open(os.path.join(ROOT, "main.py"), encoding="utf-8").read()
    assert '"--quickscan"' in cli and "quickscan.scan" in cli
    from console.plugins import BUILTIN_PLUGINS
    assert "quickscan" in [p["id"] for p in BUILTIN_PLUGINS]


def test_web_has_quick_scan_entry_and_gate():
    """网页端必须真有入口（按钮 + 接口），且快速开始先过快筛这一关。"""
    js = io.open(os.path.join(ROOT, "console", "web", "app.js"), encoding="utf-8").read()
    html = io.open(os.path.join(ROOT, "console", "web", "index.html"), encoding="utf-8").read()
    assert "btnQuick" in html and "btnQuick" in js
    assert "/ui/api/v1/quickscan" in js
    assert "verdict === 'ok'" in js


