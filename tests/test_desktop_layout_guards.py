# -*- coding: utf-8 -*-
"""桌面端三条版式规矩的守卫：对话框按内容长、菜单只有一个配色来源、控制台常开。

这三条对应的都是「看起来能用、点开就少一块」的问题：
- 对话框写死像素高 → 高 DPI 下按钮落到可视区外；
- 菜单配色两处各写一套 → 悬停整块高饱和铺底，中文看着发糊；
- 控制台只有代理在跑才点得开 → 没有可用节点时，设置与公开源也没法看。
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def test_dialogs_never_hardcode_geometry():
    src = _read("ui/dialogs.py")
    leftovers = [ln for ln in src.splitlines()
                 if 'self.geometry("' in ln and '+' not in ln and 'x' in ln]
    assert not leftovers, f"对话框仍写死尺寸：{leftovers}"
    # 每个对话框都要经过 fit_window
    assert src.count("fit_window(self") >= 8


def test_fit_window_never_exceeds_screen():
    src = _read("ui/dialogs.py")
    assert "winfo_screenwidth" in src and "winfo_screenheight" in src
    assert "winfo_reqheight" in src and "winfo_reqwidth" in src


def test_menu_colors_come_from_one_place():
    """tk.Menu 的配色只能由 _style_menu 定，别处再传一套就是两个真相源。"""
    src = _read("ui/main_window.py")
    assert "tk.Menu(self.root, tearoff=0)" in src
    assert "activebackground=theme.COLOR_PRIMARY," not in src
    assert "activebackground=theme.COLOR_PRIMARY_SOFT" in src


def test_console_is_always_available():
    """控制台不依赖可用出口：没有节点也要能进去看设置与公开源。"""
    from ui.actions import action_states
    st = action_states(busy=False, fetching=False, checking=False, total=0,
                       pending=0, dead=0, selected=0, server_running=False,
                       system_proxy_on=False)
    assert st["console"] == (True, "")


def test_open_console_starts_listener_without_exit():
    src = _read("ui/main_window.py")
    body = src[src.index("def _open_console"):]
    body = body[:body.index("def _start_watchdog")]
    assert "_start_server()" in body, "没有出口时也要能把监听拉起来"
    assert "暂无可用出口" in body, "要如实说明当前没有出口，而不是假装已连通"


def test_round_rect_draws_a_real_outline():
    """圆角矩形的描边必须是算出来的轮廓，不能交给 Tk 的平滑样条。

    早先 `smooth` 打开 + 四个角点，只有描边没有填充时（禁用态）整条边被样条
    重插值，截图里只剩顶上一条线，读起来像边框被切断。
    """
    src = _read("ui/style.py")
    body = src[src.index("def _round_rect"):]
    body = body[:body.index("def _token")]
    code = "\n".join(ln for ln in body.splitlines() if not ln.strip().startswith(("早先", "平滑", "#")))
    assert "smooth=False" in code, "圆角矩形必须使用精确多边形成边"
    assert "smooth=True," not in code, "默认的平滑样条会把描边画歪"
    assert "math.cos" in code and "math.sin" in code, "圆角要按四分之一圆逐点算出"


def test_topbar_controls_have_a_full_height_band():
    """顶栏 48 像素里先扣掉分隔线，控件才有整块可站的地方。

    以前按钮按 9 + 30 + 9 塞进 48，正好比可用高度多 1 像素，底边描边被切掉。
    """
    src = _read("ui/main_window.py")
    body = src[src.index("def _build_ui"):]
    body = body[:body.index("_view_home = self._build_view_home")]
    assert body.index("TermLine(top).pack") < body.index("topbar.pack("), \
        "分隔线必须先占位，控件装进它上方的 bar 里"
    assert "height=48" in body and "top.pack_propagate(False)" in body
    assert 'RoundedButton(topbar, "退出"' in src
    assert 'RoundedButton(topbar, "恢复"' in src
    assert "pady=9" not in body, "顶栏不要再靠写死留白对齐"


def test_toolbar_grouping_uses_space_not_a_hairline():
    """工具条分组用留白：1 像素竖线同色于按钮描边，容易被读成被切断的边框。"""
    src = _read("ui/main_window.py")
    body = src[src.index("    def _vsep"):]
    body = body[:body.index("    # ---------------- 表格")]
    assert "width=px(8)" in body
    assert "COLOR_BORDER" not in body, "分隔不要再画与边框同色的竖线"


def test_text_bearing_containers_derive_height_from_font():
    """带字的定高容器必须按字体行高算高度，不能写死像素。

    写死 30 / 32 / 48 在 100% 缩放下刚好，到 150% 就把字和描边一起切掉。
    """
    style = _read("ui/style.py")
    btn = style[style.index("class RoundedButton"):style.index("class StatusBar")]
    assert 'height=None' in btn, "按钮高度不该写死默认像素值"
    assert 'metrics("linespace")' in btn, "按钮高度要按行高推导"
    status = style[style.index("class StatusBar"):]
    status = status[:status.index("def set_dot")]
    assert 'metrics("linespace")' in status, "状态栏高度要按行高推导"
    assert "height=32" not in status, "状态栏不该写死 32 像素"

    win = _read("ui/main_window.py")
    boot = win[win.index("def _build_ui"):]
    boot = boot[:boot.index("_view_home = self._build_view_home")]
    assert "top.configure(height=need + 19)" in boot, "顶栏高度要按控件实际需要算"


def test_no_smoothed_outline_left_in_desktop_ui():
    """整个桌面 UI 里都不该再用平滑样条画描边：它会静默把直边带出画布。"""
    import glob
    for path in glob.glob(str(ROOT / "ui" / "*.py")):
        src = Path(path).read_text(encoding="utf-8")
        code = "\n".join(ln for ln in src.splitlines()
                         if not ln.strip().startswith(("#", "早先", "平滑")))
        assert "smooth=True," not in code, f"{Path(path).name} 里还有平滑样条描边"


def test_table_row_height_follows_the_font():
    """树表行高必须跟着行高走，写死 32 会把放大后的字上下切掉。"""
    src = _read("ui/style.py")
    assert 'rowheight=32)' not in src, "树表行高不该写死 32 像素"
    assert "_row_h = max(32, tkfont.Font(font=f).metrics(\"linespace\") + 14)" in src
    assert "rowheight=_row_h)" in src


# ---------- 描边 / 线条 / 生命周期（v3.17.13 起） ----------

def _contrast(a: str, b: str) -> float:
    def lum(h):
        h = h.lstrip("#")
        v = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
        v = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in v]
        return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2]
    la, lb = lum(a), lum(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def test_control_outlines_use_the_strong_border():
    """能点的控件与容器，描边一律用 border_strong。

    border 只留给分隔线：浅色主题下 #E2E5EA 与白底的对比只有 1.26，1 像素描边
    在截图里几乎不存在，用户看到的就是「边框不全」。
    """
    import glob
    for path in glob.glob(str(ROOT / "ui" / "*.py")):
        for ln in Path(path).read_text(encoding="utf-8").splitlines():
            for opt in ("highlightbackground=", "highlightcolor=", "bordercolor="):
                if opt in ln and "COLOR_BORDER" in ln:
                    assert "COLOR_BORDER_STRONG" in ln, f"{Path(path).name}: {ln.strip()}"
    from ui.state_spec import DISABLED
    assert DISABLED["border"] == "border_strong"


def test_edge_token_is_visible_on_both_themes():
    """结构描边必须看得见，且比分隔线重一档（层次不能反）。"""
    from ui.tokens import THEME_TOKENS as THEMES
    for name in ("dark", "light"):
        pal = {k[len("COLOR_"):]: v for k, v in THEMES[name].items()
               if k.startswith("COLOR_")}
        edge = _contrast(pal["BORDER_STRONG"], pal["SURFACE"])
        hair = _contrast(pal["BORDER"], pal["SURFACE"])
        assert edge >= 1.5, f"{name} 结构描边对比度只有 {edge:.2f}，1px 描边会看不见"
        assert edge >= hair, f"{name} 结构描边比分隔线还淡"


def test_pixel_geometry_scales_with_dpi():
    """像素尺寸不许写死 1：200% 缩放下 1px 描边只剩半个视觉像素。"""
    import glob
    for path in glob.glob(str(ROOT / "ui" / "*.py")):
        name = Path(path).name
        for ln in Path(path).read_text(encoding="utf-8").splitlines():
            assert "highlightthickness=1" not in ln, f"{name}: {ln.strip()}"
            assert not ("height=1," in ln and "bg=" in ln), f"{name}: {ln.strip()}"
    style = _read("ui/style.py")
    assert "def px(" in style and "def ui_scale(" in style


def test_late_ui_callbacks_survive_a_closed_dialog():
    """后台线程收尾时窗口可能已被关掉：不许再摸已销毁的控件。

    实机报过 TclError: invalid command name
    "...!toplevel.!frame.!frame2.!roundedbutton2"，来源就是诊断跑完回填按钮。
    """
    win = _read("ui/main_window.py")
    body = win[win.index("def _run_diagnostic"):]
    body = body[:body.index("def _diagnostic_body")]
    assert "dlg.after(80, pump)" not in body, "定时收结果必须走 after_alive"
    assert "after_alive(dlg, 80, pump)" in body
    assert "after_alive(dlg, 0, _finish)" in body
    assert "if not alive(dlg):" in body
    style = _read("ui/style.py")
    btn = style[style.index("class RoundedButton"):style.index("class StatusBar")]
    for meth in ("def _render", "def set_text", "def set_enabled", "def rebuild"):
        seg = btn[btn.index(meth):]
        seg = seg[:seg.index("def ", 10)]
        assert "alive(self)" in seg, f"{meth} 缺少控件存活守卫"


def test_destroyed_widget_races_are_not_reported_as_errors():
    """关窗瞬间的 TclError 不该被记成「内部失败」吓用户一跳。"""
    src = _read("main.py")
    assert "invalid command name" in src
    assert "application has been destroyed" in src
    body = src[src.index("def _tk_exception"):]
    body = body[:body.index("root.report_callback_exception")]
    assert body.index("invalid command name") < body.index("errlog.record"), \
        "竞态要在记录之前就返回"


def test_disabled_style_follows_the_button_shape():
    """禁用态只给「有底色的按钮」加空心框，工具类 ghost 只降文字。

    一律加框时，能点的「导入」没有框、不能点的「清理失效」有框，
    点得动的那一个反而像漏了边框。
    """
    src = _read("ui/style.py")
    body = src[src.index("def _render"):]
    body = body[:body.index("def _on_enter")]
    assert 'ghost = self.kind == "ghost"' in body
    assert 'outline="" if ghost else' in body
