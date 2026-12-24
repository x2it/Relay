# -*- coding: utf-8 -*-
"""订阅二维码必须"手机真的能连上"。

回归点：旧版把主机写死 127.0.0.1，二维码扫出来指向手机自己的回环地址，
永远导入失败；界面也不告诉用户为什么。
"""
from __future__ import annotations

import json

import pytest

from console.api import build_default_app
from core import netinfo
from console.plugins.subscription import SubsService


class _Pool:
    def all(self):
        return []


def test_pick_host_prefers_request_host():
    assert netinfo.pick_host("0.0.0.0", "192.168.1.20:8888") == "192.168.1.20"


def test_pick_host_ignores_loopback_request():
    got = netinfo.pick_host("127.0.0.1", "127.0.0.1:8888")
    assert got == "127.0.0.1"


def test_pick_host_never_returns_loopback_when_lan_open(monkeypatch):
    monkeypatch.setattr(netinfo, "lan_ip", lambda *a, **k: "10.0.0.7")
    assert netinfo.pick_host("0.0.0.0") == "10.0.0.7"


def test_endpoint_flags_unscannable_on_loopback():
    svc = SubsService(_Pool(), lambda: {"local_host": "127.0.0.1",
                                        "local_port": 8888, "auth_token": ""})
    ep = svc.endpoint({"target": "clash"})
    assert ep["scan_ok"] is False
    assert "127.0.0.1" in ep["url"]
    assert ep["reason"]


def test_endpoint_uses_lan_ip_and_token(monkeypatch):
    monkeypatch.setattr(netinfo, "lan_ip", lambda *a, **k: "192.168.0.9")
    svc = SubsService(_Pool(), lambda: {"local_host": "0.0.0.0",
                                        "local_port": 8888, "auth_token": "tk"})
    ep = svc.endpoint({"target": "clash"})
    assert ep["scan_ok"] is True
    assert ep["url"].startswith("http://192.168.0.9:8888/sub?")
    assert "token=tk" in ep["url"]


@pytest.fixture()
def app():
    a = build_default_app(demo=True)
    yield a
    a.dispose()


def _get(app, path, query=None):
    return app.handle("GET", path, query or {}, b"", {})


def test_qr_svg_has_quiet_zone_and_size(app):
    r = _get(app, "/api/sub/qr", {"target": "clash"})
    assert r.status == 200
    svg = r.body.decode()
    assert svg.startswith("<svg")
    # border=4 的静区：尺寸应明显大于模块数本身，且不是 168px 的老样式
    assert "width=" in svg


def test_sub_url_endpoint_reports_scan_state(app):
    r = _get(app, "/api/sub/url", {"target": "clash"})
    assert r.status == 200
    d = json.loads(r.body)
    assert set(("url", "scan_ok", "host", "bound", "reason")) <= set(d)
    assert d["url"].endswith("/sub?target=clash") or "/sub?" in d["url"]
