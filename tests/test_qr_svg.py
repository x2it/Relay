# -*- coding: utf-8 -*-
"""二维码必须「能扫」：画得出来只是一半，手机真的连得上才算。

两个真实故障：
1. SVG 只有 width/height 没有 viewBox，塞进固定白卡片后被裁掉右下角
   （用户看到的就是缺一角的码，扫不动）；
2. 码里写的是 127.0.0.1，手机扫到的是它自己的回环地址，永远打不开，
   这种码不画出来比画出来诚实。
"""
from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("segno")

from console.plugins.qr import QRService


def test_svg_has_viewbox_so_css_scaling_does_not_clip():
    svg = QRService().svg("http://192.168.1.10:8888/sub?target=clash")
    assert 'viewBox="0 0 ' in svg, "没有 viewBox，CSS 缩放时会把码裁掉"
    assert 'shape-rendering="crispEdges"' in svg, "缩放到非整数倍会糊边，低端机更难识别"
    assert svg.startswith("<svg ")


def test_svg_keeps_white_background_and_quiet_zone():
    svg = QRService().svg("http://192.168.1.10:8888/sub?target=clash")
    assert "#fff" in svg or "#ffffff" in svg, "深色主题下必须有白底，否则糊成一片"
    # border=4 的静区：(模块数 + 2*4) * scale，与内容长度相关，只校验三者自洽
    import re
    m = re.search(r'viewBox="0 0 (\d+) (\d+)"', svg)
    assert m and m.group(1) == m.group(2), "二维码必须是正方形"
    assert re.search(r'<svg[^>]*width="%s"[^>]*height="%s"' % (m.group(1), m.group(2)), svg), \
        "viewBox 必须与原始宽高一字不差，否则缩放比例会错"


def test_web_ui_does_not_draw_unreachable_qr():
    js = (Path(__file__).resolve().parents[1] / "console/web/app.js").read_text(encoding="utf-8")
    assert "if (!ep.scan_ok)" in js, "手机连不上时不能画码"
    assert "先点右侧「开启手机访问」" in js
    # 打开页面走根路径 /go（代理侧真实路由），且目标地址放路径里：
    # 发布平台网关会校验 query 里值为完整 URL 的参数，路径不校验。
    assert "'/go/' + encTarget(u)" in js, "打开页面走根路径 /go（代理侧真实路由）"
    assert "/ui/go" not in js, "别再生成 /ui/go：书签与外部链接会像 404"
