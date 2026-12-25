package com.freeproxy.app.vpn

import android.content.Context
import android.net.ConnectivityManager
import android.net.LinkProperties
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import android.util.Log
import com.freeproxy.app.data.model.ProxyInfo
import com.freeproxy.app.data.model.ProxyType
import com.freeproxy.app.data.model.VpnStatus
import io.nekohasekai.libbox.BridgeOptions
import io.nekohasekai.libbox.BridgeSession
import io.nekohasekai.libbox.CommandServer
import io.nekohasekai.libbox.CommandServerHandler
import io.nekohasekai.libbox.ConnectionOwner
import io.nekohasekai.libbox.ExchangeContext
import io.nekohasekai.libbox.InterfaceUpdateListener
import io.nekohasekai.libbox.Libbox
import io.nekohasekai.libbox.LocalDNSTransport
import io.nekohasekai.libbox.NeighborUpdateListener
import io.nekohasekai.libbox.NetworkInterface
import io.nekohasekai.libbox.NetworkInterfaceIterator
import io.nekohasekai.libbox.Notification
import io.nekohasekai.libbox.OverrideOptions
import io.nekohasekai.libbox.PlatformInterface
import io.nekohasekai.libbox.PlatformUser
import io.nekohasekai.libbox.SetupOptions
import io.nekohasekai.libbox.ShellSession
import io.nekohasekai.libbox.StringIterator
import io.nekohasekai.libbox.SystemProxyStatus
import io.nekohasekai.libbox.TunOptions
import io.nekohasekai.libbox.WIFIState
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.net.InetSocketAddress
import java.net.Socket

/**
 * sing-box 内核封装（基于 v1.14.3 libbox CommandServer）。
 *
 * 架构与桌面端 core/batch_probe.py 同构：**一个内核常驻全部节点**，
 * 每个节点有一个独立的 mixed 入站端口（21001..）和 route 规则，VPN 主入站
 * 固定 127.0.0.1:2080（final 指向当前选中节点）。
 *
 * 这样「找可用」与「VPN 连接」彻底隔离：探测不会切换/重启内核，
 * 不会把用户正在使用的 VPN 出口切走，且所有节点可真正并发探测。
 */
object SingBoxManager {

    const val LOCAL_HOST = "127.0.0.1"
    const val LOCAL_PORT = 2080
    /** TUN 入站标签：VPN 主流量走它，不再经 App 手写 TCP 栈。 */
    const val TUN_INBOUND_TAG = "tun-in"
    /** TUN 自身地址（VpnService.Builder.addAddress 必须与这里一致）。 */
    const val TUN_IP = "10.0.2.1"
    const val TUN_IPV6 = "fd00:2::1"
    /**
     * TUN MTU。1400 而不是 1500：SS/VLESS 封装还要占 40~80 字节，
     * 1500 的包封装后必然超过物理链路 MTU，只能靠 IP 分片出境，
     * 而境外路径上分片被丢是常态——症状正是「小请求通、大响应卡住」。
     */
    const val TUN_MTU = 1400
    const val PROBE_PORT_BASE = 21000
    /** 单次常驻的探测入站上限；超出时由 ReadyFinder 分批 */
    const val MAX_FLEET_NODES = 64

    private const val TAG = "SingBox"
    private const val VPN_INBOUND_TAG = "vpn"
    private const val DIRECT_TAG = "direct"
    private const val DNS_REMOTE_TAG = "dns-remote"
    private const val DNS_CN_TAG = "dns-cn"
    private const val DNS_FAKE_TAG = "dns-fake"
    /**
     * VPN 出口选择器（selector）的 tag。
     *
     * 3.7.5 之前换出口 = 重建整份配置 = 关闭并重建 TUN = 全机连接当场断。
     * 现在 fleet 是静态的，出口由 selector 指向某个 n_x，换出口只是
     * 一次本地 HTTP 调用（clash_api 的 PUT /proxies），TUN 一根头发都不动。
     */
    private const val VPN_OUT_TAG = "vpn-out"
    /** 本地 clash_api 端口：只监听 127.0.0.1，配合 secret，不对外暴露。 */
    const val CLASH_API_PORT = 2090
    private const val CLASH_API_SECRET = "relay-local-exit"
    private const val RULESET_GEOSITE_CN = "geosite-cn"
    private const val RULESET_GEOIP_CN = "geoip-cn"

    @Volatile private var server: CommandServer? = null
    @Volatile private var startedFingerprint: String? = null

    /**
     * 智能路由开关：由 ProxyVpnService 在连接前按用户设置写入。
     *
     * true  → 国内域名/IP 在内核里直接走 direct（不经过节点），海外走节点；
     * false → 全局：一切流量（含国内站）都从节点出去。
     *
     * 这是「连上之后国内网站也打不开」的根治点：全量代理时，baidu 这类
     * 国内站要从香港/日本节点回连国内 CDN，很多国内站点对境外回源直接
     * 重置或极慢；同时国内域名被送到境外的 DoH 去解析，拿到的 CDN 节点
     * 也是给境外用户的那一批，回连更慢。用户看到的就是「连上就整机断网」。
     */
    @Volatile var smartRouting: Boolean = true

    /** 已释放到 filesDir 的 CN 规则集（内核只能读真实文件路径，读不了 assets）。 */
    @Volatile private var geositeCnFile: File? = null
    @Volatile private var geoipCnFile: File? = null

    /** CN 规则集是否就位（决定了智能分流能不能真正生效）。 */
    val ruleSetReady: Boolean
        get() = geositeCnFile?.exists() == true && geoipCnFile?.exists() == true

    /**
     * 当前内核里常驻的节点（完整实体，含 configJson）。
     *
     * 存在的理由：VPN 连接时**不能**把 fleet 缩成 1 个节点。
     * 旧实现 startVpn 调 ensureRunning(单节点)，内核被重载成「只有 VPN 那个节点」，
     * 用户随后一按「验证」/「测速」又重载一次——每一次重载都会让内核关闭并重建
     * tun inbound，而重建时 App 交出去的还是那个已经失效的旧 fd，
     * 结果是「显示已连接、整机断网」。这里保留 fleet，让重载只发生在
     * 节点集合真的变化时，并且永远保住正在使用的出口节点。
     */
    @Volatile private var currentFleet: List<ProxyInfo> = emptyList()

    @Volatile var probePorts: Map<Long, Int> = emptyMap()
        private set

    private val setupLock = Any()
    @Volatile private var setupDone = false
    private var platform: RelayPlatform? = null

    /** 应用上下文：用于在未 setup 时也能算出内核日志路径、导出环境快照 */
    @Volatile private var appCtx: Context? = null

    /** setup 失败原因（不再重复调用 Go 侧 setup，避免不确定行为） */
    @Volatile private var setupError: String? = null

    /** sing-box 内核日志落盘文件（由配置里的 log.output 指定） */
    @Volatile private var kernelLogFile: File? = null

    /** 最近一次启动失败原因（供 UI / 日志展示） */
    @Volatile var lastError: String? = null
        private set

    fun isRunning(): Boolean = server != null

    /** 节点对应的探测入站端口；未部署在 fleet 中时回退到 VPN 主入站 */
    fun probePort(p: ProxyInfo): Int = probePorts[p.id] ?: LOCAL_PORT

    /**
     * 节点自己的探测端口；**没有部署进内核时返回 null**。
     *
     * 探测必须用 null 判断「这个节点压根没进内核」，而不是回退到 2080：
     * 回退 2080 测的是当前 VPN 出口，出口坏了所有节点一起判死，
     * 出口好了所有节点一起判活 —— 两种结论都是假的。
     */
    fun probePortOrNull(p: ProxyInfo): Int? = probePorts[p.id]

    /**
     * 读取 sing-box 内核日志尾部。
     *
     * 这是判断「节点到底为什么连不通」的第一手证据：内核会明确写出
     * DNS 解析失败、出站拨号失败、TLS 握手失败、Reality 校验失败等原因，
     * 而 App 侧看到的往往只是笼统的 reset / timeout。
     */
    fun kernelLogTail(maxLines: Int = 300): String {
        val f = kernelLogFile ?: return "(内核日志文件未初始化)"
        if (!f.exists()) return "(内核日志为空)"
        return runCatching {
            val lines = f.readLines()
            if (lines.size > maxLines) {
                "…(前 ${lines.size - maxLines} 行已省略)…\n" + lines.takeLast(maxLines).joinToString("\n")
            } else {
                lines.joinToString("\n")
            }
        }.getOrElse { "(读取内核日志失败: ${it.message})" }
    }

    /** 最近一次成功上报给内核的默认接口（name + index），供诊断报告核对 */
    @Volatile var lastDefaultInterface: String? = null
        private set

    /**
     * 内核日志文件路径（供诊断导出使用）。
     *
     * 即使内核还没 setup 也要返回**预期路径**：否则诊断报告里显示「未初始化」，
     * 用户根本不知道日志本该出现在哪、是不是 App 的 bug。
     */
    fun kernelLogPath(): String? {
        kernelLogFile?.let { return it.absolutePath }
        val c = appCtx ?: return null
        return File(c.filesDir, "singbox-kernel.log").absolutePath
    }

    /** 往内核日志文件追加一行（与 sing-box 自身的追加写兼容） */
    private fun writeKernelLog(text: String) {
        val f = kernelLogFile ?: return
        runCatching {
            f.parentFile?.mkdirs()
            if (!f.exists()) f.writeText("")
            f.appendText("[relay] ${ts()} $text\n")
        }
    }

    private fun ts(): String =
        java.text.SimpleDateFormat("HH:mm:ss.SSS", java.util.Locale.US).format(java.util.Date())

    private fun stackOf(t: Throwable): String = buildString {
        append(t.javaClass.name).append(": ").append(t.message ?: "(no message)").append('\n')
        t.stackTrace.take(20).forEach { append("    at ").append(it).append('\n') }
        var c = t.cause
        var d = 0
        while (c != null && d < 3) {
            append("Caused by: ").append(c.javaClass.name).append(": ")
                .append(c.message ?: "(no message)").append('\n')
            c.stackTrace.take(10).forEach { append("    at ").append(it).append('\n') }
            c = c.cause
            d++
        }
    }

    /**
     * 进程启动即初始化内核并落一份环境快照。
     *
     * 目的：让诊断报告**永远有内容**。v3.3.21 的真机报告里
     * 「内核: (未初始化) / 内核日志未初始化 / App 运行日志: (无)」——
     * 三项全空，等于没有任何可分析的信息。原因是 App 日志只在内存里，
     * 进程一重启就丢；内核 setup 只在真正连接时才发生。
     * 这里把 setup 提前到进程启动，并把环境信息写进日志文件。
     */
    fun bootstrap(ctx: Context): Boolean {
        appCtx = ctx.applicationContext
        val ok = runCatching { ensureSetup(ctx) }.isSuccess
        if (ok) {
            writeKernelLog("bootstrap: libbox setup ok, app=${com.freeproxy.app.BuildConfig.VERSION_NAME}")
            VpnStateManager.appendLog(LogLevel.INFO, "内核 setup 就绪：${kernelLogPath()}")
        } else {
            val why = setupError ?: "未知原因"
            writeKernelLog("bootstrap: libbox setup FAILED ($why)")
            VpnStateManager.appendLog(LogLevel.ERROR, "内核 setup 失败：$why")
        }
        VpnStateManager.appendLog(LogLevel.INFO, "环境快照：\n${envSnapshot(ctx)}")
        return ok
    }

    /** 环境快照：诊断报告头部。设备/系统/内核状态一目了然。 */
    fun envSnapshot(ctx: Context): String = buildString {
        appendLine("Android: ${android.os.Build.VERSION.RELEASE} (API ${android.os.Build.VERSION.SDK_INT})")
        appendLine("设备: ${android.os.Build.MANUFACTURER} ${android.os.Build.MODEL}")
        appendLine("ABI: ${android.os.Build.SUPPORTED_ABIS.joinToString(",")}")
        appendLine("版本: ${com.freeproxy.app.BuildConfig.VERSION_NAME} (${com.freeproxy.app.BuildConfig.VERSION_CODE})")
        appendLine("内核日志: ${kernelLogPath() ?: "(未知)"}")
        appendLine("内核 setup: ${if (setupDone) "已完成" else "未完成"}" +
            (setupError?.let { "（$it）" } ?: ""))
        appendLine("内核实例: ${if (server != null) "运行中" else "未启动"}")
        appendLine("默认接口: ${lastDefaultInterface ?: "未上报（内核出站可能被暂停）"}")
        appendLine("探测端口: ${if (probePorts.isEmpty()) "无" else "${probePorts.size} 个"}")
        appendLine("filesDir 可写: ${runCatching {
            val probe = File(ctx.filesDir, ".relay_write_probe")
            probe.delete()
            probe.createNewFile()
        }.getOrDefault(false)}")
        appendLine("当前错误: ${lastError ?: "无"}")
    }

    /** 清空内核日志（用户手动清理时用） */
    fun clearKernelLog() {
        runCatching { kernelLogFile?.takeIf { it.exists() }?.writeText("") }
    }

    /**
     * 兼容旧调用：只加载单节点，VPN 主入站指向该节点。
     * 新流程应优先调用 [ensureFleet]。
     */
    @Synchronized
    fun ensureRunning(proxy: ProxyInfo, appContext: Context): Boolean =
        ensureFleet(listOf(proxy), proxy, appContext)

    /**
     * 把打包在 APK 里的 CN 规则集释放到 filesDir。
     *
     * sing-box 的 rule_set(local) 只认真实文件路径，读不了 assets；
     * 用「字节数一致」判定已释放，避免每次启动重写 100KB。
     * 释放失败不致命：配置里就不加分流规则，退回全局代理（弱一点，但不会不启动）。
     */
    fun ensureRuleSets(appContext: Context): Boolean {
        val dir = File(appContext.filesDir, "ruleset")
        if (!dir.exists() && !dir.mkdirs()) return false
        fun release(name: String): File? = runCatching {
            val bytes = appContext.assets.open("ruleset/$name.srs").use { it.readBytes() }
            val out = File(dir, "$name.srs")
            if (!out.exists() || out.length() != bytes.size.toLong()) out.writeBytes(bytes)
            out
        }.getOrNull()
        geositeCnFile = release(RULESET_GEOSITE_CN)
        geoipCnFile = release(RULESET_GEOIP_CN)
        return geositeCnFile != null && geoipCnFile != null
    }

    /**
     * 测速/验证用：把一个节点并入常驻 fleet，**不改动 VPN 出口**。
     *
     * 旧实现的测速走 ensureRunning(被测节点)，等于把 VPN 主入站临时切到被测节点上：
     * 用户正在看视频，后台一测速，出口就被换走、tun 被重建。
     * 现在 VPN 出口固定取 VpnStateManager 里的 activeProxy，测速只加探测入站。
     */
    @Synchronized
    fun ensureProbe(proxy: ProxyInfo, appContext: Context): Boolean {
        val vpnNode = activeVpnNode()
        if (vpnNode != null) {
            // 连接中：绝不重载内核。
            // 每次重载 sing-box 都会关掉 tun inbound 再重新 establish，
            // 所有正在传输的连接（网页、视频、DNS 查询）当场断掉。
            // 真机日志里 4 分钟重载 62 次，用户看到的就是「一连上就断网」。
            // 已部署的节点照常可测；没部署的如实报「未部署」，等断开或换节点再测。
            return probePorts.containsKey(proxy.id) || server == null
        }
        val merged = (currentFleet + proxy).distinctBy { proxyFingerprint(it) }
        return ensureFleet(merged, vpnNode, appContext, allowVpnReload = false)
    }

    /**
     * 切换 VPN 出口：改 selector 指向，不重建内核、不重建 TUN。
     *
     * 走 sing-box 自带的本地 clash_api（127.0.0.1，带 secret），
     * 一次 PUT /proxies/vpn-out 就完成切换，在途连接只受「出口变了」影响，
     * 不会像重载那样把整块 TUN 拆掉。
     *
     * @return false 表示节点不在已部署的 fleet 里，调用方需要走部署路径
     */
    fun selectExit(proxy: ProxyInfo): Boolean {
        val idx = currentFleet.indexOfFirst { sameNode(it, proxy) }
        if (idx < 0) return false
        return runCatching {
            val url = java.net.URL("http://127.0.0.1:$CLASH_API_PORT/proxies/$VPN_OUT_TAG")
            val c = url.openConnection() as java.net.HttpURLConnection
            c.requestMethod = "PUT"
            c.doOutput = true
            c.connectTimeout = 2500
            c.readTimeout = 2500
            c.setRequestProperty("Content-Type", "application/json")
            c.setRequestProperty("Authorization", "Bearer $CLASH_API_SECRET")
            c.outputStream.use { it.write("{\"name\":\"n_$idx\"}".toByteArray()) }
            val code = c.responseCode
            c.disconnect()
            code in 200..299
        }.getOrDefault(false)
    }

    private fun selectExitQuietly(proxy: ProxyInfo) {
        runCatching { selectExit(proxy) }
    }

    /** 连接中重载内核被拦下时的原因；没有拦下返回 null。 */
    fun reloadBlockedReason(): String? =
        if (activeVpnNode() != null) "连接中不重载内核（重载会重建 TUN，打断当前所有连接）" else null

    /**
     * VPN 连接用：保住现有 fleet（不缩成单节点），只把出口指向选中节点。
     */
    @Synchronized
    fun ensureForVpn(
        proxy: ProxyInfo,
        appContext: Context,
        candidates: List<ProxyInfo> = emptyList(),
    ): Boolean {
        // 连接时一次性把候选池（最多 64）部署进内核：
        // 之后连接中探测只在这些已部署节点里做，不需要再重载，也就不会打断浏览。
        // 已在连接中且目标节点就在核内：只切出口选择器，绝不重建内核。
        // 这是「换节点 = 断网」的老账：以前换出口必然重载配置，TUN 跟着重建，
        // 正在传的一切当场断。现在换出口不碰 TUN。
        val tunUp = ProxyVpnService.instance?.tunReady == true
        if (server != null && tunUp && currentFleet.any { sameNode(it, proxy) } && selectExit(proxy)) {
            VpnStateManager.appendLog(
                LogLevel.INFO,
                "出口已切到 ${proxy.display()}（不重建隧道）",
            )
            return true
        }
        val merged = (currentFleet + candidates + proxy).distinctBy { proxyFingerprint(it) }
        if (ensureFleet(merged, proxy, appContext, allowVpnReload = true)) return true
        // 候选池里只要有一个节点配置残缺，整份配置就会生成失败；
        // 这时退回单节点，保证「连接」这条主线永远不被一个坏节点拖死。
        return ensureFleet(listOf(proxy), proxy, appContext, allowVpnReload = true)
    }

    /** 当前正在使用的 VPN 出口节点；没有连接时返回 null。 */
    private fun activeVpnNode(): ProxyInfo? {
        if (ProxyVpnService.instance == null) return null
        val s = VpnStateManager.state.value
        if (s.status != VpnStatus.CONNECTED && s.status != VpnStatus.CONNECTING) return null
        return s.activeProxy ?: currentFleet.firstOrNull()
    }

    /**
     * 一次加载全部节点 + 探测入站，启动/热重载 sing-box。
     *
     * @param proxies 待常驻的节点（顺序决定探测端口 21001+index）
     * @param vpnNode VPN 主入站 2080 的出口节点；null 表示走 direct
     */
    @Synchronized
    fun ensureFleet(
        proxies: List<ProxyInfo>,
        vpnNode: ProxyInfo?,
        appContext: Context,
        allowVpnReload: Boolean = false,
    ): Boolean {
        // 当前 VPN 出口节点必须常驻于 fleet，否则 route.final 会退化成 direct，
        // 结果就是「界面显示已连接、实际流量直连、网站打不开」。
        val base = proxies.take(MAX_FLEET_NODES)
        val vpnMissing = vpnNode != null && base.none { sameNode(it, vpnNode) }
        val fleet = if (vpnMissing) {
            base.take(MAX_FLEET_NODES - 1) + vpnNode!!
        } else base
        val vpnIndex = if (vpnNode == null) -1 else fleet.indexOfFirst { sameNode(it, vpnNode) }
        // 指纹只描述「这份配置的语义」，不含顺序、不含出口下标。
        //
        // 3.7.5 的真机日志：2 分钟里 TUN 被重建 7 次，其中最后 4 次 fleet 大小与
        // vpnIndex 完全相同——差别只在顺序。而指纹是按下标拼的，顺序一变就判「配置变了」，
        // 于是整份配置重载、TUN 重建、所有在途连接当场断。用户看到的就是「一直脱机」。
        // 现在：fleet 取排序后的集合，出口由 selector 承担（换出口不再改配置），
        // 于是「同一批节点」永远命中同一份配置，绝不会因为重新排序而重建。
        val fp = buildString {
            fleet.map { proxyFingerprint(it) }.sorted().forEach { append(it).append('|') }
            // 路由模式决定规则集怎么用，必须进指纹：切换「智能/全局」后
            // 指纹不变就不会重建配置，用户改了设置却毫无效果。
            append("@smart=").append(smartRouting)
            append("@rs=").append(geositeCnFile?.length() ?: -1)
        }
        if (server != null && startedFingerprint == fp) {
            // 配置语义没变：如果这次请求要换出口，只切 selector，不重建内核。
            if (vpnNode != null) selectExitQuietly(vpnNode)
            return true
        }
        // 连接中禁止重载：重载会关闭并重建 tun inbound，所有在途连接当场断掉。
        if (server != null && !allowVpnReload && activeVpnNode() != null) {
            appendReloadBlocked()
            return false
        }

        return runCatching {
            ensureSetup(appContext)
            // 注意：这里**不再清空**内核日志。
            // 旧实现每次 reload 都 writeText("")，结果「找可用」分 5 批跑，
            // 前 4 批的内核报错全被抹掉，最后只剩最后一批——而那批恰好是
            // 失败证据最少的一批。清空一次即可，保留全部历史证据。
            val config = buildFleetConfig(fleet, vpnIndex)
                ?: error("无法生成 sing-box 配置（缺少必要字段）")
            // 不调用 Libbox.checkConfig：它用 baseContext(nil) 构造，Android 上无
            // platform DNS 注册，可能误判 local DNS；startOrReloadService 自带校验。

            val s = server ?: run {
                val p = RelayPlatform(appContext.applicationContext)
                platform = p
                Libbox.newCommandServer(RelayHandler(), p).also {
                    it.start()
                    server = it
                }
            }
            writeKernelLog("fleet start: ${fleet.size} outbounds, vpnIndex=$vpnIndex")
            s.startOrReloadService(config, OverrideOptions().apply { autoRedirect = false })
            startedFingerprint = fp
            currentFleet = fleet

            val byId = mutableMapOf<Long, Int>()
            fleet.forEachIndexed { idx, p ->
                if (p.id > 0) byId[p.id] = PROBE_PORT_BASE + 1 + idx
            }
            probePorts = byId

            if (!waitForInboundReady(5000, LOCAL_PORT) ||
                (fleet.isNotEmpty() && !waitForInboundReady(5000, PROBE_PORT_BASE + 1))
            ) {
                lastError = "sing-box 本地入站未就绪"
                writeKernelLog("fleet FAILED: 本地入站未就绪")
                stopInternal()
                return false
            }
            lastError = null
            VpnStateManager.appendLog(
                LogLevel.INFO,
                "sing-box fleet started: ${fleet.size} outbounds, vpnIndex=$vpnIndex",
            )
            true
        }.getOrElse { e ->
            lastError = e.message ?: e.javaClass.simpleName
            Log.e(TAG, "ensureFleet failed", e)
            // 完整堆栈落盘：只有 message 是不够的，native 崩溃往往没有 message
            writeKernelLog("fleet FAILED: $lastError\n${stackOf(e)}")
            VpnStateManager.appendLog(LogLevel.ERROR, "sing-box fleet failed: $lastError")
            stopInternal()
            false
        }
    }

    @Volatile private var reloadBlockedLogged = false

    private fun appendReloadBlocked() {
        if (reloadBlockedLogged) return
        reloadBlockedLogged = true
        VpnStateManager.appendLog(
            LogLevel.INFO,
            "连接中：已停止重载内核（重载会重建 TUN 并断开当前所有连接）；" +
                "探测只覆盖内核里已有的 ${probePorts.size} 个节点",
        )
    }

    private fun sameNode(a: ProxyInfo, b: ProxyInfo): Boolean =
        proxyFingerprint(a) == proxyFingerprint(b)

    /** 停止 sing-box（VPN 断开时调用） */
    fun stop() {
        runCatching { stopInternal() }
        server = null
        startedFingerprint = null
    }

    private fun stopInternal() {
        platform?.closeMonitor()
        platform = null
        probePorts = emptyMap()
        currentFleet = emptyList()
        reloadBlockedLogged = false
        val s = server ?: return
        server = null
        startedFingerprint = null
        runCatching { s.closeService() }
        runCatching { s.close() }
    }

    private fun proxyFingerprint(proxy: ProxyInfo): String =
        "${proxy.type.value}|${proxy.host}|${proxy.port}|${proxy.configJson ?: ""}"

    private fun ensureSetup(appContext: Context) {
        if (setupDone) return
        synchronized(setupLock) {
            if (setupDone) return
            appCtx = appContext.applicationContext
            val root = File(appContext.cacheDir, "sing-box")
            root.mkdirs()
            // CN 规则集要在生成配置之前就位：配置里引用的是 filesDir 下的真实路径，
            // 文件不在就等于分流规则不存在。
            runCatching { ensureRuleSets(appContext) }
            val working = File(root, "working").apply { mkdirs() }
            val temp = File(root, "temp").apply { mkdirs() }
            // 内核日志落盘：Android 上 libbox 没有日志导出接口，只能让 sing-box 自己写文件。
            // 这是定位「节点明明可用却全判无效」的唯一真实证据来源（内核会直接说出
            // 是 DNS 解析失败、出站拨号失败还是 TLS 握手失败）。
            kernelLogFile = File(appContext.filesDir, "singbox-kernel.log")
            // 先把文件建出来并写入标记行：否则「内核没起来」与「内核起来了但没日志」
            // 在诊断报告里长得一模一样（v3.3.21 真机报告就是这个状态）。
            runCatching {
                if (!kernelLogFile!!.exists()) kernelLogFile!!.writeText("")
                kernelLogFile!!.appendText("[relay] ${ts()} libbox setup begin base=${root.absolutePath}\n")
            }
            try {
                Libbox.setup(SetupOptions().apply {
                    basePath = root.absolutePath
                    workingPath = working.absolutePath
                    tempPath = temp.absolutePath
                    logMaxLines = 3000L
                    crashReportSource = "Relay"
                    appVersion = com.freeproxy.app.BuildConfig.VERSION_NAME
                    appMarketingVersion = com.freeproxy.app.BuildConfig.VERSION_NAME
                    // 与 SFA 一致：修掉 Android 网络栈在 Go 侧的几个已知差异
                    // （socket 选项、DNS 行为）。关掉它等于用桌面假设跑手机网络。
                    fixAndroidStack = true
                    debug = false
                    oomKillerEnabled = false
                    powerReportEnabled = false
                })
                setupDone = true
                setupError = null
            } catch (t: Throwable) {
                // setup 失败只记录原因，**允许重试**：libbox.setup 本身是可重复调用的，
                // 首次失败常因目录尚未就绪等竞态，重试即可恢复。
                // 真正必须避免的是「失败后静默继续」，所以 setupError 会一直暴露给用户。
                setupError = "${t.javaClass.simpleName}: ${t.message ?: "(no message)"}"
                writeKernelLog("libbox setup FAILED\n${stackOf(t)}")
                throw t
            }
        }
    }

    private fun waitForInboundReady(timeoutMs: Long, port: Int): Boolean {
        val deadline = System.currentTimeMillis() + timeoutMs
        while (System.currentTimeMillis() < deadline) {
            try {
                val probe = Socket()
                probe.connect(InetSocketAddress(LOCAL_HOST, port), 200)
                probe.close()
                return true
            } catch (_: Throwable) {
                Thread.sleep(100)
            }
        }
        return false
    }

    // ======================================================================
    // 配置生成：单内核 + 全节点 outbounds + 每个节点独立探测入站
    // ======================================================================

    private fun buildFleetConfig(fleet: List<ProxyInfo>, vpnIndex: Int): String? {
        val rs = geositeCnFile?.takeIf { it.exists() }?.let { g ->
            geoipCnFile?.takeIf { it.exists() }?.let { i -> g to i }
        }
        return buildFleetConfig(
            fleet, vpnIndex,
            vpnIndex in fleet.indices && ProxyVpnService.instance != null,
            smartRouting, rs,
        )
    }

    /**
     * 配置生成本体（纯函数）。
     *
     * tunActive 显式传进来而不是在函数里读 ProxyVpnService.instance：
     * 这样才能在 JVM 单元测试里直接生成配置并断言规则顺序——
     * 3.7.2 之前「嗅探缺失导致整机断网」这类错误，只要有这层断言就进不了包。
     */
    internal fun buildFleetConfig(
        fleet: List<ProxyInfo>,
        vpnIndex: Int,
        tunActive: Boolean,
        smart: Boolean = true,
        ruleSets: Pair<File, File>? = null,
    ): String? {
        val outbounds = JSONArray()
        val inbounds = JSONArray()
        val rules = JSONArray()

        // TUN 入站：交给 sing-box 内核（gvisor 栈）直接处理 IP 包。
        //
        // 这里以前没有 TUN 入站——VPN 抓到的包由 App 自己写的用户态 TCP 栈
        // （ProxyVpnService.Tunnel）解析、再转成到 127.0.0.1:2080 的普通连接。
        // 那条路上小响应（一个 HTTP 200）能过，TLS 握手和多段资源（证书链、
        // 整页资源、视频分片）过不去：浏览器 ERR_CONNECTION_TIMED_OUT、
        // YouTube「你没有联网」，而隧道状态显示「已连接、有流量」。
        // 官方客户端能用、PC 端能用，正是因为它们都不经过这段手写栈。
        //
        // auto_route=true：与官方 SFA / Hiddify 一致——由内核算出地址、MTU、DNS 与路由，
        // 再经 PlatformInterface.openTun(TunOptions) 交给宿主，宿主按内核给的值建
        // VpnService。隧道参数从此只有一份来源（配置），宿主不再硬编码另一份，
        // 两边不一致导致「隧道显示在看、包不进来」这一类问题从根上消除。
        // stack=gvisor：与官方 SFA 一致，走用户态 TCP/IP，不再有分片/窗口假设。
        if (tunActive) {
            inbounds.put(
                JSONObject()
                    .put("type", "tun")
                    .put("tag", TUN_INBOUND_TAG)
                    // 只挂 IPv4：IPv6 地址会让浏览器优先走 v6，而节点是 v4，
                    // 结果是「连上就转圈」。等 v4 全链路稳定后再补 v6。
                    .put("address", JSONArray().put("$TUN_IP/24"))
                    .put("mtu", TUN_MTU)
                    .put("stack", "gvisor")
                    .put("auto_route", true)
                    .put("strict_route", false)
                    .put("endpoint_independent_nat", false)
            )
        }
        inbounds.put(
            JSONObject()
                .put("type", "mixed")
                .put("tag", VPN_INBOUND_TAG)
                .put("listen", LOCAL_HOST)
                .put("listen_port", LOCAL_PORT)
        )
        // 把「域名 → 实际拨号地址」记进 App 日志。
        // 「隧道已连接但网页打不开」时，第一件事就是确认到底连的是哪个地址：
        // 到节点的 IPv6 路径被 RST 时，内核只会给一句 connection reset by peer，
        // 看不出问题出在地址选择上。
        runCatching {
            val mapped = fleet.mapNotNull { p ->
                val d = DialAddress.forDial(p.host)
                if (d != p.host) "${p.host}→$d" else null
            }
            if (mapped.isNotEmpty()) {
                val head = mapped.take(6).joinToString("，")
                val more = if (mapped.size > 6) " 等 ${mapped.size} 个" else ""
                VpnStateManager.appendLog(
                    LogLevel.DEBUG, "节点拨号地址（IPv4 优先）：$head$more",
                )
            }
        }

        fleet.forEachIndexed { idx, p ->
            val ob = buildOutbound(p, "n_$idx") ?: return null
            outbounds.put(ob)
            val probeTag = "probe_$idx"
            inbounds.put(
                JSONObject()
                    .put("type", "mixed")
                    .put("tag", probeTag)
                    .put("listen", LOCAL_HOST)
                    .put("listen_port", PROBE_PORT_BASE + 1 + idx)
            )
            rules.put(
                JSONObject()
                    .put("inbound", JSONArray().put(probeTag))
                    .put("outbound", "n_$idx")
            )
        }
        // TUN 内的 DNS 查询交给 dns 模块（按 dns.final → dns-remote 经节点解析），
        // 不能让它们被当成普通 UDP 流量直接送出去。
        if (tunActive) {
            // 先嗅探出协议，hijack-dns 才认得「这是 DNS 查询」。
            // 少了嗅探，发往 10.0.2.1:53 的查询会被当成普通 UDP 交给节点，
            // 而 10.0.2.1 是隧道内地址、节点侧根本不存在 —— 结果是所有域名
            // 解析失败：Chrome 报 DNS_PROBE_FINISHED_NO_INTERNET，所有 App 打不开。
            // IPv6：TUN 只挂 v4 地址，v6 包进来没有出口。必须显式「拒绝」，
            // 不能让它落进黑洞：黑洞会让浏览器一直等，直到超时才回落；
            // 明确拒绝等于立刻回 ICMP unreachable，Happy Eyeballs 250ms 内改走 v4。
            rules.put(
                JSONObject()
                    .put("ip_version", 6)
                    .put("action", "reject")
            )
            rules.put(
                JSONObject()
                    .put("action", "sniff")
                    .put("sniffer", JSONArray().put("dns").put("http").put("tls"))
            )
            rules.put(
                JSONObject()
                    .put("protocol", "dns")
                    .put("action", "hijack-dns")
            )
            // QUIC（UDP/443）：SS / VLESS 节点的 UDP relay 大多不可用或半通。
            // QUIC 试探失败时浏览器会长时间卡在「正在建立安全连接」，用户看到的是
            // 「连上了但页面一直转」。直接拒绝 UDP/443，浏览器秒回 TCP/443。
            // DNS 走的是上面的 hijack-dns，不受影响。
            rules.put(
                JSONObject()
                    .put("network", "udp")
                    .put("port", 443)
                    .put("action", "reject")
            )
        }
        // 智能路由：国内域名/IP 直接出去，海外走节点。
        //
        // 这是「连上之后连国内网站都打不开」的根治：3.7.2 为了压住投毒，
        // 把 SMART 做成了「全量走节点」——名字叫智能，行为是全局。
        // 国内站在境外节点回源，大量站点直接 RST 或慢到超时；
        // 再叠加国内域名被境外 DoH 解析，拿到的是给境外用户排的 CDN 节点。
        // 现在按 geosite-cn（域名）与 geoip-cn（地址）在内核里分流，
        // 两条规则都排在「inbound → 节点」之前，命中即 direct。
        val splitReady = smart && ruleSets != null && vpnIndex in fleet.indices
        if (splitReady) {
            rules.put(
                JSONObject()
                    .put("rule_set", JSONArray().put(RULESET_GEOSITE_CN))
                    .put("outbound", DIRECT_TAG)
            )
            rules.put(
                JSONObject()
                    .put("rule_set", JSONArray().put(RULESET_GEOIP_CN))
                    .put("outbound", DIRECT_TAG)
            )
        }
        // VPN 主流量（TUN 与 2080）走出口选择器：换节点不再重建配置。
        if (vpnIndex in fleet.indices) {
            rules.put(
                JSONObject()
                    .put("inbound", if (tunActive) JSONArray().put(TUN_INBOUND_TAG).put(VPN_INBOUND_TAG)
                                 else JSONArray().put(VPN_INBOUND_TAG))
                    .put("outbound", VPN_OUT_TAG)
            )
        }
        if (vpnIndex in fleet.indices) {
            val members = JSONArray()
            fleet.indices.forEach { members.put("n_$it") }
            outbounds.put(
                JSONObject()
                    .put("type", "selector")
                    .put("tag", VPN_OUT_TAG)
                    .put("outbounds", members)
                    .put("default", "n_$vpnIndex")
            )
        }
        outbounds.put(
            if (splitReady) {
                JSONObject().put("type", "direct").put("tag", DIRECT_TAG)
                    // direct 出站拨号时用国内 DNS 解析：拿到的是就近的国内 CDN 节点，
                    // 而不是境外 DoH 给出的「给海外用户排的那一批」。
                    .put("domain_resolver", DNS_CN_TAG)
            } else {
                JSONObject().put("type", "direct").put("tag", DIRECT_TAG)
            }
        )

        val logOpt = JSONObject().put("level", "info").put("timestamp", true)
        // 内核日志落盘：Android 上没有 libbox 的日志导出接口，
        // 让 sing-box 直接写文件，是唯一能拿到内核真实报错（DNS/拨号/TLS）的途径。
        kernelLogFile?.absolutePath?.takeIf { it.isNotBlank() }?.let { logOpt.put("output", it) }

        return JSONObject()
            .put("log", logOpt)
            // 本地控制面：换出口只需要一次 PUT，不重建 TUN。
            // 只监听 127.0.0.1 且带固定 secret，外部连不进来。
            .put(
                "experimental", JSONObject().put(
                    "clash_api", JSONObject()
                        .put("external_controller", "127.0.0.1:$CLASH_API_PORT")
                        .put("secret", CLASH_API_SECRET)
                )
            )
            .put(
                "dns", JSONObject().apply {
                    val servers = JSONArray()
                    // 关键：以前是 {"type":"local"}，走 Android 系统解析器。
                    // 系统解析器在 VPN 起来后把查询发进 TUN，再回到 App 的 DoH 线程，
                    // 而那条 DoH 又要解析 dns.google —— 自举成环，日志里满屏
                    // 「inbound connection to dns.google:443 / operation was canceled」。
                    // 现在直接让内核通过节点去做 DNS：查询经加密隧道出境，
                    // 既不经过国内 DNS（无污染），也不需要先解析 DNS 服务器域名。
                    // dns-local 只作为拨号兜底：本进程被 VpnService 排除在外，
                    // 系统解析器不会把查询送回隧道，不会成环。
                    servers.put(JSONObject().put("type", "local").put("tag", "dns-local"))
                    if (splitReady) {
                        // 国内 DNS：直连阿里 223.5.5.5，不经节点。
                        // 国内域名必须由国内解析器回答——境外 DoH 对国内域名给的是
                        // 境外就近的 CDN，回连慢、部分站点直接拒绝境外来源。
                        servers.put(
                            JSONObject()
                                .put("type", "udp")
                                .put("tag", DNS_CN_TAG)
                                .put("server", "223.5.5.5")
                                .put("detour", DIRECT_TAG)
                        )
                    }
                    if (vpnIndex in fleet.indices) {
                        // 用 DoH（TCP 443）而不是 UDP 53：SS/VLESS 节点的 UDP relay
                        // 经常是关的，DNS 一旦依赖 UDP，节点能连但所有域名都解析失败，
                        // 表现和「打不开」完全一样。TCP 443 是每个节点都必须支持的。
                        // 两条 DoH 服务器互为备份：sing-box 会并行/择优使用，
                        // 单条被节点侧限制时不会全断。
                        servers.put(
                            JSONObject()
                                .put("type", "https")
                                .put("tag", "dns-remote")
                                .put("server", "8.8.8.8")
                                .put("detour", VPN_OUT_TAG)
                                .put(
                                    "tls", JSONObject()
                                        .put("enabled", true)
                                        .put("server_name", "dns.google")
                                )
                        )
                        servers.put(
                            JSONObject()
                                .put("type", "https")
                                .put("tag", "dns-remote2")
                                .put("server", "1.1.1.1")
                                .put("detour", VPN_OUT_TAG)
                                .put(
                                    "tls", JSONObject()
                                        .put("enabled", true)
                                        .put("server_name", "cloudflare-dns.com")
                                )
                        )
                        // fake-ip：与 FlClash（mihomo 默认 enhanced-mode: fake-ip）和
                        // Hiddify（hiddify-core 的 dnsGroupAddresses 注释里写明
                        // 「假地址只在 TUN 里有意义」）同一条路。
                        //
                        // 为什么必须这样：真解析模式下，每个域名都要等一次「经节点出境
                        // 再回来的 DoH 往返」才拿到地址。节点一侧 443/DoH 被限速、被干扰、
                        // 或者抖动时，所有域名一起解析失败 —— 表现不是「某个站打不开」，
                        // 而是整机脱机、Android 连「网络可用」探测都过不去。
                        // fake-ip 让域名立刻换成一个假地址回给应用，真实解析推迟到真正拨号
                        // 那一刻（由 default_domain_resolver 经节点做），浏览器不再被 DNS 卡住。
                        servers.put(
                            JSONObject()
                                .put("type", "fakeip")
                                .put("tag", DNS_FAKE_TAG)
                                .put("inet4_range", "198.18.0.0/15")
                                // 假 v6 也发下去：连接落到 v6 会被 route 里的
                                // ip_version=6 reject 立刻拒掉，浏览器 250ms 内回落 v4。
                                .put("inet6_range", "fc00::/18")
                        )
                    }
                    put("servers", servers)
                    if (splitReady) {
                        // ① 国内域名由国内解析器真解析（拿本地 CDN，回连快）。
                        // ② 其余 A/AAAA 立刻给假地址——这是 fake-ip 的正确挂法：
                        //    sing-box 不允许把 fakeip 设成 default 服务器，只能放进规则。
                        put(
                            "rules", JSONArray()
                                .put(
                                    JSONObject()
                                        .put("rule_set", JSONArray().put(RULESET_GEOSITE_CN))
                                        .put("server", DNS_CN_TAG)
                                )
                                .put(
                                    JSONObject()
                                        .put("query_type", JSONArray().put("A").put("AAAA"))
                                        .put("server", DNS_FAKE_TAG)
                                )
                        )
                    }
                    // 海外域名一律先给假地址（立刻返回，不等节点往返）；
                    // 国内域名走上一条规则由阿里 DNS 真解析，拿到的就是本地 CDN。
                    // final 必须是真解析器（sing-box 不允许 fakeip 当默认服务器）；
                    // A/AAAA 已被上一条规则截走，落到这里的是罕见查询类型。
                    put("final", if (vpnIndex in fleet.indices) DNS_REMOTE_TAG else "dns-local")
                    // 只返回 A 记录：不返回 AAAA，浏览器就不会先试 IPv6 再超时。
                    put("strategy", "ipv4_only")
                }
            )
            .put("inbounds", inbounds)
            .put("outbounds", outbounds)
            .put(
                "route", JSONObject().apply {
                    // 域名出站一律用远程 DNS 解析（经节点，无污染）；
                    // 用系统解析器会把 google.com 解析成投毒地址，连上也是空的。
                    put("default_domain_resolver",
                        if (vpnIndex in fleet.indices) DNS_REMOTE_TAG else "dns-local")
                    if (splitReady) {
                        // 规则集只做本地加载，不联网拉取：启动不求人，
                        // 机场/公共 DNS 挂了也不会连带内核起不来。
                        put(
                            "rule_set", JSONArray()
                                .put(
                                    JSONObject()
                                        .put("type", "local")
                                        .put("tag", RULESET_GEOSITE_CN)
                                        .put("format", "binary")
                                        .put("path", ruleSets!!.first.absolutePath)
                                )
                                .put(
                                    JSONObject()
                                        .put("type", "local")
                                        .put("tag", RULESET_GEOIP_CN)
                                        .put("format", "binary")
                                        .put("path", ruleSets!!.second.absolutePath)
                                )
                        )
                    }
                    put("rules", rules)
                    put("final", if (vpnIndex in fleet.indices) VPN_OUT_TAG else DIRECT_TAG)
                }
            )
            .toString()
    }

    private fun buildOutbound(proxy: ProxyInfo, tag: String): JSONObject? {
        val c = runCatching { proxy.configJson?.let { JSONObject(it) } }.getOrNull()
        return when (proxy.type) {
            ProxyType.VMESS -> buildVmess(c, proxy, tag)
            ProxyType.TROJAN -> buildTrojan(c, proxy, tag)
            ProxyType.VLESS -> buildVless(c, proxy, tag)
            ProxyType.SHADOWSOCKS -> buildSs(c, proxy, tag)
            else -> null
        }
    }

    private fun buildVmess(c: JSONObject?, proxy: ProxyInfo, tag: String): JSONObject? {
        val server = proxy.host
        val uuid = c?.optString("uuid")?.takeIf { it.isNotBlank() } ?: proxy.username ?: return null
        val security = c?.optString("security")?.takeIf { it.isNotBlank() } ?: "auto"
        val alterId = c?.optInt("alterId", 0) ?: 0
        val tls = c?.optString("tls") ?: "none"
        val sni = c?.optString("sni")?.takeIf { it.isNotBlank() } ?: server
        val network = c?.optString("network") ?: "tcp"
        val host = c?.optString("host")
        val path = c?.optString("path")
        val alpn = c?.optString("alpn")
        val fp = c?.optString("fp")
        val allowInsecure = c?.optBoolean("allowInsecure", false) ?: false

        val o = JSONObject()
            .put("type", "vmess")
            .put("tag", tag)
            .put("server", DialAddress.forDial(server))
            .put("server_port", proxy.port)
            .put("uuid", uuid)
            .put("security", security)
            .put("alter_id", alterId)
        val tlsObj = buildTls(tls == "tls", sni, allowInsecure, alpn, fp)
        if (tlsObj != null) o.put("tls", tlsObj)
        buildTransport(o, network, host, path)
        return o
    }

    private fun buildTrojan(c: JSONObject?, proxy: ProxyInfo, tag: String): JSONObject? {
        val server = proxy.host
        val password = c?.optString("password")?.takeIf { it.isNotBlank() } ?: proxy.username ?: return null
        val tls = c?.optString("tls") ?: "tls"
        val sni = c?.optString("sni")?.takeIf { it.isNotBlank() } ?: server
        val network = c?.optString("network") ?: "tcp"
        val host = c?.optString("host")
        val path = c?.optString("path")
        val allowInsecure = c?.optBoolean("allowInsecure", false) ?: false
        val fp = c?.optString("fp")

        val o = JSONObject()
            .put("type", "trojan")
            .put("tag", tag)
            .put("server", DialAddress.forDial(server))
            .put("server_port", proxy.port)
            .put("password", password)
        val tlsObj = buildTls(tls == "tls", sni, allowInsecure, null, fp)
        if (tlsObj != null) o.put("tls", tlsObj)
        buildTransport(o, network, host, path)
        return o
    }

    private fun buildVless(c: JSONObject?, proxy: ProxyInfo, tag: String): JSONObject? {
        val server = proxy.host
        val uuid = c?.optString("uuid")?.takeIf { it.isNotBlank() } ?: proxy.username ?: return null
        val tls = c?.optString("tls") ?: "none"
        val sni = c?.optString("sni")?.takeIf { it.isNotBlank() } ?: server
        val network = c?.optString("network") ?: "tcp"
        val host = c?.optString("host")
        val path = c?.optString("path")
        val flow = c?.optString("flow")?.takeIf { it.isNotBlank() && network == "tcp" }
        val fp = c?.optString("fp")
        val allowInsecure = c?.optBoolean("allowInsecure", false) ?: false
        val reality = c?.optBoolean("reality", false) ?: false
        val publicKey = c?.optString("publicKey")?.takeIf { it.isNotBlank() }
        val shortId = c?.optString("shortId")?.takeIf { it.isNotBlank() }

        val o = JSONObject()
            .put("type", "vless")
            .put("tag", tag)
            .put("server", DialAddress.forDial(server))
            .put("server_port", proxy.port)
            .put("uuid", uuid)
        if (flow != null) o.put("flow", flow)
        val tlsObj = buildTls(
            tls == "tls" || reality, sni, allowInsecure, null, fp,
            reality = reality, publicKey = publicKey, shortId = shortId,
        )
        if (tlsObj != null) o.put("tls", tlsObj)
        buildTransport(o, network, host, path)
        return o
    }

    private fun buildSs(c: JSONObject?, proxy: ProxyInfo, tag: String): JSONObject? {
        val method = c?.optString("method")?.takeIf { it.isNotBlank() } ?: proxy.username ?: return null
        val password = c?.optString("password")?.takeIf { it.isNotBlank() } ?: proxy.password ?: return null
        return JSONObject()
            .put("type", "shadowsocks")
            .put("tag", tag)
            .put("server", DialAddress.forDial(proxy.host))
            .put("server_port", proxy.port)
            .put("method", method)
            .put("password", password)
    }

    private fun buildTls(
        enabled: Boolean, sni: String, insecure: Boolean,
        alpn: String?, fp: String?,
        reality: Boolean = false, publicKey: String? = null, shortId: String? = null,
    ): JSONObject? {
        if (!enabled) return null
        val t = JSONObject()
            .put("enabled", true)
            .put("server_name", sni)
            .put("insecure", insecure)
        if (!alpn.isNullOrBlank()) t.put("alpn", JSONArray().put(alpn))
        if (reality && publicKey != null) {
            val utlsFp = if (!fp.isNullOrBlank()) fp else "chrome"
            t.put("utls", JSONObject().put("enabled", true).put("fingerprint", utlsFp))
            t.put(
                "reality", JSONObject()
                    .put("enabled", true)
                    .put("public_key", publicKey)
                    .put("short_id", shortId ?: "")
            )
        } else if (!fp.isNullOrBlank()) {
            t.put("utls", JSONObject().put("enabled", true).put("fingerprint", fp))
        }
        return t
    }

    private fun buildTransport(o: JSONObject, network: String, host: String?, path: String?) {
        when (network) {
            "ws" -> {
                val t = JSONObject().put("type", "ws")
                if (!path.isNullOrBlank()) t.put("path", path)
                if (!host.isNullOrBlank()) t.put("headers", JSONObject().put("Host", host))
                o.put("transport", t)
            }
            "grpc" -> {
                val t = JSONObject().put("type", "grpc")
                if (!path.isNullOrBlank()) t.put("service_name", path)
                o.put("transport", t)
            }
        }
    }

    // ======================================================================
    // CommandServerHandler：内核日志落到 VpnStateManager，便于可视化诊断
    // ======================================================================

    private class RelayHandler : CommandServerHandler {
        override fun serviceStop() {
            runCatching { SingBoxManager.server?.closeService() }
        }
        override fun serviceReload() {}
        override fun getSystemProxyStatus(): SystemProxyStatus =
            SystemProxyStatus().apply { available = false; enabled = false }
        override fun setSystemProxyEnabled(enabled: Boolean) {}
        override fun triggerNativeCrash(): Nothing = throw UnsupportedOperationException("native crash disabled")
        override fun connectSSHAgent(): Int = throw UnsupportedOperationException("ssh agent unsupported")
        override fun writeDebugMessage(message: String) {
            val trimmed = message.take(300)
            if (trimmed.startsWith("ERROR") || trimmed.contains("failed", ignoreCase = true)) {
                VpnStateManager.appendLog(LogLevel.ERROR, "sing-box: $trimmed")
            } else {
                VpnStateManager.appendLog(LogLevel.DEBUG, "sing-box: $trimmed")
            }
        }
    }

    // ======================================================================
    // PlatformInterface：对齐 SFA 的真实默认网络监控 + 网卡枚举 + 同步 DNS
    // ======================================================================

    private class RelayPlatform(private val ctx: Context) : PlatformInterface {
        private val cm = ctx.getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager
        private var listener: InterfaceUpdateListener? = null
        private var callback: ConnectivityManager.NetworkCallback? = null

        private val mainHandler = android.os.Handler(android.os.Looper.getMainLooper())

        @Synchronized
        override fun startDefaultInterfaceMonitor(listener: InterfaceUpdateListener) {
            closeMonitor()
            this.listener = listener
            val cb = object : ConnectivityManager.NetworkCallback() {
                override fun onAvailable(network: Network) = publishDefault(network)
                override fun onLinkPropertiesChanged(network: Network, lp: LinkProperties) = publishDefault(network)
                override fun onCapabilitiesChanged(network: Network, caps: NetworkCapabilities) = publishDefault(network)
                override fun onLost(network: Network) = publishDefault(null)
            }
            callback = cb
            // 必须在有 Looper 的线程注册；IO 线程无 Looper 会抛 IllegalStateException。
            runCatching {
                cm.registerNetworkCallback(
                    NetworkRequest.Builder()
                        .addCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
                        .build(),
                    cb,
                    mainHandler,
                )
            }
            // 同步上报一次当前默认网络：内核在 startDefaultInterfaceMonitor 返回后
            // 立刻就要用默认接口建连，异步上报会让它先拿到 nil → 内核 NetworkPause。
            publishDefault(currentDefaultNetwork())
        }

        /** 当前默认网络：排除 VPN 网络（我们自己的 TUN），否则 interfaceName 取不到 */
        private fun currentDefaultNetwork(): Network? {
            val active = runCatching { cm.activeNetwork }.getOrNull()
            if (active != null && !isVpnNetwork(active)) return active
            // activeNetwork 可能是我们自己建立的 VPN → 退而求其次找一条非 VPN 网络
            val networks = runCatching { cm.allNetworks.toList() }.getOrDefault(emptyList())
            return networks.firstOrNull { !isVpnNetwork(it) && hasInternet(it) }
        }

        private fun isVpnNetwork(network: Network): Boolean =
            runCatching { cm.getNetworkCapabilities(network) }
                .getOrNull()?.hasTransport(NetworkCapabilities.TRANSPORT_VPN) == true

        private fun hasInternet(network: Network): Boolean =
            runCatching { cm.getNetworkCapabilities(network) }
                .getOrNull()?.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET) == true

        /**
         * 上报默认接口。
         *
         * 契约（sing-box v1.14 `platformDefaultInterfaceMonitor.updateDefaultInterface`）：
         * - index == -1 → 内核把 defaultInterface 置 nil → `dispatchInterfaceUpdateLocked`
         *   打印 "missing default interface" 并 **NetworkPause() 暂停全部出站**；
         * - index 必须能在内核自己的接口列表（getInterfaces）里按 index 找到。
         *
         * 因此：**取不到 index 就绝不能传 -1**（宁可保持内核原值），
         * 且必须排除 VPN 网络——我们自己的 TUN 在 Java 层查不到 index，
         * 传下去就等于把内核出站整体停掉（真机症状：L1 通但 L2/L3 全灭、
         * 连上 VPN 后 DNS 全部解析失败）。
         * 这里对齐 SFA（sing-box-for-android）的 DefaultNetworkMonitor：
         * 取不到 index 时重试若干次，仍失败则放弃上报而不是置空。
         */
        private fun publishDefault(network: Network?) {
            val l = listener ?: return
            val name = network?.let { runCatching { cm.getLinkProperties(it)?.interfaceName }.getOrNull() }
            if (name.isNullOrBlank()) {
                // 没有可用网络：不上报（保持内核原值），而不是传 -1 把内核置空
                Log.w(TAG, "publishDefault: 无可用默认网络，保持内核原值")
                return
            }
            // index 必须与 getInterfaces() 返回的列表一致，否则内核按 index 找不到接口，
            // 轻则 "find updated interface" 报错、重则默认接口为 nil → NetworkPause 停掉全部出站。
            val ji = runCatching { java.net.NetworkInterface.getByName(name) }.getOrNull()
            val index = interfaceIndexFor(name, ji)
            reportDefault(l, name, index)
        }

        /**
         * 接口 index：优先用 Java 层的真实 index；Java 层查不到时用**稳定合成值**。
         *
         * 为什么必须给一个非 -1 的值：sing-box v1.14 的
         * `updateDefaultInterface(..., index=-1)` 会把内核的 defaultInterface 置 nil，
         * 随后 `dispatchInterfaceUpdateLocked` 打 "missing default interface"
         * 并 **NetworkPause() 暂停全部出站**——这正是真机上
         * 「L1 通（Java 直连）但 L2/L3 全灭、连上 VPN 后 DNS 全解析失败」的直接原因。
         * 合成值只要 getInterfaces() 用同一规则产出，就一定能被内核按 index 找到。
         */
        private fun interfaceIndexFor(name: String, ji: java.net.NetworkInterface?): Int {
            val real = ji?.index ?: -1
            if (real > 0) return real
            return (kotlin.math.abs(name.hashCode()) % 100000) + 1000
        }

        private fun reportDefault(l: InterfaceUpdateListener, name: String, index: Int) {
            runCatching { l.updateDefaultInterface(name, index, false, false) }
                .onFailure { Log.w(TAG, "publishDefault 上报失败: ${it.message}") }
            lastDefaultInterface = "$name (index=$index)"
        }

        /** 接口地址（CIDR）：优先 Java 层，Java 层没有就用 LinkProperties 兜底 */
        private fun addressCidrs(ji: java.net.NetworkInterface?, lp: LinkProperties): List<String> {
            val fromJava = runCatching { ji?.interfaceAddresses?.toList() }.getOrNull()
                ?.mapNotNull { ia ->
                    val host = ia.address?.hostAddress?.substringBefore('%') ?: return@mapNotNull null
                    "$host/${ia.networkPrefixLength.toInt()}"
                }
                ?.filter { it.isNotBlank() }
            if (!fromJava.isNullOrEmpty()) return fromJava
            return runCatching {
                lp.linkAddresses.mapNotNull { la ->
                    val host = la.address?.hostAddress?.substringBefore('%') ?: return@mapNotNull null
                    "$host/${la.prefixLength}"
                }
            }.getOrDefault(emptyList())
        }


        @Synchronized
        override fun closeDefaultInterfaceMonitor(listener: InterfaceUpdateListener) {
            if (this.listener === listener || listener == null) closeMonitor()
        }

        @Synchronized
        fun closeMonitor() {
            callback?.let { runCatching { cm.unregisterNetworkCallback(it) } }
            callback = null
            listener = null
        }

        override fun getInterfaces(): NetworkInterfaceIterator {
            val out = mutableListOf<NetworkInterface>()
            val javaIfaces: List<java.net.NetworkInterface> = runCatching {
                java.util.Collections.list(java.net.NetworkInterface.getNetworkInterfaces())
            }.getOrDefault(emptyList())
            val networks: List<Network> = runCatching {
                cm.allNetworks?.toList() ?: emptyList()
            }.getOrDefault(emptyList())
            for (network in networks) {
                val lp = runCatching { cm.getLinkProperties(network) }.getOrNull() ?: continue
                val caps = runCatching { cm.getNetworkCapabilities(network) }.getOrNull() ?: continue
                val name = lp.interfaceName ?: continue
                // 注意：**不能**因为 Java 层枚举不到该接口就跳过它。
                // 内核的接口列表里若没有默认接口，`updateDefaultInterface` 按 index
                // 就找不到它 → 默认接口为 nil → 内核 NetworkPause 停掉全部出站。
                // 所以这里保留接口，index 走 interfaceIndexFor 的稳定合成规则。
                val ji = javaIfaces.firstOrNull { it.name == name }
                val ni = NetworkInterface().apply {
                    setName(name)
                    setIndex(interfaceIndexFor(name, ji))
                    setMTU(runCatching { ji?.mtu ?: 1500 }.getOrDefault(1500))
                    setFlags(0)
                    setType(when {
                        caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) -> Libbox.InterfaceTypeWIFI
                        caps.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) -> Libbox.InterfaceTypeCellular
                        caps.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET) -> Libbox.InterfaceTypeEthernet
                        else -> Libbox.InterfaceTypeOther
                    })
                    // 关键：Go 侧 NetworkInterfaces() 用 netip.MustParsePrefix 解析每个地址。
                    // 传纯 IP（无 /prefixlen）会直接触发 Go panic → 整个 APP 闪退。
                    // 与 SFA 的 InterfaceAddress.toPrefix() 一致，必须传 CIDR。
                    // Java 层拿不到地址时用 LinkProperties 的地址兜底——
                    // 接口列表里没有地址，出站绑定同样会失败。
                    setAddresses(StringListIterator(addressCidrs(ji, lp)))
                    setDNSServer(StringListIterator(
                        lp.dnsServers.mapNotNull { it.hostAddress?.substringBefore('%') }
                    ))
                    setGateway(StringListIterator(
                        runCatching {
                            lp.routes.filter { it.destination.prefixLength == 0 }
                                .mapNotNull { it.gateway?.hostAddress?.substringBefore('%') }
                        }.getOrDefault(emptyList())
                    ))
                    setMetered(!caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_NOT_METERED))
                }
                out.add(ni)
            }
            return object : NetworkInterfaceIterator {
                private var pos = 0
                override fun hasNext(): Boolean = pos < out.size
                override fun next(): NetworkInterface = out[pos++]
            }
        }

        /** Android 无 /etc/resolv.conf：委托 Java 系统解析器（与 L1 同路径） */
        override fun localDNSTransport(): LocalDNSTransport = RelayLocalDns

        /**
         * protect 是「锦上添花」而非「必须成功」：本应用已被
         * addDisallowedApplication 从系统层排除出 TUN。绝不能让 protect 异常
         * 传回 Go（否则控制回调直接判 dial 失败，表现为全部节点 L2/L3 全灭）。
         */
        override fun usePlatformAutoDetectInterfaceControl(): Boolean = true

        override fun autoDetectInterfaceControl(fd: Int) {
            runCatching { ProxyVpnService.instance?.protect(fd) }
        }

        /**
         * sing-box 启动 tun inbound 时向宿主索取 TUN 的 fd。
         *
         * TUN 由 VpnService.Builder 建立（地址、路由、DNS、排除自身都在
         * ProxyVpnService 里配置），建立后把 fd 交给内核，从此 IP 包由
         * sing-box 的 gvisor 栈处理，不再经过 App 手写 TCP 栈。
         */
        override fun openTun(options: TunOptions): Int {
            val svc = ProxyVpnService.instance
                ?: throw IllegalStateException("ProxyVpnService 未运行，无法建立 TUN")
            return svc.openTunForKernel(options)
        }

        override fun useProcFS(): Boolean = false
        /**
         * 连接属主查询。
         *
         * 与 SFA 一致：Android Q+ 直接问系统要这个连接的属主 uid。
         * 关键是**查不到就返回空 owner，绝不能抛异常**：
         * 抛异常时 sing-box 每次连接都会打一条 "failed to search process" 错误，
         * 日志被刷满且掩盖真正的错误；返回空 owner 只是「没有进程信息」。
         */
        override fun findConnectionOwner(
            ipProtocol: Int,
            sourceAddress: String,
            sourcePort: Int,
            destinationAddress: String,
            destinationPort: Int,
        ): ConnectionOwner {
            val uid = runCatching {
                if (android.os.Build.VERSION.SDK_INT >= android.os.Build.VERSION_CODES.Q) {
                    cm.getConnectionOwnerUid(
                        ipProtocol,
                        java.net.InetSocketAddress(sourceAddress, sourcePort),
                        java.net.InetSocketAddress(destinationAddress, destinationPort),
                    )
                } else {
                    -1
                }
            }.getOrDefault(-1)
            return ConnectionOwner().apply {
                userId = uid
                userName = ""
                processPath = ""
            }
        }
        override fun underNetworkExtension(): Boolean = false
        override fun includeAllNetworks(): Boolean = false
        override fun readWIFIState(): WIFIState? = null
        override fun clearDNSCache() {}
        override fun sendNotification(notification: Notification) {}
        override fun cancelNotification(identifier: String, typeID: Int) {}
        override fun startNeighborMonitor(listener: NeighborUpdateListener) {}
        override fun closeNeighborMonitor(listener: NeighborUpdateListener) {}
        override fun registerMyInterface(name: String) {}
        override fun usePlatformShell(): Boolean = false
        override fun checkPlatformShell() = throw UnsupportedOperationException("shell unsupported")
        override fun openShellSession(
            user: PlatformUser?, command: String?, environ: StringIterator?,
            term: String?, rows: Int, cols: Int,
        ): ShellSession = throw UnsupportedOperationException("shell session unsupported")
        override fun lookupUser(username: String?): PlatformUser =
            throw UnsupportedOperationException("lookup user unsupported")
        override fun lookupSFTPServer(): String = throw UnsupportedOperationException("sftp unsupported")
        override fun readSystemSSHHostKey(): String = throw UnsupportedOperationException("ssh host key unsupported")
        override fun tailscaleHostname(): String = ""
        override fun usePlatformBridge(): Boolean = false
        override fun createBridge(options: BridgeOptions?): BridgeSession =
            throw UnsupportedOperationException("bridge unsupported")
    }

    private class StringListIterator(private val items: List<String>) : StringIterator {
        private var pos = 0
        override fun hasNext(): Boolean = pos < items.size
        override fun len(): Int = items.size - pos
        override fun next(): String = items[pos++]
    }

    /**
     * sing-box LocalDNSTransport：Go 侧 platformTransport.Exchange 同步调用 Lookup()
     * 后立即读 response.addresses/error，必须在返回前完成回调（异步提交线程池会
     * 返回 NOERROR 空应答，导致所有节点域名解析落空）。
     */
    private object RelayLocalDns : LocalDNSTransport {
        private const val RCODE_NXDOMAIN = 3

        override fun raw(): Boolean = false
        override fun exchange(ctx: ExchangeContext, message: ByteArray) {
            ctx.errnoCode(38)
        }

        override fun lookup(ctx: ExchangeContext, network: String, domain: String) {
            val host = domain.trimEnd('.')
            if (host.isEmpty()) {
                ctx.errorCode(RCODE_NXDOMAIN)
                return
            }
            try {
                val all = java.net.InetAddress.getAllByName(host)
                val filtered = filterAddresses(network, all)
                ctx.success(filtered.joinToString("\n"))
            } catch (e: java.net.UnknownHostException) {
                ctx.errorCode(RCODE_NXDOMAIN)
            } catch (t: Throwable) {
                Log.w(TAG, "relay local dns lookup failed: $host", t)
                ctx.errnoCode(1)
            }
        }
    }

    /** 按查询族过滤系统解析结果（network = "ip4"/"ip6"），去掉 IPv6 的 %scope 后缀。 */
    internal fun filterAddresses(
        network: String,
        all: Array<java.net.InetAddress>,
    ): List<String> = when {
        network.endsWith("4") -> all.filterIsInstance<java.net.Inet4Address>()
        network.endsWith("6") -> all.filterIsInstance<java.net.Inet6Address>()
        else -> all.toList()
    }.mapNotNull { it.hostAddress?.substringBefore('%') }
        .filter { it.isNotEmpty() }
}
