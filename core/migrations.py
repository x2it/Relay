# -*- coding: utf-8 -*-
"""数据迁移：老版本产生的数据，新版本照样能读。

原则（决定这个项目能不能长期活下去的地方）：

1. **数据先于代码**。`data/` 下的文件都带 `schema_version`，读取时先看版本，
   低版本就地升级，高版本拒绝写入（避免旧进程破坏新结构）。
2. **每一步迁移都是幂等的**。跑两次和跑一次结果相同，失败可重跑。
3. **迁移只加不减**。缺字段补默认值，不删除用户已有字段，避免"升级即丢配置"。
4. **迁移失败不阻塞启动**。降级为"用默认值继续跑"，并把原因写进结果里，
   不让用户面对一个打不开的程序。

当前版本：`SCHEMA = 3`
- v1 → v2：节点补 `tier`（历史值 `free`/`paid`）、订阅源补 `enabled`/`tier`、
  运行态补 `selection`/`privacy_mode`/`ttls`。
- v2 → v3：`tier` 措辞归一 —— 旧值 `paid` 改写为 `own`（自备订阅），
  对外不再出现"付费"相关表述；只改值不改结构，幂等可重跑。
"""
from __future__ import annotations

import json
import os
import shutil
from typing import Any, Dict, List, Tuple

from config import DATA_DIR

SCHEMA = 3
META_FILE = os.path.join(DATA_DIR, "meta.json")


def _read_json(path: str) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return None


def _write_json(path: str, data: Any) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def current_version() -> int:
    meta = _read_json(META_FILE)
    if not isinstance(meta, dict):
        return 0
    try:
        return int(meta.get("schema_version") or 0)
    except (TypeError, ValueError):
        return 0


def _backup(path: str) -> str:
    """升级前留一份副本：迁移出问题时用户还能自己捞回数据。"""
    if not os.path.exists(path):
        return ""
    dst = path + f".v{current_version()}.bak"
    try:
        shutil.copy2(path, dst)
        return dst
    except OSError:
        return ""


def _migrate_proxies(data: Any) -> Tuple[Any, int]:
    if not isinstance(data, list):
        return data, 0
    changed = 0
    for p in data:
        if not isinstance(p, dict):
            continue
        if "tier" not in p:
            p["tier"] = "free"
            changed += 1
        if "config" not in p or not isinstance(p.get("config"), dict):
            p["config"] = {}
            changed += 1
        for key, default in (("latency_ms", 0), ("speed_kbps", 0.0),
                             ("alive", False), ("last_check", "")):
            if key not in p:
                p[key] = default
                changed += 1
        if str(p.get("tier", "")).lower() == "paid":
            p["tier"] = "own"
            changed += 1
    return data, changed


def _migrate_feeds(data: Any) -> Tuple[Any, int]:
    if not isinstance(data, list):
        return data, 0
    changed = 0
    for f in data:
        if not isinstance(f, dict):
            continue
        for key, default in (("enabled", True), ("tier", "own"),
                             ("count", 0), ("error", "")):
            if key not in f:
                f[key] = default
                changed += 1
        if str(f.get("tier", "")).lower() == "paid":
            f["tier"] = "own"
            changed += 1
    return data, changed


def _migrate_tiers(data: Any) -> Tuple[Any, int]:
    """v2 → v3：把历史 `paid` 归一为 `own`（节点与订阅源都算）。"""
    if not isinstance(data, list):
        return data, 0
    changed = 0
    for item in data:
        if isinstance(item, dict) and str(item.get("tier", "")).lower() == "paid":
            item["tier"] = "own"
            changed += 1
    return data, changed


def _migrate_runtime(data: Any) -> Tuple[Any, int]:
    if not isinstance(data, dict):
        data = {}
        changed = 1
    else:
        changed = 0
    if "selection" not in data or not isinstance(data.get("selection"), dict):
        data["selection"] = {"mode": "auto", "node_id": ""}
        changed += 1
    if "privacy_mode" not in data:
        data["privacy_mode"] = "encrypt-all"
        changed += 1
    if "ttls" not in data:
        data["ttls"] = {"alive": 600, "latency": 1800, "speed": 86400}
        changed += 1
    return data, changed


def _migrate_settings(data: Any) -> Tuple[Any, int]:
    if not isinstance(data, dict):
        return data, 0
    changed = 0
    for key, default in (("privacy_mode", "encrypt-all"),
                         ("selection_mode", "auto"),
                         ("max_latency_ms", 3000),
                         ("min_speed_kbps", 0)):
        if key not in data:
            data[key] = default
            changed += 1
    return data, changed


# 文件名 → 迁移函数；新增结构时在这里挂一条，不动原有逻辑
MIGRATIONS = {
    "proxies.json": _migrate_proxies,
    "feeds.json": _migrate_feeds,
    "runtime.json": _migrate_runtime,
    "settings.json": _migrate_settings,
}


def run(data_dir: str = DATA_DIR) -> Dict[str, Any]:
    """执行迁移。返回 {from, to, changed, backups, errors}，可直接打日志/接口。"""
    global DATA_DIR, META_FILE
    DATA_DIR = data_dir
    META_FILE = os.path.join(data_dir, "meta.json")
    start = current_version()
    report: Dict[str, Any] = {"from": start, "to": SCHEMA,
                              "changed": {}, "backups": [], "errors": []}
    if start > SCHEMA:
        report["errors"].append(
            f"数据由更高版本（v{start}）生成，本程序只支持到 v{SCHEMA}，已跳过写入")
        return report
    if start == SCHEMA:
        return report

    for name, fn in MIGRATIONS.items():
        path = os.path.join(data_dir, name)
        if not os.path.exists(path):
            continue
        data = _read_json(path)
        if data is None:
            report["errors"].append(f"{name} 不是合法 JSON，已跳过（原文件保留）")
            continue
        try:
            new, changed = fn(data)
        except Exception as exc:                     # 单个文件失败不影响其他文件
            report["errors"].append(f"{name} 迁移失败：{type(exc).__name__}: {exc}")
            continue
        if changed:
            bak = _backup(path)
            if bak:
                report["backups"].append(os.path.basename(bak))
            try:
                _write_json(path, new)
                report["changed"][name] = changed
            except OSError as exc:
                report["errors"].append(f"{name} 写入失败：{exc}")

    try:
        _write_json(META_FILE, {"schema_version": SCHEMA,
                                "migrated_from": start})
    except OSError as exc:
        report["errors"].append(f"写入版本标记失败：{exc}")
    return report


def ensure(data_dir: str = DATA_DIR) -> Dict[str, Any]:
    """启动时调用：只在需要时迁，出错也不抛。"""
    try:
        return run(data_dir)
    except Exception as exc:                          # 兜底：迁移不能挡住启动
        return {"from": current_version(), "to": SCHEMA, "changed": {},
                "backups": [], "errors": [f"迁移异常已忽略：{exc}"]}


def stats() -> Dict[str, Any]:
    return {"schema": SCHEMA, "current": current_version(),
            "files": sorted(MIGRATIONS)}


def files(data_dir: str = DATA_DIR) -> List[str]:
    return [n for n in MIGRATIONS if os.path.exists(os.path.join(data_dir, n))]
