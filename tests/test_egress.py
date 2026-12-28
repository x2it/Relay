# -*- coding: utf-8 -*-
"""出口自检（core/egress）的纯函数与四端一致性守卫。

这里不联网：真实链路验证由 `Relay --selftest` 与人工实测负责，
本文件守的是「判定口径只有一份、四端不会各写一套」。
"""
from __future__ import annotations

import os
import re

from core import egress, selftest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# ---------------- 判定口径 ----------------

def test_title_of_extracts_and_truncates():
    assert egress.title_of("<html><head><title>Google</title>") == "Google"
    assert egress.title_of("<HTML><TITLE>FB</TITLE>") == "FB"
    assert egress.title_of("<html>nothing</html>") == ""
    assert egress.title_of("") == ""
    assert len(egress.title_of("<title>" + "x" * 500 + "</title>")) == 90


def test_pass_requires_200_and_title():
    assert egress.is_pass(200, "<html><title>Google</title></html>")
    # 空 200 / 拦截页：状态码对但没标题，不算通过（防假阳性）
    assert not egress.is_pass(200, "")
    assert not egress.is_pass(200, "<html><body>blocked</body></html>")
    # 有标题但状态码不对，也不算
    assert not egress.is_pass(302, "<html><title>Google</title></html>")


def test_report_ok_only_when_core_site_passes():
    rep = egress.Report(proxy="http://127.0.0.1:8888")
    rep.items = [egress.SiteResult("youtube", "u", ok=True),
                 egress.SiteResult("google", "g", ok=False)]
    assert not rep.ok, "只有 YouTube 通不算出口可用，用户要的是 Google/Facebook"

    rep.items = [egress.SiteResult("google", "g", ok=True),
                 egress.SiteResult("youtube", "u", ok=True),
                 egress.SiteResult("facebook", "f", ok=False, status=0, error="Timeout")]
    assert rep.ok
    assert rep.passed_text == "2/3"
    assert rep.conclusion() == "出口可用（facebook 未通过）"


def test_report_conclusions_are_evidence_based():
    empty = egress.Report(proxy="p")
    assert empty.conclusion() == "出口不可用（没有任何目标能打开）"
    assert empty.advice()

    partial = egress.Report(proxy="p", items=[
        egress.SiteResult("google", "g", ok=True),
        egress.SiteResult("facebook", "f", ok=False, status=0, error="ConnectTimeout"),
    ])
    assert "出口可用" in partial.conclusion() and "facebook" in partial.conclusion()

    err = egress.Report(proxy="", error="本地代理未运行")
    assert err.conclusion() == "本地代理未运行"
    assert not err.ok


def test_site_result_line_and_dict():
    bad = egress.SiteResult("google", "https://www.google.com/", status=0, error="Timeout")
    assert "失败" in bad.line() and "Timeout" in bad.line()
    d = bad.to_dict()
    assert d["ok"] is False and d["error"] == "Timeout"

    good = egress.SiteResult("google", "u", ok=True, status=200, bytes=1024,
                             seconds=0.5, title="Google")
    assert "200" in good.line() and "Google" in good.line()
    assert good.to_dict()["title"] == "Google"


def test_verify_without_proxy_does_not_go_direct():
    rep = egress.verify("")
    assert not rep.ok
    assert rep.error
    assert rep.items == [], "没有代理地址时不得直连探测，否则会误报可用"


def test_proxy_url_with_token():
    assert egress.proxy_url("127.0.0.1", 8888) == "http://127.0.0.1:8888"
    assert egress.proxy_url("127.0.0.1", 8888, "abc") == "http://abc@127.0.0.1:8888"


# ---------------- 四端一致性守卫 ----------------

def test_selftest_reuses_egress_targets():
    assert selftest.TARGETS is egress.TARGETS, "CLI 自检必须复用 core/egress 的目标清单"
    assert selftest._title is egress.title_of


def test_sites_are_unique_and_complete():
    names = [s for s, _ in egress.SITES]
    assert names == ["google", "youtube", "facebook", "github",
                     "twitter", "x", "wikipedia"]
    assert len(set(names)) == len(names)
    assert all(u.startswith("https://") for _, u in egress.SITES)


def test_desktop_dialog_uses_core_egress():
    src = open(os.path.join(ROOT, "ui", "main_window.py"), encoding="utf-8").read()
    assert "core import egress" in src or "from core import egress" in src
    assert "verify_live" in src, "桌面出口自检必须测正在运行的出口，不能另起一个"


def test_android_sites_match_core():
    path = os.path.join(ROOT, "android", "app", "src", "main", "java", "com",
                        "freeproxy", "app", "net", "LinkSelfTest.kt")
    src = open(path, encoding="utf-8").read()
    pairs = re.findall(r'"(\w+)"\s+to\s+"(https://[^"]+)"', src)
    assert pairs == list(egress.SITES), "安卓自检目标必须与 core/egress.SITES 逐项一致"


def test_web_route_registered():
    from console.api import build_default_app

    app = build_default_app(demo=True)
    # 自检会真的打开网站：必须 POST，GET 不该动得了它
    assert app.router.match("POST", "/api/v1/egress") is not None
    assert app.router.match("GET", "/api/v1/egress") is None
    res = app.handle("POST", "/api/v1/egress", {})
    # demo 进程不转发流量：必须如实报 409，而不是伪造成「通过」
    assert res.status == 409
    app.dispose()


class _FakeResp:
    def __init__(self, status, text, content=b""):
        self.status_code = status
        self.text = text
        self.content = content or text.encode("utf-8")


def _fake_requests(monkeypatch, resp):
    import sys
    import types
    mod = types.ModuleType("requests")

    def get(url, **kw):
        assert kw.get("proxies"), "探测必须带代理，禁止直连"
        return resp

    mod.get = get
    monkeypatch.setitem(sys.modules, "requests", mod)


def test_probe_fills_fields_without_attribute_errors(monkeypatch):
    """回归：_probe 曾把字段写成 res.status_code（不存在的属性），
    异常被吞成 error 导致「页面明明打开了却判失败」。"""
    _fake_requests(monkeypatch, _FakeResp(200, "<html><title>Google</title></html>"))
    r = egress._probe("http://127.0.0.1:8890", "google", "https://www.google.com/", 5)
    assert r.ok is True
    assert r.status == 200
    assert r.title == "Google"
    assert not r.error


def test_probe_marks_blocked_page_not_ok(monkeypatch):
    _fake_requests(monkeypatch, _FakeResp(200, "<html><body>blocked</body></html>"))
    r = egress._probe("http://127.0.0.1:8890", "google", "https://www.google.com/", 5)
    assert r.ok is False
    assert "无标题" in r.error


def test_probe_reports_status_without_title_as_evidence(monkeypatch):
    _fake_requests(monkeypatch, _FakeResp(400, "<html><title>Error</title></html>"))
    r = egress._probe("http://127.0.0.1:8890", "facebook", "https://www.facebook.com/", 5)
    assert r.ok is False and r.status == 400 and r.title == "Error"


def test_blocked_site_is_not_counted_as_link_failure():
    """目标站按 IP 拒绝（400/403/429）说明链路是通的：
    实测真实浏览器带 cookie 能进 Facebook，而裸 requests 拿到 400，
    所以只能记「被拒」，不能判成出口不可用。"""
    rep = egress.Report(proxy="p", items=[
        egress.SiteResult("google", "g", ok=True, status=200, bytes=190000, title="Google"),
        egress.SiteResult("facebook", "f", status=400, blocked=True, title="Error"),
    ])
    assert rep.ok
    assert "被目标站拒绝" in rep.conclusion()
    assert "被目标站拒绝" in rep.items[1].line()
    assert rep.to_dict()["items"][1]["blocked"] is True


def test_probe_marks_4xx_as_blocked(monkeypatch):
    _fake_requests(monkeypatch, _FakeResp(403, "<html><title>Forbidden</title></html>"))
    r = egress._probe("http://127.0.0.1:8890", "facebook", "https://www.facebook.com/", 5)
    assert r.ok is False and r.blocked is True and r.error == ""


def test_error_text_is_human_readable(monkeypatch):
    """连不上代理时不能把 urllib3 长串甩给用户。"""
    import sys
    import types
    mod = types.ModuleType("requests")

    def get(url, **kw):
        raise ConnectionError("Unable to connect to proxy (127.0.0.1:8888)")

    mod.get = get
    monkeypatch.setitem(sys.modules, "requests", mod)
    r = egress._probe("http://127.0.0.1:8888", "google", "https://www.google.com/", 3)
    assert r.ok is False
    assert "连不上本地代理" in r.error


def test_web_route_409_when_no_exit_at_all():
    """既没有本地代理、也没有可用节点时，必须 409。

    不能拿死地址跑出一串假失败——那会让用户以为出口坏了，
    而真相是「压根没有出口可测」。演示模式不算出口：
    那些节点是假的（IP 形如 10.x.x.x），拿它们自检会「测出假结果」。
    """
    from console.api import build_default_app

    class Idle:
        host = "127.0.0.1"
        port = 8888
        _running = False

    app = build_default_app(demo=True, proxy_server=Idle())
    try:
        res = app.handle("POST", "/api/v1/egress", {})
        assert res.status == 409, f"无出口时应 409，却返回 {res.status}"
    finally:
        app.dispose()


def test_explain_maps_proxy_status():
    exc = ConnectionError("Unable to connect to proxy")
    assert "502" in egress._explain(exc, 502) and "出口" in egress._explain(exc, 502)
    assert "Token" in egress._explain(exc, 407)
    assert "未启动" in egress._explain(exc, 0)


def test_proxy_verdict_reads_status_line(monkeypatch):
    import core.egress as eg

    class FakeSock:
        def settimeout(self, t): pass
        def sendall(self, b): self.sent = b
        def recv(self, n): return b"HTTP/1.1 502 No Available Upstream\r\n\r\n"
        def close(self): pass

    monkeypatch.setattr(eg.socket, "create_connection", lambda *a, **k: FakeSock())
    assert eg._proxy_verdict("http://127.0.0.1:8888", "www.google.com", 443, 3) == 502


def test_diagnostic_sections_numbered_1_to_8():
    """诊断弹窗节号必须连续 1..8（第 8 节是上次退出是否干净），且不许出现旧编号。"""
    import re
    from pathlib import Path
    src = Path("ui/main_window.py").read_text(encoding="utf-8")
    nums = re.findall(r'write\("(\d)/8 ', src)
    assert nums == ["1", "2", "3", "4", "5", "6", "7", "8"], nums
    assert "/ 5】" not in src and "/ 6】" not in src


def test_advice_steps_are_contiguous_and_use_real_addr():
    """建议按条件拼，但序号必须由界面连排 1..n，地址必须用实际监听地址。"""
    steps = egress.advice_for(0, 0, proxy_running=False, proxy_addr="127.0.0.1:8899")
    assert len(steps) == 4
    assert any("127.0.0.1:8899" in s for s in steps)
    assert not any(s.strip()[:2] in ("1.", "2.") for s in steps), "序号不能写进文案"
    # 一切正常时只剩「设代理」「重抓」两步
    assert len(egress.advice_for(5, 500, True, "127.0.0.1:8888")) == 2
    # 快了就不该再教用户「解除锁定」
    assert not any("解除锁定" in s for s in egress.advice_for(5, 500, True, "a:b"))


def test_no_hardcoded_listen_addr_in_diagnostic():
    """诊断文案不许再写死 127.0.0.1:8888（用户改过端口就会教错）。"""
    from pathlib import Path
    src = Path("ui/main_window.py").read_text(encoding="utf-8")
    assert "浏览器代理设为 127.0.0.1:8888" not in src


def test_result_marks_share_one_vocabulary_across_surfaces():
    """成/败标记四端必须同一套语义：通过 check/✓、未通过 dot-bad/○，不许一端一个样。

    桌面端输出到文本流，用字符 ✓/○；Web/Android 是图形界面，用同一语义的
    矢量图标（assets/icons/check.svg 与 dot-bad.svg）。两者的对应关系由
    本测试守住：Web 里通过必须映射到 check，未通过必须映射到 dot-bad。
    """
    from pathlib import Path
    ui = Path("ui/main_window.py").read_text(encoding="utf-8")
    web = Path("console/web/app.js").read_text(encoding="utf-8")
    assert 'post(f"  ✓ {t}", "pass")' in ui
    assert 'post(f"  ○ {t}", "fail")' in ui
    # Web：出口自检的成败标记必须是 check / dot-bad 这一对
    assert "icon(i.ok ? 'check' : 'dot-bad'" in web, \
        "Web 端成败标记必须映射到 check / dot-bad 图标，与桌面端同义"
    # 图标源里这两个文件必须存在
    icons = Path("assets/icons")
    for name in ("check.svg", "dot-bad.svg"):
        assert (icons / name).is_file(), f"缺图标源 {name}"
    # 不许出现别的野字符标记
    for stray in ("✕", "✗", "ℹ"):
        assert stray not in web, stray


def test_selftest_exit_code_matches_ok():
    """命令行退出码必须和「出口可用」同一判据：Google 通、Facebook 被拒也算成功。"""
    from core import selftest
    assert selftest.exit_code({"ok": True, "passed": "3/4"}) == 0
    assert selftest.exit_code({"ok": False, "passed": "0/4"}) == 1
    assert selftest.exit_code({}) == 1


def test_is_usable_is_the_single_criterion():
    """四端共用 is_usable：Google 通即算可用；Facebook 被拒不影响结论。"""
    assert egress.is_usable([{"site": "google", "ok": True},
                             {"site": "facebook", "ok": False}])
    assert egress.is_usable([{"site": "facebook", "ok": True}])
    assert not egress.is_usable([{"site": "youtube", "ok": True}])
    assert not egress.is_usable([])
    # 桌面/Web 的 Report.ok 与它是同一判据，不许各写一套
    rep = egress.Report(proxy="http://127.0.0.1:1", items=[
        egress.SiteResult(site="google", url="", ok=True, status=200, bytes=100, seconds=1.0),
        egress.SiteResult(site="facebook", url="", ok=False, status=400, bytes=100,
                          seconds=1.0, blocked=True)])
    assert rep.ok is True
