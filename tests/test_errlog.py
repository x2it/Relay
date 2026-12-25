# -*- coding: utf-8 -*-
"""被吞掉的异常必须留痕（core.errlog）。

为什么测这个：仓库里上百处 `except Exception` 兜底，兜底本身对（一个坏节点不能
带崩整轮验证），但如果兜完什么都不留，故障现场就只剩「数字不动」。这里锁住：
- 记录不抛异常、不影响控制流；
- 同一位置的连续失败合并计数，不会把环形缓冲刷满；
- 摘要能给出总数与位置，供诊断面板/健康检查直接展示；
- 环形上限生效。
"""
import pytest

from core import errlog


@pytest.fixture(autouse=True)
def _clean():
    errlog.clear()
    yield
    errlog.clear()


def test_record_never_raises_on_weird_input():
    errlog.record(None, None, None)
    errlog.record(object(), "x.y")
    assert errlog.summary()["total"] >= 2


def test_same_place_merges_into_one_item():
    for _ in range(50):
        errlog.record(OSError("reset"), "proxy.forward")
    s = errlog.summary()
    assert s["total"] == 50
    assert s["kept"] == 1
    assert errlog.recent(1)[0]["count"] == 50


def test_different_places_stay_separate():
    errlog.record(OSError("a"), "proxy.forward")
    errlog.record(OSError("a"), "speedtest.measure")
    assert errlog.summary()["kept"] == 2
    assert set(errlog.summary()["top_where"]) == {"proxy.forward", "speedtest.measure"}


def test_ring_is_bounded():
    for i in range(errlog.MAX_ITEMS + 40):
        errlog.record(RuntimeError(f"e{i}"), f"where.{i}")   # 每次都不同位置，不合并
    s = errlog.summary()
    assert s["kept"] == errlog.MAX_ITEMS
    assert s["total"] == errlog.MAX_ITEMS + 40


def test_summary_shape_for_diagnostics():
    errlog.record(ValueError("bad json"), "subscription.parse")
    s = errlog.summary()
    assert set(s) >= {"total", "kept", "last_at", "kinds", "top_where"}
    assert s["kinds"].get("ValueError") == 1
    assert errlog.recent(5)[0]["where"] == "subscription.parse"
