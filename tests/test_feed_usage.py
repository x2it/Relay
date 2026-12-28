# -*- coding: utf-8 -*-
"""订阅用量 / 到期：只在服务端真的报了数字时显示，缺哪项就不说哪项。

参考项目（Hiddify / Clash Verge）都会把 `subscription-userinfo` 显示成
「已用 / 总量 · 剩 N 天」。这里的规矩是：
- 有 total 才说「已用 / 总量」，total=0 按不限量说；
- 有 expire 才说到期，过期了如实说过期几天；
- 什么都没有就返回空串，界面不渲染这一行，不填 0 / 0 充数。
"""
from __future__ import annotations

import datetime
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import feeds  # noqa: E402


def _ts(days_from_now: int) -> int:
    when = datetime.datetime.now() + datetime.timedelta(days=days_from_now)
    return int(when.timestamp())


def test_parse_basic_header():
    u = feeds.parse_userinfo("upload=1000; download=2048; total=1073741824; expire=0")
    assert u["used"] == 3048
    assert u["total"] == 1073741824
    assert u["expire"] == 0
    assert u["remaining"] == 1073741824 - 3048


def test_parse_ignores_garbage_and_is_empty_when_absent():
    assert feeds.parse_userinfo("") == {}
    assert feeds.parse_userinfo("not a header") == {}
    u = feeds.parse_userinfo("upload=abc; download=10")
    assert u["used"] == 10


def test_zero_total_means_unlimited_not_zero_quota():
    line = feeds.userinfo_line(feeds.parse_userinfo("upload=0; download=1048576; total=0; expire=0"))
    assert "不限量" in line
    assert "0 B" not in line.split("不限量")[1]


def test_days_left_wording():
    assert "剩" in feeds.userinfo_line(feeds.parse_userinfo(f"total=100; expire={_ts(10)}"))
    assert "到期（今天）" in feeds.userinfo_line(feeds.parse_userinfo(f"total=100; expire={_ts(0)}"))
    # 到期要写清具体日期，只写「剩 N 天」无法续费与对账
    line10 = feeds.userinfo_line(feeds.parse_userinfo(f"total=100; expire={_ts(10)}"))
    assert re.search(r"\d{4}-\d{2}-\d{2} 到期（剩 10 天）", line10), line10
    assert "已过期" in feeds.userinfo_line(feeds.parse_userinfo(f"total=100; expire={_ts(-3)}"))


def test_empty_userinfo_renders_nothing():
    assert feeds.userinfo_line({}) == ""
    assert feeds.userinfo_line(None) == ""
    assert feeds.userinfo_lines({}) == []


def test_bytes_are_binary_units():
    assert feeds.fmt_bytes(1024) == "1.0 KiB"
    assert feeds.fmt_bytes(1024 ** 3) == "1.0 GiB"
    assert feeds.fmt_bytes(0) == "0 B"


def test_public_feed_carries_usage_text_and_masks_url():
    feed = {"id": "x", "url": "https://panel.example/sub?token=SECRET",
            "name": "机场", "count": 12,
            "userinfo": feeds.parse_userinfo("upload=1; download=2; total=100; expire=0")}
    out = feeds.public_feed(feed)
    assert out["usage"], "对外要带一句统一的用量文案"
    assert "SECRET" not in str(out), "地址里的 token 不能出现"


def test_surfaces_agree_on_usage_field():
    """四端都读同一个 `usage`：桌面列、Web 行、CLI 列表、Android 行。"""
    desktop = (ROOT / "ui" / "dialogs.py").read_text(encoding="utf-8")
    assert '("usage", "流量"' in desktop and '("expire", "到期"' in desktop
    web = (ROOT / "console" / "web" / "app.js").read_text(encoding="utf-8")
    assert "f.usage" in web
    cli = (ROOT / "relayctl" / "__main__.py").read_text(encoding="utf-8")
    assert "f['usage']" in cli
    android_entity = (ROOT / "android" / "app" / "src" / "main" / "java" / "com"
                      / "freeproxy" / "app" / "data" / "model"
                      / "SubscriptionEntity.kt").read_text(encoding="utf-8")
    assert "fun usageLine(" in android_entity
    android_usage = (ROOT / "android" / "app" / "src" / "main" / "java" / "com"
                     / "freeproxy" / "app" / "data" / "model" / "SubscriptionUsage.kt")
    assert android_usage.is_file(), "安卓要有自己的头解析（与桌面同规则）"
    screen = (ROOT / "android" / "app" / "src" / "main" / "java" / "com" / "freeproxy"
              / "app" / "ui" / "screens" / "SubscriptionsScreen.kt").read_text(encoding="utf-8")
    assert "usageText" in screen and "isNotBlank()" in screen, "没有数据时整行不渲染"


def test_android_migration_covers_new_columns():
    db = (ROOT / "android" / "app" / "src" / "main" / "java" / "com" / "freeproxy"
          / "app" / "data" / "db" / "AppDatabase.kt").read_text(encoding="utf-8")
    assert "version = 9," in db
    assert db.count("MIGRATION_6_7") >= 2, "既要定义也要挂到 addMigrations"
    assert db.count("MIGRATION_7_8") >= 2, "既要定义也要挂到 addMigrations"
    assert db.count("MIGRATION_8_9") >= 2, "既要定义也要挂到 addMigrations"
    for col in ("usedBytes", "totalBytes", "expireAt", "usageAt", "lastError", "resetText"):
        assert col in db, col
