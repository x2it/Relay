# -*- coding: utf-8 -*-
"""Web 控制台前端静态审计：把「肉眼能看出、但 CI 抓不到」的破版挡在提交前。

这些是真实踩过的坑，每一条都对应一次线上事故或用户投诉：
  ① 启动期引用了不存在的函数 → 整个 boot 序列中断，控制台一片空白
  ② 用了浏览器原生 prompt/confirm → 移动端系统样式，与主题割裂、按钮文案写不了后果
  ③ 节点表格 td 没有 data-label → 移动端转成卡片列表后列名全丢
  ④ 用了 Unicode 符号或字母缩写当图标 → 与 assets/icons 体系脱节
  ⑤ 移动端导航项可能被压成竖排（缺 white-space: nowrap）
"""
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB = os.path.join(ROOT, "console", "web")


def _read(name):
    with open(os.path.join(WEB, name), "r", encoding="utf-8") as f:
        return f.read()


def test_boot_has_no_undefined_handler():
    """boot 里不能引用未定义的函数——否则启动序列中断，页面全白。"""
    js = _read("app.js")
    boot = js.split("(function boot()")[1]
    for fn in ("addFeed", "addSource"):
        assert fn not in boot, (
            f"boot 里仍引用 {fn}，但该函数已不存在。"
            f"内联表单的绑定在 bindSourceActions() 里，boot 不要再重复绑。")


def test_no_native_dialogs():
    """禁止原生 prompt/confirm/alert：移动端系统样式，且按钮写不了后果。"""
    js = _read("app.js")
    for pat in (r"\bwindow\.prompt\s*\(", r"\bwindow\.confirm\s*\(",
                r"(?<![.\w])confirm\s*\(", r"(?<![.\w])alert\s*\(",
                r"\bwindow\.alert\s*\("):
        m = re.search(pat, js)
        assert not m, f"仍有原生弹窗：{m.group(0) if m else pat}（改用 dlg() / confirmDanger()）"


def test_node_table_cells_have_labels():
    """节点表格每个数据 td 要带 data-label，移动端卡片化时用它显示列名。

    两类 td 不需要标签：空状态行（colspan 整行）与勾选列（.cb，标签另行处理）。
    """
    js = _read("app.js")
    seg = js.split("function renderNodes()")[1].split("function updateBulk()")[0]
    tds = re.findall(r"<td(?![^>]*data-label)[^>]*>", seg)
    bad = [t for t in tds if "colspan" not in t and 'class="cb"' not in t]
    assert not bad, f"节点表格有 {len(bad)} 个数据 td 缺 data-label：{bad[:3]}"


def test_icons_come_from_sprite_only():
    """图标只走 sprite：页面与 JS 都不许再有内联手写 svg path。"""
    html = _read("index.html")
    assert "<symbol id=\"i-" in html, "index.html 应内联 sprite"
    # sprite 之外不许再有内联 <svg><path>
    body = html.split("<!-- relay-sprite:end -->")[-1]
    assert "<path" not in body, "sprite 之外出现内联 path，图标应统一走 sprite"
    js = _read("app.js")
    assert "<path" not in js, "app.js 出现内联 path，图标应统一用 icon()"


def test_no_letter_abbreviation_icons():
    """格式卡片图标不再用字母缩写（C/Sg/Sb/QX…）——那是设计语言里最刺眼的不一致。"""
    js = _read("app.js")
    m = re.search(r"const FMT_ICON\s*=\s*\{[^}]*'[A-Za-z0-9]{1,3}'", js)
    assert not m, f"格式图标仍是字母缩写：{m.group(0) if m else ''}"


def test_mobile_nav_cannot_wrap_vertically():
    """移动端导航项必须 nowrap 且不被压缩，否则文字会逐字竖排。"""
    css = _read("style.css")
    mobile = css.split("@media (max-width: 720px)")[1]
    assert "white-space: nowrap" in mobile, "移动端导航缺 white-space: nowrap"
    assert "flex: 0 0 auto" in mobile, "移动端导航缺 flex: 0 0 auto（会被压缩成竖排）"


def test_sprite_is_hidden():
    """内联 sprite 必须不参与布局，否则会按默认尺寸把整页撑出横向滚动。"""
    css = _read("style.css")
    assert ".relay-sprite" in css, "缺 .relay-sprite 隐藏规则"


def test_tokens_are_shared_not_duplicated():
    """颜色只能来自 tokens.css，style.css 不得再硬编码一套色板。"""
    css = _read("style.css")
    assert '@import url("tokens.css")' in css, "style.css 应引入 tokens.css"
    assert not re.search(r"--pri\s*:", css), "style.css 仍定义 --pri，色板会与令牌漂移"
    assert not re.search(r"--fg\s*:", css), "style.css 仍定义 --fg，色板会与令牌漂移"


def test_icons_have_no_unicode_glyphs():
    """Unicode 符号当图标（✓ ○ ✕ ↗ ·）是四端不一致的根源，禁止。"""
    js = _read("app.js")
    for ch in ("✓", "○", "✕", "↗"):
        # 只允许出现在纯文案里，不允许出现在 HTML 标记片段中
        for m in re.finditer(re.escape(ch), js):
            ctx = js[max(0, m.start() - 30):m.start() + 30]
            assert not ("<span" in ctx or "class=" in ctx), f"HTML 里出现字符图标 {ch}"


def test_dialog_system_exists():
    """必须有统一对话框组件，且按钮文案能写清后果。"""
    js = _read("app.js")
    assert "function dlg(" in js, "缺统一对话框组件 dlg()"
    assert "function confirmDanger(" in js, "缺危险操作确认组件 confirmDanger()"
    css = _read("style.css")
    assert ".dlg-backdrop" in css and ".dlg-foot" in css, "缺对话框样式"


def test_platform_credential_is_accepted():
    """云端部署：平台网关校验过的 sharecode 必须被 Relay 认下。

    线上 401 的根因就是双重鉴权——平台已经校验过，Relay 又要一套口令，
    用户从分享链接进来第一件事是被要求输一个他根本不知道在哪的口令。
    """
    import os
    os.environ["RELAY_PUBLIC_ACCESS_QUERY"] = "sharecode=TESTCRED123"
    try:
        from console.api import ConsoleApp
        app = ConsoleApp(settings={"token": "relay-internal-token"})
        try:
            # 带平台凭据 → 放行（查询串形式）
            r = app.handle("GET", "/api/v1/meta", {"sharecode": ["TESTCRED123"]},
                           b"", {}, peer="203.0.113.9")
            assert r.status != 401, "平台凭据应被接受，却返回 401"
            # 带平台凭据 → 放行（请求头形式：发布平台网关会剥离查询串）
            r_h = app.handle("GET", "/api/v1/meta", {},
                             b"", {"x-wb-share-code": "TESTCRED123"}, peer="203.0.113.9")
            assert r_h.status != 401, "网关头里的平台凭据应被接受，却返回 401"
            # 网关还会注入自己的 authorization 头：不能因为它先占住凭据位置，
            # 就把平台凭据挤掉（这是线上 401 的真实成因）
            r_gw = app.handle("GET", "/api/v1/meta", {},
                              b"", {"x-wb-share-code": "TESTCRED123",
                                   "authorization": "Bearer gateway-injected-token"},
                              peer="203.0.113.9")
            assert r_gw.status != 401, \
                "网关注入的 authorization 头不应挤掉平台凭据（线上 401 的成因）"
            # 错误凭据 → 拒绝
            r2 = app.handle("GET", "/api/v1/meta", {"sharecode": ["WRONG"]},
                            b"", {}, peer="203.0.113.9")
            assert r2.status == 401, f"错误凭据应被拒绝，却返回 {r2.status}"
            # 正确 token → 放行（本地直连场景不受影响）
            r3 = app.handle("GET", "/api/v1/meta", {"token": ["relay-internal-token"]},
                            b"", {}, peer="203.0.113.9")
            assert r3.status != 401, "本机 token 仍应有效"
        finally:
            app.dispose()
    finally:
        os.environ.pop("RELAY_PUBLIC_ACCESS_QUERY", None)


def test_no_platform_credential_keeps_token_required():
    """没配平台凭据时，行为不变：非本机必须带 token。"""
    import os
    os.environ.pop("RELAY_PUBLIC_ACCESS_QUERY", None)
    from console.api import ConsoleApp
    app = ConsoleApp(settings={"token": "relay-internal-token"})
    try:
        r = app.handle("GET", "/api/v1/meta", {}, b"", {}, peer="203.0.113.9")
        assert r.status == 401, "无凭据的外部请求应被拒绝"
        r2 = app.handle("GET", "/api/v1/meta", {}, b"", {}, peer="127.0.0.1")
        assert r2.status != 401, "本机访问不应被拦"
    finally:
        app.dispose()


def test_frontend_forwards_platform_credential():
    """前端必须把 sharecode 带上，否则服务端认了也收不到。"""
    js = _read("app.js")
    assert "platformCredential" in js, "前端未实现平台凭据读取"
    seg = js.split("function withToken(")[1].split("}")[0]
    assert "sharecode" in seg, "withToken 未附带 sharecode"


def test_grid_columns_can_shrink():
    """grid 的列必须允许收缩到内容宽度以下。

    `1fr` 的隐含 min-width 是 auto，列不会比内容窄——长文本（订阅地址）
    会把整列撑宽，卡片随之溢出屏幕右边界。必须写 minmax(0, 1fr)。
    """
    css = _read("style.css")
    import re
    # 所有 grid-template-columns 里的 1fr 都应写成 minmax(0, 1fr)
    bad = []
    for m in re.finditer(r"grid-template-columns:\s*([^;]+);", css):
        val = m.group(1)
        # 去掉 repeat(n, ...) 内部的写法后再找裸露的 1fr
        if re.search(r"(?<!minmax\(0,\s)(?<!,\s)\b1fr\b", val.replace("minmax(0, 1fr)", "MINMAX")):
            if "MINMAX" in val:
                # 检查是否还有未包裹的 1fr
                rest = val.replace("minmax(0, 1fr)", "").replace("MINMAX", "")
                if re.search(r"\b1fr\b", rest):
                    bad.append(val.strip())
            else:
                bad.append(val.strip())
    assert not bad, f"这些 grid 列不能收缩到内容以下（会撑破页面）：{bad}"


def test_cloud_serve_defaults_to_real_nodes_not_demo():
    """线上部署默认必须是真实节点，不能注入演示假节点。

    演示池（_demo_nodes）是 48 个假节点，IP 形如 10.x.x.x、密码形如 pw0。
    真实部署若混进假节点，用户看到「48 节点 / 36 可用」会误以为自己的
    付费订阅已经生效——这正是之前「把有效的做成无效」的观感来源。

    所以：cloud_serve.py 里 RELAY_CLOUD_DEMO 的默认值必须是 "0"，
    读回时的默认值也必须是 "0"（环境变量为空串时不得回落到演示池）。
    """
    import re as _re
    src = open(os.path.join(ROOT, "cloud_serve.py"), "r", encoding="utf-8").read()
    sets = _re.findall(r'setdefault\(\s*"RELAY_CLOUD_DEMO"\s*,\s*"(\w+)"\s*\)', src)
    assert sets, "找不到 RELAY_CLOUD_DEMO 的 setdefault"
    assert all(v == "0" for v in sets), \
        f"RELAY_CLOUD_DEMO 默认值必须是 0（真实节点），实际 {sets}"
    gets = _re.findall(r'os\.environ\.get\(\s*"RELAY_CLOUD_DEMO"\s*,\s*"(\w+)"\s*\)', src)
    assert gets, "找不到 RELAY_CLOUD_DEMO 的 get"
    assert all(v == "0" for v in gets), \
        f"RELAY_CLOUD_DEMO 读取时的默认值必须是 0，实际 {gets}"


def test_demo_nodes_are_never_mixed_into_real_pool():
    """真实模式的节点池里不允许出现 source=demo 的节点。"""
    from console.api import build_default_app
    app = build_default_app(demo=False)
    try:
        assert not app.demo, "demo=False 时 app.demo 不应为 True"
        nodes = app.pool.all()
        demo_nodes = [n for n in nodes if (n.get("source") or "") == "demo"]
        assert not demo_nodes, f"真实池里混进了 {len(demo_nodes)} 个演示节点"
    finally:
        app.dispose()
