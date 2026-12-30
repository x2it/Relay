package com.freeproxy.app.ui

import android.app.Application
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import com.freeproxy.app.FreeProxyApp
import com.freeproxy.app.data.PrefRange
import com.freeproxy.app.data.ProxyRepository
import com.freeproxy.app.data.UserPreferences
import com.freeproxy.app.data.model.AnonymityLevel
import com.freeproxy.app.data.model.ProxyInfo
import com.freeproxy.app.data.model.ProxyType
import com.freeproxy.app.data.model.SpeedLevel
import com.freeproxy.app.discover.ProxyDiscoverer
import com.freeproxy.app.net.SpeedTester
import com.freeproxy.app.net.ValLevel
import com.freeproxy.app.net.ValResult
import com.freeproxy.app.net.ValidationTester
import com.freeproxy.app.net.ReadyBar
import com.freeproxy.app.net.ReadyFinder
import com.freeproxy.app.net.meetsBar
import com.freeproxy.app.net.TargetSite
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.async
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.catch
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.debounce
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.isActive
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeout
import kotlinx.coroutines.withTimeoutOrNull
import kotlin.math.log2
import kotlin.math.max

// ========================================================================
// 新增筛选/排序枚举
// ========================================================================
enum class SortKey { COMPOSITE, LATENCY, SPEED, NEWEST, NAME }

/** 列表重排的四项产物：过滤结果 + 三个计数（可用 / 仅 HTTP / 达标）。 */
private data class Quad<A, B, C, D>(val a: A, val b: B, val c: C, val d: D)

enum class QuickChip { ALL, USABLE_L2, HTTP_ONLY, UNTESTED, GOOGLE, GITHUB, FACEBOOK }

// ========================================================================
// ProxyListState 追加字段
// ========================================================================
data class ProxyListState(
    val items: List<ProxyInfo> = emptyList(),
    val busy: Boolean = false,
    val progressText: String? = null,
    val progressPct: Int = 0,
    val query: String = "",
    val type: ProxyType? = null,
    val anon: AnonymityLevel? = null,
    val speed: SpeedLevel? = null,
    val testing: Set<Long> = emptySet(),
    val sortKey: SortKey = SortKey.COMPOSITE,
    val activeChips: Set<QuickChip> = emptySet(),
    val countries: Set<String> = emptySet(),
    /** 库内实际存在的地区码（含名称推断），国家选择器只列这些，避免点一个空结果 */
    val availableCountries: List<String> = emptyList(),
    /** 验证管线阶段：筛选 / 探测 / 发布（与 docs/05 三端口径一致） */
    val stage: String = "",
    val alive: Int = 0,
    val canCancel: Boolean = false,
    val hasMore: Boolean = false,
    val notice: String? = null,
    /** 筛选后的总条数（未分页），用于标题与底部统计 */
    val total: Int = 0,
    /** 筛选后可用条数（workCount ≥ 1） */
    val usable: Int = 0,
    /** 仅 HTTP：能连、能代理明文，但建不了 HTTPS 隧道 */
    val httpOnly: Int = 0,
    /** 达标：满足「够用标准」（目标站点可达 + 延迟/速度/失败次数门槛），可直接选路 */
    val qualified: Int = 0,
    /** 当前生效的「最大失败次数」：行样式与可选中状态都要跟它一致 */
    val failLimit: Int = com.freeproxy.app.data.model.ProxyInfo.DEFAULT_FAIL_LIMIT,
    /**
     * 当前判定站点名（Google / GitHub / X / 站点域名）。
     *
     * 卡面只允许出现这一个站点名：设置里的目标站点是单选，它是判定口径。
     * 罗列「历史上通过过的所有站点」会让人以为两边不是同一套标准。
     */
    val siteLabel: String = "Google",
    /** 当前已渲染条数（分页），避免数万条一次性进 LazyColumn */
    val shown: Int = 0,
    /** 列表是否还有更多可加载 */
    val hasMoreItems: Boolean = false,
    /** 排序是否真的能区分顺序：数据不足时如实提示，不做「看起来排了」的假象 */
    val sortHint: String? = null,
    /** 库中真实总条数（UI 仅加载前 1500 条轻量投影，避免 CursorWindow 溢出） */
    val dbCount: Int = 0,
    /**
     * 当前筛选命中的**全部**节点 id（不只是当前页）。
     *
     * 「全部重测 / 验证待测」必须按这个集合去做，不能用 items（items 只是当前页）。
     * 旧实现拿 items 去测，界面写「全部 N 个」，实际只测了一屏 —— 数字与行为都对不上。
     */
    val filteredIds: List<Long> = emptyList(),
    /** 全库口径的可用/仅HTTP 条数（SQL 聚合，不受 1500 条展示上限影响） */
    val usableAll: Int = 0,
    /** 本次从库里载入的条数（受 UI_LIST_LIMIT 约束），用于把「筛选后」和「库内」两个分母分开说 */
    val loadedCount: Int = 0,
    /** 全库证书异常条数（隧道通、证书被换，浏览器会拦） */
    val certBadAll: Int = 0,
    val httpOnlyAll: Int = 0,
    /** 已锁定的节点 id（0 = 未锁定）：锁定期间出口只认它，列表里带锁标记 */
    val lockedId: Long = 0L,
)

@OptIn(kotlinx.coroutines.FlowPreview::class)
class ProxyListViewModel(app: Application) : AndroidViewModel(app) {
    private val appCtx = getApplication<FreeProxyApp>()
    private val repo: ProxyRepository = appCtx.repository
    private val discoverer: ProxyDiscoverer = appCtx.discoverer
    private val tester: SpeedTester = appCtx.speedTester
    private val validationTester: ValidationTester = appCtx.validationTester
    private val prefs: UserPreferences = appCtx.userPrefs

    // 原 9 个 flow
    private val busy = MutableStateFlow(false)
    private val progressText = MutableStateFlow<String?>(null)
    private val progressPct = MutableStateFlow(0)
    private val query = MutableStateFlow("")
    private val fType = MutableStateFlow<ProxyType?>(null)
    private val fAnon = MutableStateFlow<AnonymityLevel?>(null)
    private val fSpeed = MutableStateFlow<SpeedLevel?>(null)
    private val testing = MutableStateFlow<Set<Long>>(emptySet())

    // 新状态（也做成 MutableStateFlow，直接进入 combine 数组可变参数）
    private val sortKey = MutableStateFlow(SortKey.COMPOSITE)
    private val activeChips = MutableStateFlow<Set<QuickChip>>(emptySet())
    private val countries = MutableStateFlow<Set<String>>(emptySet())
    private val scanStage = MutableStateFlow("")
    private val scanAlive = MutableStateFlow(0)
    private val scanCanCancel = MutableStateFlow(false)
    private val scanHasMore = MutableStateFlow(false)
    private val scanNotice = MutableStateFlow<String?>(null)
    private val pageSize = MutableStateFlow(PAGE_STEP)
    private val lockedId = MutableStateFlow(0L)

    /** 「够用标准」的实时投影：让列表能显示「达标」条数与筛选同源，不必每次去读盘 */
    private val readyBar = MutableStateFlow(ReadyBar())

    // combine: 保持原 args 0..8 解包风格不变，追加状态字段 (9..17)
    @Suppress("UNCHECKED_CAST")
    val state: StateFlow<ProxyListState> =
        combine(
            busy, progressText, progressPct, query, fType, fAnon, fSpeed, testing,
            // 批量入库/淘汰期间 Room 会高频发射，debounce 合并连续刷新，
            // 避免每次都全量排序堆积在主线程上导致 ANR/OOM。
            repo.observeAll().debounce(120),
            sortKey, activeChips, countries,
            scanStage, scanAlive, scanCanCancel, scanHasMore, scanNotice,
            pageSize, repo.observeCount(), lockedId, readyBar,
            repo.observeUsableCount(), repo.observeHttpOnlyCount(), repo.observeCertBadCount(),
        ) { args ->
            val bs = args[0] as Boolean
            val pt = args[1] as String?
            val pp = args[2] as Int
            val q = args[3] as String
            val ft = args[4] as ProxyType?
            val fa = args[5] as AnonymityLevel?
            val fs = args[6] as SpeedLevel?
            val te = args[7] as Set<Long>
            val all = args[8] as List<ProxyInfo>
            val sk = args[9] as SortKey
            val chips = args[10] as Set<QuickChip>
            val cntrs = args[11] as Set<String>
            val stg = args[12] as String
            val alv = args[13] as Int
            val cancelable = args[14] as Boolean
            val more = args[15] as Boolean
            val note = args[16] as String?
            val page = args[17] as Int
            val dbc = args[18] as Int
            val locked = args[19] as Long
            val barNow = args[20] as ReadyBar
            val usableAllNow = args[21] as Int
            val httpOnlyAllNow = args[22] as Int
            val certBadAllNow = args[23] as Int

            // 过滤 + 排序可能涉及数万条，放到 Default 调度器，避免阻塞主线程造成卡顿/假死；
            // 单次重排异常只记录日志并回退空列表，绝不冒泡到 StateFlow 收集端导致闪退。
            val (filtered, usable, httpOnly, qualified) = runCatching {
                withContext(Dispatchers.Default) {
                    val cntrsUpper = cntrs.map { it.uppercase() }.toSet()
                    val full = all.asSequence()
                        .filter { ft == null || it.type == ft }
                        .filter { fa == null || it.anonymity == fa }
                        // 速度档位按实测下载速度现算：库里旧行可能存着由延迟推导的旧档位，
                        // 直接比枚举会让「快」筛出一批并不快的节点
                        .filter { fs == null || SpeedLevel.fromKbps(it.downloadKbps) == fs }
                        .filter { p ->
                            q.isBlank() ||
                                p.host.contains(q, true) ||
                                (p.country ?: "").contains(q, true) ||
                                (p.source ?: "").contains(q, true)
                        }
                        .applyChips(chips)
                        .filter { p ->
                            cntrs.isEmpty() ||
                                (p.regionCode() ?: "") in cntrsUpper
                        }
                        .sortedWith(comparatorFor(sk))
                        .toList()
                    val usableNow = full.count { it.tunnelReady() }
                    val httpOnlyNow = full.count { it.httpOnly() }
                    val normalizedBar = barNow.normalized()
                    val qualifiedNow = full.count { it.meetsBar(normalizedBar) }
                    Quad(full, usableNow, httpOnlyNow, qualifiedNow)
                }
            }.getOrElse { t ->
                com.freeproxy.app.CrashLog.write(appCtx, "列表重排", t)
                Quad(emptyList<ProxyInfo>(), 0, 0, 0)
            }
            val measured = when (sk) {
                SortKey.LATENCY -> filtered.count { it.latencyMs != null }
                SortKey.SPEED -> filtered.count { it.downloadKbps != null }
                else -> -1
            }
            val hint = when {
                measured == 0 && sk == SortKey.LATENCY -> "这 ${filtered.size} 条都还没测过延迟，顺序是原样。点「找可用」开始实测。"
                measured == 0 && sk == SortKey.SPEED -> "这 ${filtered.size} 条都还没测过速度，顺序是原样。点「找可用」开始实测。"
                measured in 1..1 && sk != SortKey.COMPOSITE && sk != SortKey.NEWEST && sk != SortKey.NAME ->
                    "只有 1 条测过，排序只能定它在最前，其余保持原序。"
                measured > 1 && measured < filtered.size / 2 && (sk == SortKey.LATENCY || sk == SortKey.SPEED) ->
                    "已测 ${measured} 条，其余 ${filtered.size - measured} 条排在后面未参与比较。"
                else -> null
            }
            val visible = filtered.take(page)
            val judgeSite = if (barNow.site == TargetSite.CUSTOM) {
                ReadyBar.hostOf(barNow.targetUrl).ifBlank { "自定义" }
            } else barNow.site.label
            ProxyListState(
                items = visible, busy = bs, progressText = pt, progressPct = pp,
                query = q, type = ft, anon = fa, speed = fs, testing = te,
                sortKey = sk, activeChips = chips, countries = cntrs,
                stage = stg, alive = alv, canCancel = cancelable,
                hasMore = more, notice = note,
                total = filtered.size, usable = usable, httpOnly = httpOnly,
                filteredIds = filtered.map { it.id },
                loadedCount = all.size,
                usableAll = usableAllNow, httpOnlyAll = httpOnlyAllNow,
                certBadAll = certBadAllNow,
                qualified = qualified,
                failLimit = barNow.maxFail,
                siteLabel = judgeSite,
                sortHint = hint,
                shown = visible.size, hasMoreItems = filtered.size > visible.size,
                dbCount = dbc,
                availableCountries = all.asSequence()
                    .mapNotNull { it.regionCode() }
                    .distinct()
                    .sorted()
                    .toList(),
                lockedId = locked,
            )
        }.catch { t ->
            com.freeproxy.app.CrashLog.write(appCtx, "列表数据流", t)
            emit(ProxyListState(busy = busy.value, progressText = "列表刷新失败：${t.javaClass.simpleName}"))
        }.stateIn(viewModelScope, SharingStarted.Eagerly, ProxyListState())

    init {
        viewModelScope.launch {
            prefs.readyBar.collect { readyBar.value = it }
        }
        viewModelScope.launch {
            prefs.lockedProxyId.collect { lockedId.value = it }
        }
    }

    // ------------------ Chips 过滤 ------------------
    /**
     * 筛选语义：**组内并集（OR），组间交集（AND）**。
     *   - 状态组（可用/仅 HTTP/未检测）：勾选多个＝满足任一状态即显示；
     *   - 站点组（Google/GitHub/Facebook）：勾选多个＝**任一站点可达**即显示
    *     （能力位并集），「能开 Google 或 GitHub 的节点」，而不是要求
     *     同一节点三站全通（AND 语义勾选多站必得 0 条，是筛选失效的根因）；
     *   - 状态组与站点组之间：同时勾选＝既满足状态又满足站点。
     */
    private fun Sequence<ProxyInfo>.applyChips(chips: Set<QuickChip>): Sequence<ProxyInfo> {
        if (chips.isEmpty() || QuickChip.ALL in chips) return this
        var s = this
        // 状态组：可用＝HTTPS 隧道实测通过（对齐桌面 core.store.usable），仅 HTTP / 未检测 各一档
        val statusFilters = buildList<(ProxyInfo) -> Boolean> {
            if (QuickChip.USABLE_L2 in chips) add { it.tunnelReady() }
            if (QuickChip.HTTP_ONLY in chips) add { it.httpOnly() }
            if (QuickChip.UNTESTED in chips) add { it.lastChecked == 0L }
        }
        if (statusFilters.isNotEmpty()) {
            s = s.filter { p -> statusFilters.any { it(p) } }
        }
        // 站点组：按实测可达的站点做能力位并集筛选
        val siteFilters = buildList<(ProxyInfo) -> Boolean> {
            if (QuickChip.GOOGLE in chips) add { it.validGoogle }
            if (QuickChip.GITHUB in chips) add { it.validGithub }
            if (QuickChip.FACEBOOK in chips) add { it.validFacebook }
        }
        if (siteFilters.isNotEmpty()) {
            s = s.filter { p -> siteFilters.any { it(p) } }
        }
        return s
    }

    // ------------------ 排序 Comparator ------------------
    private fun comparatorFor(sk: SortKey): Comparator<ProxyInfo> = when (sk) {
        SortKey.COMPOSITE ->
            compareByDescending<ProxyInfo> { (it.workCount + it.failCount) > 0 }
                .thenByDescending { compositeScore(it) }
        // 缺数据垫底；同值按地址兜底。没有兜底时同值行的相对顺序来自数据库
        // 返回顺序，用户点排序会看到「列表没动」，那是稳定排序，不是没生效，
        // 但观感就是失败，所以一律给确定的次序。
        SortKey.LATENCY ->
            compareBy<ProxyInfo> { it.latencyMs == null }
                .thenBy { it.latencyMs ?: Long.MAX_VALUE }
                .thenBy { it.display().lowercase() }
        SortKey.SPEED ->
            compareBy<ProxyInfo> { it.downloadKbps == null }
                .thenByDescending { it.downloadKbps ?: 0L }
                .thenBy { it.display().lowercase() }
        SortKey.NEWEST ->
            compareByDescending { it.createdAt }
        SortKey.NAME ->
            compareBy { it.display().lowercase() }
    }

    private fun compositeScore(p: ProxyInfo): Double {
        val rate = p.successRate()
        val lat = p.latencyMs?.let {
            ((1000.0 - it) / 1000.0).coerceIn(0.0, 1.0)
        } ?: 0.0
        val kbps = p.downloadKbps ?: 0L
        val sp = (log2(max(kbps, 1L).toDouble()) / 12.0).coerceIn(0.0, 1.0)
        return rate * 0.5 + lat * 0.3 + sp * 0.2
    }

    // ========================================================================
    // Actions
    // ========================================================================

    fun setQuery(q: String) { query.value = q }
    fun setType(t: ProxyType?) { fType.value = t }
    fun setAnon(a: AnonymityLevel?) { fAnon.value = a }
    fun setSpeed(s: SpeedLevel?) { fSpeed.value = s }

    fun setChip(c: QuickChip, on: Boolean) {
        val next = activeChips.value.toMutableSet()
        if (on) {
            if (c == QuickChip.ALL) {
                next.clear()
                next.add(QuickChip.ALL)
            } else {
                next.remove(QuickChip.ALL)
                next.add(c)
            }
        } else {
            next.remove(c)
        }
        activeChips.value = next
    }

    fun toggleSort(key: SortKey) { sortKey.value = key }
    fun setSort(key: SortKey) { sortKey.value = key }

    fun toggleCountry(code: String) {
        val up = code.uppercase()
        val next = countries.value.toMutableSet()
        if (up in next) next.remove(up) else next.add(up)
        countries.value = next
    }

    fun setCountriesFrom(list: List<String>) {
        countries.value = list.map { it.uppercase() }.toSet()
    }

    fun clearChips() { activeChips.value = emptySet() }

    fun resetFilters() {
        query.value = ""
        fType.value = null
        fAnon.value = null
        fSpeed.value = null
        activeChips.value = emptySet()
        countries.value = emptySet()
        sortKey.value = SortKey.COMPOSITE
    }

    // ========================================================================
    // 代理发现
    // ========================================================================
    fun discover() = launchTask("抓取") {
        progressPct.value = 0
        progressText.value = getStr(com.freeproxy.app.R.string.msg_fetching)
        val workers = readOnce(prefs.fetchWorkers, PrefRange.FETCH_WORKERS_DEFAULT)
        val perSource = readOnce(prefs.fetchPerSource, PrefRange.FETCH_PER_SOURCE_DEFAULT)
        val totalCap = readOnce(prefs.fetchTotal, PrefRange.FETCH_TOTAL_DEFAULT)
        discoverer.discover(
            workers = workers,
            perSource = perSource,
            totalCap = totalCap,
            onProgress = { p ->
                ensureActive()
                progressPct.value = (p.fetched * 100f / p.total.coerceAtLeast(1)).toInt()
                progressText.value = p.message
            },
        )
        // 池上限与「本次总量」同源：用户选抓 3000 条，池里就该留 3000 条。
        // 以前这里写死 1500，抓 3000 立刻被砍回 1500，界面上的「库内 1500 条」
        // 既不是抓到的全量，也不是用户设置的数。
        val trimCap = readOnce(prefs.fetchTotal, PrefRange.FETCH_TOTAL_DEFAULT).coerceIn(1, ProxyRepository.SAFE_POOL_CAP)
        val trimmed = repo.trimPool(cap = trimCap)
        val kept = repo.count()
        progressText.value = getStr(com.freeproxy.app.R.string.msg_fetch_done, kept) +
            if (trimmed > 0) " · 已去重清理 $trimmed 条" else ""
        // 抓取完成即自动进入首轮分批探测，用户无需再手动点一次
        runScan()
    }

    // ========================================================================
    // 选中 / 删除（保留）
    // ========================================================================
    /**
     * 统一执行数据库写操作：失败时记录日志并提示，绝不让异常冒泡导致闪退。
     *
     * 删除/清空这类操作在数据库繁忙或磁盘写满时会抛异常，
     * 没有这层防护，用户点一下按钮就会直接退出 App。
     */
    private fun guarded(action: String, block: suspend () -> Unit) = viewModelScope.launch {
        runCatching { block() }.onFailure { t ->
            com.freeproxy.app.CrashLog.write(appCtx, "节点管理·$action", t)
            progressText.value = "$action 失败，已保留原数据，请重试"
        }
    }

    /**
     * 选中节点。若当前锁在别的节点上，用户的这次显式选择视为「换出口」意图：
     * 解除锁定再选中，否则会出现「点了别的节点、连上还是原来那个」的假操作。
     */
    fun selectProxy(p: ProxyInfo) = guarded("选中节点") {
        val locked = lockedId.value
        if (locked != 0L && locked != p.id) prefs.setLockedProxyId(0L)
        repo.setSelected(p.id)
    }

    /** 锁定出口：选中它 + 关掉「连接前自动挑最快」（两者语义互斥） */
    fun lockProxy(p: ProxyInfo) = guarded("锁定") {
        repo.setSelected(p.id)
        prefs.setAutoPickBeforeConnect(false)
        prefs.setLockedProxyId(p.id)
    }

    fun unlockProxy() = guarded("解锁") { prefs.setLockedProxyId(0L) }
    fun clearSelected() = guarded("取消选中") { repo.clearSelected() }
    fun delete(p: ProxyInfo) = guarded("删除节点") { repo.delete(p) }
    fun addBack(p: ProxyInfo) = guarded("恢复节点") { repo.addOrUpdate(p) }
    fun clearAll() = guarded("清空全部") { repo.deleteAll() }

    /** 清理失效：按设置里的「最大失败次数」删，不再是写死的 8 次。 */
    fun clearBad() = guarded("清理失效") {
        repo.deleteBad(readOnce(prefs.maxFail, ProxyInfo.DEFAULT_FAIL_LIMIT))
    }

    // ========================================================================
    // 分批探测：Screen → Probe → Publish（与桌面 core/batch_probe.py 同口径）
    // 每轮上限 240 条，首可用即发布；不再一次性把数万条塞进队列跑数小时。
    // ========================================================================
    companion object {
        const val BATCH_LIMIT = 240
        /** 待测的有效期：10 分钟内测过且仍达标的节点不重测，与桌面 core/detection 同一口径。 */
        const val ALIVE_TTL_MS = 10 * 60_000L
        /** 检测范围的取值，与桌面 core/detection.py 的 SCOPE_* 同名同义。 */
        const val SCOPE_PENDING = "pending"
        const val SCOPE_ALL = "all"
        /** 当前筛选命中的整批（不受分页限制）。 */
        const val SCOPE_FILTERED = "filtered"
        /** 验过但不行的：failCount 大于 0 且测过，对应桌面的「重验失败」。 */
        const val SCOPE_FAILED = "failed"
        // 默认值只认 PrefRange：这里另写一份数，界面显示 8s、实际按 5s 跑这种事迟早会发生
        val DEFAULT_CONCURRENCY = PrefRange.CONCURRENCY_DEFAULT
        val DEFAULT_TIMEOUT_MS = PrefRange.TEST_TIMEOUT_DEFAULT
        /** 单条节点验证的硬超时上限，防止底层 socket 卡死导致整轮假死 */
        const val HARD_TIMEOUT_MS = 20_000L
        /** 列表分页步长：首屏只渲染 120 条 */
        const val PAGE_STEP = 120
    }

    /** 统一任务入口：同一时间只允许一个长任务；异常与取消都保证状态复位，不会卡在 busy。 */
    private var activeJob: Job? = null
    private var activeName: String = ""

    private fun launchTask(name: String, block: suspend kotlinx.coroutines.CoroutineScope.() -> Unit) {
        if (activeJob?.isActive == true) {
            scanNotice.value = "「$activeName」正在进行，先点「停止」再开始"
            return
        }
        activeName = name
        activeJob = viewModelScope.launch {
            busy.value = true
            scanCanCancel.value = true
            scanNotice.value = null
            try {
                block()
            } catch (e: CancellationException) {
                progressText.value = "已停止 · 「$name」中断，已完成的结果已保留"
                throw e
            } catch (t: Throwable) {
                // 抓取收尾阶段的 OOM/SQLite 等 Error 不在 Exception 范畴，
                // 只 catch Exception 会直接闪退且不留痕；这里统一记日志并复位状态。
                com.freeproxy.app.CrashLog.write(appCtx, "任务·$name", t)
                progressText.value = "$name 未完成，已保留已有结果，请重试"
            } finally {
                busy.value = false
                scanCanCancel.value = false
                testing.value = emptySet()
                activeName = ""
            }
        }
    }

    /** 停止当前长任务（抓取 / 探测 / 测速 / 验证），已完成的结果保留，可随时续跑。 */
    fun cancelScan() {
        activeJob?.cancel()
        activeJob = null
    }

    fun isBusy(): Boolean = activeJob?.isActive == true

    /** 列表加载更多 */
    fun loadMore() {
        pageSize.value = (pageSize.value + PAGE_STEP).coerceAtMost(5000)
    }

    /** 优先级：加密节点与自备订阅 > 已确认可用 > 未测 > 新抓取。 */
    private fun prioritize(list: List<ProxyInfo>): List<ProxyInfo> {
        return list.sortedWith(
            compareByDescending<ProxyInfo> {
                it.source?.let { s -> s.contains("sub", true) || s.contains("own", true) } == true
            }
                .thenByDescending { it.type.isEncryptedNode }
                .thenByDescending { it.validGithub }
                .thenByDescending { it.workCount > 0 }
                .thenBy { it.latencyMs == null }
                .thenBy { it.latencyMs ?: Long.MAX_VALUE }
                .thenByDescending { it.createdAt }
        )
    }

    fun smartScan() = launchTask("分批探测") { runScan() }

    // ========================================================================
    // 一键找可用：目标站点 + 够用标准，达标即停（不为找代理而找代理）
    // ========================================================================
    private val readyFinder = ReadyFinder(repo, validationTester, appCtx::readyFleet)

    /** 读取当前「够用标准」：目标网址与够用标准同源，不再有重复的 test url 设置。 */
    suspend fun currentBar(): ReadyBar {
        val site = TargetSite.from(readOnce(prefs.targetSite, "google"))
        val custom = readOnce(prefs.customTargetUrl, "")
        return ReadyBar(
            site = site,
            url = if (site == TargetSite.CUSTOM) custom else site.defaultUrl,
            maxLatencyMs = readOnce(prefs.readyMaxLatencyMs, PrefRange.READY_LATENCY_DEFAULT).toLong(),
            minKbps = readOnce(prefs.readyMinKbps, PrefRange.READY_MIN_KBPS_DEFAULT).toLong(),
            needCount = readOnce(prefs.readyNeedCount, PrefRange.READY_NEED_DEFAULT),
            maxFail = readOnce(prefs.maxFail, PrefRange.MAX_FAIL_DEFAULT),
        ).normalized()
    }

    fun findReady() = launchTask("一键找可用") {
        val bar = currentBar()
        scanStage.value = "筛选"
        progressPct.value = 0
        progressText.value = "正在按「${bar.describe()}」查找…"

        val concurrency = readOnce(prefs.validationConcurrency, DEFAULT_CONCURRENCY)
            .coerceIn(PrefRange.CONCURRENCY.first, PrefRange.CONCURRENCY.last)
        val timeout = readOnce(prefs.testTimeoutMs, DEFAULT_TIMEOUT_MS)
        val retestMin = readOnce(prefs.retestIntervalMin, PrefRange.RETEST_MIN_DEFAULT)

        val out = readyFinder.findReady(
            barIn = bar,
            concurrency = concurrency,
            timeoutMs = timeout,
            retestIntervalMs = retestMin * 60_000L,
            scope = this,
        ) { text, pct, _ ->
            progressText.value = text
            progressPct.value = pct
        }

        val best = out.best
        if (best != null) {
            // 自动选中达标节点，用户回首页即可连接
            repo.setSelected(best.id)
            activeChips.value = when (bar.site) {
                TargetSite.GOOGLE -> setOf(QuickChip.GOOGLE)
                TargetSite.GITHUB -> setOf(QuickChip.GITHUB)
                TargetSite.CUSTOM -> emptySet()
                TargetSite.FACEBOOK -> setOf(QuickChip.FACEBOOK)
                // X 还没有对应的快捷筛选芯片：不自动选中任何芯片，也不假装筛过
                TargetSite.X -> emptySet()
            }
            scanNotice.value = "已就绪：${best.display()}（${best.latencyMs ?: 0}ms）· 回首页点连接即可"
        } else {
            scanNotice.value = null
        }
        scanStage.value = "完成"
        progressPct.value = 100
        progressText.value = out.message
        scanHasMore.value = false
    }

    private suspend fun kotlinx.coroutines.CoroutineScope.runScan() {
        scanStage.value = "筛选"
        progressPct.value = 0
        progressText.value = "正在筛选待探测节点…"

        val levelNames = readOnce(prefs.autoTestLevels, setOf("L1_TCP", "L2_HTTP", "L3_HTTPS_GOOGLE"))
        val levels = levelNames.mapNotNull {
            runCatching { ValLevel.valueOf(it) }.getOrNull()
        }.toSet()
        val timeout = readOnce(prefs.testTimeoutMs, DEFAULT_TIMEOUT_MS)
        val retestMin = readOnce(prefs.retestIntervalMin, PrefRange.RETEST_MIN_DEFAULT)
        val concurrency = readOnce(prefs.validationConcurrency, DEFAULT_CONCURRENCY)
            .coerceIn(PrefRange.CONCURRENCY.first, PrefRange.CONCURRENCY.last)
        val retestIntervalMs = retestMin * 60_000L

        val pending = withContext(Dispatchers.IO) {
            prioritize(repo.getPendingValidation(retestIntervalMs))
        }
        val totalAll = repo.count()
        if (pending.isEmpty()) {
            scanStage.value = "完成"
            scanHasMore.value = false
            progressPct.value = 100
            progressText.value = "已验证节点在 $retestMin 分钟内有效（共 $totalAll 条）"
            activeChips.value = setOf(QuickChip.USABLE_L2)
            return
        }

        val batch = pending.take(BATCH_LIMIT)
        val total = batch.size
        scanHasMore.value = pending.size > BATCH_LIMIT
        scanAlive.value = 0
        scanStage.value = "探测"
        progressText.value = "探测中 0/$total · 可用 0"

        val t0 = System.currentTimeMillis()
        var completed = 0
        val progressStep = (total * 0.05).toInt().coerceAtLeast(4)
        var firstAlive = false

        for (chunk in batch.chunked(concurrency)) {
            ensureActive()
            val defs = chunk.map { p ->
                async(Dispatchers.IO) {
                    runCatching {
                        testing.update { it + p.id }
                        try {
                            // validate 内置探测硬超时（不含内核锁排队时间），
                            // 超时/网络异常一律转 ValResult 返回，此处必然拿到结果并写回，
                            // 不再外层包 withTimeout（那会把内核排队时间计入超时，
                            // 并把写回一起吞掉，导致付费节点全被判「未检测/不可用」）。
                            var r = validationTester.validate(p, levels, timeout)
                            // 自动识别站点能力：通过 HTTPS 隧道的节点补跑 L4，
                            // 写回 validGithub / validFacebook，无需用户手动逐条测试。
                            if (r.ok && r.okL3 && ValLevel.L4_SITES !in levels) {
                                val l4 = validationTester.validate(p, setOf(ValLevel.L4_SITES), timeout)
                                r = r.copy(okGithub = l4.okGithub, okFb = l4.okFb)
                            }
                            repo.updateValidation(p.id, r)
                            Pair(r.ok, r.okGithub)
                        } finally {
                            testing.update { it - p.id }
                        }
                    }.onFailure { t ->
                        // runCatching 会吞 CancellationException，导致「停止」后仍继续跑
                        if (t is CancellationException && !currentCoroutineContext().isActive) throw t
                    }.getOrDefault(Pair(false, false))
                }
            }
            for (d in defs) {
                val (ok, ytOk) = d.await()
                completed++
                if (ok) {
                    scanAlive.value = scanAlive.value + 1
                    if (!firstAlive) {
                        firstAlive = true
                        // Publish：首个可用即交付，用户不必等完整轮次
                        activeChips.value = setOf(QuickChip.USABLE_L2)
                        scanNotice.value = if (ytOk) {
                            "已找到 GitHub 可用节点，可在首页连接"
                        } else {
                            "已找到可用节点，可在首页连接"
                        }
                    } else if (ytOk && scanNotice.value?.contains("GitHub") != true) {
                        scanNotice.value = "已找到 GitHub 可用节点，可在首页连接"
                    }
                }
                if (completed % progressStep == 0 || completed == total) {
                    val elapsed = (System.currentTimeMillis() - t0).coerceAtLeast(1L)
                    val rate = completed * 1000.0 / elapsed
                    val eta = ((total - completed) / rate.coerceAtLeast(0.001)).toLong().coerceAtMost(3600L)
                    progressPct.value = (completed * 100 / total).coerceAtMost(100)
                    progressText.value = buildString {
                        append("探测中 $completed/$total · 可用 ${scanAlive.value}")
                        if (completed < total) append(" · 预计剩余 ${eta}s")
                        if (scanHasMore.value) append(" · 还有更多待探测")
                    }
                }
            }
        }

        scanStage.value = "发布"
        // 探测结束不再顺手删数据：验证是只读动作，删不删由用户在「清理失效」里决定。
        // 以前这里按写死的 8 次直接落 DELETE，与设置里的「最大失败次数」也不是同一个数。
        val maxFail = readOnce(prefs.maxFail, ProxyInfo.DEFAULT_FAIL_LIMIT)
        val bad = withContext(Dispatchers.IO) { runCatching { repo.countBad(maxFail) }.getOrDefault(0) }
        activeChips.value = setOf(QuickChip.USABLE_L2)
        progressPct.value = 100
        progressText.value = buildString {
            append("本轮完成 · 验证 $total 条，可用 ${scanAlive.value} 条")
            if (bad > 0) append(" · 连续失败达 $maxFail 次 $bad 条，可在「清理失效」里删")
            if (scanHasMore.value) append(" · 可再次点击「分批探测」继续")
        }
        scanStage.value = "完成"
    }

    // ========================================================================
    // testCurrentFiltered：四种范围，与桌面 core/detection.py 同名同义
    //   pending  只测当前筛选里未测 / 超过重测间隔 / 已经不达标的
    //   filtered 当前筛选命中的整批，无视重测间隔（用户说的「验证当前列表」）
    //   all      库内全部，无视筛选与重测间隔
    //   failed   验过但不行的，取全库：它们本来就被筛选排除在外，按筛选取会一个都测不到
    // 都取「命中集合的全部」而不是 state.items：那只是当前页。
    // ========================================================================
    /**
     * 下拉刷新：重测当前筛选命中的节点，等同于菜单里的「重测当前列表」。
     *
     * 已有任务在跑时直接返回 false —— 下拉不能把两个验证任务叠在一起，
     * 叠加的结果是同一批节点被两条协程同时测，延迟与成功次数被写两遍。
     */
    fun refreshFromPull(): Boolean {
        if (isBusy()) {
            scanNotice.value = "「$activeName」正在进行，先点「停止」再下拉刷新"
            // 不改写进度文案：上面那条进度行已经在说「正在验证什么、几比几」，
            // 再拼一句「已有任务在跑：…，不叠加」会把一行撑成两行，把搜索框往下顶。
            // 下拉被拒这件事本身就是「同一件事正在跑」，进度行已经回答了。
            return false
        }
        progressText.value = "下拉刷新：重测当前列表"
        testCurrentFiltered(SCOPE_FILTERED)
        return true
    }

    fun testCurrentFiltered(scope: String = SCOPE_ALL) =        launchTask(
            when (scope) {
                SCOPE_PENDING -> "验证待测"
                SCOPE_FILTERED -> "重测当前列表"
                SCOPE_FAILED -> "重验失败"
                else -> "全部重测"
            }
        ) {
        val bar0 = currentBar()
        val nowMs = System.currentTimeMillis()
        val wanted = state.value.filteredIds.toSet()
        val pool = withContext(Dispatchers.IO) {
            when {
                scope in setOf(SCOPE_ALL, SCOPE_FAILED) -> repo.getAll()
                wanted.isEmpty() -> repo.getAll()
                else -> repo.getAll().filter { it.id in wanted }
            }
        }
        val list = withContext(Dispatchers.Default) {
            val items = if (pool.isEmpty()) state.value.items else pool
            // 待测的口径与桌面一致：按「可用性」有效期算，不看延迟有效期。
            // 未测过、超过 10 分钟、或已经不达标的都算待测。
            when (scope) {
                SCOPE_PENDING -> items.filter {
                    it.lastChecked == 0L || nowMs - it.lastChecked > ALIVE_TTL_MS || !it.meetsBar(bar0)
                }
                // 首验失败的节点会被沉底，服务器恢复或换了端口后没人捞它们回来。
                SCOPE_FAILED -> items.filter { it.lastChecked != 0L && it.failCount > 0 }
                else -> items
            }
        }
        if (list.isEmpty()) {
            progressText.value = when (scope) {
                SCOPE_PENDING -> "当前筛选里 ${wanted.size} 个都在 10 分钟内测过；要重测点「重测当前列表」"
                SCOPE_FAILED -> "没有验过但不行的节点"
                else -> "没有可验证的节点：先「抓取公开节点」或「订阅导入」"
            }
            return@launchTask
        }
        val timeout = readOnce(prefs.testTimeoutMs, DEFAULT_TIMEOUT_MS)
        val levels = setOf(ValLevel.L1_TCP, ValLevel.L2_HTTP, ValLevel.L3_HTTPS_GOOGLE)
        val concurrency = readOnce(prefs.validationConcurrency, DEFAULT_CONCURRENCY)
            .coerceIn(PrefRange.CONCURRENCY.first, PrefRange.CONCURRENCY.last)
        // 目标站点必须跟「够用标准」同源：以前这里固定打 google.com，
        // 用户明明选了 Facebook / X / 自定义，验证结果写的还是「google 可达」，
        // 于是「按我选的标准测」这件事在界面上是假的。
        val bar = currentBar()

        scanStage.value = "探测"
        progressPct.value = 0
        val scopeLabel = when (scope) {
            SCOPE_PENDING -> "待测"
            SCOPE_FILTERED -> "当前列表"
            SCOPE_FAILED -> "失败节点"
            else -> "全部"
        }
        progressText.value = "正在验证$scopeLabel 0/${list.size} · ${bar.site.label}"

        // 进度按「谁先完成谁先报」，不按 await 顺序。旧写法是顺序 await，
        // 一条节点卡住，前面已测完的进度也不动，真机上就停在 0/39 像整轮没跑。
        val done = java.util.concurrent.atomic.AtomicInteger(0)
        val passedCounter = java.util.concurrent.atomic.AtomicInteger(0)
        val progressStep = (list.size * 0.05).toInt().coerceAtLeast(4)
        val total = list.size

        fun publishProgress() {
            val c = done.get()
            if (c % progressStep == 0 || c == total) {
                progressPct.value = (c * 100 / total.coerceAtLeast(1)).coerceAtMost(100)
                progressText.value = "正在验证$scopeLabel $c/$total · ${bar.site.label}"
            }
        }
        for (chunk in list.chunked(concurrency)) {
            ensureActive()
            val defs = chunk.map { p ->
                async(Dispatchers.IO) {
                    // 一条节点的总时限：解析、拨号、握手、取站点全算在内。
                    // 真机事故正是卡在这一步（日志停在「解析 香港A」，一轮永不结束）。
                    val ok = withTimeoutOrNull(HARD_TIMEOUT_MS * 2) {
                    runCatching {
                        testing.update { it + p.id }
                        try {
                            // validate 内置探测硬超时并保证返回 ValResult，结果必写回
                            var r = validationTester.validate(
                                p, levels, timeout,
                                targetUrl = bar.targetUrl, targetKey = bar.targetKey,
                            )
                            // 与分批探测同口径：隧道通的节点顺手补跑 L4，
                            // 让 GitHub / Facebook 的能力位也随这次验证更新，
                            // 而不是只有 Google 一列有数据、站点筛选形同虚设。
                            if (r.ok && r.okL3 && ValLevel.L4_SITES !in levels) {
                                val l4 = validationTester.validate(
                                    p, setOf(ValLevel.L4_SITES), timeout,
                                )
                                r = r.copy(okGithub = l4.okGithub, okFb = l4.okFb)
                            }
                            repo.updateValidation(p.id, r)
                            r.ok
                        } finally {
                            testing.update { it - p.id }
                        }
                    }.onFailure { t ->
                        if (t is CancellationException && !currentCoroutineContext().isActive) throw t
                    }.getOrDefault(false)
                    } ?: false
                    if (ok) passedCounter.incrementAndGet()
                    done.incrementAndGet()
                    publishProgress()
                    ok
                }
            }
            defs.forEach { it.await() }
        }
        val passed = passedCounter.get()
        progressPct.value = 100
        // 结论必须带真实条数：以前这里写的是一句固定的「已完成验证」，
        // 测了 3 条和测了 300 条看到的话一样，数字就白测了。
        progressText.value = "验证完成 · 测了 ${list.size} 条（$scopeLabel），" +
            "通过 ${passed} 条 · 标准「${bar.site.label}」"
        scanStage.value = "完成"
    }

    // ========================================================================
    // 删除重复：按 host:port:type 去重，保留 workCount 大 / latency 小
    // ========================================================================
    fun deleteDupes() = viewModelScope.launch(Dispatchers.IO) {
        try {
            val all = repo.getAll()
            val groups = all.groupBy { "${it.host.lowercase()}:${it.port}:${it.type.name}" }
            val toDelete = mutableListOf<ProxyInfo>()
            for ((_, list) in groups) {
                if (list.size <= 1) continue
                val sorted = list.sortedWith(
                    compareByDescending<ProxyInfo> { it.workCount }
                        .thenBy { it.failCount }
                        .thenBy<ProxyInfo> { it.latencyMs == null }
                        .thenBy { it.latencyMs ?: Long.MAX_VALUE }
                        .thenByDescending { it.id }
                )
                // 保留第一个，删除其余
                toDelete.addAll(sorted.drop(1))
            }
            // 批量删除，避免逐条 IO 造成长时间无响应
            toDelete.chunked(500).forEach { repo.deleteAll(it) }
            progressText.value = "已合并 ${toDelete.size} 个重复代理"
        } catch (t: Throwable) {
            com.freeproxy.app.CrashLog.write(appCtx, "合并重复", t)
            progressText.value = "合并重复失败：${t.javaClass.simpleName}"
        }
    }

    // ========================================================================
    // 测速：同样走统一任务框架，受本轮上限保护，可随时停止
    // ========================================================================
    fun testAll() = launchTask("测速") {
        val all = withContext(Dispatchers.IO) { repo.getAll() }
        val list = withContext(Dispatchers.Default) { prioritize(all).take(BATCH_LIMIT) }
        if (list.isEmpty()) {
            progressText.value = "没有可测速的节点"
            return@launchTask
        }
        val timeout = readOnce(prefs.testTimeoutMs, DEFAULT_TIMEOUT_MS)
        val testUrl = currentBar().targetUrl
        val concurrency = readOnce(prefs.validationConcurrency, DEFAULT_CONCURRENCY)
            .coerceIn(PrefRange.CONCURRENCY.first, PrefRange.CONCURRENCY.last)
        scanStage.value = "探测"
        progressPct.value = 0
        progressText.value = "正在测速 0/${list.size} · 本轮上限 $BATCH_LIMIT 条"
        var done = 0
        var measured = 0
        val step = (list.size * 0.05).toInt().coerceAtLeast(4)
        for (chunk in list.chunked(concurrency)) {
            ensureActive()
            chunk.map { p ->
                launch(Dispatchers.IO) {
                    testing.update { it + p.id }
                    try {
                        // 结果先拿到再写回：即使超时也不吞掉已完成的测速数据
                        val r = runCatching {
                            withTimeout(HARD_TIMEOUT_MS) {
                                tester.testHttp(p, testUrl, timeout)
                            }
                        }.getOrNull()
                        if (r != null) {
                            repo.updateResult(p.id, r.ok, r.latencyMs, r.downloadKbps)
                            if ((r.downloadKbps ?: 0) > 0) measured++
                        }
                    } catch (t: Throwable) {
                        if (t is CancellationException && !currentCoroutineContext().isActive) throw t
                        // 普通网络失败属常态不刷日志；Error 级异常必须留痕
                        if (t !is Exception) com.freeproxy.app.CrashLog.write(appCtx, "单条测速", t)
                    } finally {
                        testing.update { it - p.id }
                    }
                }
            }.forEach { it.join() }
            done = (done + chunk.size).coerceAtMost(list.size)
            if (done % step < chunk.size || done == list.size) {
                progressPct.value = (done * 100f / list.size.coerceAtLeast(1)).toInt().coerceAtMost(100)
                progressText.value = "正在测速 $done/${list.size}"
            }
        }
        progressPct.value = 100
        scanStage.value = "完成"
        // 同样要说清真实条数：测了几条、几条真的出了数、几条没测出来（而不是永远一句「测速完成」）
        progressText.value = "测速完成 · 测了 ${done} 条，" +
            "出数 $measured 条 · 没测出 ${done - measured} 条"
    }

    fun testOne(p: ProxyInfo) {
        viewModelScope.launch(Dispatchers.IO) {
            testing.update { it + p.id }
            try {
                val timeout = readOnce(prefs.testTimeoutMs, DEFAULT_TIMEOUT_MS)
                val testUrl = currentBar().targetUrl
                val r = runCatching {
                    withTimeout(HARD_TIMEOUT_MS) {
                        tester.testHttp(p, testUrl, timeout)
                    }
                }.getOrNull()
                if (r != null) {
                    repo.updateResult(p.id, r.ok, r.latencyMs, r.downloadKbps)
                }
            } catch (t: Throwable) {
                if (t is CancellationException && !currentCoroutineContext().isActive) throw t
                if (t !is Exception) com.freeproxy.app.CrashLog.write(appCtx, "单条测速", t)
            } finally {
                testing.update { it - p.id }
            }
        }
    }

    /** 测试单条 L1（AddProxyDialog 添加后立即测） */
    fun testL1(p: ProxyInfo) {
        viewModelScope.launch(Dispatchers.IO) {
            testing.update { it + p.id }
            try {
                val timeout = readOnce(prefs.testTimeoutMs, DEFAULT_TIMEOUT_MS)
                val r = runCatching {
                    withTimeout(HARD_TIMEOUT_MS) {
                        validationTester.testL1(p, timeout)
                    }
                }.getOrNull()
                if (r != null && p.id > 0) {
                    repo.updateResult(p.id, r.ok, r.latencyMs, null)
                }
            } catch (t: Throwable) {
                if (t is CancellationException && !currentCoroutineContext().isActive) throw t
                if (t !is Exception) com.freeproxy.app.CrashLog.write(appCtx, "单条 L1", t)
            } finally {
                testing.update { it - p.id }
            }
        }
    }

    /** 添加并入库（AddProxyDialog -> onAdd） */
    fun addProxyAndTestL1(p: ProxyInfo) {
        viewModelScope.launch {
            try {
                val id = repo.addOrUpdate(p)
                val inserted = repo.getById(id) ?: return@launch
                testL1(inserted)
            } catch (t: Throwable) {
                // 入库失败（唯一索引冲突、磁盘写满）不能让 App 闪退
                com.freeproxy.app.CrashLog.write(appCtx, "添加节点", t)
                progressText.value = "添加节点失败：${t.javaClass.simpleName}"
            }
        }
    }

    // ========================================================================
    // 工具
    // ========================================================================
    private suspend fun <T> readOnce(flow: Flow<T>, def: T): T =
        withTimeoutOrNull(3_000L) { flow.first() } ?: def

    private fun getStr(id: Int, vararg fmt: Any): String {
        return if (fmt.isEmpty()) appCtx.getString(id)
        else appCtx.getString(id, *fmt)
    }

    override fun onCleared() {
        activeJob?.cancel()
        activeJob = null
        super.onCleared()
    }
}
