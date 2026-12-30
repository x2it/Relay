# -*- coding: utf-8 -*-
"""开机自启：只写当前用户的启动项，并且每条结论都来自读回。

为什么不是"写一次注册表就算完"
------------------------------
开机自启最容易被做成假功能：界面一个开关，写盘成功就显示"已开启"，
可目标路径其实指向一个已经不存在的位置（换了安装目录、换了解压盘符），
下次开机什么也不会发生；或者反过来，用户关了开关，注册表里还留着旧项。
两种都会让"开机自启"变成一句做不到的话。

所以这里的规矩：
- 写入后立刻**读回**注册表，读到的值必须等于期望值，`enable()` 才算成功；
- 状态是 `status()` 现场读的四种：未开启 / 已开启且指向当前程序 /
  已开启但指向别的位置 / 当前系统不支持，界面只许照抄，不许自己猜；
- 只碰 `HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run`，
  不写系统级 `HKLM`（那需要管理员权限，也不该由便携程序去动）；
- 关闭时删这个值，删完也读回确认；
- 非 Windows 上 `supported()` 为 False，调用方据此不显示这个开关，
  而不是在 Linux/macOS 上摆一个按了没反应的按钮。
"""
from __future__ import annotations

import os
import sys
from typing import Dict, Optional, Tuple

VALUE_NAME = "RelayDesktop"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"

STATE_OFF = "off"
STATE_ON = "on"
STATE_STALE = "stale"        # 有启动项，但指向的不是当前这份程序
STATE_UNSUPPORTED = "unsupported"


def supported() -> bool:
    """当前系统能不能写启动项。"""
    return sys.platform == "win32"


def launch_command() -> Tuple[str, str]:
    """返回 (启动命令行, 说明)。

    打包版（PyInstaller）直接用 exe，源码运行用同一个解释器跑 main.py；
    命令行整体加引号，路径里有空格也能被 Windows 正确解析。
    """
    exe = os.path.abspath(sys.executable or "")
    if getattr(sys, "frozen", False):
        return f'"{exe}"', "打包版：直接启动 Relay.exe"
    main_py = os.path.abspath(os.path.join(os.path.dirname(os.path.dirname(__file__)), "main.py"))
    return f'"{exe}" "{main_py}"', "源码运行：用当前 Python 解释器启动 main.py"


def _normalize(cmd: str) -> str:
    return (cmd or "").strip().strip('"').lower()


def parse(raw: Optional[str], expected: str, ok_supported: bool = True) -> Dict[str, object]:
    """把注册表里的值解释成状态；纯函数，便于在任意系统上测。

    `raw` 是读到的值（None 表示没有这个值），`expected` 是当前程序应有的命令行。
    """
    if not ok_supported:
        return {"state": STATE_UNSUPPORTED, "enabled": False, "raw": raw or "",
                "expected": expected, "reason": "只有 Windows 能写启动项"}
    if not raw:
        return {"state": STATE_OFF, "enabled": False, "raw": "", "expected": expected,
                "reason": "启动项里没有 Relay"}
    if _normalize(raw) == _normalize(expected):
        return {"state": STATE_ON, "enabled": True, "raw": raw, "expected": expected,
                "reason": "开机时用当前这份程序启动"}
    return {"state": STATE_STALE, "enabled": True, "raw": raw, "expected": expected,
            "reason": "启动项指向另一个位置，开机不会启动当前这份程序"}


def _open_key(write: bool):
    import winreg
    return winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                              winreg.KEY_READ | (winreg.KEY_WRITE if write else 0))


def _read_raw() -> Optional[str]:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ) as k:
            value, _kind = winreg.QueryValueEx(k, VALUE_NAME)
            return str(value)
    except FileNotFoundError:
        return None
    except OSError:
        return None


def status() -> Dict[str, object]:
    """现场读注册表，返回真实状态。读失败按未开启算（不编造已开启）。"""
    expected, _note = launch_command()
    if not supported():
        return parse(None, expected, ok_supported=False)
    try:
        raw = _read_raw()
    except Exception:
        raw = None
    return parse(raw, expected, ok_supported=True)


def enable() -> Tuple[bool, str]:
    """写启动项并读回校验；返回 (成功, 说明)。"""
    if not supported():
        return False, "只有 Windows 能写启动项"
    import winreg
    cmd, _note = launch_command()
    try:
        with _open_key(write=True) as k:
            winreg.SetValueEx(k, VALUE_NAME, 0, winreg.REG_SZ, cmd)
    except OSError as exc:
        return False, f"写启动项失败：{exc}"
    back = _read_raw()
    if _normalize(back or "") != _normalize(cmd):
        return False, "写入后读回不一致，启动项没有生效"
    return True, "已写入当前用户启动项，下次登录时启动"


def disable() -> Tuple[bool, str]:
    """删启动项并读回确认。"""
    if not supported():
        return False, "只有 Windows 能写启动项"
    import winreg
    try:
        with _open_key(write=True) as k:
            try:
                winreg.DeleteValue(k, VALUE_NAME)
            except FileNotFoundError:
                pass
    except OSError as exc:
        return False, f"删启动项失败：{exc}"
    if _read_raw():
        return False, "删除后读回仍存在，启动项没有清掉"
    return True, "已从启动项移除"


def repair() -> Tuple[bool, str]:
    """启动项指向旧位置时，改指到当前程序。"""
    return enable()
