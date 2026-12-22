# -*- coding: utf-8 -*-
"""theme_service 冒烟测试：切换主题后，整棵控件树（含 Toplevel 弹窗）都应是新色板。

在无显示环境下会跳过（CI 用）。
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _tk_available():
    # 无头环境（云主机 Xvfb / CI）上 tkinter 会直接 abort，不是抛异常，必须先挡掉。
    # 桌面机（Windows 打包验证机）默认跑；其他平台需显式 RELAY_TK_TEST=1。
    if os.name != "nt" and not os.environ.get("RELAY_TK_TEST"):
        return False
    try:
        import tkinter as tk
        r = tk.Tk()
        r.withdraw()
        r.destroy()
        return True
    except Exception:
        return False


@unittest.skipUnless(_tk_available(), "no display")
class ThemeServiceTest(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        from config import theme
        from ui import theme_service
        from ui.style import apply_style
        self.tk = tk
        self.theme = theme
        self.svc = theme_service
        self.root = tk.Tk()
        self.root.withdraw()
        self.svc.apply("dark", restyle=False)
        apply_style(self.root)

    def tearDown(self):
        try:
            self.root.destroy()
        except Exception:
            pass

    def test_frames_and_labels_follow_theme(self):
        from config import theme
        from ui.style import RoundedButton, StatusBar, Card
        frame = self.tk.Frame(self.root, bg=theme.COLOR_BG)
        label = self.tk.Label(self.root, text="x", bg=theme.COLOR_CARD, fg=theme.COLOR_TEXT)
        card = Card(self.root)
        bar = StatusBar(self.root)
        btn = RoundedButton(self.root, "启动本地代理")
        for w in (frame, label, card, bar, btn):
            w.pack()

        self.svc.apply("light", self.root)

        self.assertEqual(frame.cget("bg").lower(), theme.COLOR_BG.lower())
        self.assertEqual(label.cget("bg").lower(), theme.COLOR_CARD.lower())
        self.assertEqual(label.cget("fg").lower(), theme.COLOR_TEXT.lower())
        self.assertEqual(card.cget("bg").lower(), theme.COLOR_CARD.lower())
        self.assertEqual(bar.cget("bg").lower(), theme.COLOR_BAR.lower())
        self.assertEqual(btn.itemcget(btn._shape, "fill").lower(),
                         theme.COLOR_PRIMARY.lower())

    def test_toplevel_dialog_follows_theme(self):
        from config import theme
        dlg = self.tk.Toplevel(self.root)
        dlg.withdraw()
        body = self.tk.Frame(dlg, bg=theme.COLOR_BG)
        body.pack()

        self.svc.apply("light", self.root)

        self.assertEqual(dlg.cget("bg").lower(), theme.COLOR_BG.lower())
        self.assertEqual(body.cget("bg").lower(), theme.COLOR_BG.lower())

    def test_mode_roundtrip(self):
        from config import theme
        frame = self.tk.Frame(self.root, bg=theme.COLOR_BG)
        frame.pack()
        self.svc.apply("light", self.root)
        self.svc.apply("dark", self.root)
        self.assertEqual(self.svc.service.mode, "dark")
        self.assertEqual(frame.cget("bg").lower(), theme.COLOR_BG.lower())
        self.assertEqual(frame.cget("bg").lower(), "#0f1216")


if __name__ == "__main__":
    unittest.main(verbosity=2)
