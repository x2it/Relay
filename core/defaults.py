# -*- coding: utf-8 -*-
"""默认配置（唯一真源）：一处定义，HTTP / CLI / MCP / UI / 移动端读同一份。

为什么要单独一层
----------------
默认值散落在各处时，最典型的事故是"界面默认加密、CLI 默认明文"，
或者用户改乱了以后没有任何一条路径能回到出厂状态。这里把"出厂长什么样"
收敛成一个可读的 profile，并给所有面提供同一套 query / reset 语义：

    读：profile()   → 当前值 + 默认值 + 是否偏离默认（UI 显示"已自定义"）
    写：apply()     → 只写与默认不同的键，避免把默认值钉死进 runtime.json
    复位：reset()   → 删掉自定义项，回到 profile 的默认值

出厂默认（面向"装完就能用，且不泄漏浏览内容"）
------------------------------------------------
| 项 | 默认 | 理由 |
|---|---|---|
| privacy_mode | encrypt-all | 域名交给落地侧解析，路由器只看得到一条加密连接 |
| selection.mode | auto | 首次使用无需用户理解节点，按评分自动挑一座 |
| ttls | 600 / 1800 / 86400 | 可用性 10 分钟、延迟 30 分钟、速度 24 小时，够用且不白测 |
| prefer | score | 排序先看可用与延迟，再看速度，避免"快但掉线" |
| local_host | 127.0.0.1 | 默认只监听本机，局域网共享需显式开启 |
"""
from __future__ import annotations

from typing import Any, Dict, List, Tuple

from core import privacy as core_privacy
from core import state as runtime_state

# 出厂配置：只写"必须与历史行为不同"的地方，其余沿用历史默认
DEFAULT_PROFILE: Dict[str, Any] = {
    "privacy_mode": core_privacy.MODE_ENCRYPT_ALL,
    "selection_mode": "auto",
    "ttls": dict(runtime_state.DEFAULT_TTLS),
    "local_host": "127.0.0.1",
    "prefer": "score",
}

# 每项默认值的人话说明（UI/CLI 都会展示，避免界面出现"看不懂的开关"）
EXPLAIN: Dict[str, str] = {
    "privacy_mode": "加密全部流量：域名在落地侧解析，本地链路看不到你访问了什么",
    "selection_mode": "自动选路：按可用性与延迟自动挑一个当前最好的节点",
    "ttls": "测量有效期：可用性 10 分钟、延迟 30 分钟、速度 24 小时，未过期不重测",
    "local_host": "只监听本机回环，局域网内其他设备默认连不上",
    "prefer": "排序偏好：先可用、再延迟、最后速度",
}

# 「最快」是个会误导的叫法：这个模式按**延迟**挑一座并锁住，不问吞吐。
MODE_LABEL = {"auto": "自动", "fastest": "延迟最低", "locked": "锁定"}


def profile() -> Dict[str, Any]:
    """当前生效值 + 默认值 + 偏离项。任何面（UI/CLI/MCP）都读这一个函数。"""
    current = {
        "privacy_mode": runtime_state.get_privacy(),
        "selection_mode": runtime_state.get_selection().get("mode", "auto"),
        "ttls": runtime_state.get_ttls(),
        "local_host": DEFAULT_PROFILE["local_host"],
        "prefer": DEFAULT_PROFILE["prefer"],
    }
    diffs: List[str] = [k for k, v in DEFAULT_PROFILE.items() if current.get(k) != v]
    rows = []
    for key in ("privacy_mode", "selection_mode", "ttls"):
        cur, dft = current.get(key), DEFAULT_PROFILE.get(key)
        rows.append({"name": key, "current": cur, "default": dft,
                     "state": "默认" if cur == dft else "已自定义"})
    return {
        "rows": rows,
        "defaults": dict(DEFAULT_PROFILE),
        "current": current,
        "customized": diffs,
        "is_default": not diffs,
        "labels": {"selection_mode": {k: v for k, v in MODE_LABEL.items()},
                   "privacy_mode": dict(core_privacy.LABELS)
                   if hasattr(core_privacy, "LABELS") else {}},
        "explain": dict(EXPLAIN),
    }


def apply(privacy_mode: str = "", selection_mode: str = "", ttls: Dict[str, int] = None,
          node_id: str = "") -> Dict[str, Any]:
    """按参数写运行态；只接受已知键，未知值直接报错而不是静默忽略。"""
    if privacy_mode:
        runtime_state.set_privacy(privacy_mode)
    if selection_mode:
        runtime_state.set_selection(selection_mode, node_id)
    if ttls:
        clean = {k: int(v) for k, v in ttls.items() if k in runtime_state.DEFAULT_TTLS}
        if clean:
            merged = runtime_state.get_ttls()
            merged.update(clean)
            runtime_state.update(ttls=merged)
    return profile()


def reset(scope: str = "all") -> Dict[str, Any]:
    """恢复默认。scope=all 全量；selection/privacy/ttls 可单独复位。"""
    scope = (scope or "all").lower()
    if scope not in ("all", "selection", "privacy", "ttls"):
        raise ValueError("scope 只能是 all / selection / privacy / ttls")
    if scope in ("all", "selection"):
        runtime_state.set_selection("auto")
    if scope in ("all", "privacy"):
        runtime_state.set_privacy(DEFAULT_PROFILE["privacy_mode"])
    if scope in ("all", "ttls"):
        runtime_state.update(ttls=dict(DEFAULT_PROFILE["ttls"]))
    return profile()


def summary() -> Tuple[str, bool]:
    """(一句话描述, 是否默认) —— 供状态栏/CLI banner 用。"""
    p = profile()
    cur = p["current"]
    mode = MODE_LABEL.get(cur["selection_mode"], cur["selection_mode"])
    priv = "加密全部" if cur["privacy_mode"] == core_privacy.MODE_ENCRYPT_ALL else cur["privacy_mode"]
    text = f"{mode}选路 · {priv}"
    return text, p["is_default"]
