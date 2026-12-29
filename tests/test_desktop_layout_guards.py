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
