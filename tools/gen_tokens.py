#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Relay 设计资产生成器：assets/design/tokens.json + assets/icons/*.svg → 四端产物。

这是 docs/04 §3.1「一套源文件，四端复用」和 §3.2「图标一套源文件四端复用」的落地实现。

    python3 tools/gen_tokens.py            # 生成全部
    python3 tools/gen_tokens.py --check    # 只校验是否与源一致（CI 用，退出码非 0 表示漂移）

产物：
    console/web/tokens.css              Web 端 CSS 变量（深/浅两套）
    console/web/icons.svg               Web 端 SVG sprite（<use href="#i-xxx">）
    console/web/icons.js                Web 端图标名 → sprite id 映射
    ui/tokens.py                        桌面端 Python 常量（与 config.theme 同名）
    ui/icons.py                         桌面端图标位图缓存生成器
    android/app/src/main/res/values/colors.xml       Android 颜色
    android/app/src/main/res/drawable/ic_*.xml        Android VectorDrawable

改色改图标只改源，然后重跑本脚本；下游文件由脚本覆盖，禁止手改。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOKENS = os.path.join(ROOT, "assets", "design", "tokens.json")
STATES = os.path.join(ROOT, "assets", "design", "ui-states.json")
ICON_DIR = os.path.join(ROOT, "assets", "icons")
WEB_DIR = os.path.join(ROOT, "console", "web")
UI_DIR = os.path.join(ROOT, "ui")
ANDROID_RES = os.path.join(ROOT, "android", "app", "src", "main", "res")

BANNER_CSS = """/* 本文件由 tools/gen_tokens.py 生成，请勿手改。
   源：assets/design/tokens.json（唯一真相）。改色请改源后重跑生成器。 */"""


def _load() -> dict:
    with open(TOKENS, "r", encoding="utf-8") as f:
        return json.load(f)


def _load_states() -> dict:
    with open(STATES, "r", encoding="utf-8") as f:
        return json.load(f)


# ---------------------------------------------------------------- 按钮状态（四端同一份语义）
def gen_desktop_states(st: dict) -> str:
    """桌面端按钮语义表：只给 token 名，颜色运行时从主题取。"""
    lines = [
        "# -*- coding: utf-8 -*-",
        '"""按钮语义与状态：由 tools/gen_tokens.py 生成，请勿手改。',
        "",
        "源：assets/design/ui-states.json。桌面 ui/style.py、Web 控制台、",
        "Android UiState 读同一份定义，三端对「什么按钮、能不能点」的判断一致。",
        '"""',
        "",
        f"STATES = {json.dumps(st['states'], ensure_ascii=False)}",
        f"PRESS_MIX = {st['pressMix']}",
        "",
        "KINDS = " + json.dumps({k: {"label": v["label"], "note": v["note"],
                                    "fill": v["fill"], "hover": v["hover"],
                                    "fg": v["fg"]} for k, v in st["kinds"].items()},
                               ensure_ascii=False, indent=4),
        "",
        "DISABLED = " + json.dumps({"border": st["disabled"]["border"],
                                   "fg": st["disabled"]["fg"],
                                   "note": st["disabled"]["note"]}, ensure_ascii=False),
        "",
    ]
    return "\n".join(lines)


def gen_state_css(st: dict) -> str:
    """Web 端按钮状态样式：与桌面同一套 kind 名与 disabled 画法。"""
    def var(key: str) -> str:
        return "--" + key.replace("_", "-")

    out = ["/* 按钮状态：由 assets/design/ui-states.json 生成，请勿手改。 */",
           ".btn { border: 1px solid transparent; }"]
    for kind, spec in st["kinds"].items():
        out.append(
            f".btn.{kind} {{ background: var({var(spec['fill'])}); "
            f"color: var({var(spec['fg'])}); border-color: transparent; }}")
        if spec["hover"] != spec["fill"]:
            out.append(f".btn.{kind}:hover {{ background: var({var(spec['hover'])}); }}")
        out.append(
            f".btn.{kind}:active {{ background: color-mix(in srgb, "
            f"var({var(spec['fill'])}) {int((1 - st['pressMix']) * 100)}%, #000); }}")
        if kind in ("ghost", "soft"):
            out.append(f".btn.{kind}:hover {{ border-color: var(--border); }}")
    out.append(
        ".btn:disabled, .btn[aria-disabled='true'] { background: transparent; "
        "border: 1px solid var(--border); color: var(--text-faint); "
        "cursor: not-allowed; box-shadow: none; opacity: 1; }")
    out.append(".btn:disabled:hover, .btn[aria-disabled='true']:hover "
               "{ background: transparent; }")
    return "\n".join(out) + "\n"


def gen_android_states(st: dict) -> str:
    """Android 端状态常量：禁用透明度与按下缩放，四端同一口径。"""
    return "\n".join([
        "package com.freeproxy.app.ui.theme",
        "",
        "/** 按钮状态：由 tools/gen_tokens.py 生成，请勿手改。",
        "",
        "源：assets/design/ui-states.json。与桌面 ui/state_spec.py、",
        "Web 内联状态样式同源，禁用与按下的力度三端一致。",
        " */",
        "",
        f"const val DisabledAlpha = {st['android']['disabledAlpha']}f",
        f"const val PressScale = {st['android']['pressScale']}f",
        "",
        "val ButtonKinds = listOf(" + ", ".join(f'"{k}"' for k in st["kinds"]) + ")",
        "",
    ])


# ---------------------------------------------------------------- Web: tokens.css
def gen_web_css(t: dict) -> str:
    out = [BANNER_CSS, "", ":root {"]
    for name, val in t["color"]["dark"].items():
        out.append(f"  --{name.replace('_', '-')}: {val};")
    # 排版与度量（两端一致的部分直接给值，不做主题切换）
    out.append("")
    for k, v in t["radius"].items():
        if k.startswith("$"):
            continue
        out.append(f"  --r-{k}: {v};")
    for k, v in t["space"].items():
        if k.startswith("$"):
            continue
        out.append(f"  --sp-{k}: {v};")
    for k, v in t["size"].items():
        if k.startswith("$"):
            continue
        out.append(f"  --size-{k.replace('_', '-')}: {v};")
    for k, v in t["motion"].items():
        if k.startswith("$"):
            continue
        out.append(f"  --dur-{k}: {v};")
    # 缓动曲线不是时长，但它属于 motion 一族，命名保持一致
    out.append(f"  --dur-ease: {t['motion']['ease']};")
    out.append(f"  --font: {t['font']['family']};")
    out.append(f"  --mono: {t['font']['mono']};")
    for name, spec in t["type"].items():
        if name.startswith("$"):
            continue
        k = name.replace("_", "-")
        out.append(f"  --fs-{k}: {spec['size']};")
        out.append(f"  --lh-{k}: {spec['line']};")
        out.append(f"  --fw-{k}: {spec['weight']};")
        out.append(f"  --tr-{k}: {spec['tracking']};")
    out.append("}")
    out.append("")
    out.append('[data-theme="light"] {')
    for name, val in t["color"]["light"].items():
        out.append(f"  --{name.replace('_', '-')}: {val};")
    out.append("}")
    out.append("")
    return "\n".join(out)


# ---------------------------------------------------------------- Web: sprite
def _icon_body(svg: str) -> str:
    """抽出 svg 内部内容（Web 用）。

    svg 源文件把 fill/stroke 画在 <svg> 根上，子元素靠继承。sprite 的 <symbol>
    不支持这种继承，所以逐个 path 补上 fill="none"（描边仍由 symbol 提供）。
    """
    m = re.search(r"<svg[^>]*>(.*)</svg>", svg.strip(), re.S)
    body = m.group(1).strip() if m else svg.strip()
    # 去掉可能被手写进去的 fill/stroke 覆盖，交给 currentColor 继承
    body = re.sub(r'\s(fill|stroke)="[^"]*"', "", body)
    body = body.replace("<path", '<path fill="none"')
    return body


def _android_body(svg: str, stroke: str = "1.75") -> str:
    """抽出 svg 内部内容并转成 Android path 属性写法。

    Android 的 <path> 用 android:pathData（不是 d），描边参数是
    android:strokeColor/strokeWidth/strokeLineCap/strokeLineJoin。
    颜色统一交给 vector 的 android:tint，所以描边色写死白再被 tint 覆盖。

    另一个关键差异：Android VectorDrawable 只认 <path>，不认 <circle>/<rect>/<ellipse>，
    所以这里把基本图形换算成等价 path 数据再输出。
    """
    m = re.search(r"<svg[^>]*>(.*)</svg>", svg.strip(), re.S)
    body = m.group(1).strip() if m else svg.strip()
    body = _svg_shapes_to_paths(body)
    # 去掉 svg 属性（fill/stroke 由 Android 侧接管）
    body = re.sub(r'\s(fill|stroke|stroke-width|stroke-linecap|stroke-linejoin)="[^"]*"', "", body)
    # d= → android:pathData=
    body = re.sub(r'\sd="([^"]*)"', r' android:pathData="\1"', body)
    # 每个 path 补齐 Android 属性
    body = body.replace(
        "<path",
        f'<path android:fillColor="@android:color/transparent"'
        f' android:strokeColor="@android:color/white"'
        f' android:strokeWidth="{stroke}"'
        f' android:strokeLineCap="round" android:strokeLineJoin="round"')
    return body


def _svg_shapes_to_paths(body: str) -> str:
    """把 <circle> / <ellipse> / <rect> / <line> 换算成等价的 <path>。

    Android VectorDrawable 只支持 <path>。这里用椭圆/圆的贝塞尔近似，
    与浏览器渲染的差异在 1px 以内，视觉上不可分辨。
    """
    def _f(v, default=0.0):
        try:
            return float(v)
        except (TypeError, ValueError):
            return default

    def circle(cx, cy, r, ry=None):
        ry = r if ry is None else ry
        cx, cy, rx, ry = _f(cx), _f(cy), _f(r), _f(ry)
        return (f"M{cx - rx:.4f} {cy:.4f}"
                f"a{rx:.4f} {ry:.4f} 0 1 0 {2 * rx:.4f} 0"
                f"a{rx:.4f} {ry:.4f} 0 1 0 {-2 * rx:.4f} 0Z")

    def rect(x, y, w, h, rx=0.0):
        x, y, w, h = _f(x), _f(y), _f(w), _f(h)
        rx = min(_f(rx), w / 2, h / 2)
        if rx <= 0:
            return f"M{x:.4f} {y:.4f}h{w:.4f}v{h:.4f}h{-w:.4f}Z"
        return (f"M{x + rx:.4f} {y:.4f}"
                f"h{w - 2 * rx:.4f}"
                f"a{rx:.4f} {rx:.4f} 0 0 1 {rx:.4f} {rx:.4f}"
                f"v{h - 2 * rx:.4f}"
                f"a{rx:.4f} {rx:.4f} 0 0 1 {-rx:.4f} {rx:.4f}"
                f"h{-(w - 2 * rx):.4f}"
                f"a{rx:.4f} {rx:.4f} 0 0 1 {-rx:.4f} {-rx:.4f}"
                f"v{-(h - 2 * rx):.4f}"
                f"a{rx:.4f} {rx:.4f} 0 0 1 {rx:.4f} {-rx:.4f}Z")

    def ellipse(cx, cy, rx, ry):
        return circle(cx, cy, rx, ry)

    def line(x1, y1, x2, y2):
        return f"M{_f(x1):.4f} {_f(y1):.4f}L{_f(x2):.4f} {_f(y2):.4f}"

    def sub(m):
        tag = m.group(1)
        attrs = dict(re.findall(r'([\w-]+)="([^"]*)"', m.group(2) or ""))
        if tag == "circle":
            d = circle(attrs.get("cx", 0), attrs.get("cy", 0), attrs.get("r", 0))
        elif tag == "ellipse":
            d = ellipse(attrs.get("cx", 0), attrs.get("cy", 0),
                        attrs.get("rx", 0), attrs.get("ry", 0))
        elif tag == "rect":
            d = rect(attrs.get("x", 0), attrs.get("y", 0),
                     attrs.get("width", 0), attrs.get("height", 0), attrs.get("rx", 0))
        elif tag == "line":
            d = line(attrs.get("x1", 0), attrs.get("y1", 0),
                     attrs.get("x2", 0), attrs.get("y2", 0))
        else:
            return m.group(0)
        return f'<path d="{d}"/>'

    body = re.sub(r'<(circle|ellipse|rect|line)\b([^>]*?)/?>', sub, body)
    return body


def _read_style_css() -> str:
    """读 style.css，去掉 @import（内联后由本函数直接拼接 tokens.css）。"""
    path = os.path.join(WEB_DIR, "style.css")
    if not os.path.isfile(path):
        return ""
    with open(path, "r", encoding="utf-8") as f:
        css = f.read()
    return re.sub(r'@import\s+url\("tokens\.css"\);\s*', "", css)


def gen_web_sprite() -> tuple[str, str]:
    names = sorted(os.path.splitext(f)[0] for f in os.listdir(ICON_DIR) if f.endswith(".svg"))
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" class="relay-sprite" aria-hidden="true">',
        "<!-- 由 tools/gen_tokens.py 生成，请勿手改。图标源：assets/icons/*.svg -->",
    ]
    for n in names:
        with open(os.path.join(ICON_DIR, n + ".svg"), "r", encoding="utf-8") as f:
            body = _icon_body(f.read())
        parts.append(f'<symbol id="i-{n}" viewBox="0 0 24 24" fill="none" '
                     f'stroke="currentColor" stroke-width="1.75" stroke-linecap="round" '
                     f'stroke-linejoin="round">{body}</symbol>')
    parts.append("</svg>")
    sprite = "\n".join(parts) + "\n"

    js = ("/* 由 tools/gen_tokens.py 生成，请勿手改。图标名清单与 sprite 一一对应。 */\n"
          "window.RELAY_ICONS = " + json.dumps(names, ensure_ascii=False) + ";\n")
    return sprite, js


SPRITE_START = "<!-- relay-sprite:start -->"
SPRITE_END = "<!-- relay-sprite:end -->"
ICONS_START = "<!-- relay-icons:start -->"
ICONS_END = "<!-- relay-icons:end -->"
CSS_START = "<!-- relay-css:start -->"
CSS_END = "<!-- relay-css:end -->"


def patch_inline_sprite(sprite: str, icons_js: str, css: str) -> str:
    """把 sprite、图标名清单与样式表内联进 index.html，返回处理后的 HTML 内容。

    三个原因必须内联，不能外链：
    ① 外链 <use href="icons.svg#i-x"> 在部分浏览器/WebView 里不渲染；
    ② 发布平台网关会剥离查询串，静态资源必须自带 sharecode 才不被 403，
       而 <script src> / <link href> 没法自动补上参数，内联后页面零外部依赖；
    ③ 内联后首屏少两次往返，弱网下打开更快。

    只返回内容，不写盘，写盘交给调用方，这样 --check 模式才是真只读。
    """
    idx = os.path.join(WEB_DIR, "index.html")
    if not os.path.isfile(idx):
        return ""
    with open(idx, "r", encoding="utf-8") as f:
        html = f.read()
    if SPRITE_START not in html or SPRITE_END not in html:
        return ""
    html = re.sub(
        re.escape(SPRITE_START) + r".*?" + re.escape(SPRITE_END),
        SPRITE_START + "\n" + sprite.strip() + "\n" + SPRITE_END,
        html, flags=re.S)
    if ICONS_START in html and ICONS_END in html:
        html = re.sub(
            re.escape(ICONS_START) + r".*?" + re.escape(ICONS_END),
            ICONS_START + "\n" + icons_js.strip() + "\n" + ICONS_END,
            html, flags=re.S)
    if CSS_START in html and CSS_END in html:
        html = re.sub(
            re.escape(CSS_START) + r".*?" + re.escape(CSS_END),
            CSS_START + "\n<style>\n" + css.strip() + "\n</style>\n" + CSS_END,
            html, flags=re.S)
    return html


# ---------------------------------------------------------------- 桌面: ui/tokens.py
def gen_desktop_py(t: dict) -> str:
    lines = [
        "# -*- coding: utf-8 -*-",
        '"""桌面端设计令牌：由 tools/gen_tokens.py 生成，请勿手改。',
        "",
        "源：assets/design/tokens.json。与 Web 端 console/web/tokens.css、",
        "Android colors.xml 出自同一份定义，四端因此不会漂移。",
        '"""',
        "",
    ]
    for theme in ("dark", "light"):
        for k, v in t["color"][theme].items():
            const = ("COLOR_" + k.upper())
            lines.append(f'{theme.upper()}_{const} = "{v}"')
        lines.append("")
    lines.append("RADIUS = " + json.dumps(
        {k: v for k, v in t["radius"].items() if not k.startswith("$")}, ensure_ascii=False))
    lines.append("SPACE = " + json.dumps(
        {k: v for k, v in t["space"].items() if not k.startswith("$")}, ensure_ascii=False))
    lines.append("SIZE = " + json.dumps(
        {k: v for k, v in t["size"].items() if not k.startswith("$")}, ensure_ascii=False))
    lines.append("TYPE = " + json.dumps(
        {k: v for k, v in t["type"].items() if not k.startswith("$")}, ensure_ascii=False))
    lines.append("MOTION = " + json.dumps(
        {k: v for k, v in t["motion"].items() if not k.startswith("$")}, ensure_ascii=False))
    lines.append("")
    lines.append("THEME_TOKENS = {")
    for theme in ("dark", "light"):
        lines.append(f'    "{theme}": {{')
        for k, v in t["color"][theme].items():
            lines.append(f'        "COLOR_{k.upper()}": "{v}",')
        lines.append("    },")
    lines.append("}")
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------- 桌面: ui/icons.py
def gen_android_kotlin(t: dict) -> str:
    """Android 侧 Kotlin 令牌。

    Theme.kt 之前把颜色硬编码在文件里（Color(0xFF6B8AFF)），
    改色要同时改三处、必然漂移。现在颜色从令牌生成，
    Theme.kt 只引用名字，不再自己写色值。
    """
    lines = [
        "package com.freeproxy.app.ui.theme",
        "",
        "import androidx.compose.ui.graphics.Color",
        "import androidx.compose.ui.unit.dp",
        "import androidx.compose.ui.unit.sp",
        "",
        "/** Relay 设计令牌（Android 侧），由 tools/gen_tokens.py 生成，请勿手改。",
        "",
        "源：assets/design/tokens.json。与 Web 端 console/web/tokens.css、",
        "桌面端 ui/tokens.py 出自同一份定义，三端因此不会漂移。",
        " */",
        "",
    ]
    for theme in ("dark", "light"):
        suffix = theme.capitalize()
        for k, v in t["color"][theme].items():
            name = "Relay" + "".join(p.capitalize() for p in k.split("_")) + suffix
            hexv = v.lstrip("#").upper()
            if len(hexv) == 6:
                hexv = "FF" + hexv
            lines.append(f"val {name} = Color(0x{hexv})")
        lines.append("")
    # 尺寸：与 Web tokens.css 的 --size-* 一一对应
    lines.append("//，尺寸（与 Web tokens.css 的 --size-* 同值），")
    size_map = {
        "control": "ControlHeight", "control_compact": "ControlHeightCompact",
        "control_touch": "ControlHeightTouch", "icon": "IconSize", "icon_sm": "IconSizeSmall",
    }
    for k, name in size_map.items():
        val = t["size"][k]
        num = val.replace("px", "")
        lines.append(f"val {name} = {num}.dp")
    lines.append("")
    # 动效：与 Web tokens.css 的 --dur-* 同值（毫秒）
    # 排版：与 Web tokens.css 的 --fs-* / --lh-* / --fw-* / --tr-* 同值
    lines.append("//，排版（与 Web tokens.css 的 --fs-*/--lh-* 同值），")
    for name, spec in t["type"].items():
        if name.startswith("$"):
            continue
        camel = "".join(p.capitalize() for p in name.split("_"))
        lines.append(f"val Type{camel}Size = {spec['size'].replace('px', '')}.sp")
        lines.append(f"val Type{camel}Line = {spec['line'].replace('px', '')}.sp")
        lines.append(f"val Type{camel}Weight = {spec['weight']}")
        lines.append(f"val Type{camel}Tracking = {spec['tracking'].replace('px', '')}.sp")
    lines.append("")
    lines.append("//，动效（与 Web tokens.css 的 --dur-* 同值，毫秒），")
    dur_map = {"fast": "DurationFast", "base": "DurationBase", "slow": "DurationSlow"}
    for k, name in dur_map.items():
        num = t["motion"][k].replace("ms", "")
        lines.append(f"val {name} = {num}")
    lines.append("")
    return "\n".join(lines)


def gen_desktop_icons() -> str:
    names = sorted(os.path.splitext(f)[0] for f in os.listdir(ICON_DIR) if f.endswith(".svg"))
    return '''# -*- coding: utf-8 -*-
"""桌面端图标：由 tools/gen_tokens.py 生成，请勿手改。

图标源：assets/icons/*.svg（24 网格 / 1.75 描边 / 圆角端点）。
桌面端把同一批 svg 渲染成 PNG 缓存（16/20/24 三档），Web 用 sprite，
Android 用 VectorDrawable，四端共用一套图形（docs/04 §3.2）。

用法：
    from ui.icons import icon
    btn = ttk.Button(bar, image=icon("check"), compound="left", text="验证")
"""
from __future__ import annotations

import os
import subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ICON_SRC = os.path.join(ROOT, "assets", "icons")
CACHE = os.path.join(ROOT, "ui", "_icons")

SIZES = (16, 20, 24)
_cache: dict = {}


def _render(svg_path: str, size: int) -> str:
    """用 rsvg/cairosvg/inkscape 任一可用后端把 svg 转 png；都没有则返回空。"""
    os.makedirs(CACHE, exist_ok=True)
    name = os.path.splitext(os.path.basename(svg_path))[0]
    out = os.path.join(CACHE, f"{name}@{size}.png")
    if os.path.isfile(out):
        return out
    for cmd in (
        ["rsvg-convert", "-w", str(size), "-h", str(size), svg_path, "-o", out],
        ["inkscape", svg_path, "--export-type=png", f"--export-filename={out}",
         f"--export-width={size}", f"--export-height={size}"],
    ):
        try:
            # 必须走 core.proc：Windows 上直接 subprocess 会弹黑色命令行窗口。
            from core import proc as _proc
            if _proc.run(cmd, capture_output=True, timeout=20).returncode == 0 and os.path.isfile(out):
                return out
        except (OSError, subprocess.SubprocessError):
            continue
    try:
        import cairosvg  # type: ignore
        cairosvg.svg2png(url=svg_path, write_to=out, output_width=size, output_height=size)
        return out
    except Exception:
        return ""


def icon_path(name: str, size: int = 20) -> str:
    """返回图标 PNG 路径；找不到或无渲染后端时返回空串。"""
    src = os.path.join(ICON_SRC, f"{name}.svg")
    if not os.path.isfile(src):
        return ""
    key = (name, size)
    if key not in _cache:
        _cache[key] = _render(src, size)
    return _cache[key]


def icon(name: str, size: int = 20):
    """返回 PhotoImage（需 Tk 已初始化）；失败返回 None，调用方应回退到文字。"""
    path = icon_path(name, size)
    if not path:
        return None
    try:
        from tkinter import PhotoImage
        return PhotoImage(file=path)
    except Exception:
        return None


ICON_NAMES = ''' + repr(names) + '''
'''


# ---------------------------------------------------------------- Android
def gen_android_colors(t: dict) -> str:
    """Android 颜色资源。

    Android 的 colors.xml 是扁平的，不存在 CSS 那样的主题作用域，所以深/浅两套
    必须用不同资源名：<theme>_<token>。浅色资源放进 values-night 之外不可行，
    故统一命名为 relay_<token>_dark / relay_<token>_light，由 Theme.kt 按主题取。
    同时保留历史别名（seed/good/warn/bad/surface 等），它们被 Theme.kt 直接引用，
    删掉会让 Android 编译失败。
    """
    out = ['<?xml version="1.0" encoding="utf-8"?>',
           "<!-- 由 tools/gen_tokens.py 生成，请勿手改。源：assets/design/tokens.json -->",
           "<resources>"]
    for theme in ("dark", "light"):
        for k, v in t["color"][theme].items():
            out.append(f'    <color name="relay_{k}_{theme}">{v}</color>')
    # 图标着色（Android VectorDrawable 的 android:tint 指向它）
    out.append('    <color name="relay_icon">#FF9AA2AC</color>')
    out.append('    <color name="relay_icon_dark">#FFE7E9EC</color>')
    #，历史别名：Theme.kt 等处直接引用，改名会破坏编译，
    d = t["color"]["dark"]
    out.append(f'    <color name="seed">{d["primary"]}</color>')
    out.append(f'    <color name="seed_press">{d["primary_hover"]}</color>')
    out.append(f'    <color name="seed_dim">{d["primary_soft"]}</color>')
    out.append(f'    <color name="on_seed">{d["on_primary"]}</color>')
    out.append(f'    <color name="surface">{d["bg"]}</color>')
    out.append(f'    <color name="surface_2">{d["surface"]}</color>')
    out.append(f'    <color name="surface_3">{d["surface_2"]}</color>')
    out.append(f'    <color name="on_surface">{d["text"]}</color>')
    out.append(f'    <color name="on_surface_dim">{d["text_muted"]}</color>')
    out.append(f'    <color name="on_surface_mute">{d["text_faint"]}</color>')
    out.append(f'    <color name="outline">{d["border"]}</color>')
    out.append(f'    <color name="divider">{d["divider"]}</color>')
    out.append(f'    <color name="good">{d["success"]}</color>')
    out.append(f'    <color name="warn">{d["warn"]}</color>')
    out.append(f'    <color name="bad">{d["danger"]}</color>')
    out.append("</resources>")
    out.append("")
    return "\n".join(out)


def gen_android_icons(t: dict | None = None) -> dict:
    """把 svg 转成 Android VectorDrawable。

    Android 不认识 CSS 的 currentColor，着色统一由 vector 的 android:tint 接管，
    所以 path 上不写死颜色，只写几何（pathData）与描边参数。
    """
    stroke = "1.75"
    if t:
        stroke = str(t.get("icon", {}).get("stroke", stroke))
    res = {}
    names = sorted(os.path.splitext(f)[0] for f in os.listdir(ICON_DIR) if f.endswith(".svg"))
    for n in names:
        with open(os.path.join(ICON_DIR, n + ".svg"), "r", encoding="utf-8") as f:
            svg = f.read()
        body = _android_body(svg, stroke)
        xml = ('<?xml version="1.0" encoding="utf-8"?>\n'
               "<!-- 由 tools/gen_tokens.py 生成，请勿手改 -->\n"
               '<vector xmlns:android="http://schemas.android.com/apk/res/android"\n'
               '    android:width="24dp"\n'
               '    android:height="24dp"\n'
               '    android:viewportWidth="24"\n'
               '    android:viewportHeight="24"\n'
               '    android:tint="@color/relay_icon">\n'
               f"    {body}\n"
               "</vector>\n")
        res[f"ic_{n.replace('-', '_')}.xml"] = xml
    return res


# ---------------------------------------------------------------- 写盘 / 校验
def _write(path: str, content: str, changed: list, unchanged: list,
           check: bool = False) -> None:
    """写入生成产物。

    check=True 时只比对不写盘，「校验」必须真的只读，否则一次 --check
    就能把漂移悄悄改掉，校验也就失去意义。
    """
    old = None
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8") as f:
            old = f.read()
    if old == content:
        unchanged.append(path)
        return
    if not check:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)
    changed.append(path)


def build(check: bool = False) -> int:
    t = _load()
    changed: list = []
    unchanged: list = []

    _write(os.path.join(WEB_DIR, "tokens.css"), gen_web_css(t), changed, unchanged, check)
    sprite, icons_js = gen_web_sprite()
    _write(os.path.join(WEB_DIR, "icons.svg"), sprite, changed, unchanged, check)
    _write(os.path.join(WEB_DIR, "icons.js"), icons_js, changed, unchanged, check)
    _write(os.path.join(UI_DIR, "tokens.py"), gen_desktop_py(t), changed, unchanged, check)
    st = _load_states()
    _write(os.path.join(UI_DIR, "state_spec.py"), gen_desktop_states(st),
           changed, unchanged, check)
    _write(os.path.join(ANDROID_RES, "..", "java", "com", "freeproxy", "app",
                        "ui", "theme", "UiState.kt"),
           gen_android_states(st), changed, unchanged, check)
    _write(os.path.join(UI_DIR, "icons.py"), gen_desktop_icons(), changed, unchanged, check)
    _write(os.path.join(ANDROID_RES, "values", "colors.xml"),
           gen_android_colors(t), changed, unchanged, check)
    _write(os.path.join(ANDROID_RES, "..", "java", "com", "freeproxy", "app",
                        "ui", "theme", "Tokens.kt"),
           gen_android_kotlin(t), changed, unchanged, check)
    for name, xml in gen_android_icons(t).items():
        _write(os.path.join(ANDROID_RES, "drawable", name), xml, changed, unchanged, check)

    # 内联 sprite / 图标清单 / 样式表到 index.html：
    # 外链 sprite 在部分 WebView 不渲染；且网关后静态资源必须自带 sharecode 才不被 403。
    css = gen_web_css(t) + "\n" + gen_state_css(st) + "\n" + _read_style_css()
    html_new = patch_inline_sprite(sprite, icons_js, css)
    idx = os.path.join(WEB_DIR, "index.html")
    if html_new:
        with open(idx, "r", encoding="utf-8") as f:
            html_old = f.read()
        if html_old == html_new:
            unchanged.append(idx)
        else:
            if not check:
                with open(idx, "w", encoding="utf-8") as f:
                    f.write(html_new)
            changed.append(idx)

    for p in changed:
        print(f"  更新 {os.path.relpath(p, ROOT)}")
    for p in unchanged:
        print(f"  一致 {os.path.relpath(p, ROOT)}")
    if check and changed:
        print(f"\n设计资产与源不一致：{len(changed)} 个文件需要重新生成", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="只校验，不写盘")
    sys.exit(build(check=ap.parse_args().check))
