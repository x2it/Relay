# -*- coding: utf-8 -*-
"""系统托盘常驻：关闭窗口后仍可从托盘唤回或退出。

设计取舍：
- 托盘是"可选增强"：没有 pystray 或没有桌面会话时静默降级，绝不阻塞主流程；
- 菜单只有两项（打开主界面 / 停止并退出），不堆功能；
- 所有回调都切回 Tk 主线程执行，避免跨线程操作控件。
"""
import os
import sys
import time
from typing import Callable, Optional

try:
    import pystray
    from PIL import Image, ImageDraw
except Exception:  # pragma: no cover - 缺少依赖时降级
    pystray = None
    Image = None
    ImageDraw = None


def _asset_path(name: str) -> str:
    base = getattr(sys, "_MEIPASS", "") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, "assets", name)


def _fallback_image(size: int = 64):
    """没有 ico 时画一个品牌色圆角块，避免托盘出现空白图标。"""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([2, 2, size - 2, size - 2], radius=14, fill=(88, 101, 242, 255))
    d.ellipse([size * 0.3, size * 0.3, size * 0.7, size * 0.7], outline=(255, 255, 255, 255), width=4)
    return img


def _icon_image():
    for name in ("Relay.ico", "relay.png"):
        p = _asset_path(name)
        if os.path.exists(p):
            try:
                return Image.open(p).convert("RGBA")
            except Exception:
                continue
    return _fallback_image()


class Tray:
    """托盘图标；available 为 False 时调用方应保持普通关闭行为。"""

    def __init__(self, on_show: Callable[[], None], on_quit: Callable[[], None],
                 tooltip: str = "Relay · 节点加速"):
        self._on_show = on_show
        self._on_quit = on_quit
        self._tooltip = tooltip
        self._icon: Optional["pystray.Icon"] = None
        self.available = pystray is not None

    def start(self) -> bool:
        if not self.available or self._icon is not None:
            return False
        try:
            menu = pystray.Menu(
                pystray.MenuItem("打开主界面", lambda *_: self._on_show(), default=True),
                pystray.MenuItem("停止并退出", lambda *_: self._on_quit()),
            )
            self._icon = pystray.Icon("relay", _icon_image(), self._tooltip, menu)
            self._icon.run_detached()
            # run_detached 只是起了线程，图标要过一会儿才真的出现在通知区。
            # 在这里等它自证，比事后让用户点一次「关闭」才发现没有图标划算。
            # 3 秒的上限按冷机首帧估算：注册窗口类、建两个隐藏窗口、NIM_ADD 都在这一段。
            for _ in range(30):
                time.sleep(0.1)
                if self.is_up():
                    return True
        except Exception:
            self._icon = None
            self.available = False
            return False

    def is_up(self) -> bool:
        """托盘图标是否真的在系统里。`run_detached()` 立刻返回不代表图标出来了：

        Windows 上 backend 线程可能建窗口失败、或打包时漏了 pystray 的后端模块，
        这时图标根本不存在。先把窗口收起来再看有没有落点，用户就再也找不回来。
        """
        icon = self._icon
        if icon is None:
            return False
        return bool(getattr(icon, "visible", False))

    def notify(self, text: str) -> None:
        try:
            if self._icon is not None:
                self._icon.notify(text, "Relay")
        except Exception:
            pass

    def stop(self) -> None:
        try:
            if self._icon is not None:
                self._icon.stop()
        except Exception:
            pass
        finally:
            self._icon = None
