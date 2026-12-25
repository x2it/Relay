# -*- coding: utf-8 -*-
"""上游失效必须立刻纠正，而不是继续把流量送进死节点。

真实症状（用户截图）：窗口标题写着「（未响应）」，Edge 显示
ERR_TUNNEL_CONNECTION_FAILED，而应用里写着「可用 6 · 当前上游 socks4 · 已锁定」。
三个独立缺陷叠在一起：
    1. 锁定的上游已经死了，report_fail 却「不修改验证结果、锁定时不切换」；
    2. 建隧道自检（最长 10s×2×4）同步跑在按钮回调里，UI 线程被堵死；
    3. 于是用户既打不开网页，也点不动界面。
"""
import re
from pathlib import Path

from core.local_proxy import ProxyRotator


def _rot(cands):
    return ProxyRotator(lambda: cands, auto_switch=True)


def test_dead_locked_upstream_yields_after_two_failures():
    dead = {"ip": "104.200.152.30", "port": 4145, "protocol": "socks4",
            "https_ok": True, "alive": True}
    ok = {"ip": "1.2.3.4", "port": 8080, "protocol": "http",
          "https_ok": True, "alive": True, "latency_ms": 100}
    r = _rot([dead, ok])
    r.lock(dead)
    assert r.pick_https() is dead

    r.report_fail(dead)            # 第一次：可能只是抖动，不动
    assert dead["https_ok"] is True
    assert r.pick_https() is dead

    r.report_fail(dead)            # 第二次：判定失效
    assert dead["https_ok"] is False, "两次都建不起隧道，可用结论必须被纠正"
    assert r.pick_https() is not dead, "锁定已失效的节点必须让位，否则浏览器永远 502"


def test_pick_https_skips_locked_but_dead():
    dead = {"ip": "10.0.0.9", "port": 1080, "protocol": "http",
            "https_ok": False, "alive": True}
    good = {"ip": "10.0.0.10", "port": 8080, "protocol": "http",
            "https_ok": True, "alive": True, "latency_ms": 120}
    r = _rot([dead, good])
    r.lock(dead)
    assert r.pick_https() is good


def test_open_site_self_check_runs_off_ui_thread():
    """开站点前的自检必须在线程里跑：同步跑会把窗口变成「未响应」。"""
    src = Path("ui/main_window.py").read_text(encoding="utf-8")
    body = src[src.index("def _finish_open("):src.index("def _ensure_egress(")]
    assert "threading.Thread(" in body, "开站自检必须在后台线程"
    assert "_ensure_egress(" not in body.split("_finish_open_worker")[0].split("threading.Thread")[0], \
        "主线程分支里不能直接调阻塞自检"
    # UI 更新必须经 after 回主线程
    worker = src[src.index("def _finish_open_worker("):src.index("def _ensure_egress(")]
    assert "_ui_async(" in worker
    assert not re.search(r"^\s+self\.status\.set\(", worker, re.M), \
        "后台线程不得直接操作控件"
