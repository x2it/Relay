# -*- coding: utf-8 -*-
"""界面回调传参的静态守卫。

真实事故（v3.12.1 真机 errors.log）：
`ui.callback TypeError: Misc.configure() takes from 1 to 2 positional arguments but 3 were given`。
来源是 `self._ui_async(self.prog_lbl.configure, "text", "…")`：`_ui_async(fn, *args)`
会把参数原样展开成 `configure("text", "…")`，而 Tk 的 `configure` 只接受关键字参数。
后果是「出口不通 → 自动重新验证节点」这一步静默失败，用户只看到界面卡住。
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_ui_async_never_passes_positional_configure():
    src = (ROOT / "ui/main_window.py").read_text(encoding="utf-8")
    bad = re.findall(r"_ui_async\(\s*[^\n]*\.configure\s*,", src)
    assert not bad, f"configure 只能接关键字参数，不能这样交给 _ui_async：{bad}"


def test_ui_callback_errors_carry_a_location():
    """异常写盘要带文件:行，否则日志里只有一句话，查不到是哪一行。"""
    src = (ROOT / "main.py").read_text(encoding="utf-8")
    body = src[src.index("def _tk_exception("):]
    body = body[:body.index("root.report_callback_exception")]
    assert "extract_tb" in body
    assert "errlog.record(exc, \"ui.callback\", spot)" in body
