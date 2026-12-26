# -*- coding: utf-8 -*-
"""界面会话状态：窗口在哪、停在哪一页、筛了什么，下次打开原样回来。

为什么要单独一个文件（`data/session.json`）
------------------------------------------
数据分三层，互不侵犯：

| 文件 | 内容 | 归属 |
|---|---|---|
| `data/proxies.json` | 节点池与测量结果 | 业务数据（store） |
| `data/settings.json` | 监听端口、分流模式、主题等**配置合同** | 配置（store） |
| `data/runtime.json` | 选路方式、隐私模式 | 运行态（state） |
| `data/session.json` | 窗口尺寸位置、当前视图、筛选与排序、选中行 | 界面会话（本模块） |

混进 settings 的代价：拖动窗口、改一次筛选都要重写"配置合同"，配置变更日志被
UI 细节淹没，导出/同步配置时还会把"上次窗口在副屏"这种本机状态带到别的机器。

写盘纪律（与 store/state 一致，不另立规矩）
------------------------------------------
1. **写入即生效**：任何一次改动立刻落盘，不攒批、不要求用户点"保存"。
2. **原子替换**：先写 `.tmp` 再 `os.replace`，断电不会留下半个 JSON。
3. **读坏不崩**：文件缺失、字段类型不对、JSON 损坏一律回退默认值（fail-soft），
   界面照常启动 —— 会话态是体验优化，绝不能成为启动失败的入口。
"""
from __future__ import annotations

import json
import os
import re
import threading
from typing import Any, Dict, Optional

from core import fileio
from config import DATA_DIR

SESSION_FILE = os.path.join(DATA_DIR, "session.json")
_lock = threading.RLock()

# 三视图固定为这三个，多一个都不认（防止旧版本写入的名字把界面切到空白页）
VIEWS = ("home", "list", "conf")

DEFAULTS: Dict[str, Any] = {
    "geometry": "",          # "1180x720+120+80"；空 = 用默认尺寸居中
    "zoomed": False,         # 最大化
    "view": "home",          # home / list / conf
    "filter": {              # 节点页筛选条件（与界面控件一一对应）
        "kw": "", "proto": "全部", "status": "全部",
        "max_lat": "", "min_spd": "",
    },
    "sort": {"key": "", "desc": False},
    "selected": "",          # 选中节点的 key（state.node_key 口径），用于回填高亮
    "columns": {},           # 节点表列宽 {列名: 像素}，用户拖过的宽度要记住
}

_GEOMETRY_RE = re.compile(r"^(\d{2,5})x(\d{2,5})([+-]-?\d{1,5})([+-]-?\d{1,5})$")


# ------------------------------------------------------------------ 读写
def load() -> Dict[str, Any]:
    """读取会话状态；任何异常都回退默认值，绝不抛出。"""
    data: Dict[str, Any] = {}
    try:
        with open(SESSION_FILE, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, dict):
            data = raw
    except (FileNotFoundError, json.JSONDecodeError, OSError, ValueError):
        data = {}
    return normalize(data)


def save(state: Dict[str, Any]) -> Dict[str, Any]:
    """原子写入；入参先归一化，保证落盘内容永远合法。"""
    clean = normalize(state)
    fileio.atomic_write_json(SESSION_FILE, clean)
    return clean


def update(**kw) -> Dict[str, Any]:
    """局部更新：读 → 合并 → 校验 → 落盘，返回合并后的完整状态。"""
    with _lock:
        st = load()
        for key, value in kw.items():
            if key in ("filter", "sort") and isinstance(value, dict):
                st[key].update(value)
            else:
                st[key] = value
        return save(st)


def clear() -> None:
    """删掉会话文件（「恢复默认布局」用）。缺失视为成功。"""
    try:
        os.remove(SESSION_FILE)
    except FileNotFoundError:
        pass


# ------------------------------------------------------------------ 校验
def normalize(data: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """把任意输入收敛成合法状态：字段缺失补默认，类型不对回默认，越界不认。"""
    data = data if isinstance(data, dict) else {}
    out: Dict[str, Any] = {
        "geometry": data.get("geometry") if isinstance(data.get("geometry"), str) else "",
        "zoomed": bool(data.get("zoomed", DEFAULTS["zoomed"])),
        "view": data.get("view") if data.get("view") in VIEWS else DEFAULTS["view"],
    }
    if not is_geometry(out["geometry"]):
        out["geometry"] = ""

    flt = data.get("filter") if isinstance(data.get("filter"), dict) else {}
    out["filter"] = {}
    for key, default in DEFAULTS["filter"].items():
        value = flt.get(key, default)
        out["filter"][key] = value if isinstance(value, str) else str(default)

    srt = data.get("sort") if isinstance(data.get("sort"), dict) else {}
    key = srt.get("key", "")
    out["sort"] = {"key": key if isinstance(key, str) else "",
                   "desc": bool(srt.get("desc", False))}

    sel = data.get("selected", "")
    out["selected"] = sel if isinstance(sel, str) else ""

    cols = data.get("columns") if isinstance(data.get("columns"), dict) else {}
    out["columns"] = {}
    for key, width in cols.items():
        if not isinstance(key, str) or not isinstance(width, (int, float)):
            continue
        if 30 <= int(width) <= 800:
            out["columns"][key] = int(width)
    return out


def is_geometry(text: str) -> bool:
    """`WxH+X+Y`（X/Y 可负，多显示器负坐标合法）。"""
    return bool(isinstance(text, str) and _GEOMETRY_RE.match(text.strip()))


def _num(token: str) -> int:
    """Tk 的坐标形如 `+120` / `+-1920`（负坐标是"符号 + 负号"），统一剥掉前导 `+`。"""
    token = token.strip()
    return int(token[1:]) if token.startswith("+") else int(token)


DEFAULT_GEOMETRY = "1240x820"


def _fit_default(screen_w: int, screen_h: int) -> str:
    """默认尺寸只保证「在常见屏幕上放得下」，不做死值。

    1240x820 在 1080p 上很从容，但 1366x768 的笔记本装不下——窗口一开
    下半截就跑出屏幕，配置页的「关于」永远看不到。所以按屏幕取 92% 并封顶。
    """
    dw, dh = (int(x) for x in DEFAULT_GEOMETRY.split("x"))
    if screen_w > 0:
        dw = min(dw, int(screen_w * 0.92))
    if screen_h > 0:
        dh = min(dh, int(screen_h * 0.92))
    return f"{dw}x{dh}"


def safe_geometry(text: str, screen_w: int = 0, screen_h: int = 0,
                  default: str = "") -> str:
    """把上次的窗口位置修正到"能看见"的范围。

    典型翻车场景：上次在副屏最大化，这次副屏拔了 → 窗口坐标 -1920，打开后
    什么都看不到。这里只要标题栏落在屏幕内就保留，否则回退默认尺寸居中。
    """
    default = default or _fit_default(screen_w, screen_h)
    text = (text or "").strip()
    if not is_geometry(text):
        return default
    m = _GEOMETRY_RE.match(text)
    w, h, x, y = (_num(m.group(1)), _num(m.group(2)),
                  _num(m.group(3)), _num(m.group(4)))
    if w < 480 or h < 320 or w > 20000 or h > 20000:
        return default
    if screen_w > 0 and screen_h > 0:
        # 至少 120×40 的标题栏可见，才认为这个位置可用
        if x > screen_w - 120 or y > screen_h - 40 or x + w < 120 or y + h < 40:
            # 只是位置跑出去了：尺寸是用户自己拉的，保留；坐标丢掉让窗口管理器居中。
            return f"{w}x{h}"
    return text


def remember_node_key(proxy: Optional[Dict[str, Any]]) -> str:
    """选中行用的稳定 key；与 core.state.node_key 同口径，节点不在池里也能对齐。"""
    if not isinstance(proxy, dict):
        return ""
    cfg = proxy.get("config") or {}
    return f"{proxy.get('ip')}:{proxy.get('port')}:{proxy.get('protocol')}:{cfg.get('method', '')}"
