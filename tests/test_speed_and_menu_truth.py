# -*- coding: utf-8 -*-
"""速度列不许恒为「未测得」，右键不许弹不出来，双击不许被覆盖。

三条都是用户亲眼见到的现象：
- 网络明明能用，35 个节点「速度」全是「未测得」——内核验证路径根本没测速；
- 右键点下去没菜单——菜单项按文案找，文案改了就成了 TclError；
- 双击表头跑去锁节点——`<Double-1>` 绑了两次，后一次把分区判断覆盖了。
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _read(*parts) -> str:
    return ROOT.joinpath(*parts).read_text(encoding="utf-8")


def test_engine_path_really_measures_speed():
    src = _read("core", "checker.py")
    body = src.split("def _check_via_engine", 1)[1].split("def _check_encrypted", 1)[0]
    assert "measure_via_socks" in body
    # 必须在引擎 stop 之前测：端口一停就测不了
    assert body.index("measure_via_socks") < body.rindex("stop()")


def test_socks_speed_measurement_exists():
    src = _read("core", "speedtest.py")
    assert "def measure_via_socks" in src
    assert "def _socks5_connect" in src
    # 走 SOCKS5 CONNECT，不引第三方依赖
    assert "import socks" not in src and "import PySocks" not in src


def test_right_click_uses_index_not_label():
    src = _read("ui", "main_window.py")
    assert "MENU_ITEM_RESTORE = 1" in src
    body = src.split("def _on_right_click", 1)[1].split("def ", 1)[0]
    assert "entryconfigure(MENU_ITEM_RESTORE" in body
    # 例外必须吞掉：菜单项缺失不该让右键彻底不响应
    assert "except Exception" in body


def test_double_click_is_bound_once():
    src = _read("ui", "main_window.py")
    assert src.count('bind("<Double-1>"') == 1


def test_scroll_host_hides_bar_when_content_fits():
    src = _read("ui", "main_window.py")
    body = src.split("def _scroll_host", 1)[1].split("def _build_view_conf", 1)[0]
    assert "pack_forget()" in body
    # 滚轮只在指针位于本容器内时生效
    assert "winfo_containing" in body
    # 只看真实调用，注释里解释「为什么弃用 bind_all」不算
    code = "\n".join(line for line in body.splitlines()
                     if not line.strip().startswith("#"))
    code = re.sub(r'"""[\s\S]*?"""', "", code)
    assert "bind_all" not in code
