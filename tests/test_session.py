# -*- coding: utf-8 -*-
"""界面会话持久化：窗口/视图/筛选/选中必须"改了就记住"。

这组测试锁的是产品承诺，不是实现细节：

1. 导入或拖动窗口后**不需要再点保存**，重启原样回来；
2. 文件损坏、字段乱写不能让界面启动失败（fail-soft）；
3. 上次窗口落在已拔掉的副屏，不能把窗口开到看不见的地方。
"""
import io
import json
import os

import pytest

from core import session


@pytest.fixture
def sess(tmp_path, monkeypatch):
    path = tmp_path / "session.json"
    monkeypatch.setattr(session, "SESSION_FILE", str(path))
    monkeypatch.setattr(session, "DATA_DIR", str(tmp_path))
    return str(path)


def _write(path, payload):
    with open(path, "w", encoding="utf-8") as f:
        f.write(payload if isinstance(payload, str) else json.dumps(payload))


def test_missing_file_returns_defaults(sess):
    st = session.load()
    assert st["view"] == "home"
    assert st["geometry"] == ""
    assert st["filter"]["proto"] == "全部"


def test_update_writes_through_immediately(sess):
    """写一次就在盘上，不需要"保存"动作。"""
    session.update(view="conf")
    with open(sess, "r", encoding="utf-8") as f:
        assert json.load(f)["view"] == "conf"
    assert session.load()["view"] == "conf"


def test_partial_filter_update_keeps_other_fields(sess):
    session.update(filter={"kw": "日本"})
    session.update(filter={"status": "可用"})
    flt = session.load()["filter"]
    assert flt["kw"] == "日本" and flt["status"] == "可用"
    assert flt["max_lat"] == ""          # 没动过的字段保持默认


def test_corrupt_json_falls_back_to_defaults(sess):
    _write(sess, "{ this is not json")
    assert session.load()["view"] == "home"


def test_wrong_types_are_coerced_not_crashed(sess):
    _write(sess, {"view": 123, "zoomed": "yes", "filter": {"kw": 5, "proto": None},
                  "sort": {"key": 7}, "selected": ["x"]})
    st = session.load()
    assert st["view"] == "home"            # 未知视图不认
    assert st["zoomed"] is True            # 真值归一
    # 类型不对就回默认值：数字 5 不是合法搜索词，不能悄悄变成 "5" 把节点表筛空
    assert st["filter"]["kw"] == "" and st["filter"]["proto"] == "全部"
    assert st["sort"]["key"] == "" and st["selected"] == ""


def test_unknown_view_rejected(sess):
    session.update(view="does-not-exist")
    assert session.load()["view"] == "home"


def test_geometry_validation():
    assert session.is_geometry("1180x720+120+80")
    assert session.is_geometry("1180x720+-1920+80")     # 多显示器负坐标
    assert not session.is_geometry("big")
    assert not session.is_geometry("")
    assert not session.is_geometry("1180x720")


def test_safe_geometry_falls_back_when_display_gone():
    # 上次在 1920 宽的副屏，这次只剩一块 1920 的主屏
    assert session.safe_geometry("1180x720+-1920+80", 1920, 1080) == "1180x720"
    # 默认尺寸按屏幕封顶：1366x768 的笔记本不能开出一个比屏幕还高的窗口
    assert session.safe_geometry("", 1366, 768) == "1240x706"
    assert session.safe_geometry("", 1920, 1080) == session.DEFAULT_GEOMETRY
    # 位置正常就原样保留
    assert session.safe_geometry("1180x720+120+80", 1920, 1080) == "1180x720+120+80"
    # 越界尺寸不认
    assert session.safe_geometry("40000x300+0+0", 1920, 1080) == session.DEFAULT_GEOMETRY


def test_geometry_written_alongside_view(sess):
    session.update(geometry="1400x900+60+40", view="list", zoomed=False)
    st = session.load()
    assert st["geometry"] == "1400x900+60+40" and st["view"] == "list"


def test_remember_node_key_matches_state_key():
    from core import state
    p = {"ip": "1.1.1.1", "port": 8080, "protocol": "ss", "config": {"method": "aes-256-gcm"}}
    assert session.remember_node_key(p) == state.node_key(p)
    assert session.remember_node_key(None) == ""


def test_clear_removes_file(sess):
    session.update(view="list")
    session.clear()
    assert session.load()["view"] == "home"
    session.clear()                        # 再删一次也不报错


# ---------------------------------------------------------------- 界面接线守卫
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _ui_src():
    return io.open(os.path.join(ROOT, "ui", "main_window.py"), encoding="utf-8").read()


def test_desktop_flushes_session_on_exit_and_tray():
    """收进托盘、真正退出都必须先 flush：被强杀也不能丢"停在哪一页"。"""
    src = _ui_src()
    quit_block = src[src.index("def _shutdown_steps"):src.index("def restore_window")]
    assert "_flush_session()" in quit_block
    close_block = src[src.index("def on_close"):src.index("def _ensure_tray")]
    assert "_flush_session()" in close_block


def test_desktop_restores_session_before_first_refresh():
    """恢复顺序不能反：先复位筛选与视图，再刷表，否则首屏显示的是默认筛选。"""
    src = _ui_src()
    init = src[src.index("self._build_ui()"):src.index("self._update_status_bar()")]
    assert init.index("_restore_session()") < init.index("_refresh_table()")


def test_desktop_geometry_goes_through_safe_geometry():
    """窗口位置只能经 safe_geometry 落地，禁止再写死 1180x720 覆盖会话。"""
    src = _ui_src()
    assert 'root.geometry("1180x720")' not in src
    assert "session.safe_geometry" in src


def test_subscription_message_matches_registration():
    """只有真的登记了订阅源，才能说"订阅已登记"。"""
    src = _ui_src()
    block = src[src.index("def _subscription_done"):src.index("def _on_export")]
    assert "if feeds:" in block
    assert "无法登记为订阅源" in block


def test_web_console_remembers_filters():
    """Web 端同一契约：筛选改了要存，启动要回填，别只存不显。"""
    js = io.open(os.path.join(ROOT, "console", "web", "app.js"), encoding="utf-8").read()
    assert "function saveUI()" in js and "function loadUI()" in js
    assert "saveUI(); loadNodes(true)" in js          # 改筛选即写
    assert js.index("loadUI();\n  bind();") >= 0      # 先恢复再绑定
    assert "$('#searchInput').value = state.filters.q" in js


def test_onefile_spec_is_valid_python_and_ships_console():
    """单文件 spec 曾把 _engine 循环插进 Analysis() 参数里 → 语法错误，打包直接失败。
    这类"构建配置坏了但 CI 看不见"的问题必须变成断言。"""
    spec = io.open(os.path.join(ROOT, "Relay.spec"), encoding="utf-8").read()
    compile(spec, "Relay.spec", "exec")          # 语法必须过
    assert "_engine = []" in spec.split("a = Analysis(")[0]   # 循环必须在 Analysis 之前
    assert "('console/web', 'console/web')" in spec           # 不打进去 Web 控制台会 404
