# -*- coding: utf-8 -*-
"""四端「参数 / 按钮 / 接口」的交叉校验。

这个文件回答的不是「功能对不对」，而是三类更难自动发现、只能靠人去点才会撞见的错：

1. **假设置**：界面上能改、库里也存了，但没有任何代码读它。
   桌面 `core.store.load_settings()` 的每个键、安卓 `UserPreferences` 的每个键，
   都必须至少有一个消费方（读它、用它），否则就是在骗用户。
2. **假按钮**：`app.js` 里 `$('#x')` 绑了动作，但页面上根本没有 `#x`
   （或在别处悄悄生成），点了没反应。
3. **假接口**：前端按某个 method 调某条路径，服务端却没注册这条路由
   （或只注册了别的 method）。这类不一致在独立服务与经本地代理转发两种
   启动方式下表现不同，肉眼几乎看不出来。

跑法：`python3 -m pytest tests/test_wiring.py -q`
"""
from __future__ import annotations

import os
import re

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB = os.path.join(ROOT, "console", "web")
ANDROID = os.path.join(ROOT, "android", "app", "src", "main", "java", "com",
                       "freeproxy", "app")


def _read(*parts: str) -> str:
    with open(os.path.join(*parts), "r", encoding="utf-8") as f:
        return f.read()


def _py_files(*dirs: str):
    for d in dirs:
        for base, _dirs, files in os.walk(os.path.join(ROOT, d)):
            for name in files:
                if name.endswith(".py"):
                    yield os.path.join(base, name)


def _kt_files():
    for base, _dirs, files in os.walk(ANDROID):
        for name in files:
            if name.endswith(".kt"):
                yield os.path.join(base, name)


# ----------------------------------------------------------------------
# 1) 桌面设置项：每个键都要有人读
# ----------------------------------------------------------------------
# 只在这些文件里出现、别处没人读的键，就是「显示了但没用」的假设置。
_DESKTOP_DEF_SITES = ("core/store.py", "ui/dialogs.py")
# 纯数据型设置：由别的模块整体消费（清单内容本身），不算假设置
_DESKTOP_WHITELIST = {"direct_domains", "proxy_domains"}


def _desktop_setting_keys():
    src = _read(ROOT, "core", "store.py")
    block = src.split("def load_settings()", 1)[1].split("if not os.path.exists", 1)[0]
    return re.findall(r'"([a-z_]+)":', block)


def test_desktop_settings_all_consumed():
    keys = _desktop_setting_keys()
    assert keys, "没有解析到桌面设置键，测试本身失效了"
    consumers = "\n".join(
        open(p, encoding="utf-8").read()
        for p in _py_files(".", "console", "core", "ui")
        if not p.endswith("store.py") and "/tests/" not in p
    )
    dead = [
        k for k in keys
        if k not in _DESKTOP_WHITELIST
        and f'"{k}"' not in consumers
        and f"'{k}'" not in consumers
        and f".get(\"{k}\"" not in consumers
        and k not in consumers
    ]
    assert not dead, "这些桌面设置项没有任何消费方（假设置）：" + "、".join(dead)


# ----------------------------------------------------------------------
# 2) 安卓设置项：每个键都要有人读
# ----------------------------------------------------------------------
# 只在这三处出现的键，说明「设置页能改、后续没人用」。
_ANDROID_DEF_SITES = ("UserPreferences.kt", "SettingsViewModel.kt", "SettingsScreen.kt")


def _android_pref_names():
    src = _read(ANDROID, "data", "UserPreferences.kt")
    # 两类写法：显式常量 KEY_X + 直接 intPreferencesKey("x")
    names = set(re.findall(r'private val (KEY_[A-Z_]+)\s*=', src))
    raw = set(re.findall(r'(?:int|long|string|boolean)PreferencesKey\("([a-z_]+)"\)', src))
    return names, raw


def test_android_prefs_have_consumers():
    consts, raws = _android_pref_names()
    assert consts or raws, "没有解析到安卓设置键，测试本身失效了"
    # 每个 KEY_ 常量在 UserPreferences 里被哪些属性读到 → 属性名即对外 API
    src = _read(ANDROID, "data", "UserPreferences.kt")
    api_names = set()
    for m in re.finditer(r"val ([a-zA-Z]+): Flow<", src):
        api_names.add(m.group(1))
    # 设置页暴露的属性（SettingsViewModel）代表「用户能改的」
    vm = _read(ANDROID, "ui", "SettingsViewModel.kt")
    exposed = set(re.findall(r"val ([a-zA-Z]+): Flow<", vm))
    # 这些属性必须在别的 Kotlin 文件里被读过，否则就是假设置
    others = "\n".join(
        open(p, encoding="utf-8").read()
        for p in _kt_files()
        if not p.endswith(("UserPreferences.kt", "SettingsViewModel.kt", "SettingsScreen.kt"))
    )
    # 纯 UI 显示态：本身不驱动行为，只决定控件长什么样，行为由它派生出来的键承担
    # （suggestedExcludedChecked 就是 excludedApps 的镜像，见 UserPreferences 注释）
    ui_only = {"suggestedExcludedChecked"}
    dead = sorted(n for n in exposed if n not in ui_only and f".{n}" not in others)
    assert not dead, "这些安卓设置项只显示不生效（假设置）：" + "、".join(dead)


# ----------------------------------------------------------------------
# 3) 网页按钮：$('#id') 必须在页面上存在（或由脚本显式生成）
# ----------------------------------------------------------------------
# 抽屉里的按钮是点开某条节点后才注入 DOM 的，它们不在 index.html 里。
_DYNAMIC_IDS = {"drawerCheck", "drawerDel", "drawerLock"}


def test_web_button_ids_exist():
    js = _read(WEB, "app.js")
    html = _read(WEB, "index.html")
    used = set(re.findall(r"\$\('#([A-Za-z0-9_-]+)'\)", js))
    present = set(re.findall(r'id="([A-Za-z0-9_-]+)"', html))
    # 脚本里用模板字符串注入的 id 也算存在
    present |= set(re.findall(r'id="([A-Za-z0-9_-]+)"', js))
    missing = sorted(used - present - _DYNAMIC_IDS)
    assert not missing, "这些按钮 id 有绑定但页面上不存在（点了没反应）：" + "、".join(missing)


def test_web_dynamic_ids_still_declared_in_js():
    """抽屉按钮既然不在 HTML 里，就必须在 JS 里真的生成，否则白名单会掩盖问题。"""
    js = _read(WEB, "app.js")
    for pid in _DYNAMIC_IDS:
        assert f'id="{pid}"' in js, f"{pid} 既不在页面里也没生成"


# ----------------------------------------------------------------------
# 4) 网页接口调用：method + 路径必须能在服务端路由表里命中
# ----------------------------------------------------------------------
_PATH_RE = re.compile(r"""api\(\s*(?:`([^`]+)`|'([^']+)'|"([^"]+)")""")


def _balanced(js: str, start: int) -> str:
    """从 api( 之后取到配对的右括号，跳过字符串与模板字面量。

    不能用「第一个 {…}」这类正则：`body: JSON.stringify({...})` 里嵌着花括号，
    正则会提前截断，于是 method 抓不到，POST 全被当成 GET 报错。
    """
    depth = 1
    i = start
    quote = ""
    while i < len(js) and depth > 0:
        ch = js[i]
        if quote:
            if ch == "\\":
                i += 2
                continue
            if ch == quote:
                quote = ""
        elif ch in "'\"`":
            quote = ch
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        i += 1
    return js[start:i]


def _js_calls():
    js = _read(WEB, "app.js")
    out = []
    for m in _PATH_RE.finditer(js):
        path = m.group(1) or m.group(2) or m.group(3) or ""
        opts = _balanced(js, m.end())
        meth = "GET"
        mm = re.search(r"method\s*:\s*['\"](\w+)['\"]", opts)
        if mm:
            meth = mm.group(1).upper()
        out.append((meth, path))
    return out


def _normalize(path: str) -> str:
    p = path.split("?", 1)[0]
    p = re.sub(r"\$\{[^}]+\}", ":id", p)      # 模板变量 → 路径参数
    if p.startswith("/ui/"):
        p = p[3:]                              # 控制台把 /ui 前缀当静态挂载点
    elif p == "/ui":
        p = "/"
    return p.rstrip("/") or "/"


@pytest.fixture(scope="module")
def console_app():
    from console.api import build_default_app
    app = build_default_app(demo=True)
    yield app
    app.dispose()


def test_web_api_calls_hit_real_routes(console_app):
    router = console_app.router
    bad = []
    for meth, raw in _js_calls():
        path = _normalize(raw)
        if not path.startswith("/"):
            continue
        if path in ("/", "/ui/"):
            continue
        if router.match(meth, path) is None:
            # 同一路径存在别的 method 也算错：前端 method 用错就是 405
            alt = [m for m in ("GET", "POST", "DELETE", "PATCH", "PUT")
                   if router.match(m, path) is not None]
            bad.append(f"{meth} {path}" + (f"（该路径只有 {'/'.join(alt)}）" if alt else "（无此路由）"))
    assert not bad, "前端调用的接口在服务端不存在或 method 不符：\n" + "\n".join(sorted(set(bad)))


def test_panel_args_cover_required_fields(console_app):
    """能力面板会被界面自动调用，缺必需参数就是一张空白卡。"""
    caps = console_app.kernel.root.capabilities
    assert caps is not None, "能力注册表没有挂上"
    panels = caps.manifest("ui")["panels"]
    assert panels, "没有 ui 面板"
    for panel in panels:
        cap = caps.get(panel["capability"])
        schema = getattr(cap, "schema", None) or {}
        required = set(schema.get("required") or [])
        args = set((panel.get("args") or {}).keys())
        missing = required - args
        assert not missing, (
            f"面板 {panel['capability']} 需要 {sorted(missing)} 但没有默认参数，"
            f"自动渲染会 400，用户看到空白卡"
        )
