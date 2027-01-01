# -*- coding: utf-8 -*-
"""安卓端与桌面端的口径对齐守卫（不依赖 Kotlin 编译器）。

CI 在 Ubuntu 上跑 Gradle 才知道 Kotlin 编不过，一次要等几分钟；而「加了枚举忘了补
分支」这类错误在源码层面就能抓出来。这里检查：`TargetSite` 每加一个站点，
`reaches()` 的分支必须同步跟上，上一轮就是这样漏了 X，CI 直接红。
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KT = ROOT / "android/app/src/main/java/com/freeproxy/app"


def _read(rel: str) -> str:
    return (KT / rel).read_text(encoding="utf-8")


def _enum_names(src: str, enum: str) -> list:
    """抽出 Kotlin 枚举的成员名（形如 `GOOGLE("google", ...)`）。"""
    body = re.search(rf"enum class {enum}\([^)]*\)\s*\{{(.*?)\n\}}", src, re.S)
    assert body, f"找不到 enum class {enum}"
    return re.findall(r"^\s{4}([A-Z][A-Z0-9_]*)\(", body.group(1), re.M)


def test_every_target_site_has_a_reaches_branch():
    src = _read("net/ReadyCriteria.kt")
    members = _enum_names(src, "TargetSite")
    assert "X" in members, "X 应该在 TargetSite 里（与桌面快捷站点一致）"
    reaches = re.search(r"fun ProxyInfo\.reaches\(.*?\n\}", src, re.S).group(0)
    missing = [m for m in members if f"TargetSite.{m} ->" not in reaches]
    assert not missing, f"reaches() 缺少分支：{missing}（Kotlin 的 when 会因此编译失败）"


def test_probe_key_of_x_is_persisted():
    """X 没有独立布尔列，验证结果要落进 lastSitesOk，否则下次还得重测。"""
    src = _read("data/ProxyRepository.kt")
    assert 'if (r.ok && r.targetKey == "x") add("x")' in src, "站点键只能在探测成功时写入，否则失败的探测也会被记成可达"
    assert '"x" in keys' in _read("net/ReadyCriteria.kt")


def test_verification_scopes_are_named_the_same_on_every_surface():
    """验证范围四档，四端同名：验证待测 / 重测当前列表 / 全部重测 / 重验失败。

    以前的约束是「只许两档」，理由是对「要不要重测测过的」说不清。现在多出来的
    两档各自把两个维度都写在名字里：重测当前列表=范围是筛选命中、无视新鲜度；
    重验失败=范围是验过但不行的。范围与新鲜度都不再靠猜。
    """
    from core import detection

    assert detection.SCOPES == ("pending", "all", "filtered", "failed")
    assert detection.LABELS["filtered"] == "重测当前列表"
    assert detection.LABELS["failed"] == "重验失败"

    screen = _read("ui/screens/ProxyListScreen.kt")
    for label in ("验证待测", "重测当前列表", "全部重测", "重验失败"):
        assert label in screen, f"安卓菜单缺「{label}」"

    vm = _read("ui/ProxyListViewModel.kt")
    for scope in ("pending", "all", "filtered", "failed"):
        assert f'const val SCOPE_{scope.upper()} = "{scope}"' in vm
    # 待测按可用性有效期判，不看延迟有效期
    assert "ALIVE_TTL_MS" in vm and "lastChecked" in vm

    main_win = (ROOT / "ui/main_window.py").read_text(encoding="utf-8")
    for label in ("重测当前列表", "重验失败"):
        assert label in main_win, f"桌面按钮缺「{label}」"
    assert "SCOPE_FILTERED" in main_win and "SCOPE_FAILED" in main_win

    probe = (ROOT / "console/plugins/probe.py").read_text(encoding="utf-8")
    assert 'scope == "filtered"' in probe, "网页接口没有按筛选重测的分支"
    assert "core.nodefilter" in probe, "重测当前列表必须与节点表用同一份筛选实现"
    web = (ROOT / "console/web/index.html").read_text(encoding="utf-8")
    assert "重测当前列表" in web and "重验失败" in web


def test_clear_bad_uses_the_failure_limit_from_settings():
    """清理失效按设置里的「最大失败次数」删，不许写死一个数。"""
    vm = _read("ui/ProxyListViewModel.kt")
    assert "fun clearBad()" in vm
    body = vm[vm.index("fun clearBad()"):]
    body = body[:body.index("}")]
    assert "prefs.maxFail" in body, "清理失效没读设置里的失败次数上限"
    assert "deleteBadByFail(" not in vm, "写死阈值的入口不允许在界面上被调用"
    # 探测结束不许顺手删数据：验证是只读动作，删由用户在「清理失效」里决定
    assert "repo.deleteBadByFail(8)" not in vm
    screen = _read("ui/screens/ProxyListScreen.kt")
    assert "state.failLimit" in screen, "菜单里要说清按几次算失效"


def test_fetch_limits_reach_the_discoverer():
    """抓取三限量在安卓要真的传到 discover()，而不是只在设置里躺着。"""
    prefs = _read("data/UserPreferences.kt")
    for key in ("fetch_workers", "fetch_per_source", "fetch_total"):
        assert key in prefs, f"UserPreferences 缺 {key}"
    disco = _read("discover/ProxyDiscoverer.kt")
    for p in ("workers: Int = MAX_CONCURRENCY", "perSource: Int = MAX_PER_SOURCE",
              "totalCap: Int = MAX_DISCOVER_RESULTS", "take(perCap)"):
        assert p in disco, f"discover() 没有消费 {p}"
    vm = _read("ui/ProxyListViewModel.kt")
    assert "perSource = perSource" in vm and "totalCap = totalCap" in vm
    screen = _read("ui/screens/SettingsScreen.kt")
    for label in ("同时抓取的源", "单源上限", "本次总量"):
        assert label in screen, f"设置页缺「{label}」"


def test_ready_finder_escalates_instead_of_truncating():
    """「找可用」不许把候选截断在固定条数：不够就要扩样，直到候选全量。

    旧实现 `.take(MAX_PROBE)` 让 1500 条节点池只测 480 条就宣布「没有可用节点」，
    且与「本次总量」毫无关联。这里钉住新口径：
    - 候选不再 take 截断；
    - 有起步样本常量与扩样倍率；
    - 扩样过程有进度文案与「全部测完」的如实结论。
    """
    src = _read("net/ReadyFinder.kt")
    assert "const val FIRST_SAMPLE" in src and "const val SAMPLE_GROWTH" in src
    body = re.search(r"val merged = .*?\.toList\(\)", src, re.S).group(0)
    assert ".take(" not in body, "候选列表又被截断了：采样上限必须由扩样推进，而不是截断"
    assert "扩样到" in src and "候选 $covers" in src
    assert "已全部测完" in src


def test_ready_finder_shares_sample_scope_with_settings_copy():
    """设置页要把「找可用」的覆盖口径讲清楚，否则用户只能猜数量从哪来。"""
    src = _read("ui/screens/SettingsScreen.kt")
    assert "起步样本" in src and "扩样" in src
    assert "不受并发源数影响" in src


def test_node_counts_are_full_db_and_labelled_by_scope():
    """节点页的数字必须分口径：标题说全库（SQL 聚合），列表底部说当前筛选。

    旧实现两块都用「受 1500 条展示上限约束的列表」去数，库里 3000 条时
    「可用」只算了前 1500 条；同时标题写库内总数、底部写筛选后总数，
    两个分母摆在一个屏幕上，用户自然读到「1500 条 · 可用 0 / 共 0 个代理」这种自相矛盾。
    """
    dao = _read("data/db/ProxyDao.kt")
    assert "fun observeUsableCount(): Flow<Int>" in dao
    assert "fun observeHttpOnlyCount(): Flow<Int>" in dao
    # 可用 = 隧道通 + 证书可信 + 成功过：证书被换掉的节点浏览器必拦，不能算可用
    assert "httpsTunnel = 1" in dao and "failReason != 'cert'" in dao
    assert "workCount > 0" in dao

    vm = _read("ui/ProxyListViewModel.kt")
    assert "repo.observeUsableCount()" in vm and "repo.observeHttpOnlyCount()" in vm
    assert "usableAll" in vm and "httpOnlyAll" in vm and "certBadAll" in vm
    assert "observeCertBadCount" in dao

    screen = _read("ui/screens/ProxyListScreen.kt")
    assert "库内 ${state.dbCount} 条 · 可用 ${state.usableAll}" in screen
    assert "筛选后 ${state.total} 条（库内 ${state.dbCount} 条）" in screen
    assert "其中可用 ${state.usable}" in screen
    top = screen[: screen.index("actions =")]
    assert "可用 ${state.usable}" not in top, "标题栏不许用筛选后的可用数冒充全库可用数"


def test_byte_units_are_the_same_on_both_ends():
    """字节单位必须同名：桌面写 GiB，安卓不许写 GB（同一个数差 7% 会变成「两个数字」）。"""
    home = _read("ui/screens/HomeScreen.kt")
    assert "KiB" in home and "MiB" in home and "GiB" in home
    assert '"%.2fGB"' not in home and '"%.1fKB"' not in home
    feeds = (ROOT / "core/feeds.py").read_text(encoding="utf-8")
    assert "KiB" in feeds and "GiB" in feeds


def test_pool_cap_comes_from_the_total_setting():
    """「库内 N 条」必须是真实条数：池上限跟着「本次总量」，不再写死 1500。

    旧实现 `trimPool(cap = 1500)` 让「本次总量 3000」形同虚设：抓 3000 条当场被砍回 1500，
    节点页那行「库内 1500 条」既不是抓到的全量，也不是用户设的数。
    """
    repo = _read("data/ProxyRepository.kt")
    assert "suspend fun trimPool(cap: Int = 3000)" in repo
    assert "const val SAFE_POOL_CAP" in repo
    vm = _read("ui/ProxyListViewModel.kt")
    assert "readOnce(prefs.fetchTotal, PrefRange.FETCH_TOTAL_DEFAULT).coerceIn(1, ProxyRepository.SAFE_POOL_CAP)" in vm
    assert "repo.trimPool()" not in vm, "还有没传 cap 的调用，上限又回到默认值"

    settings = _read("ui/screens/SettingsScreen.kt")
    assert "本次总量同时是节点池的保留上限" in settings


def test_region_code_has_one_definition_for_list_and_filter():
    """「地区未知」与「国家筛选点不出来」是同一个根因：列表与筛选各读一个字段。

    库里旧行的 countryCode 为空、名字里写着「香港 / US」，列表读 countryCode 显示未知，
    筛选取 countryCode 又筛不到；现在两处都走 ProxyInfo.regionCode()（带名称兜底）。
    """
    info = _read("data/model/ProxyInfo.kt")
    assert "fun regionCode(): String?" in info
    assert "CountryInfer.infer(it)" in info

    screen = _read("ui/screens/ProxyListScreen.kt")
    # 地区码只在标题是 host:port 时补：节点名本身写着「香港」，再跟一个 HK 是同一件事说两遍
    assert 'p.regionCode() ?: "地区未知"' in screen
    assert "selected = state.countries" in screen
    assert "available = state.availableCountries" in screen
    assert "if (available.isEmpty()) COMMON_COUNTRIES else available" in screen

    vm = _read("ui/ProxyListViewModel.kt")
    assert "(p.regionCode() ?: \"\") in cntrsUpper" in vm
    assert "val availableCountries: List<String> = emptyList()" in vm
