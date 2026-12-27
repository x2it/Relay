# -*- coding: utf-8 -*-
"""数据源真值校准：四态统计恒等、内置源不可删、失败必带原因、订阅类源必须走 auto 解析。

这一组断言对应的都是用户能在页面上直接核对的东西：
    「源 36 · 启用 36 · 正常 33 · 失败 2」——33 + 2 = 35，少的那一条去哪了？
    「自定义 35」——用户只加过 1 个，为什么 35 个都算自定义？
    「失败」——失败在哪，超时还是 404？
这些都必须由机器守住，不能靠人肉记。
"""
from __future__ import annotations

import json

import config
from core import fetcher, store


# ---------------------------------------------------------------- 四态统计
def test_source_stats_partition_is_exact():
    items = [
        {"url": "https://a", "enabled": True, "last_status": "OK", "last_count": 10},
        {"url": "https://b", "enabled": False, "last_status": "ERR", "last_error": "超时"},
        {"url": "https://c", "enabled": True, "last_status": "N"},
        # 没有 last_status 的老数据也算「未测」，不能凭空消失
        {"url": "https://d", "enabled": True},
    ]
    st = store.source_stats(items)
    assert st["total"] == 4
    assert st["ok"] + st["err"] + st["untested"] == st["total"]
    assert st["ok"] == 1 and st["err"] == 1 and st["untested"] == 2
    assert st["enabled"] == 3


def test_source_stats_on_default_sources_is_consistent():
    st = store.source_stats(config.DEFAULT_SOURCES)
    assert st["total"] == len(config.DEFAULT_SOURCES)
    assert st["ok"] + st["err"] + st["untested"] == st["total"]


# ---------------------------------------------------------------- 内置源不可删
def test_is_default_source_matches_seeded_urls():
    for s in config.DEFAULT_SOURCES[:3]:
        assert store.is_default_source(s["url"])
    assert not store.is_default_source("https://example.com/my-own.txt")


# ---------------------------------------------------------------- 订阅类源必须 auto
def test_subscription_like_sources_use_auto_parser():
    """Clash YAML / Base64 订阅只能用 auto（内部会按内容分流）。

    历史 bug：这类源被标成 plain，解析器只认 ip:port，内容永远解析成 0 条，
    界面上稳定显示「失败」，看起来像源死了。
    """
    for s in config.DEFAULT_SOURCES:
        url = s["url"].lower()
        looks_sub = (
            s["name"].startswith("sub/")
            or url.endswith((".yaml", ".yml"))
            or "sub.txt" in url
            or "v2ray" in url
        )
        if looks_sub:
            assert s.get("parser") == "auto", f"{s['name']} 必须用 auto：{s.get('parser')}"


def test_every_source_declares_protocol_and_parser():
    for s in config.DEFAULT_SOURCES:
        assert s.get("url", "").startswith(("http://", "https://")), s.get("name")
        assert s.get("name"), s.get("url")
        assert s.get("parser") in ("auto", "plain", "clash", "html_table"), s.get("name")
        assert isinstance(s.get("mirrors", []), list)


# ---------------------------------------------------------------- 失败必带原因
def test_write_status_records_and_clears_error():
    src = {"url": "https://x", "name": "x"}
    fetcher._write_status(src, "ERR", 0, "超时")
    assert src["last_status"] == "ERR"
    assert src["last_error"] == "超时"
    assert src["last_count"] == 0
    fetcher._write_status(src, "OK", 42)
    assert src["last_status"] == "OK"
    assert src["last_count"] == 42
    # 成功必须清掉旧原因，否则成功行会一直挂着一个失败理由
    assert src["last_error"] == ""


def test_err_text_never_leaks_exception_class_names():
    import socket
    errs = {
        "超时": socket.timeout("timed out"),
        "连不上": ConnectionResetError("reset by peer"),
    }
    for expect, exc in errs.items():
        text = fetcher._err_text(exc)
        assert text == expect, text
        assert "Error" not in text and "Exception" not in text


# ---------------------------------------------------------------- Web 控制台同口径
class _Router:
    def __init__(self):
        self.routes = {}

    def add(self, method, path, fn):
        self.routes[(method, path)] = fn


class _Ctx:
    def __init__(self):
        self.router = _Router()
        self.undo = []

    def require(self, name):
        assert name == "router"
        return self.router

    def effect(self, fn, undo=None):
        fn()
        self.undo.append(undo)


def _apply_sources_plugin(tmp_path, monkeypatch, items):
    from console.plugins import sources as plugin

    src_file = tmp_path / "sources.json"
    src_file.write_text(json.dumps(items), encoding="utf-8")
    monkeypatch.setattr(store, "SOURCES_FILE", str(src_file))
    ctx = _Ctx()
    plugin.apply(ctx, None)
    return ctx, plugin, src_file


def test_console_sources_payload_and_delete_guard(tmp_path, monkeypatch):
    builtin_url = config.DEFAULT_SOURCES[0]["url"]
    items = [
        dict(config.DEFAULT_SOURCES[0], enabled=True, last_status="OK", last_count=12),
        {"name": "我的源", "url": "https://example.com/list.txt", "parser": "auto",
         "protocol": "http", "enabled": True, "mirrors": [], "timeout": 20000,
         "last_status": "ERR", "last_count": 0, "last_error": "超时",
         "last_fetched_at": 0},
    ]
    ctx, _plugin, src_file = _apply_sources_plugin(tmp_path, monkeypatch, items)

    def body_of(resp):
        return json.loads(resp.body.decode("utf-8") or "{}")

    get_list = ctx.router.routes[("GET", "/api/sources")]
    data = body_of(get_list({"query": {}}))
    # load_sources 会把缺失的内置源按 url 合并回来，所以总数 = 写入的 2 条 + 其余内置源
    assert data["total"] >= 2
    assert data["ok"] + data["err"] + data["untested"] == data["total"]
    custom_row = [i for i in data["items"] if i["name"] == "我的源"][0]
    assert custom_row["last_error"] == "超时"
    assert custom_row["deletable"] is True
    builtin_row = [i for i in data["items"] if i["url"].startswith(builtin_url.split("//")[0])][0]
    assert builtin_row["deletable"] is False

    # 删内置源必须被拒，不能让它下次启动又被补回来
    delete = ctx.router.routes[("DELETE", "/api/sources")]
    res = delete({"query": {"index": "0"}, "body": b""})
    body = body_of(res)
    assert res.status == 409
    assert (body.get("error") or {}).get("code") == "builtin_source"
    assert len(json.loads(src_file.read_text(encoding="utf-8"))) == data["total"]

    # 自定义源可以删
    res = delete({"query": {"index": "1"}, "body": b""})
    body = body_of(res)
    assert res.status == 200
    assert body.get("ok") is True
    assert len(json.loads(src_file.read_text(encoding="utf-8"))) == data["total"] - 1


# ---------------------------------------------------------------- 安卓同口径（静态）
def test_android_source_screen_reports_untested_and_reasons():
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent / "android/app/src/main/java/com/freeproxy/app"
    screen = (root / "ui/screens/SourceManageScreen.kt").read_text(encoding="utf-8")
    vm = (root / "ui/SourceViewModel.kt").read_text(encoding="utf-8")
    disc = (root / "discover/ProxyDiscoverer.kt").read_text(encoding="utf-8")
    db = (root / "data/db/AppDatabase.kt").read_text(encoding="utf-8")
    dao = (root / "data/db/SourceDao.kt").read_text(encoding="utf-8")

    # 统计行必须含「未测」，否则正常 + 失败 加起来比总数少
    assert "未测 $untested" in screen
    # 行内必须有失败原因，不允许只有一个「失败」字
    assert "失败 · " in screen and "lastError" in screen
    # 内置源不给删除按钮（删了会回弹），自定义才给
    assert "item.deletable" in screen
    assert "内置源不可删除" in vm
    # 抓取解析必须走订阅解析器，Clash 源不能再被当明文解析成 0 条
    assert "SubscriptionParser.detect" in disc and "parseDetailed" in disc
    # 失败原因要落库，否则重开 App 就丢
    assert "lastError" in dao and "lastError" in db
    # 编辑保存不得把抓取状态清成未测
    assert "cur.copy(" in screen
