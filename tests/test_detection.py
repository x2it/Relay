# -*- coding: utf-8 -*-
"""检测范围：说测什么就真测什么。

症状是：界面上找不到全量检测的入口，看起来像在抽样。真实原因不是抽样，
而是「验证全部」只挑没测过或过期的节点，名字承诺全部、行为只做增量。
这里钉住四件事：

1. 范围语义：只测待测 / 全部重测；
2. 「待测」按**可用性**有效期（10 分钟）判，不是延迟有效期（30 分钟）；
3. 快筛样本 0 = 不限（全量快筛），并且快筛不许把证书异常的节点算通过；
4. 四端同一套措辞与入口（桌面按钮 / 配置域、网页按钮、命令行参数）。
"""
from __future__ import annotations

import datetime
import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import detection as D  # noqa: E402
from core import quickscan as qs  # noqa: E402
from core import store  # noqa: E402


def _read(*parts):
    return io.open(ROOT.joinpath(*parts), encoding="utf-8").read()


def _node(ip="1.1.1.1", minutes_ago=None, **kw):
    p = {"ip": ip, "port": 8080, "protocol": "http", "alive": True, "https_ok": True}
    if minutes_ago is not None:
        t = datetime.datetime.now() - datetime.timedelta(minutes=minutes_ago)
        p["last_check"] = t.strftime("%Y-%m-%d %H:%M:%S")
    p.update(kw)
    return p


# ------------------------------------------------------------------ 范围语义

def test_pending_uses_alive_ttl_not_latency_ttl():
    """20 分钟前测过的节点：可用性已过期（10 分钟），必须算待测。"""
    old = _node(minutes_ago=20)
    assert old in D.pending([old])


def test_fresh_node_is_not_pending():
    fresh = _node(minutes_ago=1)
    assert D.pending([fresh]) == []


def test_plan_pending_skips_fresh_and_names_itself_honestly():
    fresh, old = _node(ip="1.1.1.1", minutes_ago=1), _node(ip="2.2.2.2", minutes_ago=40)
    targets, label = D.plan([fresh, old], {"check_scope": "pending"})
    assert targets == [old]
    assert label == "待测", label


def test_plan_all_takes_everything_even_fresh():
    fresh, old = _node(ip="1.1.1.1", minutes_ago=1), _node(ip="2.2.2.2", minutes_ago=40)
    targets, label = D.plan([fresh, old], {"check_scope": "all"})
    assert len(targets) == 2
    assert label == "全部重测"


def test_plan_says_all_when_everything_is_pending():
    """全都待测时，增量和全量是同一批：写「全部」比「待测」更直白。"""
    targets, label = D.plan([_node(minutes_ago=60), _node(ip="2.2.2.2", minutes_ago=60)])
    assert len(targets) == 2 and label == "全部"


def test_unknown_scope_falls_back_to_pending():
    assert D.normalize_scope("whatever") == D.SCOPE_PENDING
    assert D.normalize_scope("") == D.SCOPE_PENDING
    assert D.normalize_scope("ALL") == D.SCOPE_ALL


def test_button_label_follows_scope():
    assert D.button_label("pending") == "验证待测"
    assert D.button_label("all") == "验证全部"


def test_idle_hint_tells_user_where_full_retest_lives():
    line = D.idle_hint(0, 12)
    assert "全部重测" in line
    assert "待测" in D.idle_hint(3, 12)


# ------------------------------------------------------------------ 快筛样本

def test_sample_zero_means_no_limit():
    assert D.normalize_sample(0) == 0
    assert D.normalize_sample(-5) == 0
    assert D.normalize_sample("9000") == D.SAMPLE_MAX
    assert D.normalize_sample("x") == D.SAMPLE_DEFAULT
    assert D.sample_of({"quick_sample": 0}) == 0
    assert D.sample_of({}) == D.SAMPLE_DEFAULT


def test_quickscan_limit_zero_covers_whole_pool():
    pool = [_node(ip=f"9.9.9.{i}", port=8000 + i) for i in range(1, 21)]
    rep = qs.scan(pool, limit=0, probe=lambda n: True)
    assert rep["sampled"] == 20
    assert rep["sampled_all"] is True
    assert "全量" in qs.summary_text(rep)

    part = qs.scan(pool, limit=5, probe=lambda n: True)
    assert part["sampled"] == 5 and part["sampled_all"] is False


def test_quickscan_probe_rejects_replaced_certificate():
    """快筛与验证同口径：证书被换掉的节点不能算「有戏」。"""
    def fake_tunnel(node, host=None, port=None, timeout=0):
        return True, 90, "bad", "证书签发者不受信任"

    from core import checker
    original = checker._test_connect_tunnel
    checker._test_connect_tunnel = fake_tunnel
    try:
        assert qs._default_probe(_node()) is False
    finally:
        checker._test_connect_tunnel = original


def test_quickscan_probe_accepts_good_certificate():
    from core import checker
    original = checker._test_connect_tunnel
    checker._test_connect_tunnel = (
        lambda node, host=None, port=None, timeout=0: (True, 60, checker.CERT_OK, ""))
    try:
        assert qs._default_probe(_node()) is True
    finally:
        checker._test_connect_tunnel = original


# ------------------------------------------------------------------ 设置与四端

def test_settings_defaults_exist():
    s = store.load_settings()
    assert s["check_scope"] in D.SCOPES
    assert isinstance(s["quick_sample"], int)


def test_prefs_dialog_offers_scope_and_sample():
    src = _read("ui", "dialogs.py")
    block = src.split("class RoutingDialog", 1)[1].split("class AppearanceDialog", 1)[0]
    assert "检测范围" in block and "快筛样本" in block
    assert "check_scope" in block and "quick_sample" in block
    # 抓取量也是这一域：抓多少、单源留多少、一次最多留多少
    for label in ("并发源数", "单源上限", "本次总量"):
        assert label in block, f"验证与选路缺「{label}」"
    for key in ("fetch_workers", "fetch_per_source", "fetch_total"):
        assert key in block, f"验证与选路没有写回 {key}"


def test_fetch_limits_are_consumed():
    """对话框里改的三个数必须真的传给抓取器，否则就是假设置。"""
    win = _read("ui", "main_window.py")
    assert "def _fetch_limits" in win
    assert "**self._fetch_limits()" in win
    fsrc = _read("core", "fetcher.py")
    assert "workers: Optional[int] = None" in fsrc
    assert "per_source: Optional[int] = None" in fsrc
    assert "total: Optional[int] = None" in fsrc
    assert "items[:per_cap]" in fsrc and "_dedup(picked)[:all_cap]" in fsrc


def test_desktop_has_one_click_full_retest():
    src = _read("ui", "main_window.py")
    assert "def _on_recheck_all" in src
    assert '"全部重测"' in src
    assert "DETECTION.plan(self.proxies, self.settings)" in src


def test_web_has_full_retest_button_and_scope():
    html = _read("console", "web", "index.html")
    js = _read("console", "web", "app.js")
    assert 'id="btnRecheck"' in html
    assert "scope: 'all'" in js


def test_web_probe_treats_stale_nodes_as_pending():
    src = _read("console", "plugins", "probe.py")
    assert "detection.pending(nodes)" in src


def test_web_can_filter_certificate_anomaly():
    """网页端也要能只看「证书异常」：与桌面同一档，不是只画个徽标。"""
    html = _read("console", "web", "index.html")
    js = _read("console", "web", "app.js")
    py = _read("console", "plugins", "insight.py")
    assert 'data-k="cert"' in html
    assert "state.filters.cert" in js
    assert 'q.get("cert", "")' in py


def test_desktop_list_has_certificate_column():
    src = _read("ui", "main_window.py")
    assert '"cert": "证书"' in src
    assert "_cert_mark(p)" in src
    assert "_sync_check_buttons" in src


def test_cli_accepts_full_quick_scan():
    src = _read("main.py")
    assert '"--sample"' in src
    assert "detection.SAMPLE_DEFAULT" in src


# ------------------------------------------------------------ 快速开始的范围

def test_oneshot_reuses_fresh_owned_nodes():
    """刚测过、还有可用节点：快速开始不该把几十条订阅节点再全量重测一遍。"""
    owned = [_node(ip="1.1.1.1", minutes_ago=1), _node(ip="2.2.2.2", minutes_ago=3)]
    targets, mode = D.oneshot_plan(owned, {"check_scope": "pending"}, store.usable)
    assert targets == [] and mode == D.ONESHOT_REUSE


def test_oneshot_checks_only_stale_owned_nodes():
    fresh, old = _node(ip="1.1.1.1", minutes_ago=1), _node(ip="2.2.2.2", minutes_ago=40)
    targets, mode = D.oneshot_plan([fresh, old], {"check_scope": "pending"}, store.usable)
    assert targets == [old] and mode == D.ONESHOT_CHECK


def test_oneshot_honors_full_retest_setting():
    owned = [_node(ip="1.1.1.1", minutes_ago=1), _node(ip="2.2.2.2", minutes_ago=1)]
    targets, mode = D.oneshot_plan(owned, {"check_scope": "all"}, store.usable)
    assert len(targets) == 2 and mode == D.ONESHOT_CHECK


def test_oneshot_retries_when_fresh_results_are_all_dead():
    dead = [_node(ip="1.1.1.1", minutes_ago=1, alive=False, https_ok=False)]
    targets, mode = D.oneshot_plan(dead, {"check_scope": "pending"}, store.usable)
    assert targets == dead and mode == D.ONESHOT_CHECK


def test_oneshot_without_owned_nodes_is_empty():
    assert D.oneshot_plan([], {}, store.usable) == ([], D.ONESHOT_EMPTY)


def test_desktop_quick_start_uses_oneshot_plan():
    win = _read("ui", "main_window.py")
    assert "DETECTION.oneshot_plan(owned, self.settings, store.usable)" in win
    assert "DETECTION.ONESHOT_REUSE" in win
