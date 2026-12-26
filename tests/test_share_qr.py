# -*- coding: utf-8 -*-
"""分发二维码：三端说同一件事，且桌面真的有码可扫。

真实故障：Web 的移动端提示写着「也可以在电脑端「分发 → 二维码」里扫描」，
而桌面那个对话框里根本没有二维码——用户照着找，找不到。文案承诺了不存在的入口，
比没有入口更糟。
"""
from __future__ import annotations

import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
DIALOGS = (ROOT / "ui/dialogs.py").read_text(encoding="utf-8")
WINDOW = (ROOT / "ui/main_window.py").read_text(encoding="utf-8")
WEB = (ROOT / "console/web/index.html").read_text(encoding="utf-8")


def test_desktop_share_has_real_qr():
    src = DIALOGS[DIALOGS.index("class ShareDialog"):DIALOGS.index("class SubscriptionDialog")]
    assert "segno" in src, "分发对话框必须自己画码（用 segno），不能只在 Web 里有"
    assert "_render_qr" in src
    assert "扫" in src


def test_qr_says_why_when_it_cannot_draw():
    src = DIALOGS[DIALOGS.index("class ShareDialog"):DIALOGS.index("class SubscriptionDialog")]
    # 出不了码时必须给原因与替代路径，而不是留一块空白
    assert "画不出二维码" in src
    assert "127.0.0.1" in src


def test_one_word_for_distribution():
    """功能名全端只有「分发」；「对外供应」只能作解释句，不能当菜单/标题。"""
    assert 'self.title("分发")' in DIALOGS
    assert '("分发",' in WINDOW
    assert '("对外供应"' not in WINDOW
    assert "分发" in WEB
