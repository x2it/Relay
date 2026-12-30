# -*- coding: utf-8 -*-
"""键盘快捷键：一张表是全部真源。

为什么要有这张表：以前桌面端一个键都没绑，用户能做的动作只在按钮和右键菜单里，
窗口被别的程序挡住就得先切回窗口。现在常用动作有键可依，并且键值可改。

规则（都写在这里，接线方不许另起一套）：
  - 每个动作一个 `aid`，也是写进 `settings["keymap"]` 的键名；
  - 默认值只出现在 `DEFAULTS`，界面文案与帮助页都从它派生，不手打第二遍；
  - 单个字母/数字必须带修饰键（否则抢走正常输入），功能键 F1-F12 可单独用；
  - 同一组合只允许绑一个动作，冲突在这里判，不在接线处判。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple


@dataclass(frozen=True)
class Shortcut:
    aid: str           # 动作 id，写入设置用
    label: str         # 动作名，与界面/帮助同一串
    keys: str          # Tk 键序列，如 "<Control-f>"
    hint: str = ""     # 一句说明，写清这个键做什么


DEFAULTS: Tuple[Shortcut, ...] = (
    Shortcut("recheck_filtered", "重测当前列表", "<F5>", "只测当前筛选命中的节点，无视新鲜度"),
    Shortcut("refetch", "重新抓取并验证", "<Control-r>", "丢掉旧结果，重新抓公开源再验证"),
    Shortcut("find_search", "搜索节点", "<Control-f>", "切到节点页，光标进搜索框"),
    Shortcut("oneshot", "一键复用", "<Control-Return>", "抓取、选路、启动本地代理，再打开站点"),
    Shortcut("toggle_lock", "锁定或解锁选中节点", "<Control-l>", "出口固定在这座节点，或恢复自动选路"),
    Shortcut("view_home", "切到首页", "<Control-Key-1>", ""),
    Shortcut("view_list", "切到节点", "<Control-Key-2>", ""),
    Shortcut("view_conf", "切到配置", "<Control-Key-3>", ""),
    Shortcut("help_shortcuts", "快捷键一览", "<F1>", "打开这张表，可在里面改键"),
    # 真退出原本写死在 __init__ 的 root.bind("<Control-q>")，帮助页也写着 Ctrl+Q，
    # 但它不在表里：一览看不到、改键改不到。退出是最需要能改的一个键。
    Shortcut("quit", "完全退出", "<Control-q>", "还原系统代理、停内核，然后结束进程"),
)

MODIFIERS = ("Control", "Shift", "Alt")
MODIFIER_ALIASES = {"ctrl": "Control", "control": "Control", "shift": "Shift", "alt": "Alt"}

# 允许单独使用的键（不带修饰键也不会抢走输入）
_BARE_OK = re.compile(r"^F([1-9]|1[0-2])$")
_SEQ = re.compile(
    r"^<((?:(?:Control|Shift|Alt)-)+)?(Key-)?"
    r"(F(?:[1-9]|1[0-2])|[A-Za-z]|[0-9]|comma|period|slash|semicolon|space|Return|Escape"
    r"|Home|End|Prior|Next|Left|Right|Up|Down)>$"
)

# 显示用的键名
_DISPLAY = {
    "comma": ",", "period": ".", "slash": "/", "semicolon": ";", "space": "空格",
    "Return": "Enter", "Escape": "Esc", "Prior": "PageUp", "Next": "PageDown",
    "Left": "左方向键", "Right": "右方向键", "Up": "上方向键", "Down": "下方向键",
}

_DEFAULTS_BY_AID = {s.aid: s for s in DEFAULTS}


SETTINGS_KEY = "keymap"


def load(settings: Optional[dict] = None) -> Dict[str, str]:
    """读当前键位：设置里的覆盖 + 默认值。

    `settings["shortcuts"]` 是「快速开始」的站点清单（列表），不是键位表；
    键位只写 `settings["keymap"]`，两件事不共用同一个键，避免互相覆盖。
    """
    overrides = settings.get(SETTINGS_KEY) if isinstance(settings, dict) else None
    return resolve(overrides if isinstance(overrides, dict) else None)


def save(settings: dict, mapping: Dict[str, str]) -> Dict[str, str]:
    """把键位写回设置：只存与默认不同的项，避免设置文件被默认值灌满。"""
    clean_map = resolve(mapping)
    diff = {aid: seq for aid, seq in clean_map.items()
            if seq != _DEFAULTS_BY_AID[aid].keys}
    settings[SETTINGS_KEY] = diff
    return clean_map


def migrate_legacy(settings: Any) -> bool:
    """老版本把键位 dict 误写进 `settings["shortcuts"]`，把它挪到 `keymap`。

    返回是否改动。列表形态的 `shortcuts`（站点清单）原样不动。
    """
    if not isinstance(settings, dict):
        return False
    legacy = settings.get("shortcuts")
    if not isinstance(legacy, dict):
        return False
    if not isinstance(settings.get(SETTINGS_KEY), dict):
        settings[SETTINGS_KEY] = {k: v for k, v in legacy.items()
                                  if k in _DEFAULTS_BY_AID and validate(v)}
    del settings["shortcuts"]
    return True


def validate(seq: str) -> bool:
    """这个键序列能不能绑：格式合法、且不会抢走正常的文字输入。"""
    if not isinstance(seq, str):
        return False
    seq = seq.strip()
    m = _SEQ.match(seq)
    if not m:
        return False
    mods = m.group(1) or ""
    key = m.group(3)
    if not mods and not _BARE_OK.match(key):
        return False
    # 只允许一个修饰键组合内的重复项不出现两次
    names = [p for p in mods.split("-") if p]
    return len(names) == len(set(names))


def canon(seq: str) -> str:
    """规范化用于判重：修饰键固定顺序、键名统一小写。"""
    m = _SEQ.match((seq or "").strip())
    if not m:
        return (seq or "").strip().lower()
    mods = [p for p in (m.group(1) or "").split("-") if p]
    order = {name: i for i, name in enumerate(MODIFIERS)}
    mods.sort(key=lambda n: order.get(n, 99))
    key = m.group(3)
    if len(key) == 1:
        key = key.lower()
    return "<" + "-".join(mods + [key]) + ">"


def display(seq: str) -> str:
    """给人看的写法：F5 / Ctrl+Shift+R / Ctrl+Enter。"""
    m = _SEQ.match((seq or "").strip())
    if not m:
        return (seq or "").strip()
    mods = [p for p in (m.group(1) or "").split("-") if p]
    key = m.group(3)
    key = _DISPLAY.get(key, key.upper() if len(key) == 1 else key)
    return "+".join([{"Control": "Ctrl"}.get(p, p) for p in mods] + [key])


def resolve(overrides: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """默认值 + 用户覆盖，非法值丢弃（宁可回到默认，也不绑一个按不响的键）。"""
    out = {s.aid: s.keys for s in DEFAULTS}
    if not isinstance(overrides, dict):
        return out
    for aid, seq in overrides.items():
        if aid not in out or not validate(seq):
            continue
        out[aid] = seq.strip()
    return out


def conflicts(mapping: Dict[str, str]) -> List[Tuple[str, str]]:
    """返回冲突的 (aid, aid) 对；空列表表示没有冲突。"""
    seen: Dict[str, str] = {}
    bad: List[Tuple[str, str]] = []
    for aid, seq in mapping.items():
        if not validate(seq):
            continue
        c = canon(seq)
        if c in seen:
            bad.append((seen[c], aid))
        else:
            seen[c] = aid
    return bad


def with_override(mapping: Dict[str, str], aid: str, seq: str) -> Tuple[Optional[Dict[str, str]], str]:
    """给某个动作换键；返回 (新映射, 错误说明)。失败时映射为 None。"""
    if not validate(seq):
        return None, "这个组合不能绑：单个字母或数字需要配 Ctrl / Alt / Shift（功能键可单独用）"
    trial = dict(mapping)
    trial[aid] = seq.strip()
    bad = conflicts(trial)
    if bad:
        other = [b for b in bad if aid in b]
        if other:
            clash = other[0][0] if other[0][1] == aid else other[0][1]
            name = _DEFAULTS_BY_AID[clash].label if clash in _DEFAULTS_BY_AID else clash
            return None, f"{display(seq)} 已经绑给「{name}」，先改那一个"
    return trial, ""


def section_lines(mapping: Optional[Dict[str, str]] = None) -> List[str]:
    """帮助页用的一段纯文本：动作与当前键一一对应。"""
    m = mapping or resolve()
    return [f"· {display(m[s.aid])}  {s.label}" for s in DEFAULTS]


def label_of(aid: str) -> str:
    """动作名；未知 id 原样返回，界面不至于空着。"""
    sc = _DEFAULTS_BY_AID.get(aid)
    return sc.label if sc else aid


def labels() -> List[str]:
    return [s.label for s in DEFAULTS]


def tk_sequence_from_event(event) -> str:
    """把一次真实按键还原成 Tk 序列字符串（设置对话框录键用）。"""
    order = []
    state = int(getattr(event, "state", 0) or 0)
    if state & 0x0004:
        order.append("Control")
    if state & 0x0001:
        order.append("Shift")
    if state & 0x0008:
        order.append("Alt")
    key = str(getattr(event, "keysym", "") or "")
    if not key or key in MODIFIERS or key in ("Shift_L", "Shift_R", "Control_L", "Control_R",
                                             "Alt_L", "Alt_R", "Caps_Lock"):
        return ""
    if len(key) == 1:
        key = key.lower()
    seq = "<" + "-".join(order + [key]) + ">"
    return seq if validate(seq) else ""
