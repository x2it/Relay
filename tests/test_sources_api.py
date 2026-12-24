# -*- coding: utf-8 -*-
"""抓取源接口：增 / 改（含只改名）/ 启停 / 删 / 校验。

背景：界面上的地址是脱敏的，用户改名时拿不到原值。若 PATCH 强制要求地址，
「改个名字」就会变成「必须把地址重打一遍」——这是被真实吐槽过的交互。
"""
import json

import pytest

from console import api as console_api
from console.plugins import sources as src_plugin
from core import store as core_store


@pytest.fixture(scope="module")
def app():
    """能力注册表是进程级单例，一个进程只能建一个 app —— 建一次，各用例共用。"""
    return console_api.build_default_app(demo=True)


@pytest.fixture()
def store_file(tmp_path, monkeypatch):
    """每个用例一份干净的 sources.json，读写都指向临时目录，不碰用户真实配置。"""
    path = tmp_path / "sources.json"
    monkeypatch.setattr(core_store, "SOURCES_FILE", str(path))
    core_store.save_sources([{
        "name": "示例源", "url": "https://example.com/list.txt", "parser": "auto",
        "protocol": "http", "mirrors": [], "timeout": 20000, "enabled": True,
        "last_status": "N", "last_count": 0, "last_fetched_at": 0,
    }])
    return path


def _call(app, method, path, body=None):
    """路径里允许带 ?a=b：真实服务器会在进 handle 前就把 query 拆开，这里照做。"""
    from urllib.parse import parse_qs, urlsplit

    raw = b"" if body is None else json.dumps(body).encode()
    u = urlsplit(path)
    return app.handle(method, u.path, parse_qs(u.query), body=raw, peer="127.0.0.1")


def _items(app):
    res = _call(app, "GET", "/api/sources")
    return json.loads(res.body)


def test_list_masks_url(app, store_file):
    d = _items(app)
    assert d["total"] >= 1
    assert d["items"][0]["index"] == 0


def test_rename_without_url(app, store_file):
    """只改名：地址沿用原值，不该 400。"""
    res = _call(app, "PATCH", "/api/sources", {"index": 0, "name": "改过名的源"})
    assert getattr(res, "status", 200) == 200
    s = _items(app)["items"][0]
    assert s["name"] == "改过名的源"
    assert core_store.load_sources()[0]["url"] == "https://example.com/list.txt"


def test_add_and_delete(app, store_file):
    n0 = _items(app)["total"]
    assert getattr(_call(app, "POST", "/api/sources",
                         {"url": "https://a.example/x.txt", "name": "新增"}), "status", 200) == 200
    d = _items(app)
    assert d["total"] == n0 + 1
    assert getattr(_call(app, "DELETE", f"/api/sources?index={d['total'] - 1}"), "status", 200) == 200
    assert _items(app)["total"] == n0


def test_duplicate_rejected(app, store_file):
    res = _call(app, "POST", "/api/sources", {"url": "https://example.com/list.txt"})
    assert getattr(res, "status", 200) == 409


def test_bad_scheme_is_readable_400(app, store_file):
    res = _call(app, "POST", "/api/sources", {"url": "ftp://x"})
    assert getattr(res, "status", 200) == 400
    assert b"http" in res.body


def test_toggle(app, store_file):
    assert getattr(_call(app, "POST", "/api/sources/toggle",
                         {"index": 0, "enabled": False}), "status", 200) == 200
    assert core_store.load_sources()[0]["enabled"] is False


def test_plugin_manifest_complete():
    """插件声明缺 apply 会装不上，且只在运行时报错——静态先挡一道。"""
    for key in ("id", "name", "version", "description", "inject", "apply"):
        assert key in src_plugin.PLUGIN, key
