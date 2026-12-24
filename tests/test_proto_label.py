# -*- coding: utf-8 -*-
"""协议展示名：任何协议都不该把 raw 小写标识直接甩到界面上。"""
from core.protocols import PROTOCOL_LABELS, proto_label


def test_known_protocols_use_registry_labels():
    for key, label in PROTOCOL_LABELS.items():
        assert proto_label(key) == label


def test_kernel_only_and_unknown_protocols_are_readable():
    assert proto_label("hysteria2") == "Hysteria2"
    assert proto_label("hy2") == "Hysteria2"
    assert proto_label("tuic") == "TUIC"
    assert proto_label("ssr") == "SSR"
    assert proto_label("wireguard") == "WireGuard"
    assert proto_label("somethingnew") == "Somethingnew"


def test_case_and_blank_are_normalised():
    assert proto_label("VLESS") == "VLESS"
    assert proto_label("  ss ") == "SS"
    assert proto_label("") == "—"
    assert proto_label(None) == "—"


def test_ui_protocol_order_covers_everything_and_puts_encrypted_first():
    from core.protocols import ALL_PROTOCOLS, ENCRYPTED_PROTOCOLS, UI_PROTOCOL_ORDER

    assert set(UI_PROTOCOL_ORDER) == set(ALL_PROTOCOLS)
    assert len(UI_PROTOCOL_ORDER) == len(set(UI_PROTOCOL_ORDER))
    # 加密协议排在前面：用户选路先看这些
    head = UI_PROTOCOL_ORDER[:len(ENCRYPTED_PROTOCOLS)]
    assert set(head) == set(ENCRYPTED_PROTOCOLS)
