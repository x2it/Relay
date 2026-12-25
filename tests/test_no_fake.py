# -*- coding: utf-8 -*-
"""「不许有假功能」的机器化防线。

用户反复撞上同一类问题：界面上的控件点了没反应、下拉里的选项后端根本不实现、
文案承诺的能力其实不存在。人眼复查三端（桌面 tkinter / 安卓 Compose / Web）
靠不住，于是把「能不能点得动、点了是否真生效」变成静态断言。

这些检查不依赖界面运行，CI 里就能跑；它们抓的是**声明与实现的漂移**，
不是像素。发现新的假交互时，往这里加一条即可。
"""
from __future__ import annotations

import re
from pathlib import Path

from core import sorting

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "console" / "web"
ANDROID_UI = ROOT / "android" / "app" / "src" / "main" / "java" / "com" / "freeproxy" / "app" / "ui"

# 界面上承诺「以后会有」的话术，一律不允许存在
FORBIDDEN_COPY = ("敬请期待", "即将上线", "暂未支持", "暂不支持", "功能开发中", "TODO", "FIXME")


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8")


def test_web_sort_options_are_really_implemented():
    """Web 排序下拉里出现的每个值，后端 sorting 必须认得。"""
    html = _read(WEB / "index.html")
    m = re.search(r'<select id="sortSelect".*?</select>', html, re.S)
    assert m, "找不到排序下拉"
    opts = re.findall(r'<option value="([^"]+)"', m.group(0))
    assert opts, "排序下拉没有任何选项"
    unknown = [o for o in opts if o not in sorting.SORT_KEYS]
    assert not unknown, f"下拉里有后端不实现的排序键：{unknown}"

    app_js = _read(WEB / "app.js")
    m2 = re.search(r"const UI_SORTS = \[(.*?)\]", app_js, re.S)
    assert m2, "app.js 里找不到 UI_SORTS"
    js_sorts = re.findall(r"'([^']+)'", m2.group(1))
    assert js_sorts == opts, f"JS 白名单 {js_sorts} 与 HTML 选项 {opts} 不一致，会出现「选了被静默改回」"


def test_console_api_accepts_every_sort_key():
    """relay.nodes 的 schema enum 必须覆盖 sorting 的全部键。"""
    src = _read(ROOT / "console" / "plugins" / "capabilities.py")
    assert "list(sorting.SORT_KEYS)" in src, "schema 的 sort enum 必须由 core.sorting 生成，不能手写"


def test_desktop_sortable_columns_all_handled():
    """表头声明可排序的列，排序分支里必须真的处理它。"""
    src = _read(ROOT / "ui" / "main_window.py")
    m = re.search(r"SORTABLE = \((.*?)\)", src, re.S)
    assert m
    cols = re.findall(r'"([^"]+)"', m.group(1))
    assert cols
    body = src[src.index("# 排序"):]
    body = body[: body.index("return out")]
    shared = re.search(r"shared = \{(.*?)\}", body, re.S)
    shared_keys = set(re.findall(r'"([^"]+)":', shared.group(1))) if shared else set()
    for c in cols:
        handled = f'sk == "{c}"' in body or c in shared_keys
        assert handled, f"表头列 {c} 可点，但排序分支里没有它 —— 点了不会重排"


def test_desktop_sort_respects_direction():
    """延迟/速度两列以前把方向写死，点表头只换箭头。防止回退。"""
    src = _read(ROOT / "ui" / "main_window.py")
    body = src[src.index("# 排序"):]
    body = body[: body.index("return out")]
    assert "sorting.sort_nodes" in body, "桌面排序应走 core.sorting，保证与 Web/CLI 同一套规则"
    assert 'sort_nodes([x[1] for x in out], shared[sk], reverse)' in body, "方向必须传进去"


def test_android_sort_keys_have_labels_and_comparators():
    vm = _read(ANDROID_UI / "ProxyListViewModel.kt")
    screen = _read(ANDROID_UI / "screens" / "ProxyListScreen.kt")
    m = re.search(r"enum class SortKey \{([^}]*)\}", vm)
    assert m
    keys = [k.strip() for k in m.group(1).split(",") if k.strip()]
    for k in keys:
        assert f"SortKey.{k} ->" in vm, f"{k} 没有 comparator 分支"
        assert f"SortKey.{k} to" in screen, f"{k} 没有中文标签，菜单里会露出枚举名"


def test_android_sort_pipeline_is_not_ignored():
    """排序键必须真的进到重排里，而不是只改了个状态。"""
    vm = _read(ANDROID_UI / "ProxyListViewModel.kt")
    assert "sortedWith(comparatorFor(sk))" in vm
    assert ".thenBy { it.display().lowercase() }" in vm, "同值必须有兜底次序，否则观感像没排序"


def test_no_dead_click_handlers():
    """空点击是假按钮的最常见形态。"""
    pats = {
        r"\.clickable\s*\{\s*\}": "clickable {} 空实现",
        r"onClick\s*=\s*\{\s*\}": "onClick = {} 空实现",
        r"command\s*=\s*lambda\s*:\s*None": "command=lambda: None",
        r"addEventListener\(\s*'click'\s*,\s*\(\s*\)\s*=>\s*\{\s*\}\s*\)": "空 click 监听",
    }
    targets = list(ANDROID_UI.rglob("*.kt")) + [WEB / "app.js", ROOT / "ui" / "main_window.py"]
    hits = []
    for f in targets:
        src = _read(f)
        for pat, why in pats.items():
            if re.search(pat, src):
                hits.append(f"{f.name}: {why}")
    assert not hits, "存在空点击：" + "; ".join(hits)


def test_no_promise_only_copy():
    """界面上不许出现「以后会有」的承诺文案。"""
    targets = list(ANDROID_UI.rglob("*.kt")) + [WEB / "index.html", WEB / "app.js",
                                                 ROOT / "ui" / "main_window.py"]
    hits = []
    for f in targets:
        src = _read(f)
        for word in FORBIDDEN_COPY:
            if word == "TODO" or word == "FIXME":
                continue  # 代码注释里的记号不面向用户，单独由 lint 管
            if word in src:
                hits.append(f"{f.name}: {word}")
    assert not hits, "存在空承诺文案：" + "; ".join(hits)


def test_sort_rules_are_shared_not_copied():
    """三端排序不能各写一份，否则必然漂移。"""
    assert sorting.SORT_KEYS["latency"][2] is False
    assert sorting.SORT_KEYS["speed"][2] is True
    nodes = [
        {"host": "a", "port": 1, "alive": True, "latency_ms": 300, "speed_kbps": 10},
        {"host": "b", "port": 2, "alive": True, "latency_ms": 100, "speed_kbps": 99},
        {"host": "c", "port": 3, "alive": False, "latency_ms": 50, "speed_kbps": 0},
        {"host": "d", "port": 4, "alive": True, "latency_ms": None, "speed_kbps": None},
    ]
    asc = [n["host"] for n in sorting.sort_nodes(nodes, "latency")]
    desc = [n["host"] for n in sorting.sort_nodes(nodes, "latency", True)]
    assert asc == ["b", "a", "d", "c"], asc        # 可用优先 + 缺数据垫底
    assert desc == ["a", "b", "d", "c"], desc      # 降序真的降序，但缺数据仍在后
    speed = [n["host"] for n in sorting.sort_nodes(nodes, "speed")]
    assert speed[0] == "b" and speed[-1] == "c", speed


def test_android_prefs_are_all_wired():
    """设置项必须有人读。

    `keepTopN` 曾经既存不读、也不在界面出现；`autoPickTopN` 被 `val n = 10`
    写死覆盖。这类「能调但不起作用」的配置是用户眼里最典型的假能力。
    """
    prefs_path = ROOT / "android" / "app" / "src" / "main" / "java" / "com" / "freeproxy" / "app" / "data" / "UserPreferences.kt"
    src = _read(prefs_path)
    names = re.findall(r"val (\w+): Flow<", src)
    assert names, "解析不到任何偏好项"
    others = []
    for f in (ROOT / "android" / "app" / "src" / "main" / "java").rglob("*.kt"):
        if f.name == "UserPreferences.kt":
            continue
        others.append(_read(f))
    blob = "\n".join(others)
    dead = [n for n in names if not re.search(r"\b" + n + r"\b", blob)]
    assert not dead, f"这些设置项只写不读（假配置）：{dead}"


def test_settings_help_points_at_real_buttons():
    """引导文案里引号括起来的按钮名，界面上必须真的存在。"""
    screen = _read(ANDROID_UI / "screens" / "SettingsScreen.kt")
    m = re.search(r"val helpLines = listOf\((.*?)\)\n", screen, re.S)
    assert m, "找不到使用引导文案"
    quoted = re.findall(r"「([^」]+)」", m.group(1))
    assert quoted
    all_ui = "\n".join(_read(f) for f in ANDROID_UI.rglob("*.kt"))
    missing = [q for q in quoted if q not in all_ui]
    assert not missing, f"引导里提到、界面上却不存在的入口：{missing}"
