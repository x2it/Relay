# -*- coding: utf-8 -*-
"""跨端一致性与「无假链接 / 无假描述」守卫（docs/05）。

不需要 Tk 或 Android SDK，只做源码结构断言，可在 CI 直接跑。
"""
import io
import os
import re

import config

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ANDROID = os.path.join(ROOT, "android", "app", "src", "main")
WEB = os.path.join(ROOT, "console", "web")
DOCS = os.path.join(ROOT, "docs")


def _read(*parts):
    with io.open(os.path.join(*parts), encoding="utf-8") as f:
        return f.read()


def _android_sources():
    out = []
    for base, _, files in os.walk(os.path.join(ANDROID, "java")):
        for name in files:
            if name.endswith(".kt"):
                out.append(os.path.join(base, name))
    return out


def test_version_single_source():
    """桌面 / Web / CLI / MCP / Android 版本号必须一致，且 Android 无硬编码旧版本。"""
    ver = config.APP_VERSION
    gradle = _read(ROOT, "android", "app", "build.gradle.kts")
    assert f'versionName = "{ver}"' in gradle
    readme = _read(ROOT, "README.md")
    assert readme.count(f"v{ver}") >= 2
    for path in _android_sources():
        src = io.open(path, encoding="utf-8").read()
        assert 'appVersion = "2.0.0"' not in src, path
        assert 'VERSION = "v2.0.0"' not in src, path


def test_android_no_ascii_pseudo_glyphs_or_question_marks():
    """docs/03 字形政策：禁止 ASCII 伪图标与 ?? 地区占位。"""
    banned = ("[ ]", "[○]", "[●]", "[HOME]", "[LIST]", "[CONF]",
              "> proxy list", "[SCAN]", '"??"')
    for path in _android_sources():
        src = io.open(path, encoding="utf-8").read()
        for token in banned:
            assert token not in src, f"{path} 含禁用占位 {token}"


def test_docs_index_complete_and_unique():
    """docs/README.md 必须覆盖全部文档，且编号不重复。"""
    index = _read(DOCS, "README.md")
    files = sorted(f for f in os.listdir(DOCS) if f.endswith(".md") and f != "README.md")
    for f in files:
        assert f"({f})" in index, f"文档索引缺失 {f}"
    nums = [f[:2] for f in files]
    assert len(nums) == len(set(nums)), "文档编号重复"


def test_web_uses_ui_prefix_for_all_assets_and_apis():
    """Web 前端一律使用 /ui 前缀，避免子路径挂载时样式与脚本加载失败。

    样式表、图标 sprite、图标清单已由 tools/gen_tokens.py 内联进 index.html
    （外链在发布平台网关后会被 403，且部分 WebView 不渲染外链 sprite），
    所以断言从「必须有外链样式」改为「资源引用要么内联、要么带 /ui 前缀」。
    """
    html = _read(WEB, "index.html")
    js = _read(WEB, "app.js")
    for token in ('href="/style.css"', 'src="/app.js"', 'href="/pac"',
                  'href="/api/', "('/api/", '"/api/', '`/api/'):
        assert token not in html, f"index.html 仍含根路径 {token}"
        assert token not in js, f"app.js 仍含根路径 {token}"
    # /go 是代理侧的真实路由（不挂在控制台目录下），必须用根路径；
    # 旧写法 /ui/go 只是靠服务端剥前缀才认，书签与外部链接都会显得像 404。
    assert "/ui/go" not in js, "app.js 不该再生成 /ui/go 链接"
    assert "/ui/go" not in html, "index.html 不该再写 /ui/go 链接"
    # 仍走网络的脚本必须带 /ui 前缀
    assert "'/ui/app.js'" in html or '"/ui/app.js"' in html
    # 样式与图标必须内联，不许外链
    assert '<link rel="stylesheet"' not in html, "样式应内联进 index.html"
    assert '<symbol id="i-' in html, "图标 sprite 应内联进 index.html"
    assert "RELAY_ICONS" in html, "图标名清单应内联进 index.html"


def test_web_no_implementation_jargon_in_ui():
    """界面不暴露内部实现术语（docs/05）。"""
    html = _read(WEB, "index.html")
    assert "Cordis 式可回滚副作用" not in html
    assert "ctx.effect(acquire, release)" not in html


def test_web_calls_match_backend_routes():
    """前端调用的每个接口都在后端注册，杜绝假链接。"""
    routes = set()
    files = [os.path.join(ROOT, "console", "api.py")]
    plugins = os.path.join(ROOT, "console", "plugins")
    for name in os.listdir(plugins):
        if name.endswith(".py"):
            files.append(os.path.join(plugins, name))
    for path in files:
        src = io.open(path, encoding="utf-8").read()
        for m, p in re.findall(r'router\.add\(\s*["\'](GET|POST|PUT|DELETE)["\']\s*,\s*["\']([^"\']+)["\']', src):
            routes.add((m, p))
        # 插件里成批注册写的是 ("GET", "/api/x", fn) 元组表，上面的字面量正则抓不到，
        # 会把正常的路由误报成「前端调用未注册」。
        for _m, _p in re.findall(r"\(\s*['\"](GET|POST|PUT|DELETE)['\"]\s*,\s*['\"](/api/[^'\"]+)['\"]", src):
            routes.add((_m, _p))

    js = _read(WEB, "app.js")
    paths = {m.group(1) for m in re.finditer(r"['\"`](/ui/api/[^'\"`?$]+)['\"`]", js)
             if "${" not in m.group(1)}
    calls = set()
    for p in paths:
        m = "GET"
        hit = re.search(re.escape(p) + r"['\"`]\s*,\s*\{\s*method:\s*['\"](GET|POST)['\"]", js)
        if hit:
            m = hit.group(1)
        calls.add((m, p[3:]))

    def _match(call_p, route_p):
        a, b = call_p.split("/"), route_p.split("/")
        return len(a) == len(b) and all(y.startswith(":") or x == y for x, y in zip(a, b))

    for m, p in calls:
        assert any(rm == m and _match(p, rp) for rm, rp in routes), f"前端调用未注册：{m} {p}"


def test_android_long_tasks_are_cancellable_and_never_stick():
    """docs/05 §8：长任务必须可真正取消、状态必复位、单条有硬超时。"""
    vm = _read(ANDROID, "java", "com", "freeproxy", "app", "ui", "ProxyListViewModel.kt")
    # 统一任务入口 + finally 复位
    assert "private fun launchTask(" in vm
    assert "finally {" in vm
    assert "busy.value = false" in vm
    # 取消必须是真正 cancel，而不是只置标志位
    assert "activeJob?.cancel()" in vm
    assert "scanCancelled" not in vm, "禁止用标志位伪装取消"
    # 单条硬超时兜底
    assert "withTimeout(HARD_TIMEOUT_MS)" in vm
    # 一次性配置读取禁止用抛异常中断 collect 的写法
    assert "throw kotlinx.coroutines.CancellationException" not in vm
    assert "withTimeoutOrNull" in vm
    # ViewModel 清理时取消在途任务
    assert "override fun onCleared()" in vm


def test_android_list_is_paginated_and_sorted_off_main_thread():
    """docs/05 §8：过滤排序不得阻塞主线程，列表必须分页。"""
    vm = _read(ANDROID, "java", "com", "freeproxy", "app", "ui", "ProxyListViewModel.kt")
    assert "withContext(Dispatchers.Default)" in vm
    assert "PAGE_STEP" in vm
    assert "fun loadMore()" in vm
    screen = _read(ANDROID, "java", "com", "freeproxy", "app", "ui", "screens", "ProxyListScreen.kt")
    assert "onLoadMore" in screen
    assert "加载更多" in screen


def test_android_no_dead_callbacks_or_fake_entries():
    """docs/05 §9：不允许「参数存在但未接线」的空实现，也不允许空注释占位入口。"""
    for path in _android_sources():
        src = io.open(path, encoding="utf-8").read()
        assert "/* Screen 内部控制" not in src, f"{path} 含空实现入口"
        assert "TODO()" not in src, f"{path} 含未实现入口"
    screen = _read(ANDROID, "java", "com", "freeproxy", "app", "ui", "screens", "ProxyListScreen.kt")
    # 危险操作必须二次确认
    assert "showClearConfirm" in screen
    assert "确认清空" in screen


def test_satisficing_bar_is_shared_across_ends():
    """docs/05 §10：目标站点与够用标准两端同口径，且必须「复用优先 + 达标即停」。"""
    from core import ready as desk

    # 桌面端
    assert set(desk.SITES) == {"google", "github", "facebook"}
    assert desk.ReadyBar().site == "google"
    src = _read(ROOT, "core", "ready.py")
    assert "ready_from_pool" in src and "stopped_early" in src
    assert "_test_connect_tunnel" in src, "站点可达必须走真实 CONNECT 隧道"

    # Android 端
    kt = _read(ANDROID, "java", "com", "freeproxy", "app", "net", "ReadyCriteria.kt")
    for token in ("enum class TargetSite", "data class ReadyBar", "meetsBar", "readyScore"):
        assert token in kt, f"Android 缺少 {token}"
    finder = _read(ANDROID, "java", "com", "freeproxy", "app", "net", "ReadyFinder.kt")
    assert "readyFromPool" in finder, "必须先复用池中达标节点"
    assert "stoppedEarly" in finder, "必须达标即停"
    assert "testTarget" in _read(ANDROID, "java", "com", "freeproxy", "app", "net", "ValidationTester.kt"), "必须按目标网址真实探测"

    # 两端默认目标一致
    assert desk.ReadyBar().site == "google"


def test_android_watchdog_maintains_ready_node():
    """docs/05 §10：连接后必须维持，失效自动换节点。"""
    wd = _read(ANDROID, "java", "com", "freeproxy", "app", "net", "ReadyWatchdog.kt")
    assert "verifyStillReady" in wd
    assert "readyFromPool" in wd
    assert "onSwitch" in wd
    home = _read(ANDROID, "java", "com", "freeproxy", "app", "ui", "HomeViewModel.kt")
    assert "startWatchdogIfNeeded" in home
    assert "stopWatchdog" in home
    assert "watchdog.stop()" in home, "ViewModel 清理时必须停止维持"


def test_ui_exposes_target_site_and_bar_settings():
    """用户必须能改目标站点与达标线，且一键入口可见。"""
    settings = _read(ANDROID, "java", "com", "freeproxy", "app", "ui", "screens", "SettingsScreen.kt")
    for token in ("够用标准", "GitHub", "Facebook", "自定义", "检测网址", "延迟上限", "速度下限", "需要几个", "连接后维持"):
        assert token in settings, f"设置页缺少 {token}"
    screen = _read(ANDROID, "java", "com", "freeproxy", "app", "ui", "screens", "ProxyListScreen.kt")
    assert "找可用" in screen, "一键找可用必须在节点页可见"
    assert "onFindReady" in screen


def test_android_has_subscription_domain_like_desktop():
    """「订阅导入」是动作，「订阅源」是配置域，两端同一套字段与动作（docs/03 §3）。

    桌面端 3.3.4 把重复入口合并成「配置 · 订阅源」；Android 必须同样具备：
    登记表（url 唯一）、刷新/停用/移除、地址脱敏，而不是只有一个导入弹窗。
    """
    java = os.path.join(ANDROID, "java", "com", "freeproxy", "app")
    ent = _read(java, "data", "model", "SubscriptionEntity.kt")
    for token in ("tableName = \"subscriptions\"", "Index(value = [\"url\"], unique = true)",
                  "nodeCount", "lastRefreshAt", "lastStatus", "lastError",
                  "fun maskUrl(", "fun guessName("):
        assert token in ent, f"SubscriptionEntity 缺少 {token}"

    dao = _read(java, "data", "db", "SubscriptionDao.kt")
    for token in ("setEnabled", "setRefreshResult", "deleteById", "observeAll"):
        assert token in dao, f"SubscriptionDao 缺少 {token}"

    db = _read(java, "data", "db", "AppDatabase.kt")
    assert "SubscriptionEntity::class" in db
    assert "MIGRATION_5_6" in db and "index_subscriptions_url" in db

    repo = _read(java, "data", "ProxyRepository.kt")
    for token in ("registerSubscription", "refreshSubscription", "refreshSubscriptions",
                  "setSubscriptionEnabled", "removeSubscription", "markSubscriptionImported"):
        assert token in repo, f"ProxyRepository 缺少 {token}"

    screen = _read(java, "ui", "screens", "SubscriptionsScreen.kt")
    # 行内动作收进「更多」菜单后，仍要求三个动作词与空态文案在页面里
    for token in ("刷新全部", '"刷新"', '"移除"', "还没有登记订阅", "DropdownMenuItem"):
        assert token in screen, f"订阅源页缺少 {token}"

    main = _read(java, "ui", "MainActivity.kt")
    assert 'composable("subscriptions")' in main, "订阅源页必须可达"
    settings = _read(java, "ui", "screens", "SettingsScreen.kt")
    assert 'TNav("订阅源"' in settings, "设置页必须有一级入口「订阅源」"
    # 配置域与动作分工：设置页不得再放导入动作
    assert 'TNav("订阅导入"' not in settings, "配置页不放动作入口"


def test_subscription_fetch_has_single_implementation():
    """订阅拉取只能有一份实现：对话框与订阅源页共用 SubscriptionFetcher。"""
    java = os.path.join(ANDROID, "java", "com", "freeproxy", "app")
    fetcher = _read(java, "discover", "SubscriptionFetcher.kt")
    assert "X509TrustManager" in fetcher
    assert "class SubscriptionFetcher" not in fetcher and "object SubscriptionFetcher" in fetcher
    dialog = _read(java, "ui", "screens", "SubscriptionImportDialog.kt")
    assert "SubscriptionFetcher.fetch(" in dialog
    assert "X509TrustManager" not in dialog, "对话框不得再自带一份拉取实现"
    assert "markSubscriptionImported(" in dialog, "地址型导入必须登记订阅源"


def test_usable_means_https_tunnel_not_merely_alive():
    """「可用」= 能建 HTTPS 隧道（docs/05 §5 判定标准）。

    公开源里大量节点 TCP 通、http:// 通，但 CONNECT 被拒，浏览器打开 Google 必然失败。
    2026-12-23 实测：3000 条抽样里 alive 261、https_ok 0。把 alive 当「可用」对用户
    宣称，就是假承诺。三端统计口径统一由 core.store.usable / tally 定义。
    """
    from core import store

    only_http = {"alive": True, "https_ok": False, "last_check": "2026-12-23 10:00:00"}
    tun = {"alive": True, "https_ok": True, "last_check": "2026-12-23 10:00:00"}
    dead = {"alive": False, "https_ok": False, "last_check": "2026-12-23 10:00:00"}
    new = {}

    assert not store.usable(only_http), "只通 HTTP 不能算可用"
    assert store.http_only(only_http)
    assert store.usable(tun)
    assert not store.http_only(tun)
    c = store.tally([only_http, tun, dead, new])
    assert (c["total"], c["usable"], c["http_only"], c["dead"], c["unknown"]) == (4, 1, 1, 1, 1)

    # 桌面端：状态列三态 + 卡片区分 HTTPS 可用 / 仅 HTTP
    ui = _read(ROOT, "ui", "main_window.py") + _read(ROOT, "config.py")
    assert '"仅 HTTP"' in ui
    assert '"https": "可用"' in ui
    assert "store.usable(p)" in ui

    # Web 端已有同口径的两个卡片，不再合并成一个「可用节点」
    html = _read(WEB, "index.html")
    assert '<div class="stat-label">可用</div>' in html


def test_android_usable_semantics_match_desktop():
    """Android 的「可用」必须与桌面 core.store.usable 同义：只认 HTTPS 隧道。"""
    java = os.path.join(ANDROID, "java", "com", "freeproxy", "app")
    info = _read(java, "data", "model", "ProxyInfo.kt")
    assert "fun tunnelReady(): Boolean = lastChecked > 0 && httpsTunnel && workCount > 0" in info
    assert "fun httpOnly(): Boolean = lastChecked > 0 && !httpsTunnel && workCount > 0" in info

    vm = _read(java, "ui", "ProxyListViewModel.kt")
    assert "full.count { it.tunnelReady() }" in vm, "可用计数必须只算隧道通过"
    assert "full.count { it.httpOnly() }" in vm, "仅 HTTP 必须单独计数"
    assert "QuickChip.HTTP_ONLY" in vm

    screen = _read(java, "ui", "screens", "ProxyListScreen.kt")
    row_text = _read(java, "ui", "ProxyRowText.kt")
    assert '"仅 HTTP 明文"' in row_text, "列表必须显式标注仅 HTTP 节点（写全，不用缩写）"
    assert "state.httpOnly" in screen

    home = _read(java, "ui", "HomeViewModel.kt")
    assert "p.httpOnly()" in home, "仅 HTTP 节点连接前必须拦下并说明原因"


def test_android_has_no_ascii_pseudo_icons():
    """安卓端不得再用「> 」这类 ASCII 伪图标前缀。

    桌面端 v1 图标规范（ui/style.py、docs/01）只允许 ● ○ ✓ › ▾ ↑ ↓ · ©，
    并明确禁止 [x]/[ ] 与 "> " 这类伪图标，它们跨字体错位，是"界面像拼凑"的根因。
    安卓历史上把 "> " 当行首装饰，等于同一能力在两套视觉语言里长成两个样。
    """
    java = os.path.join(ANDROID, "java", "com", "freeproxy", "app", "ui")
    offenders = []
    for root, _dirs, files in os.walk(java):
        for name in files:
            if not name.endswith(".kt"):
                continue
            path = os.path.join(root, name)
            with open(path, "r", encoding="utf-8") as f:
                for i, line in enumerate(f, 1):
                    if '"> ' in line or '"&gt; ' in line:
                        offenders.append(f"{name}:{i}")
    assert not offenders, f"安卓端出现 ASCII 伪图标前缀：{offenders[:5]}"
