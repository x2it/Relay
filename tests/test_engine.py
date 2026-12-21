# -*- coding: utf-8 -*-
"""内核适配层：节点 dict → sing-box 配置的翻译正确性 + 失败要明确。"""
from __future__ import annotations

import pytest

from core import engine as eng


def test_outbound_type_mapping():
    ss = eng.outbound_for({"protocol": "ss", "ip": "1.1.1.1", "port": 8388,
                           "config": {"method": "aes-256-gcm", "password": "p"}})
    assert ss["type"] == "shadowsocks"        # sing-box 里不叫 ss
    assert ss["server"] == "1.1.1.1" and ss["server_port"] == 8388

    socks = eng.outbound_for({"protocol": "socks5", "ip": "2.2.2.2", "port": 1080,
                              "config": {}})
    assert socks["type"] == "socks" and socks["version"] == "5"

    https = eng.outbound_for({"protocol": "https", "ip": "3.3.3.3", "port": 8443,
                              "config": {}})
    assert https["type"] == "http" and https["tls"]["enabled"] is True


def test_vless_reality_and_grpc_translation():
    node = {"protocol": "vless", "ip": "4.4.4.4", "port": 443,
            "config": {"id": "uuid-1", "tls": True, "sni": "www.example.com",
                       "reality": True, "public_key": "PK", "short_id": "ab12",
                       "net": "grpc", "service_name": "svc", "flow": "xtls-rprx-vision"}}
    ob = eng.outbound_for(node)
    assert ob["type"] == "vless" and ob["flow"] == "xtls-rprx-vision"
    assert ob["tls"]["reality"] == {"enabled": True, "public_key": "PK", "short_id": "ab12"}
    assert ob["tls"]["server_name"] == "www.example.com"
    assert ob["transport"] == {"type": "grpc", "service_name": "svc"}


def test_ws_transport_carries_host_header():
    ob = eng.outbound_for({"protocol": "vmess", "ip": "5.5.5.5", "port": 80,
                           "config": {"id": "u", "net": "ws", "path": "/ray",
                                      "host": "cdn.example.com", "tls": False}})
    assert ob["transport"] == {"type": "ws", "path": "/ray",
                               "headers": {"Host": "cdn.example.com"}}
    assert "tls" not in ob


def test_unknown_protocol_is_rejected_loudly():
    with pytest.raises(ValueError):
        eng.outbound_for({"protocol": "wireguard", "ip": "6.6.6.6", "port": 1,
                          "config": {}})


def test_build_config_shape():
    cfg = eng.build_config({"protocol": "ss", "ip": "7.7.7.7", "port": 9000,
                            "config": {"method": "aes-128-gcm", "password": "x"}}, 19999)
    assert cfg["inbounds"][0]["listen_port"] == 19999
    assert cfg["inbounds"][0]["type"] == "socks"
    assert cfg["route"]["final"] == cfg["outbounds"][0]["tag"]
    assert {"direct", "block"} <= {o["type"] for o in cfg["outbounds"]}


@pytest.mark.skipif(not eng.find_binary("sing-box"), reason="未安装 sing-box")
def test_engine_reports_config_error_instead_of_pretending():
    e = eng.SingBoxEngine()
    st = e.start({"protocol": "vless", "ip": "8.8.8.8", "port": 443,
                  "config": {"id": "u", "tls": True, "reality": True,
                             "public_key": "not-a-key", "sni": "x"}})
    assert st.running is False
    assert "配置校验失败" in st.last_error
    e.stop()


@pytest.mark.skipif(not eng.find_binary("sing-box"), reason="未安装 sing-box")
def test_engine_version_is_real():
    e = eng.SingBoxEngine()
    assert e.version().startswith("sing-box version")
