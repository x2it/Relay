# -*- coding: utf-8 -*-
"""开了「手机访问」之后，本机不该被自己的口令挡在门外。

真实故障：为局域网监听设定 auth_token 后，所有 /api 一律要口令，连
127.0.0.1:8888/ui 都弹「请输入访问口令（设置里的 auth_token）」——而口令
只存在配置文件里，界面上无处可看，本机用户直接卡死。
"""
from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture()
def app():
    from console.api import build_default_app
    a = build_default_app(demo=True)
    a.settings["token"] = "s3cret"
    yield a
    a.dispose()


def test_loopback_needs_no_token(app):
    assert app.handle("GET", "/api/v1/health", {}, b"", {}, peer="127.0.0.1").status == 200
    assert app.handle("GET", "/api/v1/health", {}, b"", {}, peer="::1").status == 200


def test_other_machine_still_needs_token(app):
    assert app.handle("GET", "/api/v1/health", {}, b"", {}, peer="192.168.1.23").status == 401
    assert app.handle("GET", "/api/v1/health", {"token": ["s3cret"]}, b"", {},
                      peer="192.168.1.23").status == 200


def test_lan_share_returns_openable_link_with_token():
    src = (Path(__file__).resolve().parents[1] / "console/plugins/settings.py").read_text(encoding="utf-8")
    assert '"ui_url"' in src and "?token=" in src, "开启手机访问要把口令带进链接，否则手机进来还是猜口令"


def test_web_ui_adopts_token_from_url():
    js = (Path(__file__).resolve().parents[1] / "console/web/app.js").read_text(encoding="utf-8")
    assert "function adoptTokenFromUrl" in js
    assert js.index("adoptTokenFromUrl();") < js.index("loadUI();"), "必须先接管口令再发第一个请求"


def test_root_serves_console_and_foreign_host_is_not_hijacked():
    """127.0.0.1:8888/ 就该是控制台；经代理去 example.com 的请求不能被截。"""
    from core.local_proxy import _console_path_of

    class Srv:
        host = "127.0.0.1"
        port = 8888

    s = Srv()
    assert _console_path_of("/", s) == "/"
    assert _console_path_of("/ui", s) == "/ui"
    assert _console_path_of("/style.css", s) == "/style.css"
    assert _console_path_of("http://127.0.0.1:8888/", s) == "/"
    assert _console_path_of("http://example.com/", s) is None
    assert _console_path_of("http://example.com/api/x", s) is None
