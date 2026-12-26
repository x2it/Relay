# -*- coding: utf-8 -*-
"""用户可见文案与标签规范验收（纯静态检查，不触网）。

依据《Relay 3.3.11 · 视觉 / 文案 / 标签 系统性审计报告》：
单一事实源、禁止开发标记/伪图标、状态四态统一、协议名规范。
"""
import os
import re

import config

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(rel):
    with open(os.path.join(ROOT, *rel.split("/")), encoding="utf-8") as f:
        return f.read()


def _py_files(folder):
    out = []
    base = os.path.join(ROOT, folder)
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = [d for d in dirnames if d != "__pycache__"]
        for fn in filenames:
            if fn.endswith(".py"):
                out.append(os.path.join(dirpath, fn))
    return out


def test_protocol_labels_single_source():
    defs = 0
    for p in _py_files("."):
        if "/build/" in p:
            continue
        defs += len(re.findall(r"^PROTOCOL_LABELS\s*=\s*\{", _read_rel(p), re.M))
    assert defs == 1, f"PROTOCOL_LABELS 应在 config.py 唯一定义，实际 {defs} 处"
    assert config.PROTOCOL_LABELS == {
        "http": "HTTP", "https": "HTTPS", "socks4": "SOCKS4", "socks5": "SOCKS5",
        "ss": "SS", "vmess": "VMess", "vless": "VLESS", "trojan": "Trojan",
    }
    assert "auto" not in config.PROTOCOL_LABELS


def _read_rel(abs_path):
    with open(abs_path, encoding="utf-8") as f:
        return f.read()


def test_help_copy_has_no_stale_or_internal_marks():
    help_src = _read("ui/dialogs.py")
    assert "[global]" not in help_src
    assert "[direct]" not in help_src
    assert "v1.7.1" not in help_src
    assert "诊断第 1/5" not in help_src
    assert "Step 1" not in help_src


def test_no_dev_marks_in_ui():
    """验收口径与审计报告一致：UI 层无伪图标/开发标记，ViewModel 文案不泄异常类名。"""
    banned = ["[ed]", "[rm]", "[●]", "[○]", "[ALBUM]", "[ESC]", "测L1"]
    roots = ["ui", "console/web",
             "android/app/src/main/java/com/freeproxy/app/ui"]
    hits = []
    for folder in roots:
        base = os.path.join(ROOT, folder)
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [d for d in dirnames if d != "__pycache__"]
            for fn in filenames:
                if not fn.endswith((".py", ".js", ".kt", ".html")):
                    continue
                path = os.path.join(dirpath, fn)
                text = _read_rel(path)
                for token in banned:
                    if token in text:
                        hits.append((os.path.relpath(path, ROOT), token))
                if folder.endswith("/ui/screens") and "javaClass.simpleName" in text:
                    hits.append((os.path.relpath(path, ROOT), "javaClass.simpleName"))
                if fn == "app.js" and "state=" in text:
                    hits.append((os.path.relpath(path, ROOT), "state="))
    assert not hits, f"UI 层仍有开发标记/内部实现外露：{hits}"


def test_four_state_vocabulary_present():
    desktop = _read("ui/main_window.py") + _read("config.py")
    web_js = _read("console/web/app.js")
    web_html = _read("console/web/index.html")
    android = _read("android/app/src/main/java/com/freeproxy/app/ui/screens/ProxyListScreen.kt")
    for token in ("HTTPS", "仅 HTTP", "证书异常", "不可用", "未检测"):
        assert token in desktop, f"桌面缺状态词 {token}"
        assert token in web_js, f"Web 缺状态词 {token}"
    for token in ("可用 = 隧道内已读到目标站 TLS，且证书可信",):
        assert token in desktop
        assert token in web_html
        assert token in android
    assert config.STATUS_LABELS == {
        "https": "HTTPS", "http_only": "仅 HTTP", "dead": "不可用",
        "untested": "未检测", "unsafe": "证书异常",
    }
    assert config.STATUS_HINT == "可用 = 隧道内已读到目标站 TLS，且证书可信"


def test_android_strings_clean():
    s = _read("android/app/src/main/res/values/strings.xml")
    assert "发现代理" not in s
    assert "「代理」页" not in s
    assert "default_test_url" not in s
    assert "relay · 代理隧道" not in s
    assert "需要系统VPN授权" not in s
    assert '<string name="label_type">协议</string>' in s
