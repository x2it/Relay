# -*- coding: utf-8 -*-
"""浅色主题不能留深色残留：行 tag / Text tag 都是实例级颜色。

真实故障：切到浅色后表格每隔一行出现一条黑底白字的斑马纹。原因是
Treeview 的 tag 颜色在建表时写死成当时的深色色板，换肤只重刷了 ttk style，
tag 没人管。Text 的彩色 tag 同理（诊断日志会留着旧主题的深色字）。
"""
from __future__ import annotations

import re
from pathlib import Path

from config import _THEMES

UI = Path(__file__).resolve().parents[1] / "ui"


def test_light_palette_has_every_role_dark_has():
    dark, light = _THEMES["dark"], _THEMES["light"]
    assert not set(dark) - set(light), "浅色色板缺角色，运行时会取到 None 变成黑色"
    assert not set(light) - set(dark)


def test_tag_colors_come_from_one_place():
    style = (UI / "style.py").read_text(encoding="utf-8")
    assert "TREE_TAG_ROLES" in style and "def apply_tree_tags" in style
    assert "TEXT_TAG_ROLES" in style and "def apply_text_tags" in style


def test_theme_switch_refreshes_instance_level_tags():
    svc = (UI / "theme_service.py").read_text(encoding="utf-8")
    assert "apply_tree_tags" in svc, "换肤必须重刷 Treeview 行 tag"
    assert "apply_text_tags" in svc, "换肤必须重刷 Text 彩色 tag"


def test_no_hardcoded_colors_in_table_tags():
    mw = (UI / "main_window.py").read_text(encoding="utf-8")
    hits = re.findall(r'tag_configure\("[a-z]+",[^)]*"#[0-9A-Fa-f]{6}"', mw)
    assert not hits, f"表格/日志 tag 里仍有硬编码颜色：{hits}"


def test_web_light_theme_declares_every_color_token():
    """浅色主题漏声明变量时，会悄悄沿用深色值（发灰、看不清）。

    颜色令牌的唯一真相是 assets/design/tokens.json（docs/04 §3.1），
    生成的 tokens.css 里深浅两套必须一一对应。所以校验源头，
    而不是校验某一份生成产物——源头错了，产物必然跟着错。
    """
    import json
    from pathlib import Path
    tokens_path = Path(__file__).resolve().parents[1] / "assets" / "design" / "tokens.json"
    data = json.loads(tokens_path.read_text(encoding="utf-8"))
    dark = set(data["color"]["dark"])
    light = set(data["color"]["light"])
    assert dark, "深色令牌为空"
    missing = dark - light
    assert not missing, f"浅色主题缺颜色令牌：{sorted(missing)}"
    extra = light - dark
    assert not extra, f"浅色主题多出深色没有的令牌：{sorted(extra)}"

    # 生成产物也要同步：tokens.css 的深浅两套变量名必须一致
    css_path = Path(__file__).resolve().parents[1] / "console" / "web" / "tokens.css"
    css = css_path.read_text(encoding="utf-8")
    root = re.search(r":root\s*\{(.*?)\}", css, re.S).group(1)
    light_css = re.search(r'\[data-theme="light"\]\s*\{(.*?)\}', css, re.S).group(1)
    rv = set(re.findall(r"(--[\w-]+)\s*:", root))
    lv = set(re.findall(r"(--[\w-]+)\s*:", light_css))
    # 非颜色变量（排版/间距/圆角/尺寸/动效）只在 :root 声明一次，不随主题切换；
    # 这里按令牌源推出来，避免新增阶梯时一个个补白名单。
    structural = {"--font", "--mono", "--dur-ease"}
    for k in data["radius"]:
        if not k.startswith("$"):
            structural.add("--r-" + k)
    for k in data["space"]:
        if not k.startswith("$"):
            structural.add("--sp-" + k)
    for k in data["size"]:
        if not k.startswith("$"):
            structural.add("--size-" + k.replace("_", "-"))
    for k in data["motion"]:
        if not k.startswith("$"):
            structural.add("--dur-" + k)
    for name in data.get("type", {}):
        if name.startswith("$"):
            continue
        n = name.replace("_", "-")
        structural |= {f"--fs-{n}", f"--lh-{n}", f"--fw-{n}", f"--tr-{n}"}
    missing_css = {v for v in rv - lv if v not in structural}
    assert not missing_css, f"tokens.css 浅色主题缺颜色变量：{sorted(missing_css)}"
