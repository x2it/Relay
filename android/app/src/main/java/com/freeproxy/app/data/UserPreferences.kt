package com.freeproxy.app.data

import android.content.Context
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.booleanPreferencesKey
import androidx.datastore.preferences.core.intPreferencesKey
import androidx.datastore.preferences.core.longPreferencesKey
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.core.stringSetPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import com.freeproxy.app.data.model.ProxyType
import com.freeproxy.app.vpn.RouteMode
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.map

private val Context.dataStore by preferencesDataStore(name = "user_prefs")

/**
 * 用户设置（DataStore）
 */
class UserPreferences(private val ctx: Context) {

    companion object {
        private val KEY_CUSTOM_TARGET_URL = stringPreferencesKey("custom_target_url")
        private val KEY_TEST_TIMEOUT = intPreferencesKey("test_timeout")
        private val KEY_CONNECT_TIMEOUT = intPreferencesKey("connect_timeout")
        private val KEY_AUTO_RECONNECT = stringPreferencesKey("auto_reconnect")
        private val KEY_MAX_FAIL = intPreferencesKey("max_fail")
        private val KEY_ROUTE_MODE = intPreferencesKey("route_mode")
        private val KEY_EXCLUDED_APPS = stringSetPreferencesKey("excluded_apps")
        private val KEY_AUTO_PICK_BEFORE_CONNECT = booleanPreferencesKey("auto_pick_before_connect")
        private val KEY_AUTO_TEST_LEVELS = stringSetPreferencesKey("auto_test_levels")
        private val KEY_AUTO_PICK_TOP_N = intPreferencesKey("auto_pick_top_n")
        private val KEY_LOCKED_PROXY_ID = longPreferencesKey("locked_proxy_id")
        private val KEY_RETEST_INTERVAL_MIN = intPreferencesKey("retest_interval_min")
        private val KEY_VALIDATION_CONCURRENCY = intPreferencesKey("validation_concurrency")
        private val KEY_FETCH_WORKERS = intPreferencesKey("fetch_workers")
        private val KEY_FETCH_PER_SOURCE = intPreferencesKey("fetch_per_source")
        private val KEY_FETCH_TOTAL = intPreferencesKey("fetch_total")
        private val KEY_TARGET_SITE = stringPreferencesKey("target_site")
        private val KEY_READY_MAX_LATENCY = intPreferencesKey("ready_max_latency_ms")
        private val KEY_READY_MIN_KBPS = intPreferencesKey("ready_min_kbps")
        private val KEY_READY_NEED = intPreferencesKey("ready_need_count")
        private val KEY_KEEP_READY = booleanPreferencesKey("keep_ready")
        private val KEY_KEEP_READY_INTERVAL = intPreferencesKey("keep_ready_interval_sec")
    }

    val testTimeoutMs: Flow<Int> = ctx.dataStore.data.map {
        it[KEY_TEST_TIMEOUT] ?: 8000
    }

    val connectTimeoutMs: Flow<Int> = ctx.dataStore.data.map {
        it[KEY_CONNECT_TIMEOUT] ?: 10000
    }

    val autoReconnect: Flow<Boolean> = ctx.dataStore.data.map {
        it[KEY_AUTO_RECONNECT]?.toBooleanStrictOrNull() ?: true
    }

    val maxFail: Flow<Int> = ctx.dataStore.data.map {
        it[KEY_MAX_FAIL] ?: com.freeproxy.app.data.model.ProxyInfo.DEFAULT_FAIL_LIMIT
    }

    val routeMode: Flow<RouteMode> = ctx.dataStore.data.map {
        RouteMode.fromCode(it[KEY_ROUTE_MODE] ?: RouteMode.SMART.code)
    }

    val excludedApps: Flow<Set<String>> = ctx.dataStore.data.map {
        it[KEY_EXCLUDED_APPS] ?: emptySet()
    }

    /**
     * 「应用建议排除」开关的状态 = 建议清单是否已包含在 excludedApps 里。
     *
     * 以前这个开关单独存一个布尔值，于是两份状态会各自走散：
     * 用户到「应用直连」里手动删掉几个建议包，开关仍然显示「已开」；
     * 反过来手动加满，开关还是「关」。派生状态只能有一份来源。
     */
    val suggestedExcludedChecked: Flow<Boolean> = excludedApps.map { apps ->
        apps.containsAll(com.freeproxy.app.vpn.SUGGESTED_EXCLUDED_PACKAGES)
    }

    /** 连接前自动挑最快节点（默认 false） */
    val autoPickBeforeConnect: Flow<Boolean> = ctx.dataStore.data.map {
        it[KEY_AUTO_PICK_BEFORE_CONNECT] ?: false
    }
    suspend fun setAutoPickBeforeConnect(v: Boolean) =
        ctx.dataStore.edit { it[KEY_AUTO_PICK_BEFORE_CONNECT] = v }

    /**
     * 锁定的节点 id：0 = 未锁定。
     *
     * 为什么要有它：桌面端一直有「用此节点上网」= 锁出口；移动端只有「选中」，
     * 而连接前自动挑、结论陈旧复核都会把选中项改掉，用户以为固定了、其实换了出口，
     * 需要稳定网络环境的平台（登录、支付、后台作业）就会触发风控。
     * 锁定后：连接、断线重连、复测都只认这一个节点，失效就如实报错，绝不换。
     */
    val lockedProxyId: Flow<Long> = ctx.dataStore.data.map {
        it[KEY_LOCKED_PROXY_ID] ?: 0L
    }
    suspend fun setLockedProxyId(id: Long) =
        ctx.dataStore.edit { it[KEY_LOCKED_PROXY_ID] = id.coerceAtLeast(0L) }

    /** 自定义目标网址（仅当目标站点选「自定义」时生效），默认留空 */
    val customTargetUrl: Flow<String> = ctx.dataStore.data.map {
        it[KEY_CUSTOM_TARGET_URL] ?: ""
    }
    suspend fun setCustomTargetUrl(url: String) =
        ctx.dataStore.edit { it[KEY_CUSTOM_TARGET_URL] = url.trim() }
    suspend fun setTestTimeout(ms: Int) = ctx.dataStore.edit { it[KEY_TEST_TIMEOUT] = ms }
    suspend fun setConnectTimeout(ms: Int) = ctx.dataStore.edit { it[KEY_CONNECT_TIMEOUT] = ms }
    suspend fun setAutoReconnect(v: Boolean) = ctx.dataStore.edit { it[KEY_AUTO_RECONNECT] = v.toString() }
    suspend fun setMaxFail(v: Int) = ctx.dataStore.edit { it[KEY_MAX_FAIL] = v }
    suspend fun setRouteMode(m: RouteMode) = ctx.dataStore.edit { it[KEY_ROUTE_MODE] = m.code }
    suspend fun setExcludedApps(apps: Set<String>) = ctx.dataStore.edit { it[KEY_EXCLUDED_APPS] = apps }


    /** 重测间隔（分钟）：上次验证未超此间隔的代理跳过，默认 30 分钟，范围 5..1440 */
    val retestIntervalMin: Flow<Int> = ctx.dataStore.data.map {
        (it[KEY_RETEST_INTERVAL_MIN] ?: 30).coerceIn(5, 1440)
    }
    suspend fun setRetestIntervalMin(v: Int) =
        ctx.dataStore.edit { it[KEY_RETEST_INTERVAL_MIN] = v.coerceIn(5, 1440) }

    /** 验证并发数：默认 8，范围 2..24（移动端不建议过高） */
    val validationConcurrency: Flow<Int> = ctx.dataStore.data.map {
        (it[KEY_VALIDATION_CONCURRENCY] ?: 8).coerceIn(2, 24)
    }
    suspend fun setValidationConcurrency(v: Int) =
        ctx.dataStore.edit { it[KEY_VALIDATION_CONCURRENCY] = v.coerceIn(2, 24) }

    /** 抓取并发源数：默认 6，范围 1..32（与桌面 fetch_workers 同名同义）。 */
    val fetchWorkers: Flow<Int> = ctx.dataStore.data.map {
        (it[KEY_FETCH_WORKERS] ?: 6).coerceIn(1, 32)
    }
    suspend fun setFetchWorkers(v: Int) =
        ctx.dataStore.edit { it[KEY_FETCH_WORKERS] = v.coerceIn(1, 32) }

    /** 单源上限：默认 500，范围 1..20000。 */
    val fetchPerSource: Flow<Int> = ctx.dataStore.data.map {
        (it[KEY_FETCH_PER_SOURCE] ?: 500).coerceIn(1, 20_000)
    }
    suspend fun setFetchPerSource(v: Int) =
        ctx.dataStore.edit { it[KEY_FETCH_PER_SOURCE] = v.coerceIn(1, 20_000) }

    /** 本次总量上限：默认 3000，范围 1..50000；单源上限大于总量时以总量为准。 */
    val fetchTotal: Flow<Int> = ctx.dataStore.data.map {
        (it[KEY_FETCH_TOTAL] ?: 3000).coerceIn(1, 50_000)
    }
    suspend fun setFetchTotal(v: Int) =
        ctx.dataStore.edit { it[KEY_FETCH_TOTAL] = v.coerceIn(1, 50_000) }

    /** 自动测试等级（默认 L1+L2+L3） */
    val autoTestLevels: Flow<Set<String>> = ctx.dataStore.data.map {
        it[KEY_AUTO_TEST_LEVELS] ?: setOf("L1_TCP", "L2_HTTP", "L3_HTTPS_GOOGLE")
    }
    suspend fun setAutoTestLevels(v: Set<String>) =
        ctx.dataStore.edit { it[KEY_AUTO_TEST_LEVELS] = v }

    /** 自动挑最快前 N 条（默认 10，范围 3..20） */
    val autoPickTopN: Flow<Int> = ctx.dataStore.data.map {
        (it[KEY_AUTO_PICK_TOP_N] ?: 10).coerceIn(3, 20)
    }
    suspend fun setAutoPickTopN(v: Int) =
        ctx.dataStore.edit { it[KEY_AUTO_PICK_TOP_N] = v.coerceIn(3, 20) }

    // ========================================================================
    // 够用标准（satisficing）：目标站点 + 达标线 + 维持
    // ========================================================================

    /** 目标站点：google / youtube / facebook */
    val targetSite: Flow<String> = ctx.dataStore.data.map {
        it[KEY_TARGET_SITE] ?: "google"
    }
    suspend fun setTargetSite(v: String) =
        ctx.dataStore.edit { it[KEY_TARGET_SITE] = v }

    /** 达标延迟上限（ms），默认 1500 */
    val readyMaxLatencyMs: Flow<Int> = ctx.dataStore.data.map {
        (it[KEY_READY_MAX_LATENCY] ?: 3000).coerceIn(100, 30_000)
    }
    suspend fun setReadyMaxLatencyMs(v: Int) =
        ctx.dataStore.edit { it[KEY_READY_MAX_LATENCY] = v.coerceIn(100, 30_000) }

    /** 达标速度下限（KB/s），默认 200：连通但极慢等于不可用，不能留空或默认 0 */
    val readyMinKbps: Flow<Int> = ctx.dataStore.data.map {
        (it[KEY_READY_MIN_KBPS] ?: 200).coerceIn(0, 100_000)
    }
    suspend fun setReadyMinKbps(v: Int) =
        ctx.dataStore.edit { it[KEY_READY_MIN_KBPS] = v.coerceIn(0, 100_000) }

    /** 需要几个达标节点（默认 2：留一个冗余便于失效秒切） */
    val readyNeedCount: Flow<Int> = ctx.dataStore.data.map {
        (it[KEY_READY_NEED] ?: 2).coerceIn(1, 20)
    }
    suspend fun setReadyNeedCount(v: Int) =
        ctx.dataStore.edit { it[KEY_READY_NEED] = v.coerceIn(1, 20) }

    /** 连接后是否自动维持（失效自动换节点） */
    val keepReady: Flow<Boolean> = ctx.dataStore.data.map {
        it[KEY_KEEP_READY] ?: true
    }
    suspend fun setKeepReady(v: Boolean) =
        ctx.dataStore.edit { it[KEY_KEEP_READY] = v }

    /** 维持复测间隔（秒），默认 120 */
    val keepReadyIntervalSec: Flow<Int> = ctx.dataStore.data.map {
        (it[KEY_KEEP_READY_INTERVAL] ?: 120).coerceIn(20, 3600)
    }
    suspend fun setKeepReadyIntervalSec(v: Int) =
        ctx.dataStore.edit { it[KEY_KEEP_READY_INTERVAL] = v.coerceIn(20, 3600) }

    /**
     * 代理URL快捷格式：scheme://user:pass@host:port
     */
    fun parseProxyUrl(url: String): com.freeproxy.app.data.model.ProxyInfo? {
        return runCatching {
            val u = url.trim()
            if (u.isBlank()) return@runCatching null
            val (schemePart, rest1) = if ("://" in u) {
                val a = u.split("://", limit = 2)
                a[0] to a[1]
            } else ("" to u)
            val type = if (schemePart.isNotBlank()) ProxyType.from(schemePart) else ProxyType.HTTP

            val authAndRest = rest1.split("@", limit = 2)
            val (userPass, hostPort) = if (authAndRest.size == 2) {
                authAndRest[0] to authAndRest[1]
            } else ("" to authAndRest[0])

            val (user, pass) = if (userPass.isBlank()) null to null else {
                val parts = userPass.split(":", limit = 2)
                parts.getOrNull(0) to parts.getOrNull(1)
            }

            val hp = hostPort.split(":", limit = 2)
            val host = hp[0].removePrefix("[").substringBeforeLast("]")
            val port = hp.getOrNull(1)?.toIntOrNull() ?: 80

            com.freeproxy.app.data.model.ProxyInfo(
                host = host, port = port, type = type,
                username = user, password = pass
            )
        }.getOrNull()
    }

    /**
     * 「够用标准」的单一真源：目标站点 + 延迟上限 + 速度下限 + 需要几个 + 失败次数上限。
     *
     * 以前这些参数散在各处各自读一遍，界面上又分成两组显示，用户选完不知道自己
     * 改的到底是哪一件事。这里合成一个对象，列表「达标」计数、找可用探测、
     * 验证待测、全部重测、找可用、测速的目标站点都从它取值，语义只有一份。
     */
    val readyBar: Flow<com.freeproxy.app.net.ReadyBar> =
        combine(targetSite, customTargetUrl, readyMaxLatencyMs) { site, custom, lat ->
            Triple(site, custom, lat)
        }.combine(
            combine(readyMinKbps, readyNeedCount, maxFail) { kbps, need, fail ->
                Triple(kbps, need, fail)
            }
        ) { a, b ->
            val site = com.freeproxy.app.net.TargetSite.from(a.first)
            com.freeproxy.app.net.ReadyBar(
                site = site,
                url = if (site == com.freeproxy.app.net.TargetSite.CUSTOM) a.second else site.defaultUrl,
                maxLatencyMs = a.third.toLong(),
                minKbps = b.first.toLong(),
                needCount = b.second,
                maxFail = b.third,
            ).normalized()
        }
}
