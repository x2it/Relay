# -*- coding: utf-8 -*-
"""按钮语义三端同源：改一处，桌面 / Web / Android 同时变。"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import gen_tokens  # noqa: E402

SPEC = json.loads((ROOT / "assets" / "design" / "ui-states.json").read_text(encoding="utf-8"))


def test_generated_state_assets_match_source():
    """生成物必须与 ui-states.json 一致，手改下游会被这里拦下。"""
    assert gen_tokens.build(check=True) == 0


def test_desktop_reads_spec_instead_of_own_kind_branches():
    src = (ROOT / "ui" / "style.py").read_text(encoding="utf-8")
    body = src.split("def _palette", 1)[1].split("def _render", 1)[0]
    assert "KIND_SPEC" in body
    # 不允许再按 kind 写死一套色值分支
    assert 'if kind == "primary"' not in body
    assert 'if kind == "danger"' not in body


def test_desktop_spec_has_every_kind_and_disabled():
    spec = (ROOT / "ui" / "state_spec.py").read_text(encoding="utf-8")
    for kind in SPEC["kinds"]:
        assert f'"{kind}"' in spec, kind
    assert '"disabled"' in spec or "STATES" in spec
    assert "PRESS_MIX" in spec


def test_web_uses_generated_button_states():
    html = (ROOT / "console" / "web" / "index.html").read_text(encoding="utf-8")
    for kind in SPEC["kinds"]:
        assert f".btn.{kind}" in html, kind
    assert ".btn:disabled" in html
    assert "color-mix(in srgb, var(--primary" in html or ".btn.primary:active" in html
    # 旧的第二套按钮配色不许回流
    css = (ROOT / "console" / "web" / "style.css").read_text(encoding="utf-8")
    assert "linear-gradient(180deg, var(--primary)" not in css
    assert ".btn.ghost:hover { color" not in css


def test_android_uses_same_state_numbers():
    kt = (ROOT / "android" / "app" / "src" / "main" / "java" / "com" / "freeproxy"
          / "app" / "ui" / "theme" / "UiState.kt").read_text(encoding="utf-8")
    assert f"DisabledAlpha = {SPEC['android']['disabledAlpha']}f" in kt
    assert f"PressScale = {SPEC['android']['pressScale']}f" in kt
    for kind in SPEC["kinds"]:
        assert f'"{kind}"' in kt, kind
    home = (ROOT / "android" / "app" / "src" / "main" / "java" / "com" / "freeproxy"
            / "app" / "ui" / "screens" / "HomeScreen.kt").read_text(encoding="utf-8")
    assert "DisabledAlpha" in home, "主按钮没有用统一禁用透明度"


def test_three_surfaces_agree_on_kind_names():
    """三端 kind 名单必须一致，少一个就会出现某一端说不清的按钮。"""
    kinds = set(SPEC["kinds"])
    desktop = (ROOT / "ui" / "state_spec.py").read_text(encoding="utf-8")
    kt = (ROOT / "android" / "app" / "src" / "main" / "java" / "com" / "freeproxy"
          / "app" / "ui" / "theme" / "UiState.kt").read_text(encoding="utf-8")
    for k in kinds:
        assert f'"{k}"' in desktop and f'"{k}"' in kt
