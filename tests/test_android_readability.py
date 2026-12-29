# -*- coding: utf-8 -*-
"""节点页的可读性守卫：菜单不许回到「左名右注」的挤行式，行内标注不许挤成一行。

真实反馈：菜单里动作名在左、说明在右，说明 10sp 折成两三行，和左边的名字错位，
看不到「谁是谁」；代理行把仅 HTTP、证书异常、G/Y/F、失败原因全塞在第二行，
窄屏后半截被裁掉。这两件事都靠版式保证，不靠文案自觉。
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCREEN = ROOT / "android/app/src/main/java/com/freeproxy/app/ui/screens/ProxyListScreen.kt"


def _src() -> str:
    return SCREEN.read_text(encoding="utf-8")


def test_menu_items_are_stacked_not_left_name_right_note():
    s = _src()
    menu = s[s.index("private fun TerminalMenu("):s.index("private fun TDivider()")]
    # 两行式：动作名与说明各自一行，都从左边起
    assert "Column(" in menu, "菜单项必须是纵向两行布局"
    assert "Spacer(Modifier.weight(1f))" not in menu, "说明不许再靠 weight 顶到右边"
    assert "maxLines = 2" in menu, "说明最多两行，超出用省略号，不许无限折行"
    # 底部弹层：宽度跟屏幕走；仍是下拉时必须至少 300dp
    assert "fillMaxWidth()" in menu or (
        re.search(r"\.width\((\d+)\.dp\)", menu)
        and int(re.search(r"\.width\((\d+)\.dp\)", menu).group(1)) >= 300
    ), "菜单要么铺满屏宽，要么至少 300dp，中文说明需要位置"
    assert "lineHeight" in menu, "中文行高必须显式给，默认行距会把两行挤在一起"


def test_action_sheet_rows_use_the_same_stacked_layout():
    """长按操作单与「⋯」菜单同一套版式：名字在上、说明在下，说明最多两行。"""
    s = _src()
    blk = s[s.index("private fun SheetAction("):]
    end = blk.find("\n@Composable", 10)
    blk = blk[:end] if end > 0 else blk
    assert "Column(" in blk, "操作单也要两行式"
    assert "maxLines = 2" in blk, "说明最多两行，不许一行省略号砍掉整句"


def test_menu_groups_follow_the_workflow():
    s = _src()
    for title in ("抓取", "验证", "测量", "清理", "导入导出", "危险操作"):
        assert f'TerminalGroup("{title}"' in s, f"缺少分组「{title}」"
    # 一组最多四个动作，再多眼睛就没有落脚点
    for block in re.finditer(r'TerminalGroup\("([^"]+)", listOf\((.*?)\n\s*\)\),', s, re.S):
        n = block.group(2).count("TAction(")
        assert n <= 4, f"分组「{block.group(1)}」有 {n} 个动作，超过四个就该再分"


def test_action_descriptions_fit_one_line_each():
    """说明一句话说完：超过 22 个汉字的会在 304dp 里折行，读起来又散。"""
    s = _src()
    for cmd, desc in re.findall(r'TAction\("([^"]+)", "([^"]*)"\)', s):
        plain = re.sub(r"\$\{[^}]*\}", "N", desc)
        assert len(plain) <= 22, f"「{cmd}」的说明 {len(plain)} 字，太长：{desc}"


def test_row_marks_live_on_their_own_wrapping_line():
    s = _src()
    row = s[s.index("private fun ProxyRow("):]
    row = row[:row.index("private fun MenuDivider(")]
    assert "FlowRow(" in row, "行内标注必须放在可换行的 FlowRow 里，避免窄屏被裁"
    # 异常标注不许再写进「地区 · 延迟 · 速度」那一行
    line2 = row[row.index("// 行 2：延迟"):row.index("// 行 3：")]
    for mark in ("仅 HTTP 明文", "证书异常", "可达"):
        assert mark not in line2, f"「{mark}」应当移到第三行，不要挤在地区延迟那一行"
    assert "maxLines = 1" in row, "行 1 与标注不许折行，折行会把卡片撑成三四种高度"
