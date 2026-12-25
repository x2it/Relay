# -*- coding: utf-8 -*-
"""relayctl 外部调用守卫：--api 自带的 query（如发布层 ?sharecode=）不得丢失。"""
from relayctl.mcp import Api


def test_api_preserves_base_query():
    api = Api("https://relay.example.com/?sharecode=ABC123")
    assert api._url("/api/state") == "https://relay.example.com/api/state?sharecode=ABC123"
    assert api._url("/api/nodes", {"alive": "1"}) == \
        "https://relay.example.com/api/nodes?sharecode=ABC123&alive=1"
    assert api._url("/api/sub/share") == \
        "https://relay.example.com/api/sub/share?sharecode=ABC123"


def test_api_plain_base_unchanged():
    api = Api("http://127.0.0.1:8888/")
    assert api._url("/api/state") == "http://127.0.0.1:8888/api/state"
    assert api._url("/api/nodes", {"limit": 5}) == "http://127.0.0.1:8888/api/nodes?limit=5"
