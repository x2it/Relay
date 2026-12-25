# -*- coding: utf-8 -*-
"""安全约束：凭据不回显、对外监听必须带口令、日志不带完整 URL。"""
from __future__ import annotations

import pytest

from core import redact


def test_mask_url_keeps_shape_hides_secret():
    url = "https://sub.example.com:1000/config?token=a1b2c3d4e5f60718293a4b5c6d7e8f90&flag=clash"
    out = redact.mask_url(url)
    assert "sub.example.com:1000" in out and "flag=clash" in out
    assert "a1b2c3d4e5f60718293a4b5c6d7e8f90" not in out
    assert out.endswith("87ad") or "*" in out


def test_mask_url_hides_token_in_path():
    out = redact.mask_url("https://sub.example.com/s/b96477aa00e9148f61890467b8b74343")
    assert "b96477aa00e9148f61890467b8b74343" not in out
    assert out.endswith("4343")


def test_redact_text_masks_credentials():
    line = "connect uuid=00000000-0000-4000-8000-000000000001 password=secret123 failed"
    out = redact.redact_text(line)
    assert "00000000-0000-4000-8000-000000000001" not in out
    assert "secret123" not in out


def test_redact_obj_recurses():
    data = {"url": "https://a/b?token=abcdefgh1234", "password": "secretpw",
            "nodes": [{"uuid": "1234567890abcdef"}]}
    out = redact.redact_obj(data)
    assert "abcdefgh1234" not in out["url"]
    assert out["password"].endswith("etpw")
    assert out["nodes"][0]["uuid"].endswith("cdef")


def test_console_requires_token_when_configured():
    from console.api import build_default_app
    app = build_default_app(demo=True)
    try:
        app.settings["token"] = "s3cret"
        unauthorized = app.handle("GET", "/api/v1/health", {}, b"", {})
        assert unauthorized.status == 401
        ok = app.handle("GET", "/api/v1/health", {"token": ["s3cret"]}, b"", {})
        assert ok.status == 200
        ok2 = app.handle("GET", "/api/v1/health", {}, b"",
                         {"authorization": "Bearer s3cret"})
        assert ok2.status == 200
    finally:
        app.dispose()          # 能力注册表是全局的，不 dispose 会污染后续用例


def test_serve_refuses_public_bind_without_token():
    from console.api import build_default_app
    from console import server as console_server
    app = build_default_app(demo=True)
    try:
        app.settings["token"] = ""
        with pytest.raises(SystemExit):
            console_server.serve(app, host="0.0.0.0", port=0)
    finally:
        app.dispose()
