# -*- coding: utf-8 -*-
"""全局快捷键：窗口收进通知区后，仍能用键盘把它叫回来。

为什么不是窗口内的 bind
-----------------------
窗口内的键要焦点，窗口一收起就什么都没了。全局键走 `RegisterHotKey` +
独立线程的消息循环，与焦点无关，任何程序在前台都能收到。

规矩
----
- 只注册**一个**组合：唤回/收起。不去抢 `Ctrl+Q` 这类全系统通用的输入习惯；
- 组合来自设置（`settings["hotkey"]`），可在配置里改，改完立刻重注册；
- 注册失败（被别的程序占用 / 非 Windows / 组合写法不认识）时 `start()`
  返回 False，并把真实原因记在 `error` 上，调用方据此**不在界面上提这个键**：
  宁可不写，也不给一个按了没反应的说明；
- 失败不会让程序崩：没有全局键时，托盘图标与任务栏照旧能唤回。
"""
from __future__ import annotations

import sys
import threading
from typing import Tuple

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012

HOTKEY_ID = 0xB10
DEFAULT_SPEC = "Ctrl+Alt+R"

_MOD_BY_NAME = {
    "ctrl": MOD_CONTROL, "control": MOD_CONTROL,
    "alt": MOD_ALT, "shift": MOD_SHIFT,
}

# 只收这些键：字母、数字、F1-F12。够用，且全部有稳定的虚拟键码
_VK_LETTERS = {chr(ord("A") + i): 0x41 + i for i in range(26)}
_VK_DIGITS = {str(d): 0x30 + d for d in range(10)}
_VK_FKEYS = {f"F{i}": 0x6F + i for i in range(1, 13)}


def _vk(key: str):
    up = key.upper()
    return _VK_LETTERS.get(up) or _VK_DIGITS.get(up) or _VK_FKEYS.get(up)


def parse_spec(spec: str) -> Tuple[int, int]:
    """把 "Ctrl+Alt+R" 解析成 (修饰键位, 虚拟键码)；不认识就抛 ValueError。

    规则与窗口内快捷键一致：必须有 Ctrl/Alt/Shift 之一，单键（含 F1-F12）不收。
    """
    text = (spec or "").strip()
    if not text:
        raise ValueError("没有设置全局快捷键")
    parts = [p.strip() for p in text.replace("-", "+").split("+") if p.strip()]
    if len(parts) < 2:
        raise ValueError(f"{text} 需要配 Ctrl / Alt / Shift 之一")
    mods = 0
    keys = []
    for part in parts:
        low = part.lower()
        if low in _MOD_BY_NAME:
            mods |= _MOD_BY_NAME[low]
        elif _vk(part):
            keys.append(part)
        else:
            raise ValueError(f"{part} 不是可用的键：只收 A-Z、0-9 与 F1-F12")
    if not keys:
        raise ValueError(f"{text} 里没有主键：请写 Ctrl+Alt+R 这样的组合")
    if len(keys) > 1:
        # 系统级热键一次只能绑一个主键，多写的部分必然不生效，直接拒掉
        raise ValueError(f"{text} 里有多个主键：全局快捷键只收一个键")
    key = keys[0]
    if not mods:
        raise ValueError(f"{text} 需要配 Ctrl / Alt / Shift 之一")
    return mods, _vk(key)


def spec_label(spec: str) -> str:
    """规范化成界面上的写法；解析不了就返回原样。"""
    try:
        mods, vk = parse_spec(spec)
    except ValueError:
        return (spec or "").strip()
    names = []
    if mods & MOD_CONTROL:
        names.append("Ctrl")
    if mods & MOD_ALT:
        names.append("Alt")
    if mods & MOD_SHIFT:
        names.append("Shift")
    key = next((k for k, v in {**_VK_LETTERS, **_VK_DIGITS, **_VK_FKEYS}.items() if v == vk), "?")
    return "+".join(names + [key])


def tk_sequence(spec: str) -> str:
    """全局键写法换成窗口内键位表用的 Tk 序列，供两处判重。

    全局键是系统级抢占：一旦设成窗口内某个动作的组合，那个动作就再也收不到键。
    两处用同一个写法比较冲突，比各写一套可靠。
    """
    mods, vk = parse_spec(spec)
    names = []
    if mods & MOD_CONTROL:
        names.append("Control")
    if mods & MOD_ALT:
        names.append("Alt")
    if mods & MOD_SHIFT:
        names.append("Shift")
    key = next((k for k, v in {**_VK_LETTERS, **_VK_DIGITS, **_VK_FKEYS}.items() if v == vk), "")
    if not key:
        raise ValueError(f"{spec} 里没有可用的主键")
    return "<" + "-".join(names + [key.lower() if len(key) == 1 else key]) + ">"


class GlobalHotkey:
    """注册一个全局热键；`on_fire` 在后台线程被调用，调用方自行切回 UI 线程。"""

    def __init__(self, on_fire, spec: str = DEFAULT_SPEC):
        self._on_fire = on_fire
        self.spec = spec
        self.label = spec_label(spec)
        self.error = ""
        self._thread = None
        self._thread_id = 0
        self._ok = threading.Event()

    def start(self) -> bool:
        if sys.platform != "win32":
            self.error = "只有 Windows 支持全局快捷键"
            return False
        try:
            parse_spec(self.spec)
        except ValueError as exc:
            self.error = str(exc)
            return False
        self.error = ""
        self._ok.clear()
        self._thread = threading.Thread(target=self._run, name="relay-hotkey", daemon=True)
        self._thread.start()
        # 等待注册结果：注册不上（被占用）就不要对外宣称有热键
        self._ok.wait(1.0)
        if not self._ok.is_set():
            if not self.error:
                self.error = f"{self.label} 已被其它程序占用"
            return False
        return True

    def _run(self):
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._thread_id = kernel32.GetCurrentThreadId()
        try:
            mods, vk = parse_spec(self.spec)
        except ValueError as exc:
            self.error = str(exc)
            return
        if not user32.RegisterHotKey(None, HOTKEY_ID, mods | MOD_NOREPEAT, vk):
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

    def rebind(self, spec: str) -> bool:
        """换一个组合：先撤旧的，再注册新的；失败时 `error` 里是真实原因。"""
        self.stop()
        self.spec = spec
        self.label = spec_label(spec)
        return self.start()

    def stop(self):
        if sys.platform != "win32" or not self._thread_id:
            return
        try:
            import ctypes
            ctypes.WinDLL("user32").PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
        except Exception:
            pass
        self._thread_id = 0
