# -*- coding: utf-8 -*-
"""站点级自动选路 + 全局滚动条规范 + 筛选简化：行为与接线守卫。

这组测试锁的是"用户点了就打不开"类的体验承诺：
1. 某个站点在当前出口上连续失败 → 上层被通知一次（节流），由上层现测现选；
2. 选出口不允许信任旧记录（见 test_ready 的复用实测用例）；
3. 四端滚动条有统一规格，不能再出现"看不见的滚动条"。
"""
import io
import os

from config import theme
from core import local_proxy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _src(*parts):
    return io.open(os.path.join(ROOT, *parts), encoding="utf-8").read()


# ---------------------------------------------------------------- 自动换出口
def test_egress_fail_callback_is_throttled_per_host():
    seen = []
    server = local_proxy.LocalProxyServer.__new__(local_proxy.LocalProxyServer)
    import threading
    server.on_egress_fail = lambda host: seen.append(host)
    server._heal_marks = {}
    server._heal_lock = threading.Lock()
    server.heal_events = 0

    server._note_egress_fail("www.google.com")
    server._note_egress_fail("www.google.com")      # 30 秒内不重复上报
    server._note_egress_fail("facebook.com")
    assert seen == ["www.google.com", "facebook.com"]
    assert server.heal_events == 2


def test_connect_failure_reports_before_direct_fallback():
    """打不开要走上报，而不是悄悄直连装作成功。"""
    src = _src("core", "local_proxy.py")
    assert "self._note_egress_fail(host)" in src
    i_note = src.index("self._note_egress_fail(host)")
    i_direct = src.index("direct_sock = self._connect_direct(host, port)")
    assert i_note < i_direct


def test_desktop_wires_auto_heal_and_locks_best():
    src = _src("ui", "main_window.py")
    assert "self.server.on_egress_fail = self._on_egress_fail" in src
    assert "self._auto_heal_async" in src and "self._auto_heal_done" in src
    # 自动换出口也要落到真实出口上：走统一的 selection.lock_to（带内核切换），
    # 而不是只改 rotator 指针，那正是「锁了却打不开」的老问题。
    assert "selection.lock_to(self.server, best" in src
    assert "ready.find_ready" in src


def test_cli_has_autopick():
    assert '"--autopick"' in _src("main.py")


def test_ready_verifies_before_reuse():
    src = _src("core", "ready.py")
    assert "_verify_reuse" in src
    assert "verify_reuse: bool = True" in src


# ---------------------------------------------------------------- 滚动条规范
def test_scrollbar_tokens_exist_for_both_themes():
    for key in ("COLOR_SCROLL", "COLOR_SCROLL_TRACK", "COLOR_SCROLL_HOVER"):
        assert getattr(theme, key), key


def test_desktop_scrollbar_is_visible_by_spec():
    """握把不能和卡片同色（旧 bug：视觉上等于没有滚动条）。"""
    src = _src("ui", "style.py")
    block = src[src.index("Vertical.TScrollbar"):src.index("# Entry")]
    assert "background=theme.COLOR_SCROLL" in block.replace(
        "background=theme.COLOR_SCROLL,", "background=theme.COLOR_SCROLL")
    assert "COLOR_SCROLL_TRACK" in block
    assert "width=12" in block


def test_web_scrollbar_is_global_not_per_panel():
    css = _src("console", "web", "style.css")
    assert "*::-webkit-scrollbar" in css
    assert "*::-webkit-scrollbar-thumb:hover" in css
    # 表格自己成为滚动容器，页面不用整页滚才看到第 200 行
    assert "overflow: auto" in css[css.index(".table-wrap"):css.index(".table-wrap") + 120]


def test_android_has_shared_scroll_hint_and_wiring():
    comp = _src("android", "app", "src", "main", "java", "com", "freeproxy", "app",
                "ui", "components", "RelayScrollHint.kt")
    assert "fun RelayScrollHint" in comp
    for screen in ("ProxyListScreen.kt", "SourceManageScreen.kt"):
        src = _src("android", "app", "src", "main", "java", "com", "freeproxy", "app",
                   "ui", "screens", screen)
        assert "RelayScrollHint" in src, screen


# ---------------------------------------------------------------- 表格可用性
def test_table_has_column_guide_and_wheel():
    src = _src("ui", "main_window.py")
    assert "_on_col_guide" in src and "sb_h_double_arrow" in src
    assert '"<Shift-MouseWheel>"' in src and '"<B2-Motion>"' in src
    assert "session.update(columns=" in src


def test_column_widths_persist_in_session():
    from core import session
    st = session.normalize({"columns": {"ip": 160, "bad": "x", "port": 9999}})
    assert st["columns"] == {"ip": 160}          # 只收合法列宽，越界的丢掉


# ---------------------------------------------------------------- 筛选简化
def test_web_protocol_filter_is_one_select():
    html = _src("console", "web", "index.html")
    js = _src("console", "web", "app.js")
    assert 'id="protoSelect"' in html
    assert 'data-k="proto"' not in html          # 6 个协议 chip 已收成下拉
    assert "$('#protoSelect')" in js
    assert "state.filters.proto = e.target.value" in js
    # 状态筛选仍是一眼可读的 chip
    assert 'data-k="alive"' in html


def test_version_follows_semver_and_matches_readme():
    """版本号只在 config.py 定义一次；这里只校验形态与 README 同步，
    不再把具体版本写进断言（否则每次发版都要改两处）。
    """
    from config import APP_VERSION
    parts = APP_VERSION.split(".")
    assert len(parts) == 3 and all(p.isdigit() for p in parts), APP_VERSION
    readme = open("README.md", encoding="utf-8").read()
    assert f"v{APP_VERSION}" in readme


# ---------------------------------------------------------------- 底部状态栏
def test_status_bar_layouts_by_pixels_not_chars():
    """旧版按字符数截断，中英混排必然出现 "失…" 这种残句。"""
    src = _src("ui", "style.py")
    assert "import tkinter.font as tkfont" in src
    assert "def _elide" in src and "def _reflow" in src
    assert '"<Configure>"' in src
    assert "tkfont.Font" in src


def test_status_helpers_elide_host_and_url():
    from ui.main_window import _host_of, _mid
    long_host = "sgp02ngms1.example-node.net"
    short = _mid(long_host, 24)
    assert short.startswith("sgp02") and "…" in short and short.endswith("node.net")
    assert _mid("1.2.3.4", 24) == "1.2.3.4"
    assert _host_of("https://www.google.com/search?q=1") == "www.google.com"
    assert _host_of("127.0.0.1:8888") == "127.0.0.1"


def test_failed_auto_start_is_surfaced_not_silent():
    """自动启动不许静默失败；也不许在没有可用出口时先起监听假装「运行中」。"""
    src = _src("ui", "main_window.py")
    assert "本地代理没能启动" in src, "起不来必须写在进度行，不能静默"
    i = src.index("def _auto_start_proxy")
    block = src[i:i + 900]
    assert "_start_server_if_ready" in block, "先看出口再起监听"
    assert "本地代理 待启动 · 无可用出口" in block, "没有出口时如实写待启动"


def test_direct_mode_consequence_is_stated():
    """模式选「直连」时浏览器根本不走代理，必须在状态栏说清，否则用户以为在加速。"""
    assert "直连模式（浏览器不走代理）" in _src("ui", "main_window.py")


def test_auto_heal_starts_server_first():
    src = _src("ui", "main_window.py")
    i = src.index("def _auto_heal_async")
    block = src[i:i + 900]
    assert "self._start_server()" in block
