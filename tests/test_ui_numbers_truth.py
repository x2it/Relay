# -*- coding: utf-8 -*-
"""界面数字与错误文案的真值约定。

真机上报过三类问题，全部钉死在这里，避免回归：

1. 点「全部重测」弹出 ``'tuple' object has no attribute 'get'``：
   ``_update_count`` 拿 ``_filter()`` 的 ``(索引, 节点)`` 当节点用，
   于是每次刷新都抛异常，表头停在旧数字（「共 0 条」配着 22 行）。
2. 状态栏把「0+0+0+15+52=67」这道算术念给用户听：自我解释式文案，
   用户读到的不是信息，是程序在自己对账。
3. 「本次总量 3000」形同虚设：``fetch_all`` 把形参 ``total`` 覆盖成源个数，
   实际只留 36 条，于是「抓到 5 万条、池里 36 条」两个数互相打架。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import types  # noqa: E402

from core import fetcher  # noqa: E402
from ui.main_window import MainWindow, _plain_reason, _traffic_line  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def _src(*parts) -> str:
    return ROOT.joinpath(*parts).read_text(encoding="utf-8")


def _seg(src, start, end):
    i = src.index(start)
    j = src.index(end, i)
    return src[i:j]


# ---------------- 1. 列表表头不再把 (索引, 节点) 当节点 ----------------

def test_update_count_unpacks_filter_pairs():
    seg = _seg(_src("ui", "main_window.py"), "def _update_count", "def _turn_page")
    assert "_filter()" in seg
    # 必须拆包后再判可用：直接 for p in rows 会把 tuple 传给 store.usable
    assert "for _i, p in rows" in seg
    assert "for p in rows if store.usable" not in seg


def test_plain_reason_hides_python_internals():
    try:
        (1, 2).get("x")           # noqa: B018 - 故意触发真实异常形状
    except AttributeError as exc:
        text = _plain_reason(exc)
        assert "tuple" not in text
        assert "AttributeError" not in text
        assert "诊断" in text
    # 我们自己抛的人话原样透出，不失真
    assert _plain_reason(ValueError("监听端口必须是 1-65535 的整数")) == \
        "监听端口必须是 1-65535 的整数"


def test_tk_callback_message_has_no_class_name():
    src = _src("main.py")
    seg = _seg(src, "def _tk_exception", "root.report_callback_exception")
    assert "界面操作出错" in seg
    assert "__class__.__name__" not in seg


# ---------------- 2. 流量行只报数，不念等式 ----------------

def test_traffic_line_reports_numbers_without_arithmetic():
    st = {"requests": 67, "proxy": 0, "direct": 0, "fail": 15, "internal": 52}
    line = _traffic_line(st)
    assert line == "已完成 67 · 经代理 0 · 直连 0 · 失败 15 · 本机控制台 52"
    assert "=" not in line and "（" not in line and "+" not in line


def test_traffic_line_marks_pending_and_omits_empty_console():
    st = {"requests": 10, "proxy": 5, "direct": 1, "fail": 3, "internal": 0}
    line = _traffic_line(st)
    assert line == "已完成 9 · 经代理 5 · 直连 1 · 失败 3 · 进行中 1"
    assert "本机控制台" not in line


# ---------------- 3. 本次总量真的生效 ----------------

def _fake_source(name):
    return {"name": name, "url": "https://example.invalid/" + name,
            "enabled": True, "parser": "auto"}


def _items(base_ip, n, port_base=10000):
    return [{"ip": f"10.0.{base_ip}.{i}", "port": port_base + i,
             "protocol": "http", "source": "fake"} for i in range(n)]


def test_fetch_all_honours_total_cap(monkeypatch):
    """总量上限 = 交给池子的条数，与源个数无关。"""
    table = {"a": _items(0, 100), "b": _items(1, 100)}

    def fake_fetch(src):
        return list(table[src["name"]])

    monkeypatch.setattr(fetcher, "fetch_source", fake_fetch)
    stats = {}
    out = fetcher.fetch_all([_fake_source("a"), _fake_source("b")],
                            workers=1, per_source=100, total=120, stats=stats)
    assert len(out) == 120
    assert stats["raw"] == 200
    assert stats["deduped"] == 200
    assert stats["kept"] == 120


def test_fetch_all_reports_progress_denominator_as_source_count(monkeypatch):
    """进度分母是源个数，不能变成总量上限。"""
    def fake_fetch(src):
        return _items(0, 1)

    monkeypatch.setattr(fetcher, "fetch_source", fake_fetch)
    seen = []
    fetcher.fetch_all([_fake_source("a"), _fake_source("b"), _fake_source("c")],
                       workers=1, per_source=10, total=500,
                       on_progress=lambda d, t, n, c, ok: seen.append((d, t)))
    assert seen and all(t == 3 for _d, t in seen)


# ---------------- 4. 抓取结束那一行的漏斗能对上 ----------------

def test_funnel_text_is_additive_and_readable():
    fake_self = types.SimpleNamespace(proxies=[{} for _ in range(130)])
    items = [{} for _ in range(120)]
    stats = {"raw": 200, "per_source": 180, "deduped": 150, "kept": 120}
    line = MainWindow._fetch_funnel_text(fake_self, items, 7, stats)
    assert line.startswith("抓取完成 · ")
    assert "读到 200 条" in line
    assert "去重后 150 条" in line
    assert "入池 120 条" in line
    assert "剔除重复/超上限 50 条" in line
    assert "新增 7 条" in line
    assert "池内共 130 条" in line


def test_pool_and_table_share_one_unit():
    """同一件事一个词：节点一律按「条」计数，首页卡片与列表头不允许一个写「个」。"""
    src = _src("ui", "main_window.py")
    assert "共 {total:,} 条" in src
    assert "共 {total} 个" not in src
