# -*- coding: utf-8 -*-
"""长期演进：数据能升级、内核能替换、契约能共存。"""
from __future__ import annotations

import json

import pytest

from core import engine, migrations


@pytest.fixture()
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(migrations, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(migrations, "META_FILE", str(tmp_path / "meta.json"))
    return tmp_path


def test_migrates_old_shape_without_losing_fields(data_dir):
    (data_dir / "proxies.json").write_text(json.dumps([
        {"ip": "1.1.1.1", "port": 80, "protocol": "http", "note": "用户自己写的备注"},
    ]), encoding="utf-8")
    (data_dir / "feeds.json").write_text(json.dumps([
        {"id": "x", "url": "https://a/b", "name": "机场A"},
    ]), encoding="utf-8")
    rep = migrations.run(str(data_dir))
    assert rep["errors"] == []
    assert migrations.current_version() == migrations.SCHEMA

    nodes = json.loads((data_dir / "proxies.json").read_text(encoding="utf-8"))
    assert nodes[0]["tier"] == "free"
    assert nodes[0]["note"] == "用户自己写的备注"        # 不删用户字段
    assert nodes[0]["latency_ms"] == 0
    feeds = json.loads((data_dir / "feeds.json").read_text(encoding="utf-8"))
    assert feeds[0]["enabled"] is True
    # v3 起统一用 own 表示"自备订阅"，历史 paid 会在迁移中改写
    assert feeds[0]["tier"] == "own"
    assert rep["backups"], "升级前应留备份"


def test_migration_is_idempotent(data_dir):
    (data_dir / "proxies.json").write_text(json.dumps(
        [{"ip": "1.1.1.1", "port": 80, "protocol": "http"}]), encoding="utf-8")
    first = migrations.run(str(data_dir))
    assert first["changed"]
    second = migrations.run(str(data_dir))
    assert second["changed"] == {}                       # 再跑一次什么都不做
    assert second["errors"] == []


def test_refuses_downgrade(data_dir):
    (data_dir / "meta.json").write_text(json.dumps({"schema_version": 99}),
                                        encoding="utf-8")
    (data_dir / "proxies.json").write_text("[]", encoding="utf-8")
    rep = migrations.run(str(data_dir))
    assert rep["errors"] and "更高版本" in rep["errors"][0]
    assert json.loads((data_dir / "meta.json").read_text())["schema_version"] == 99


def test_broken_json_is_skipped_not_fatal(data_dir):
    (data_dir / "settings.json").write_text("{ not json", encoding="utf-8")
    rep = migrations.ensure(str(data_dir))
    assert any("settings.json" in e for e in rep["errors"])
    assert migrations.current_version() == migrations.SCHEMA


def test_ensure_never_raises(data_dir, monkeypatch):
    monkeypatch.setattr(migrations, "run", lambda *_a, **_k: 1 / 0)
    rep = migrations.ensure(str(data_dir))
    assert rep["errors"], "异常必须被吞掉，但要说清原因"


def test_backend_registry_is_replaceable():
    """换内核不改上层：注册一个适配器即可被选中。"""
    class Fake(engine.EngineAdapter):
        name = "fake"

        def supports(self, protocol):
            return protocol == "wireguard"

        def build_config(self, node, socks_port, log_level="warn"):
            return {"inbounds": [], "outbounds": [{"type": "wireguard"}]}

        def check_config(self, config):
            return True, ""

    engine.register_backend(Fake())
    try:
        assert engine.backend("fake").supports("wireguard")
        assert engine.backend("不存在的内核").name == "sing-box"   # 回退默认
        assert engine.register_backend.__doc__
    finally:
        engine.BACKENDS.pop("fake", None)


def test_singbox_adapter_matches_build_config():
    node = {"protocol": "ss", "ip": "1.2.3.4", "port": 8388,
            "config": {"method": "aes-256-gcm", "password": "p"}}
    adapter = engine.backend()
    cfg = adapter.build_config(node, 10809)
    assert cfg["outbounds"][0]["type"] == "shadowsocks"
    assert adapter.supports("vless") and not adapter.supports("wireguard")


def test_cli_parser_builds_with_aliases():
    """别名曾让 argparse 重复注册 --api，导致 relayctl 整个起不来。"""
    from relayctl.__main__ import build_parser
    p = build_parser()
    # 能构建、能解析带别名的子命令即通过
    ns = p.parse_args(["sub", "--target", "clash"])
    assert ns.func.__name__ == "cmd_sub"
    ns2 = p.parse_args(["settings", "reset", "--scope", "privacy"])
    assert ns2.scope == "privacy"


def test_defaults_profile_and_reset(tmp_path, monkeypatch):
    """默认配置：一处定义、可读、可复位。"""
    from core import state as runtime_state
    from core import defaults

    monkeypatch.setattr(runtime_state, "STATE_FILE", str(tmp_path / "runtime.json"))
    prof = defaults.profile()
    assert prof["current"]["privacy_mode"] == "encrypt-all"       # 默认加密
    assert prof["current"]["selection_mode"] == "auto"            # 默认自动选路
    assert prof["is_default"] is True

    defaults.apply(selection_mode="locked", node_id="n1")
    assert defaults.profile()["current"]["selection_mode"] == "locked"
    assert "selection_mode" in defaults.profile()["customized"]

    after = defaults.reset("all")
    assert after["is_default"] is True and after["current"]["selection_mode"] == "auto"
