# -*- coding: utf-8 -*-
"""品牌标记：一份几何，四端产物。

原先 PC 的 .ico 是「粗实心环 + 白孔」、Android 是「细渐变描边环 + 光点」、
网页 favicon 是一段折线 —— 三个符号。统一不是把同一张 PNG 到处贴，
而是同一套几何按各平台规范重新出片：

    几何常量（本文件顶部）  ──┬─→ assets/brand/mark.svg      母版（可读、可外链）
                             ├─→ assets/brand/glyph.svg      只有字形（自适应图标前景/单色）
                             ├─→ assets/Relay.ico            Windows 7 档尺寸
                             ├─→ console/web/favicon.svg/32 网页标签页
                             └─→ android ic_launcher_*      背景 / 前景 / 单色 三层
                             
几何：渐变方圆形（squircle，圆角 23.2%）上压一枚几何 R —— 竖干 + 右半碗 + 45° 斜腿。
R 是 Relay 的首字母，字形全部用等宽笔画构成，16px 下仍能认出是 R；
环/点的抽象符号在小尺寸会糊成一圈灰，字母撑得住。

位图用纯 PIL 画（按几何直接算多边形），不依赖 cairosvg / ImageMagick：
4 倍超采样后降采样，圆头端点是真正的半圆，不是打出来的圆点。
"""
from __future__ import annotations

import io
import math
import os
import sys

from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOKENS = os.path.join(ROOT, "assets", "design", "tokens.json")
BRAND_DIR = os.path.join(ROOT, "assets", "brand")
ICO = os.path.join(ROOT, "assets", "Relay.ico")
AND_RES = os.path.join(ROOT, "android", "app", "src", "main", "res")
WEB = os.path.join(ROOT, "console", "web")

# --- 唯一几何源（108 画布，与 Android 自适应图标同一坐标系）------------------
VIEW = 108.0
CORNER = 25.0          # squircle 圆角
STEM_X = 32.0          # 竖干
CAP_TOP, CAP_BOT = 24.0, 84.0
BOWL_R = 24.0          # 碗外半径
BOWL_CY = CAP_TOP + BOWL_R
LEG_TO = (56.0, CAP_BOT)
STROKE = 9.6
INK = "#F8F9FF"
GRAD_TOP = "#8E9CFF"
GRAD_BOT = "#3E4BBC"

ICO_SIZES = (16, 24, 32, 48, 64, 128, 256)

# Android <API26 的位图启动图标：密度 → 边长(px)
LEGACY_DPI = {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}
SS = 4  # 超采样倍数（字形边缘）


def _hex(c: str) -> tuple:
    c = c.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


# ---------------------------------------------------------------- 位图（PIL）
def _gradient_tile(size_px: int) -> Image.Image:
    """对角渐变（135°）+ 圆角遮罩。

    渐变本身是线性的，所以先在 96px 的小图上算，再放缩到目标尺寸——
    逐像素 Python 循环在 1024px 上要几秒，而线性渐变放缩不会有可见损失。
    """
    S = size_px
    top, bot = _hex(GRAD_TOP), _hex(GRAD_BOT)
    small = min(S, 96)
    ramp = Image.new("RGB", (small, small))
    px = ramp.load()
    for y in range(small):
        for x in range(small):
            t = (x + y) / (2.0 * (small - 1)) if small > 1 else 0.0
            px[x, y] = (int(top[0] + (bot[0] - top[0]) * t),
                        int(top[1] + (bot[1] - top[1]) * t),
                        int(top[2] + (bot[2] - top[2]) * t))
    img = ramp.resize((S, S), Image.BICUBIC) if small != S else ramp
    M = S * 2
    mask = Image.new("L", (M, M), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, M - 1, M - 1],
                                           radius=M * CORNER / VIEW, fill=255)
    mask = mask.resize((S, S), Image.LANCZOS)
    out = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    out.paste(img, (0, 0), mask)
    return out


def _thick_line(d: ImageDraw.ImageDraw, p0, p1, w: float, fill) -> None:
    """圆头粗线：四边形 + 两端半圆，端点是真的半圆（PIL 的 line 端点不可控）。"""
    (x0, y0), (x1, y1) = p0, p1
    ang = math.atan2(y1 - y0, x1 - x0)
    nx, ny = -math.sin(ang), math.cos(ang)
    h = w / 2.0
    quad = [(x0 + nx * h, y0 + ny * h), (x1 + nx * h, y1 + ny * h),
            (x1 - nx * h, y1 - ny * h), (x0 - nx * h, y0 - ny * h)]
    d.polygon(quad, fill=fill)
    for (cx, cy) in (p0, p1):
        d.ellipse([cx - h, cy - h, cx + h, cy + h], fill=fill)


def _arc_band(d: ImageDraw.ImageDraw, cx, cy, r, w, a0, a1, fill) -> None:
    """圆环扇段（右半碗）：外弧 + 内弧围成的实体。"""
    ro, ri = r + w / 2.0, r - w / 2.0
    outer = [(cx + ro * math.cos(math.radians(a)), cy + ro * math.sin(math.radians(a)))
             for a in _angles(a0, a1)]
    inner = [(cx + ri * math.cos(math.radians(a)), cy + ri * math.sin(math.radians(a)))
             for a in _angles(a1, a0)]
    d.polygon(outer + inner, fill=fill)
    # 两端封口（半圆帽），与粗线端点同款
    for a, sign in ((a0, -1), (a1, 1)):
        cx2 = cx + r * math.cos(math.radians(a))
        cy2 = cy + r * math.sin(math.radians(a))
        d.ellipse([cx2 - w / 2, cy2 - w / 2, cx2 + w / 2, cy2 + w / 2], fill=fill)


def _angles(a0: float, a1: float, steps: int = 96):
    return [a0 + (a1 - a0) * i / steps for i in range(steps + 1)]


def _glyph_layer(size_px: int, stroke: float = STROKE) -> Image.Image:
    """字形层（只有 R，透明底）。坐标按 108 画布等比映射。"""
    S = size_px
    f = S / VIEW
    layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    ink = _hex(INK) + (255,)
    w = stroke * f
    stem = STEM_X * f
    _thick_line(d, (stem, CAP_TOP * f), (stem, CAP_BOT * f), w, ink)
    _arc_band(d, stem, BOWL_CY * f, BOWL_R * f, w, -90, 90, ink)
    _thick_line(d, (stem, (BOWL_CY + BOWL_R) * f),
                (LEG_TO[0] * f, LEG_TO[1] * f), w, ink)
    return layer


def render(size_px: int, stroke: float = STROKE, transparent: bool = False) -> Image.Image:
    """整枚图标。transparent=True 时只出字形（供单色层/前景用）。"""
    S = size_px * SS
    glyph = _glyph_layer(S, stroke=stroke)
    if transparent:
        return glyph.resize((size_px, size_px), Image.LANCZOS)
    tile = _gradient_tile(S)
    tile.alpha_composite(glyph)
    return tile.resize((size_px, size_px), Image.LANCZOS)


# ---------------------------------------------------------------- 矢量产物
def gen_mark_svg() -> str:
    """母版：方圆形 + 渐变 + 字形（浏览器/设计软件可直接用）。"""
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 108 108">\n'
        '  <!-- 由 tools/gen_brand.py 生成，几何常量在脚本顶部，请勿手改 -->\n'
        '  <defs>\n'
        '    <linearGradient id="tile" x1="0" y1="0" x2="1" y2="1">\n'
        f'      <stop offset="0" stop-color="{GRAD_TOP}"/>\n'
        f'      <stop offset="1" stop-color="{GRAD_BOT}"/>\n'
        '    </linearGradient>\n'
        '  </defs>\n'
        f'  <rect width="108" height="108" rx="{CORNER:g}" fill="url(#tile)"/>\n'
        f'  {_glyph_svg_body(indent="  ", stroke=STROKE)}\n'
        '</svg>\n'
    )


def gen_glyph_svg() -> str:
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 108 108">\n'
        '  <!-- 由 tools/gen_brand.py 生成：只有字形，用于自适应图标前景/单色层 -->\n'
        f'{_glyph_svg_body(indent="  ", stroke=STROKE)}\n'
        '</svg>\n'
    )


def _glyph_svg_body(indent: str, stroke: float) -> str:
    bowl_end = BOWL_CY + BOWL_R
    return (
        f'{indent}<g fill="none" stroke="{INK}" stroke-width="{stroke:g}" '
        'stroke-linecap="round" stroke-linejoin="round">\n'
        f'{indent}  <path d="M{STEM_X:g} {CAP_TOP:g} V{CAP_BOT:g}"/>\n'
        f'{indent}  <path d="M{STEM_X:g} {CAP_TOP:g} A{BOWL_R:g} {BOWL_R:g} 0 0 1 '
        f'{STEM_X:g} {bowl_end:g}"/>\n'
        f'{indent}  <path d="M{STEM_X:g} {bowl_end:g} L{LEG_TO[0]:g} {LEG_TO[1]:g}"/>\n'
        f'{indent}</g>'
    )


def gen_favicon_svg() -> str:
    """32 网格版：小尺寸把笔画加粗一点，缩到 16px 仍清楚。"""
    k = 32.0 / VIEW
    stroke = STROKE * k * 1.12
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">\n'
        '  <!-- 由 tools/gen_brand.py 从同一套几何生成，请勿手改 -->\n'
        '  <defs>\n'
        '    <linearGradient id="t" x1="0" y1="0" x2="1" y2="1">\n'
        f'      <stop offset="0" stop-color="{GRAD_TOP}"/>\n'
        f'      <stop offset="1" stop-color="{GRAD_BOT}"/>\n'
        '    </linearGradient>\n'
        '  </defs>\n'
        f'  <rect width="32" height="32" rx="{CORNER * k:.2f}" fill="url(#t)"/>\n'
        f'  <g fill="none" stroke="{INK}" stroke-width="{stroke:.2f}" '
        'stroke-linecap="round" stroke-linejoin="round">\n'
        f'    <path d="M{STEM_X * k:.2f} {CAP_TOP * k:.2f} V{CAP_BOT * k:.2f}"/>\n'
        f'    <path d="M{STEM_X * k:.2f} {CAP_TOP * k:.2f} A{BOWL_R * k:.2f} {BOWL_R * k:.2f} '
        f'0 0 1 {STEM_X * k:.2f} {(BOWL_CY + BOWL_R) * k:.2f}"/>\n'
        f'    <path d="M{STEM_X * k:.2f} {(BOWL_CY + BOWL_R) * k:.2f} '
        f'L{LEG_TO[0] * k:.2f} {LEG_TO[1] * k:.2f}"/>\n'
        '  </g>\n'
        '</svg>\n'
    )


def _adaptive_fg(monochrome: bool = False) -> str:
    """自适应图标前景：108 画布，字形按 0.8 缩到 66dp 安全区内。"""
    color = "#FFFFFF" if monochrome else INK
    bowl_end = BOWL_CY + BOWL_R
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<!-- 由 tools/gen_brand.py 从同一套几何生成，请勿手改 -->\n'
        '<vector xmlns:android="http://schemas.android.com/apk/res/android"\n'
        '    android:width="108dp"\n'
        '    android:height="108dp"\n'
        '    android:viewportWidth="108"\n'
        '    android:viewportHeight="108">\n'
        '    <group\n'
        '        android:scaleX="0.8"\n'
        '        android:scaleY="0.8"\n'
        '        android:pivotX="54"\n'
        '        android:pivotY="54">\n'
        f'        <path android:pathData="M{STEM_X:g},{CAP_TOP:g} L{STEM_X:g},{CAP_BOT:g}"\n'
        f'            android:strokeColor="{color}"\n'
        f'            android:strokeWidth="{STROKE:g}"\n'
        '            android:strokeLineCap="round"\n'
        '            android:fillColor="@android:color/transparent"/>\n'
        f'        <path android:pathData="M{STEM_X:g},{BOWL_CY - BOWL_R:g} '
        f'A{BOWL_R:g},{BOWL_R:g} 0 0 1 {STEM_X:g},{bowl_end:g}"\n'
        f'            android:strokeColor="{color}"\n'
        f'            android:strokeWidth="{STROKE:g}"\n'
        '            android:strokeLineCap="round"\n'
        '            android:fillColor="@android:color/transparent"/>\n'
        f'        <path android:pathData="M{STEM_X:g},{bowl_end:g} '
        f'L{LEG_TO[0]:g},{LEG_TO[1]:g}"\n'
        f'            android:strokeColor="{color}"\n'
        f'            android:strokeWidth="{STROKE:g}"\n'
        '            android:strokeLineCap="round"\n'
        '            android:fillColor="@android:color/transparent"/>\n'
        '    </group>\n'
        '</vector>\n'
    )


def _adaptive_bg() -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<!-- 由 tools/gen_brand.py 生成：与母版同一个 135° 渐变 -->\n'
        '<vector xmlns:android="http://schemas.android.com/apk/res/android"\n'
        '    xmlns:aapt="http://schemas.android.com/aapt"\n'
        '    android:width="108dp"\n'
        '    android:height="108dp"\n'
        '    android:viewportWidth="108"\n'
        '    android:viewportHeight="108">\n'
        '    <path android:pathData="M0,0h108v108h-108z">\n'
        '        <aapt:attr name="android:fillColor">\n'
        '            <gradient android:type="linear"\n'
        '                android:startX="0" android:startY="0"\n'
        '                android:endX="108" android:endY="108"\n'
        f'                android:startColor="{GRAD_TOP}"\n'
        f'                android:endColor="{GRAD_BOT}"/>\n'
        '        </aapt:attr>\n'
        '    </path>\n'
        '</vector>\n'
    )


def _adaptive_ref() -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<!-- 由 tools/gen_brand.py 生成：三层（背景 / 前景 / Android 13 单色） -->\n'
        '<adaptive-icon xmlns:android="http://schemas.android.com/apk/res/android">\n'
        '    <background android:drawable="@drawable/ic_launcher_background"/>\n'
        '    <foreground android:drawable="@drawable/ic_launcher_foreground"/>\n'
        '    <monochrome android:drawable="@drawable/ic_launcher_monochrome"/>\n'
        '</adaptive-icon>\n'
    )


# ---------------------------------------------------------------- 写盘 / 校验
def _write(path: str, content, check: bool, changed: list, unchanged: list) -> None:
    if isinstance(content, str):
        content = content.encode("utf-8")
    old = None
    if os.path.isfile(path):
        with open(path, "rb") as f:
            old = f.read()
    if old == content:
        unchanged.append(path)
        return
    if not check:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(content)
    changed.append(path)


def build(check: bool = False) -> int:
    changed: list = []
    unchanged: list = []

    _write(os.path.join(BRAND_DIR, "mark.svg"), gen_mark_svg(), check, changed, unchanged)
    _write(os.path.join(BRAND_DIR, "glyph.svg"), gen_glyph_svg(), check, changed, unchanged)

    # Windows：小尺寸用加粗笔画变体，否则 16px 上笔画只剩半像素
    frames = []
    for s in ICO_SIZES:
        stroke = STROKE * (1.22 if s <= 24 else 1.0)
        frames.append(render(s, stroke=stroke).convert("RGBA"))
    buf = io.BytesIO()
    frames[-1].save(buf, format="ICO", sizes=[(s, s) for s in ICO_SIZES])
    _write(ICO, buf.getvalue(), check, changed, unchanged)

    # Web
    _write(os.path.join(WEB, "favicon.svg"), gen_favicon_svg(), check, changed, unchanged)
    png = io.BytesIO()
    render(32, stroke=STROKE * 1.12).save(png, format="PNG")
    _write(os.path.join(WEB, "favicon-32.png"), png.getvalue(), check, changed, unchanged)

    # Android 旧系统（<API26）：位图启动图标，方形 + 圆形两版
    for dpi, px in LEGACY_DPI.items():
        png = io.BytesIO()
        render(px).save(png, format="PNG")
        _write(os.path.join(AND_RES, f"mipmap-{dpi}", "ic_launcher.png"),
               png.getvalue(), check, changed, unchanged)
        # 圆形版：同图裁成圆，launcher 会按需取用
        round_img = render(px)
        mask = Image.new("L", (px * 4, px * 4), 0)
        ImageDraw.Draw(mask).ellipse([0, 0, px * 4 - 1, px * 4 - 1], fill=255)
        round_img.putalpha(mask.resize((px, px), Image.LANCZOS))
        png2 = io.BytesIO()
        round_img.save(png2, format="PNG")
        _write(os.path.join(AND_RES, f"mipmap-{dpi}", "ic_launcher_round.png"),
               png2.getvalue(), check, changed, unchanged)

    # Android
    d = os.path.join(AND_RES, "drawable")
    _write(os.path.join(d, "ic_launcher_foreground.xml"), _adaptive_fg(), check, changed, unchanged)
    _write(os.path.join(d, "ic_launcher_monochrome.xml"),
           _adaptive_fg(True), check, changed, unchanged)
    _write(os.path.join(d, "ic_launcher_background.xml"), _adaptive_bg(), check, changed, unchanged)
    for name in ("ic_launcher.xml", "ic_launcher_round.xml"):
        _write(os.path.join(AND_RES, "mipmap-anydpi-v26", name),
               _adaptive_ref(), check, changed, unchanged)

    head = "校验" if check else "生成"
    for p in changed:
        print(f"  {head} {os.path.relpath(p, ROOT)}")
    for p in unchanged:
        print(f"  一致 {os.path.relpath(p, ROOT)}")
    if check and changed:
        print(f"\n品牌产物漂移 {len(changed)} 个，请运行 python tools/gen_brand.py")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(build(check="--check" in sys.argv))
