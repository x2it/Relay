# -*- coding: utf-8 -*-
"""够用即停（core/ready.py）单元测试：纯逻辑，不触网。"""
import threading

import pytest

from core import ready


def _p(ip="1.2.3.4", port=8080, alive=True, https_ok=True, site="google",
       latency=300, kbps=500.0, protocol="http", **kw):
    d = {"ip": ip, "port": port, "protocol": protocol, "alive": alive,
         "https_ok": https_ok, "site_ok": site, "latency_ms": latency,
         "speed_kbps": kbps}
    d.update(kw)
    return d


def test_bar_normalize_clamps_and_falls_back():
    bar = ready.ReadyBar(site="unknown", max_latency_ms=1, min_kbps=-5, need=99).normalized()
    assert bar.site == "google"
    assert bar.max_latency_ms == 100
    # 速度下限不会被归一化成 0：0 会被当成「不限」而放行慢节点
    assert bar.min_kbps >= 1.0
    assert bar.need == 20


def test_default_bar_is_presets_for_google():
    """默认参数必须为「能正常访问 Google」预设好，不留空。"""
    bar = ready.ReadyBar().normalized()
    assert bar.site == "google"
    assert bar.max_latency_ms == ready.DEFAULT_MAX_LATENCY_MS > 0
    assert bar.min_kbps == ready.DEFAULT_MIN_KBPS > 0, "速度必须有下限，不能不限"
    assert bar.need == ready.DEFAULT_NEED >= 1
    # describe 里三项门槛都要出现，UI 才能让用户看清标准
    text = bar.describe()
    assert "google" in text and "延迟" in text and "速度" in text and "需要" in text


def test_meets_bar_requires_site_latency_and_speed():
    bar = ready.ReadyBar(site="github", max_latency_ms=1000, min_kbps=200, need=1)
    assert ready.meets_bar(_p(site="github", latency=500, kbps=300), bar)
    # 站点不匹配：能到 Google 不等于能到 GitHub
    assert not ready.meets_bar(_p(site="google", latency=500, kbps=300), bar)
    # 延迟超线
    assert not ready.meets_bar(_p(site="github", latency=1500, kbps=300), bar)
    # 速度不达标
    assert not ready.meets_bar(_p(site="github", latency=500, kbps=100), bar)
    # 未验证过站点
    assert not ready.meets_bar(_p(site="", latency=500, kbps=300), bar)


def test_ready_from_pool_sorts_by_score_and_excludes():
    bar = ready.ReadyBar(site="google", need=2)
    pool = [
        _p(ip="a", latency=1500, work_count=0, fail_streak=3),
        _p(ip="b", latency=200, work_count=8, fail_streak=0),
        _p(ip="c", latency=400, work_count=2, fail_streak=0),
    ]
    got = ready.ready_from_pool(pool, bar)
    assert [p["ip"] for p in got] == ["b", "c", "a"]
    assert [p["ip"] for p in ready.ready_from_pool(pool, bar, exclude_ip="b")] == ["c", "a"]


def test_find_ready_verifies_reuse_before_locking(monkeypatch):
    """复用不等于盲信：锁定给用户之前必须真测一次（旧结论可能是几小时前的）。"""
    called = []
    monkeypatch.setattr(ready.checker, "_test_connect_tunnel",
                        lambda *a, **k: called.append(1) or (True, 100))
    pool = [_p(ip="a"), _p(ip="b")]
    out = ready.find_ready(ready.ReadyBar(site="google", need=2), proxies=pool)
    assert out["reused"] == 2 and len(out["ready"]) == 2
    assert out["probed"] == 2, "复用前必须逐个实测"
    assert len(called) == 2


def test_find_ready_drops_stale_reuse_and_keeps_reporting_honestly(monkeypatch):
    """标着可用其实已死的节点绝不能被锁定，「导入订阅后仍打不开 Google」的根因。"""
    monkeypatch.setattr(ready.checker, "_test_connect_tunnel", lambda *a, **k: (False, 0))
    pool = [_p(ip="stale")]
    out = ready.find_ready(ready.ReadyBar(site="google", need=1), proxies=pool)
    assert out["ready"] == []
    assert "实测" in out["message"] and out["reused"] == 0


def test_find_ready_stops_as_soon_as_need_is_met(monkeypatch):
    probed = []

    def fake_tunnel(p, host, port, timeout=5):
        probed.append(p["ip"])
        return (True, 200)

    monkeypatch.setattr(ready.checker, "_test_connect_tunnel", fake_tunnel)
    # 测速是真实下载行为，测试里固定返回值，避免触网
    monkeypatch.setattr(ready, "_measure_speed", lambda p, timeout: 5000.0)
    pool = [_p(ip=f"n{i}", alive=False, https_ok=False, site="", latency=0, kbps=0.0)
            for i in range(50)]
    out = ready.find_ready(ready.ReadyBar(site="google", need=1),
                           proxies=pool, workers=4, max_probe=50)
    assert out["stopped_early"] is True
    assert len(out["ready"]) == 1
    # 达标即停：远小于全量 50 条
    assert out["probed"] <= 8, f"应达标即停，实际探测 {out['probed']} 条"


def test_find_ready_reports_when_nothing_qualifies(monkeypatch):
    monkeypatch.setattr(ready.checker, "_test_connect_tunnel",
                        lambda *a, **k: (False, 0))
    pool = [_p(ip=f"n{i}", alive=False, https_ok=False, site="", latency=0, kbps=0.0)
            for i in range(10)]
    out = ready.find_ready(ready.ReadyBar(site="github", need=1), proxies=pool)
    assert out["ready"] == []
    assert "放宽" in out["message"]


def test_find_ready_respects_cancel(monkeypatch):
    ev = threading.Event()
    ev.set()
    monkeypatch.setattr(ready.checker, "_test_connect_tunnel",
                        lambda *a, **k: (True, 100))
    pool = [_p(ip=f"n{i}", alive=False, https_ok=False, site="", latency=0, kbps=0.0)
            for i in range(20)]
    out = ready.find_ready(ready.ReadyBar(site="google", need=1),
                           proxies=pool, cancel_event=ev)
    assert out["probed"] == 0


def test_verify_still_ready_updates_status(monkeypatch):
    monkeypatch.setattr(ready.checker, "_test_connect_tunnel",
                        lambda *a, **k: (True, 250))
    monkeypatch.setattr(ready, "_measure_speed", lambda p, timeout: 3000.0)
    p = _p(ip="x", site="", latency=0)
    ok, node = ready.verify_still_ready(p, ready.ReadyBar(site="github"))
    assert ok is True
    assert node["site_ok"] == "github"
    assert node["latency_ms"] == 250


def test_verify_still_ready_rejects_slow_node(monkeypatch):
    """连通但速度不达标的节点不算可用，这是硬门槛。"""
    monkeypatch.setattr(ready.checker, "_test_connect_tunnel",
                        lambda *a, **k: (True, 250))
    monkeypatch.setattr(ready, "_measure_speed", lambda p, timeout: 20.0)
    p = _p(ip="x", site="", latency=0)
    bar = ready.ReadyBar(site="github", min_kbps=200.0, need=1)
    ok, node = ready.verify_still_ready(p, bar)
    assert ok is False, "速度不达标必须判为不可用"


def test_probe_failure_reason_is_recorded(monkeypatch):
    """探测异常不能被静默吞掉：原因要落到节点上，否则自身 bug 会伪装成「节点不可用」。"""
    def boom(*a, **k):
        raise NameError("name 'time' is not defined")

    monkeypatch.setattr(ready.checker, "_test_connect_tunnel", boom)
    p = _p(ip="x", site="", latency=0, protocol="http")
    ready._probe_one(p, ready.ReadyBar(site="google", need=1), 5)
    assert "NameError" in p.get("fail_reason", ""), "异常原因必须记录"
    assert p["alive"] is False


@pytest.mark.parametrize("site", ["google", "github", "facebook"])
def test_all_sites_have_real_probe_host(site):
    host = ready.SITES[site]
    assert "." in host and not host.startswith(("127.", "localhost", "0."))


def test_custom_target_url_is_first_class():
    bar = ready.ReadyBar(site="custom", url="https://example.org/login").normalized()
    assert ready._site_host(bar) == "example.org"
    assert bar.target_key == "custom:example.org"
    assert "example.org" in bar.describe()
    node = _p(site="custom:example.org", latency=500, kbps=300)
    assert ready.meets_bar(node, bar)


def test_find_ready_escalates_sample_until_candidates_exhausted(monkeypatch):
    """起步样本没找到就扩样，一直测到候选全量，而不是 480 条封顶。"""
    seen = []

    def fake_tunnel(p, host, port, timeout=5):
        seen.append(p["ip"])
        return (False, 0)

    monkeypatch.setattr(ready.checker, "_test_connect_tunnel", fake_tunnel)
    pool = [_p(ip=f"n{i}", alive=False, https_ok=False, site="", latency=0, kbps=0.0)
            for i in range(40)]
    steps = []
    out = ready.find_ready(ready.ReadyBar(site="google", need=2), proxies=pool,
                           workers=4, max_probe=8,
                           on_progress=lambda msg, pct, n: steps.append(msg))
    assert out["probed"] == 40, f"应测到全量，实际 {out['probed']}"
    assert len(set(seen)) == 40
    assert any("扩样到" in s for s in steps), steps
    assert "全部测完" in out["message"]


def test_find_ready_can_disable_escalation(monkeypatch):
    monkeypatch.setattr(ready.checker, "_test_connect_tunnel", lambda *a, **k: (False, 0))
    pool = [_p(ip=f"n{i}", alive=False, https_ok=False, site="", latency=0, kbps=0.0)
            for i in range(40)]
    out = ready.find_ready(ready.ReadyBar(site="google", need=2), proxies=pool,
                           workers=4, max_probe=8, escalate=False)
    assert out["probed"] == 8
    assert "已测 8 条" in out["message"]
