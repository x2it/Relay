# -*- coding: utf-8 -*-
"""pytest 公共夹具：把仓库根目录加入 sys.path，保证 `import config` / `import core.*` 可用。

测试全部为纯逻辑 / mock 网络，不依赖 Windows 专属模块（winreg / PowerShell）。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


import pytest


@pytest.fixture(autouse=True)
def _fresh_capability_registry():
    """每个用例一份干净的能力注册表。

    注册表是进程级单例：同一次 pytest 里第二个测试再建 console app 时，
    插件会因为「能力 xxx 已存在」挂不上去，接口全变 404——那是测试互相污染，
    不是产品的问题，所以在这里统一隔离。
    """
    from core import capabilities as caps

    caps.REGISTRY = caps.Registry()
    yield


@pytest.fixture(autouse=True)
def _isolated_data(tmp_path, monkeypatch):
    """把配置/统计落在临时目录。

    对外供应会写 settings.json 的 `sub_key` 和 subserve.json 的用量——
    不隔离的话，跑一次测试就把开发机的钥匙换了。
    """
    import core.store as store
    import core.subserve as subserve  # noqa: F401

    settings = str(tmp_path / "settings.json")
    monkeypatch.setattr(store, "SETTINGS_FILE", settings, raising=False)
    monkeypatch.setattr(subserve, "STATS_FILE", str(tmp_path / "subserve.json"), raising=False)
    monkeypatch.setattr(subserve, "DATA_DIR", str(tmp_path), raising=False)
    yield
