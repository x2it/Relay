# -*- coding: utf-8 -*-
"""信息架构守卫：把 docs/03 的硬规则变成断言，防止再退化成"拼凑感"。

不需要 Tk（只做源码结构断言），可在 CI/无显示环境跑。
"""
import io
import os
import re
import unicodedata

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UI = os.path.join(ROOT, "ui")


def _read(name):
    return io.open(os.path.join(UI, name), encoding="utf-8").read()


def test_no_collection_name_as_top_level_row():
    """一级行禁止出现「设置」这类集合名（配置页每一行都必须是功能域）。"""
    src = _read("main_window.py")
    block = src[src.index("items = ["):src.index("for i, (title, desc, cmd) in enumerate(items)")]
    assert '("设置"' not in block
    assert "设置" not in block, block


def test_config_rows_are_domains_with_effect_note():
    """每个一级行都要有「改什么 · 何时生效」的副标题。"""
    src = _read("main_window.py")
    block = src[src.index("items = ["):src.index("for i, (title, desc, cmd) in enumerate(items)")]
    titles = re.findall(r'\("([^"]+)",\s*"', block)
    # 一级行的顺序即产品叙事顺序：先监听、再选路、再订阅与来源，外观放最后
    # 「订阅源」与「分发」是一件事的两端（读别人的、让别人读你的），相邻摆放。
    # 功能名统一用「分发」，「对外供应」只作解释句（Web 导航、CLI、帮助里都写「分发」）。
    assert titles[:4] == ["本地代理", "验证与选路", "订阅源", "分发"], titles
    assert titles == ["本地代理", "验证与选路", "订阅源", "分发",
                      "界面外观", "公开源", "分流规则", "启动与键盘"], titles
    assert "分流规则" in titles and "公开源" in titles
    for desc in re.findall(r'"[^"]*?·\s*[^"]*?"', block):
        assert ("生效" in desc) or ("重启" in desc), desc


def test_dialog_titles_equal_top_level_rows():
    """二级对话框标题必须与一级行标题一字不差。"""
    dialogs = _read("dialogs.py")
    for cls, title in (("ListenDialog", "本地代理"),
                       ("RoutingDialog", "验证与选路"),
                       ("AppearanceDialog", "界面外观")):
        seg = dialogs[dialogs.index("class %s(_PrefsDialog):" % cls):]
        seg = seg[:seg.index("class ", 10)] if "class " in seg[10:] else seg
        assert 'TITLE = "%s"' % title in seg, cls


def test_fields_do_not_cross_domains():
    """监听域不得持有阈值/主题字段，外观域不得持有监听字段。"""
    dialogs = _read("dialogs.py")
    def body(cls):
        seg = dialogs[dialogs.index("class %s(_PrefsDialog):" % cls):]
        nxt = seg.find("\nclass ", 10)
        return seg if nxt < 0 else seg[:nxt]

    listen = body("ListenDialog")
    assert "max_latency_ms" not in listen and "theme" not in listen
    routing = body("RoutingDialog")
    assert "local_port" not in routing and "auth_token" not in routing
    appearance = body("AppearanceDialog")
    assert "local_host" not in appearance and "max_latency_ms" not in appearance


def test_glyph_policy():
    """界面源码里只允许 5 类角色字符，其余符号一律算缺陷。

    ✓ 不在其中：桌面自检写「通过 · …」文字，图形端的对勾是图标（SVG），
    两者都不需要在字符串里出现这个字符。
    """
    allowed = set("●○›‹▾↑↓·©")
    bad = []
    for name in os.listdir(UI):
        if not name.endswith(".py"):
            continue
        src = _read(name)
        # 只看字符串字面量里的符号，注释/docstring 不参与
        for m in re.finditer(r'"([^"\n]{1,80})"|\'([^\'\n]{1,80})\'', src):
            lit = m.group(1) or m.group(2)
            for ch in lit:
                if ch in allowed:
                    continue
                # 只抓"图形符号"：So/Sk/Sm 与箭头/框线区，汉字(So 之外)不算
                cat = unicodedata.category(ch)
                if ord(ch) < 128:
                    continue
                if cat in ("So", "Sk", "Sm") or 0x2190 <= ord(ch) <= 0x2BFF:
                    bad.append((name, ch, lit))
    assert not bad, bad[:10]


def test_help_button_is_text_only():
    src = _read("main_window.py")
    assert '"帮助"' in src
    assert '"? 帮助"' not in src


def test_version_single_source():
    """Web API 与窗口共用 config.APP_VERSION。"""
    api = io.open(os.path.join(ROOT, "console", "api.py"), encoding="utf-8").read()
    assert "from config import APP_VERSION as VERSION" in api


def test_conf_rows_are_domains_not_actions():
    """配置页一级行只放配置域：动作型入口（与首页工具栏同名的命令）只能出现在一处。

    v3.3.3 前「订阅导入」同时出现在首页工具栏与配置页第一级，两处都调
    _on_import_subscription，点进去是同一个对话框，同一动作两个一级入口，
    违反「配置页每行是一个配置域」的契约。
    """
    src = _read("main_window.py")
    conf = src.split("def _build_view_conf", 1)[1].split("def ", 1)[0]
    items = conf.split("items = [", 1)[1].split("]", 1)[0]
    for action in ("订阅导入", "抓取节点", "验证全部", "快速开始", "启动本地代理", "导入", "导出"):
        assert f'"{action}"' not in items, f"配置页一级行不应出现动作「{action}」"
    # 动作的唯一入口留在首页工具栏
    assert '"订阅导入"' in src and "self._on_import_subscription" in src


def test_conf_page_provides_subscription_domain():
    """配置页必须有「订阅源」这个配置域，且主界面的「配置 · X」引用都指向真实一级行。"""
    src = _read("main_window.py")
    conf = src.split("def _build_view_conf", 1)[1].split("def ", 1)[0]
    items = conf.split("items = [", 1)[1].split("]", 1)[0]
    titles = re.findall(r'\("([^"]+)",', items)
    assert "订阅源" in titles, titles
    # 文案里出现的「配置 · X」必须是一级行，否则就是指向不存在页面的假文案
    for ref in re.findall(r"「配置 · ([^」]+)」", src):
        assert ref in titles, f"文案引用了不存在的配置域「{ref}」"
