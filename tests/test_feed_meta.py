# -*- coding: utf-8 -*-
"""订阅的账号信息：到期与流量重置是两件事，来源也可能不在同一个地方。

- 响应头 `subscription-userinfo` 只约定 upload / download / total / expire，没有「下次重置」；
- 机场把「套餐到期」「流量重置」写成正文注释，或做成伪装成节点的信息条目。

这里锁住三件事：能从头里读到到期、能从正文注释读到重置、三端用同一套说法。
"""
from __future__ import annotations

import os

from core import feeds

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ANDROID = os.path.join(ROOT, "android", "app", "src", "main", "java", "com", "freeproxy", "app")


def test_meta_expire_and_reset_from_comments():
    meta = feeds.parse_feed_meta("# 套餐到期：2027-06-16\n# 流量重置：每月1日 00:00\nss://x")
    assert meta["expire_at"] == "2027-06-16"
    assert meta["expire"] > 0
    assert meta["reset"].startswith("每月")


def test_meta_reset_from_pseudo_node():
    body = "- { name: '距离下次重置剩余：3 天', type: ss, server: e.example.com, port: 1, cipher: x, password: y }"
    meta = feeds.parse_feed_meta(body)
    assert meta["reset"] == "3 天后重置"


def test_meta_empty_when_absent():
    assert feeds.parse_feed_meta("ss://abc")["reset"] == ""
    assert feeds.parse_feed_meta("")["expire_at"] == ""


def test_format_reset_reads_as_a_sentence():
    assert feeds.format_reset("") == ""
    assert feeds.format_reset("每月1日 00:00") == "每月 1日 00:00 重置"


def test_public_feed_carries_reset_apart_from_usage():
    """Web / CLI / MCP 都读 public_feed：到期在 usage 里，重置单独一个字段，不混在一句里。"""
    feed = {
        "id": "f1", "url": "https://example.com/sub", "name": "demo",
        "userinfo": {"used": 1 << 30, "total": 2 << 30, "percent": 50.0,
                     "expire_at": "2027-06-16", "remaining_days": 170},
        "meta": {"reset": "每月1日 00:00"},
    }
    out = feeds.public_feed(feed)
    assert "到期" in out["usage"]
    assert out["reset"] == "每月 1日 00:00 重置"
    assert "重置" not in out["usage"]


def test_android_has_same_two_concepts():
    meta = open(os.path.join(ANDROID, "discover", "SubscriptionMeta.kt"), encoding="utf-8").read()
    for token in ("套餐到期", "流量重置", "expireAt", "resetText"):
        assert token in meta, f"SubscriptionMeta 缺少 {token}"
    ent = open(os.path.join(ANDROID, "data", "model", "SubscriptionEntity.kt"), encoding="utf-8").read()
    assert "val resetText: String = \"\"" in ent
    db = open(os.path.join(ANDROID, "data", "db", "AppDatabase.kt"), encoding="utf-8").read()
    assert "MIGRATION_8_9" in db and "ADD COLUMN resetText" in db
    screen = open(os.path.join(ANDROID, "ui", "screens", "SubscriptionsScreen.kt"), encoding="utf-8").read()
    assert "resetText" in screen


def test_narrow_screens_show_the_date_without_ellipsis():
    """用量与到期在安卓拆两行、在桌面拆两列：合成一句时被砍掉的正是日期。"""
    screen = open(os.path.join(ANDROID, "ui", "screens", "SubscriptionsScreen.kt"), encoding="utf-8").read()
    assert "SubscriptionEntity.usagePart(" in screen
    assert "SubscriptionEntity.expiryPart(" in screen
    for key in ("usageText,", "expiryText,"):
        block = screen.split(key, 1)[1][:260]
        assert "Ellipsis" not in block, f"{key} 那一行又被省略号砍了"
    desktop = open(os.path.join(ROOT, "ui", "dialogs.py"), encoding="utf-8").read()
    assert '("expire", "到期"' in desktop
    assert "userinfo_split" in desktop
