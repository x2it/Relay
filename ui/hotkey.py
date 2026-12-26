# -*- coding: utf-8 -*-
"""全局快捷键：窗口收进任务栏（或托盘）后，仍能用键盘把它叫回来。

为什么必须有：关窗会把主窗口 withdraw 掉，此时窗口没有焦点，`root.bind` 上的
Ctrl+Q 永远收不到按键——界面上写的「按 Ctrl+Q 可彻底退出」在窗口收起后是
一句做不到的话。全局热键走 `RegisterHotKey` + 独立线程的消息循环，不依赖焦点。

只注册一个组合：`Ctrl+Alt+R` 唤回/收起。不去抢 `Ctrl+Q`（那是全系统通用的
输入习惯，抢过来等于替所有程序接管），也不注册多个记不住的组合。
注册失败（被别的程序占用 / 非 Windows）时 `start()` 返回 False，调用方就
不要在界面上提这个键——宁可不写，也不给一个按了没反应的说明。
"""
import sys
import threading

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
VK_R = 0x52

HOTKEY_ID = 0xB10
HOTKEY_LABEL = "Ctrl+Alt+R"


class GlobalHotkey:
    """注册一个全局热键；`on_fire` 在后台线程被调用，调用方自行切回 UI 线程。"""

    def __init__(self, on_fire, label: str = HOTKEY_LABEL):
        self._on_fire = on_fire
        self.label = label
        self._thread = None
        self._thread_id = 0
        self._ok = threading.Event()

    def start(self) -> bool:
        if sys.platform != "win32":
            return False
        self._thread = threading.Thread(target=self._run, name="relay-hotkey", daemon=True)
        self._thread.start()
        # 等待注册结果：注册不上（被占用）就不要对外宣称有热键
        self._ok.wait(1.0)
        return self._ok.is_set()

    def _run(self):
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._thread_id = kernel32.GetCurrentThreadId()
        mods = MOD_CONTROL | MOD_ALT | MOD_NOREPEAT
        if not user32.RegisterHotKey(None, HOTKEY_ID, mods, VK_R):
            return
        self._ok.set()
        msg = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY and msg.wParam == HOTKEY_ID:
                    try:
                        self._on_fire()
                    except Exception:
                        pass
        finally:
            user32.UnregisterHotKey(None, HOTKEY_ID)

    def stop(self):
        if sys.platform != "win32" or not self._thread_id:
            return
        try:
            import ctypes
            ctypes.WinDLL("user32").PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
        except Exception:
            pass
        self._thread_id = 0
