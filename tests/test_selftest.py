# -*- coding: utf-8 -*-
"""自检模块的纯函数部分（不启动内核、不联网）。"""
from core.selftest import _title, pick_node


def test_pick_node_prefers_alive_and_fast():
    nodes = [
        {"ip": "a", "alive": False, "latency_ms": 10},
        {"ip": "b", "alive": True, "latency_ms": 900},
        {"ip": "c", "alive": True, "latency_ms": 120},
    ]
    assert pick_node(nodes)["ip"] == "c"


def test_pick_node_falls_back_to_all_when_none_alive():
    nodes = [{"ip": "a", "alive": False, "latency_ms": 500},
             {"ip": "b", "alive": False, "latency_ms": 100}]
    assert pick_node(nodes)["ip"] == "b"


def test_pick_node_empty():
    assert pick_node([]) is None


def test_title_extraction():
    assert _title("<html><head><title>YouTube</title></head>") == "YouTube"
    assert _title("<html><body>no title</body></html>") == ""
