package com.freeproxy.app.ui

import android.app.Application
import android.content.Intent
import android.net.Uri
import androidx.activity.result.ActivityResult
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import com.freeproxy.app.FreeProxyApp
import com.freeproxy.app.data.ProxyRepository
import com.freeproxy.app.data.model.ProxyInfo
import com.freeproxy.app.data.model.VpnStatus
import com.freeproxy.app.net.OkHttpFactory
import com.freeproxy.app.net.ReadyBar
import com.freeproxy.app.net.ReadyFinder
import com.freeproxy.app.net.ReadyWatchdog
import com.freeproxy.app.net.TargetSite
import com.freeproxy.app.net.ValLevel
import com.freeproxy.app.net.ValidationTester
import com.freeproxy.app.proxy.LocalHttpProxyServer
import com.freeproxy.app.vpn.LogLevel
import com.freeproxy.app.vpn.ProxyVpnService
import com.freeproxy.app.vpn.SingBoxManager
import com.freeproxy.app.vpn.VpnStateManager
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.async
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.OutputStreamWriter
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

data class LogLine(val ts: String, val text: String, val level: Level = Level.INFO) {
    enum class Level { INFO, OK, WARN, ERR }
}

data class HomeState(
    val vpnStatus: VpnStatus = VpnStatus.IDLE,
    val selectedProxy: ProxyInfo? = null,
    val sessionStart: Long? = null,
    val bytesIn: Long = 0,
    val bytesOut: Long = 0,
    val rateIn: Long = 0,
    val rateOut: Long = 0,
    val message: String? = null,
    /** 全库条数（SQL 计数，不受列表展示上限影响） */
    val storedCount: Int = 0,
    /** 全库可用条数（隧道实测通过，SQL 聚合） */
    val usableCount: Int = 0,
    val logs: List<LogLine> = emptyList(),
    // ===== T4.2 自动挑最快 =====
    val autoPickBeforeConnect: Boolean = false,
    val autoPickMessage: String? = null,
    val autoPickProgress: Int = 0,
    // ===== T4.4 本地代理服务 =====
    val localProxyPort: Int? = null,
    val localProxyRunning: Boolean = false,
    // ===== 锁定出口（固定 IP 语义）=====
    /** 已锁定的节点；非空表示出口固定，任何入口都不会自动换 */
    val lockedProxy: ProxyInfo? = null,
    /** 锁定相关的一句话提示（复测中 / 复测未通过） */
    val lockNotice: String? = null,
)

class HomeViewModel(app: Application) : AndroidViewModel(app) {
    private val appCtx = getApplication<FreeProxyApp>()
    private val repo: ProxyRepository = appCtx.repository
    private val validationTester: ValidationTester = appCtx.validationTester

    private val logsFlow = MutableStateFlow<List<LogLine>>(emptyList())
    private var maxLogLines = 80

    // ===== 自动挑最快状态 =====
    private val autoPickMessageFlow = MutableStateFlow<String?>(null)
    private val autoPickProgressFlow = MutableStateFlow(0)

    // ===== 自动挑开关（读写都走 UserPreferences）=====
    private val autoPickFlow = MutableStateFlow(false)

    // ===== 锁定出口 =====
    private val lockedIdFlow = MutableStateFlow(0L)
    private val lockNoticeFlow = MutableStateFlow<String?>(null)

    // ===== 本地代理服务 =====
    private val localProxyPortFlow = MutableStateFlow<Int?>(null)
    private val localProxyRunningFlow = MutableStateFlow(false)
    private var localProxyServer: LocalHttpProxyServer? = null

    // ===== 连接前 auto-pick 正在执行的 Job（避免重入）=====
    @Volatile private var pickingJob: Job? = null

    fun log(text: String, level: LogLine.Level = LogLine.Level.INFO) {
        val ts = SimpleDateFormat("HH:mm:ss", Locale.getDefault()).format(Date())
        val line = LogLine(ts, text, level)
        logsFlow.value = (logsFlow.value + listOf(line)).takeLast(maxLogLines)
    }

    /** 清空进程日志 */
    fun clearLogs() { logsFlow.value = emptyList() }

    /** 把当前进程日志导出为 TXT（可复用、可留存调试） */
    suspend fun exportLogs(uri: Uri): Int = withContext(Dispatchers.IO) {
        val lines = logsFlow.value
        if (lines.isEmpty()) return@withContext 0
        val dateTag = SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.getDefault()).format(Date())
        val header = "# Relay 连接进程日志  $dateTag" +
            "  共 ${lines.size} 条\n" +
            "# level / time / message\n"
        runCatching {
            appCtx.contentResolver.openOutputStream(uri)?.use { out ->
                OutputStreamWriter(out).use { w ->
                    w.write(header)
                    lines.forEach { l ->
                        val tag = when (l.level) {
                            LogLine.Level.INFO -> "INFO"
                            LogLine.Level.OK   -> "OK  "
                            LogLine.Level.WARN -> "WARN"
                            LogLine.Level.ERR  -> "ERR "
                        }
                        w.write("[${tag}] ${l.ts}  ${l.text}\n")
                    }
                    w.flush()
                }
            }
        }
        lines.size
    }

    /** 保证首次进入首页时，DB 中选中项会同步到 state */
    fun refreshSelected() {
        viewModelScope.launch {
            runCatching {
                val all = repo.observeAll().first()
                if (all.none { it.selected }) {
                    val firstUsable = all.firstOrNull { it.isUsable(failLimitNow) }
                    if (firstUsable != null) repo.setSelected(firstUsable.id)
                }
            }.onFailure { t ->
                com.freeproxy.app.CrashLog.write(appCtx, "首页同步选中节点", t)
            }
        }
        // 同步 autoPickBeforeConnect 初始值
        viewModelScope.launch {
            appCtx.userPrefs.autoPickBeforeConnect.collect { v ->
                autoPickFlow.value = v
            }
        }
        // 锁定出口：连接、重连、复测都只认它
        viewModelScope.launch {
            appCtx.userPrefs.lockedProxyId.collect { v -> lockedIdFlow.value = v }
        }
    }

    fun setAutoPickBeforeConnect(on: Boolean) {
        viewModelScope.launch {
            // 「自动挑最快」与「锁定出口」互斥：要自动挑就意味着出口可以变，
            // 两者同时开着只会让用户以为固定了、其实每连一次都换 IP。
            if (on && lockedIdFlow.value != 0L) {
                appCtx.userPrefs.setLockedProxyId(0L)
                log("已开启自动挑最快，锁定已解除", LogLine.Level.WARN)
            }
            appCtx.userPrefs.setAutoPickBeforeConnect(on)
            // DataStore flow 会自动回写到 autoPickFlow
        }
    }

    val state: StateFlow<HomeState> = combine(
        VpnStateManager.state,
        repo.observeAll(),
        logsFlow,
        autoPickFlow,
        autoPickMessageFlow,
        autoPickProgressFlow,
        localProxyPortFlow,
        localProxyRunningFlow,
        lockedIdFlow,
        lockNoticeFlow,
        repo.observeCount(),
        repo.observeUsableCount(),
    ) { args: Array<Any?> ->
        @Suppress("UNCHECKED_CAST")
        val vs = args[0] as VpnStateManager.State
        @Suppress("UNCHECKED_CAST")
        val proxies = args[1] as List<ProxyInfo>
        @Suppress("UNCHECKED_CAST")
        val logs = args[2] as List<LogLine>
        val ap = args[3] as Boolean
        val apMsg = args[4] as String?
        val apProg = args[5] as Int
        val lpPort = args[6] as Int?
        val lpRun = args[7] as Boolean
        val lockedId = args[8] as Long
        val lockNote = args[9] as String?
        HomeState(
            vpnStatus = vs.status,
            selectedProxy = vs.activeProxy ?: proxies.firstOrNull { it.selected },
            sessionStart = vs.sessionStart,
            bytesIn = vs.bytesIn,
            bytesOut = vs.bytesOut,
            rateIn = vs.rateIn,
            rateOut = vs.rateOut,
            message = vs.lastError,
            storedCount = args[10] as Int,
            usableCount = args[11] as Int,
            logs = logs.takeLast(8),
            autoPickBeforeConnect = ap,
            autoPickMessage = apMsg,
            autoPickProgress = apProg,
            localProxyPort = lpPort,
            localProxyRunning = lpRun,
            lockedProxy = proxies.firstOrNull { it.id == lockedId && lockedId != 0L },
            lockNotice = lockNote,
        )
    }.stateIn(viewModelScope, SharingStarted.Eagerly, HomeState())

    /**
     * 如果还没给过VPN授权，返回可启动的Intent（需要Activity用registerForActivityResult 发起）；
     * 否则返回 null 表示可直接 startVpn。
     */
    fun prepareVpnIntent(): Intent? = android.net.VpnService.prepare(appCtx)

    fun onPrepareResult(result: ActivityResult) {
        if (result.resultCode != android.app.Activity.RESULT_OK) {
            log("用户取消了 VPN 授权", LogLine.Level.WARN)
            return
        }
        val p = VpnPrepareBridge.pending ?: state.value.selectedProxy
        if (p == null) {
            log("没有可用的代理配置", LogLine.Level.ERR)
            return
        }
        VpnPrepareBridge.pending = null
        startVpn(p)
    }

    /**
     * 首页大按钮点击入口，返回到底是「已启动连接/断开」还是「需要跳VPN授权」
     */
    sealed class ToggleOutcome {
        data object Switched : ToggleOutcome()
        data object NeedPrepare : ToggleOutcome()
        data class Invalid(val reason: String) : ToggleOutcome()
        data object AutoPicking : ToggleOutcome() // 正在后台挑最快，UI 显示进度
    }

    fun toggle(selected: ProxyInfo?): ToggleOutcome {
        val cur = state.value.vpnStatus
        return when (cur) {
            VpnStatus.CONNECTED, VpnStatus.CONNECTING -> {
                stopVpn()
                ToggleOutcome.Switched
            }
            else -> {
                // 锁定优先：不看自动挑、不看历史选中，只连锁定的那一条
                val lockedNode = state.value.lockedProxy
                if (lockedNode != null) {
                    startVpn(lockedNode)
                    return if (lockNoticeFlow.value == null) ToggleOutcome.Switched
                    else ToggleOutcome.AutoPicking
                }
                // 如果开启了自动挑，或者 selected 为空 → 先后台 pickBestFast()，完成后再真正连接
                val shouldAuto = autoPickFlow.value || selected == null
                if (shouldAuto) {
                    if (pickingJob?.isActive == true) return ToggleOutcome.AutoPicking
                    // 异步启动：挑完后自动走 VPN 连接流程（需要授权会走 NeedPrepare）
                    pickingJob = viewModelScope.launch(Dispatchers.IO) {
                        val best = pickBestFast()
                        if (best == null) {
                            autoPickMessageFlow.value = "未找到可用节点，请先发现或导入代理"
                            delay(2500)
                            autoPickMessageFlow.compareAndSet(
                                "未找到可用节点，请先发现或导入代理",
                                null
                            )
                            return@launch
                        }
                        // 把 best 写入 selected，然后发起 VPN（用 post 切换到主线程处理 prepare 检查）
                        withContext(Dispatchers.Main) {
                            val intent = prepareVpnIntent()
                            if (intent != null) {
                                VpnPrepareBridge.pending = best
                                log("等待 VPN 授权…", LogLine.Level.WARN)
                                // 外部 Activity 需要观察 pending 变化，这里我们用 VpnPrepareBridge 桥接
                            } else {
                                startVpn(best)
                            }
                        }
                    }
                    return ToggleOutcome.AutoPicking
                }
                val p = selected
                if (p == null || !p.isUsable(failLimitNow)) return ToggleOutcome.Invalid("请先在「节点」页选一个可用节点")
                // 陈旧结论不能直接连。免费池节点常在几十分钟内失效，数据库里的
                // 「可用」只是上一次的结论：直接连上去的结果就是截图里那样，
                // 首页写着「隧道已连接 · 90ms」，浏览器/YouTube 全打不开，
                // 内核日志里是 `dial tcp 82.38.81.24:25070: i/o timeout`。
                if (isStale(p)) {
                    if (pickingJob?.isActive == true) return ToggleOutcome.AutoPicking
                    pickingJob = viewModelScope.launch(Dispatchers.IO) {
                        log("${p.display()} 的可用结论已超过 ${STALE_MIN} 分钟，先重新确认…",
                            LogLine.Level.INFO)
                        val best = pickBestFast() ?: p   // 真找不到就仍按用户选的试
                        withContext(Dispatchers.Main) {
                            val intent = prepareVpnIntent()
                            if (intent != null) {
                                VpnPrepareBridge.pending = best
                                log("等待 VPN 授权…", LogLine.Level.WARN)
                            } else {
                                startVpn(best)
                            }
                        }
                    }
                    return ToggleOutcome.AutoPicking
                }
                // 仅 HTTP 的节点连上也打不开 HTTPS 站点：当场说清楚，不让用户以为连上就能上网
                if (p.httpOnly()) {
                    return ToggleOutcome.Invalid("该节点仅能代理 HTTP，浏览器打不开 HTTPS 站点：请用「找可用」换一个")
                }
                val intent = prepareVpnIntent()
                if (intent != null) {
                    VpnPrepareBridge.pending = p
                    log("等待 VPN 授权…", LogLine.Level.WARN)
                    ToggleOutcome.NeedPrepare
                } else {
                    startVpn(p)
                    ToggleOutcome.Switched
                }
            }
        }
    }

    /** 结论是否已经过期（免费池节点寿命短，超过 10 分钟就必须重新确认）。 */
    private fun isStale(p: ProxyInfo): Boolean {
        if (p.lastChecked <= 0L) return true
        return System.currentTimeMillis() - p.lastChecked > STALE_MS
    }

    /** 「最大失败次数」的实时值：选路/连接前置判断都用它，避免各处各写一个 5 */
    @Volatile
    private var failLimitNow: Int = com.freeproxy.app.data.model.ProxyInfo.DEFAULT_FAIL_LIMIT

    companion object {
        /** 可用结论的有效期：超过就当场复测，而不是连上再等看门狗。 */
        private const val STALE_MIN = 10
        private const val STALE_MS = STALE_MIN * 60 * 1000L
    }

    // ======================================================================
    // T4.2 自动挑最快：并发测试 n 条，选最快可用
    // ======================================================================

    suspend fun pickBestFast(): ProxyInfo? = withContext(Dispatchers.IO) {
        // 候选数以前写死 10，设置里的 autoPickTopN 只写不读，等于假配置
        val n = runCatching { appCtx.userPrefs.autoPickTopN.first() }
            .getOrDefault(10).coerceIn(3, 50)
        val testTimeoutMs = runCatching {
            appCtx.userPrefs.testTimeoutMs.first()
        }.getOrDefault(8000)

        // 步骤 1：候选集
        val candidates = runCatching { repo.topValid(n) }.getOrNull()
            ?.takeIf { it.isNotEmpty() }
            ?: run {
                val all = runCatching { repo.getAll() }.getOrElse { emptyList() }
                all.sortedBy { it.latencyMs ?: Long.MAX_VALUE }.take(n)
            }
        if (candidates.isEmpty()) return@withContext null

        autoPickProgressFlow.value = 0
        autoPickMessageFlow.value = "挑最快节点 0/${candidates.size} ..."

        // 步骤 2：并发跑 L3 HTTPS 验证，retries = 0（快速挑）
        val results: MutableMap<Long, Pair<ProxyInfo, com.freeproxy.app.net.ValResult>> =
            java.util.concurrent.ConcurrentHashMap()
        var doneCount = 0

        val deferreds = candidates.map { p ->
            async(Dispatchers.IO) {
                runCatching {
                    val r = validationTester.validate(
                        p,
                        levels = setOf(ValLevel.L3_HTTPS_GOOGLE),
                        timeoutMs = testTimeoutMs,
                        retries = 0,
                    )
                    results[p.id] = p to r
                    // 写回验证结果到 DB
                    if (p.id > 0) {
                        runCatching { repo.updateValidation(p.id, r) }
                    }
                    synchronized(this@HomeViewModel) {
                        doneCount++
                        autoPickProgressFlow.value = (doneCount * 100) / candidates.size
                        autoPickMessageFlow.value =
                            "挑最快节点 $doneCount/${candidates.size} ..."
                    }
                }
            }
        }
        deferreds.forEach { it.await() }

        val list = results.values.toList()

        // 步骤 3：优先级筛选
        // 1) okL3=true 且 latencyMs 最小
        val l3Best = list.filter { it.second.okL3 }
            .minByOrNull { it.second.latencyMs ?: Long.MAX_VALUE }
        if (l3Best != null) {
            autoPickMessageFlow.value =
                "已挑最快(L3) ${l3Best.first.display()} 延迟 ${l3Best.second.latencyMs}ms"
            delay(1500)
            autoPickMessageFlow.value = null
            // 把选中项写入仓库
            runCatching { repo.setSelected(l3Best.first.id) }
            return@withContext l3Best.first
        }
        // 2) L2 ok 最小延迟
        val l2Candidates = list.filter {
            val r = it.second
            r.okL2 || // 如果我们只测了 L3，这里会 okL2=false；降级看 L1+httpsTunnel
                (r.okL1 && r.httpsTunnel) ||
                (it.first.workCount + it.first.failCount > 0 && it.first.successRate() > 0.5)
        }
        val l2Best = l2Candidates
            .minByOrNull { it.second.latencyMs ?: Long.MAX_VALUE }
        if (l2Best != null) {
            autoPickMessageFlow.value =
                "已挑最快(L2回退) ${l2Best.first.display()}"
            delay(1500)
            autoPickMessageFlow.value = null
            runCatching { repo.setSelected(l2Best.first.id) }
            return@withContext l2Best.first
        }
        // 3) workCount+failCount==0（未测过）：随机挑 L1 TCP 通过的
        val l1Best = list.filter { it.second.okL1 }
            .minByOrNull { it.second.latencyMs ?: Long.MAX_VALUE }
        if (l1Best != null) {
            autoPickMessageFlow.value =
                "已挑最快(L1回退) ${l1Best.first.display()}"
            delay(1500)
            autoPickMessageFlow.value = null
            runCatching { repo.setSelected(l1Best.first.id) }
            return@withContext l1Best.first
        }
        // 4) 都不行，null
        autoPickMessageFlow.value = null
        null
    }

    // ======================================================================
    // VPN 启停
    // ======================================================================

    /** 用户主动断开/切换（区别于意外断线，用于「断线自动重连」判定） */
    @Volatile private var userRequestedStop = false
    /** 自动重连已尝试次数（指数退避，最多 3 次） */
    @Volatile private var reconnectAttempts = 0

    /**
     * 连接唯一入口（首页按钮、列表切换、断线重连、授权回调都走这里）。
     *
     * 锁定语义在此收口：锁定后不允许任何路径换成别的节点；锁定的节点也必须
     * 复测通过才连，打不开就如实停下，绝不「顺手挑个最快的」，
     * 那正是会让需要稳定出口的平台触发风控的行为。
     */
    fun startVpn(p: ProxyInfo) {
        val lockedId = lockedIdFlow.value
        if (lockedId != 0L && p.id != lockedId) {
            log("已锁定，忽略对 ${p.display()} 的连接；如需切换请先解锁", LogLine.Level.WARN)
            return
        }
        if (lockedId != 0L) {
            startLockedExit(p)
            return
        }
        startVpnNow(p)
    }

    /** 锁定出口的连接：新鲜结论直接用，过期就只复测这一条 */
    private fun startLockedExit(p: ProxyInfo) {
        if (!isStale(p) && p.isUsable(failLimitNow)) {
            startVpnNow(p)
            return
        }
        log("复测锁定的出口 ${p.display()} …", LogLine.Level.INFO)
        lockNoticeFlow.value = "正在复测锁定的出口 ${p.display()}…"
        viewModelScope.launch(Dispatchers.IO) {
            val timeout = runCatching { appCtx.userPrefs.testTimeoutMs.first() }.getOrDefault(8000)
            val r = runCatching {
                validationTester.validate(
                    p, levels = setOf(ValLevel.L3_HTTPS_GOOGLE),
                    timeoutMs = timeout, retries = 1,
                )
            }.getOrNull()
            if (r != null && p.id > 0) runCatching { repo.updateValidation(p.id, r) }
            if (r?.okL3 == true) {
                lockNoticeFlow.value = null
                withContext(Dispatchers.Main) { startVpnNow(p) }
            } else {
                lockNoticeFlow.value =
                    "锁定的节点现在打不开，已保持断开：不会自动换节点。要联网可到「节点」页解锁"
                log("锁定 ${p.display()} 复测未通过，保持断开（未换节点）", LogLine.Level.ERR)
            }
        }
    }

    private fun startVpnNow(p: ProxyInfo) {
        if (!p.isUsable(failLimitNow)) {
            log("代理不可用 ${p.display()}", LogLine.Level.ERR)
            return
        }
        userRequestedStop = false
        log("使用 ${p.type.value} ${p.display()} 建立隧道", LogLine.Level.INFO)
        // 同步发起 startForegroundService：异步协程会引入「点击后无响应」的时序竞态；
        // 轻量投影缺 configJson 的问题由 ProxyVpnService 内部用 getById 补全。
        startProxyVpnServiceSvc(p)
        // 10s 内还没连上就提示用户可能失败
        val id = Job()
        viewModelScope.launch(id) {
            delay(12_000)
            val s = VpnStateManager.state.value.status
            if (s == VpnStatus.CONNECTING) {
                log("连接时间较长，可能代理响应慢或已失效", LogLine.Level.WARN)
            }
        }
    }

    fun stopVpn() {
        userRequestedStop = true
        reconnectAttempts = 0
        log("主动断开隧道", LogLine.Level.INFO)
        val svc = Intent(appCtx, ProxyVpnService::class.java)
            .setAction(ProxyVpnService.ACTION_STOP)
        appCtx.startService(svc)
    }

    /**
     * 隧道运行中切换节点：断开旧隧道后自动重连到新节点，无需用户手动断开再连。
     * 调用方已先完成 setSelected；这里只负责「断旧 → 连新」。
     */
    fun switchNode(p: ProxyInfo) {
        log("切换节点 → ${p.display()}", LogLine.Level.INFO)
        userRequestedStop = true // 主动切换不算意外断线，不触发自动重连
        reconnectAttempts = 0
        val st = VpnStateManager.state.value.status
        if (st == VpnStatus.CONNECTED || st == VpnStatus.CONNECTING || st == VpnStatus.DISCONNECTING) {
            stopVpn()
        }
        viewModelScope.launch {
            // 等旧隧道真正释放（tun 关闭、状态机回落），再建新连接，避免 establish 撞车。
            // 等待上限用设置里的「连接超时」：以前写死 4000，设置项只显示不生效。
            val releaseWaitMs = runCatching {
                appCtx.userPrefs.connectTimeoutMs.first()
            }.getOrDefault(10_000).coerceIn(1_000, 30_000)
            var waited = 0
            while (waited < releaseWaitMs) {
                val s = VpnStateManager.state.value.status
                if (s != VpnStatus.CONNECTED && s != VpnStatus.CONNECTING && s != VpnStatus.DISCONNECTING) break
                delay(150); waited += 150
            }
            startVpn(p)
        }
    }

    /**
     * 断线自动重连（设置页「断线自动重连」开关的真实消费方）：
     * 隧道意外断开/连接错误时，按 2s/4s/8s 退避自动重连当前节点，最多 3 次。
     * 用户主动断开或切换节点时不触发。
     */
    private fun maybeAutoReconnect(reason: String) {
        if (userRequestedStop) return
        viewModelScope.launch {
            val enabled = runCatching {
                appCtx.userPrefs.autoReconnect.first()
            }.getOrDefault(false)
            if (!enabled) return@launch
            if (reconnectAttempts >= 3) {
                log("自动重连已尝试 3 次仍未恢复，请检查节点或手动重连", LogLine.Level.ERR)
                reconnectAttempts = 0
                return@launch
            }
            val lockedId = lockedIdFlow.value
            val p = if (lockedId != 0L) {
                runCatching { repo.getById(lockedId) }.getOrNull()
            } else {
                state.value.selectedProxy ?: runCatching { repo.getSelected() }.getOrNull()
            }
            if (p == null) {
                log("自动重连中止：没有选中的节点", LogLine.Level.WARN)
                return@launch
            }
            reconnectAttempts++
            // 2s / 4s / 8s 指数退避，与设置页文案一致（以前是 2/4/6，文字对不上实现）
            val waitMs = 2000L shl (reconnectAttempts - 1)
            val totalAttempts = 3
            log("$reason，${waitMs / 1000}s 后自动重连（第 $reconnectAttempts/$totalAttempts 次）", LogLine.Level.WARN)
            delay(waitMs)
            if (userRequestedStop) return@launch
            startVpn(p)
        }
    }

    /**
     * 换出口但不断隧道：先让内核把 selector 指到目标节点，成功就只更新状态；
     * 目标节点不在已部署的 fleet 里（例如刚补货的新节点）才退回「断开重连」。
     */
    private fun switchExitSeamless(p: ProxyInfo) {
        viewModelScope.launch(Dispatchers.IO) {
            // 列表流是轻量投影（不含 configJson），必须取完整实体才能和核内节点对上
            val full = runCatching { repo.getById(p.id) }.getOrNull() ?: p
            val ok = runCatching { SingBoxManager.selectExit(full) }.getOrDefault(false)
            if (ok) {
                VpnStateManager.update { copy(activeProxy = full) }
                VpnStateManager.appendLog(
                    LogLevel.INFO, "出口已切到 ${full.display()}（隧道未重建）",
                )
                log("已切到 ${full.display()}（隧道未中断）", LogLine.Level.OK)
            } else {
                log("目标节点未部署，断开重连到 ${full.display()}", LogLine.Level.WARN)
                stopVpn()
                delay(600)
                startVpn(full)
            }
        }
    }

    private fun startProxyVpnServiceSvc(p: ProxyInfo) {
        val svc = Intent(appCtx, ProxyVpnService::class.java)
            .setAction(ProxyVpnService.ACTION_START)
            .putExtra(ProxyVpnService.EXTRA_PROXY, p)
        if (android.os.Build.VERSION.SDK_INT >= android.os.Build.VERSION_CODES.O) {
            appCtx.startForegroundService(svc)
        } else {
            appCtx.startService(svc)
        }
    }

    // ======================================================================
    // T4.4 本地代理服务启停
    // ======================================================================

    fun startLocalProxy() {
        val cur = localProxyRunningFlow.value
        if (cur) return
        viewModelScope.launch(Dispatchers.IO) {
            try {
                val selected = state.value.selectedProxy
                val server = LocalHttpProxyServer(
                    baseOkHttp = appCtx.okhttp,
                    selected = selected,
                    // 设置里的「连接超时」真正生效的地方：上游建连与普通请求都按它来
                    connectTimeoutMs = {
                        runCatching { kotlinx.coroutines.runBlocking {
                            appCtx.userPrefs.connectTimeoutMs.first()
                        } }.getOrDefault(10_000)
                    },
                )
                localProxyServer = server
                server.start(viewModelScope)
                // 等待 start 绑定好端口（最多 1s）
                var waited = 0
                while (server.localPort == 0 && !server.isRunning && waited < 1000) {
                    delay(50); waited += 50
                }
                if (server.isRunning && server.localPort in 1..65535) {
                    localProxyPortFlow.value = server.localPort
                    localProxyRunningFlow.value = true
                    withContext(Dispatchers.Main) {
                        log("本地代理服务已启动 127.0.0.1:${server.localPort}", LogLine.Level.OK)
                    }
                } else {
                    log("本地代理服务启动失败（端口占用？）", LogLine.Level.ERR)
                    runCatching { server.close() }
                    localProxyServer = null
                }
            } catch (t: Throwable) {
                log("本地代理服务异常: ${t.message}", LogLine.Level.ERR)
                VpnStateManager.appendLog(
                    com.freeproxy.app.vpn.LogLevel.ERROR,
                    "LocalHttpProxy start err: ${t.message}"
                )
            }
        }
    }

    fun stopLocalProxy() {
        val server = localProxyServer
        localProxyServer = null
        localProxyRunningFlow.value = false
        localProxyPortFlow.value = null
        runCatching { server?.close() }
        log("本地代理服务已停止", LogLine.Level.INFO)
    }

    // 更新本地代理使用的选中节点（当用户切换选中时调用）
    private fun updateLocalProxySelected(p: ProxyInfo?) {
        localProxyServer?.updateSelected(p)
    }

    /** 让首页观察 VPN 状态变化时追加日志 */
    private var lastStatus: VpnStatus? = null

    // ===== 维持：连接后周期复测，失效自动换节点 =====
    private val readyFinder = ReadyFinder(repo, validationTester, appCtx::readyFleet)
    private val watchdog = ReadyWatchdog(repo, readyFinder) {
        // 锁定状态直接从偏好里读：节点页锁定 / 解锁后，维持的行为要立刻跟着变，
        // 不能等下一次启动才生效。
        appCtx.userPrefs.lockedProxyId.first()
    }

    private fun startWatchdogIfNeeded() {
        viewModelScope.launch {
            if (!appCtx.userPrefs.keepReady.first()) return@launch
            if (watchdog.isRunning()) return@launch
            val site = TargetSite.from(appCtx.userPrefs.targetSite.first())
            val bar = ReadyBar(
                site = site,
                url = if (site == TargetSite.CUSTOM) appCtx.userPrefs.customTargetUrl.first() else site.defaultUrl,
                maxLatencyMs = appCtx.userPrefs.readyMaxLatencyMs.first().toLong(),
                minKbps = appCtx.userPrefs.readyMinKbps.first().toLong(),
                needCount = appCtx.userPrefs.readyNeedCount.first(),
            )
            val interval = appCtx.userPrefs.keepReadyIntervalSec.first()
            watchdog.start(
                scope = viewModelScope,
                barIn = bar,
                intervalSec = interval,
                current = { state.value.selectedProxy },
                onSwitch = { next ->
                    log("维持：切换到 ${next.display()}", LogLine.Level.WARN)
                    switchExitSeamless(next)
                },
                onMessage = { msg -> log(msg, LogLine.Level.INFO) },
            )
            log("维持已开启：每 ${interval} 秒复测，不可用自动换节点", LogLine.Level.INFO)
        }
    }

    private fun stopWatchdog() {
        if (watchdog.isRunning()) {
            watchdog.stop()
            log("维持已停止", LogLine.Level.INFO)
        }
    }

    fun startStatusLogger() {
        viewModelScope.launch {
            VpnStateManager.state.collect { s ->
                val st = s.status
                // 同步 activeProxy 给本地代理（当 VPN 侧 active 变化时）
                s.activeProxy?.let { updateLocalProxySelected(it) }
                if (st != lastStatus) {
                    when (st) {
                        VpnStatus.CONNECTING -> log("隧道建立中…", LogLine.Level.INFO)
                        VpnStatus.CONNECTED -> {
                            s.activeProxy?.let { p ->
                                log("已连接 ${p.display()}（${p.type.value}）", LogLine.Level.OK)
                            } ?: log("隧道已连接", LogLine.Level.OK)
                            reconnectAttempts = 0
                            startWatchdogIfNeeded()
                        }
                        VpnStatus.DISCONNECTING -> log("隧道关闭中…", LogLine.Level.INFO)
                        VpnStatus.IDLE -> {
                            if (lastStatus == VpnStatus.CONNECTED || lastStatus == VpnStatus.CONNECTING) {
                                log("隧道已关闭", LogLine.Level.INFO)
                                // 意外断开（非用户主动 stop/切换）→ 断线自动重连
                                maybeAutoReconnect("隧道意外断开")
                            }
                            stopWatchdog()
                        }
                        VpnStatus.ERROR -> {
                            log("连接错误：${s.lastError ?: "未知"}", LogLine.Level.ERR)
                            stopWatchdog()
                            maybeAutoReconnect("连接错误")
                        }
                    }
                    lastStatus = st
                }
            }
        }
    }

    override fun onCleared() {
        watchdog.stop()
        stopLocalProxy()
        super.onCleared()
    }

    init {
        startStatusLogger()
        // 设置里的「最大失败次数」是选路与连接的前置门槛，随改随生效
        viewModelScope.launch {
            appCtx.userPrefs.maxFail.collect { failLimitNow = it.coerceIn(1, 50) }
        }
    }
}
