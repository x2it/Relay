package com.freeproxy.app.vpn

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Intent
import android.net.VpnService
import android.os.Build
import android.os.ParcelFileDescriptor
import androidx.core.app.NotificationCompat
import com.freeproxy.app.FreeProxyApp
import com.freeproxy.app.R
import com.freeproxy.app.data.model.ProxyInfo
import com.freeproxy.app.data.model.VpnStatus
import com.freeproxy.app.ui.MainActivity
import io.nekohasekai.libbox.TunOptions
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import java.io.Closeable
import java.io.FileInputStream
import java.io.FileOutputStream
import java.net.InetSocketAddress
import java.net.Proxy as JvmProxy
import java.net.Socket
import java.nio.ByteBuffer
import java.nio.charset.StandardCharsets
import java.util.Locale
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.atomic.AtomicLong

/**
 * 轻量级 VPN 服务：
 *   1) 建立 TUN 接口（10.0.2.1/24，DNS 8.8.8.8）
 *   2) 读取 IPv4 TCP / UDP 包
 *   3) TCP：根据 srcPort 对应当前连接，通过 HTTP/SOCKS 代理做 CONNECT 握手，双向桥接
 *   4) UDP DNS (dst 53)：DoH 按域名分流解析（国内域名→国内 DoH 直连优先；
 *      非国内域名→经代理 DoH，失败即 SERVFAIL，绝不回退国内解析防污染 IP）
 */
class ProxyVpnService : VpnService() {

    private val serviceScope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    /** TUN 是否已真正建立：出口切换据此判断「能只切 selector、不动隧道」。 */
    val tunReady: Boolean get() = tun != null
    private var tun: ParcelFileDescriptor? = null
    private var vpnJob: Job? = null
    private var trafficSyncJob: Job? = null
    private var bytesIn = AtomicLong(0)
    private var bytesOut = AtomicLong(0)
    // 速率计算：上次同步时的字节和时间戳
    private var lastSyncBytesIn = 0L
    private var lastSyncBytesOut = 0L
    private var lastSyncTime = 0L

    private val connections = ConcurrentHashMap<Int, Tunnel>() // sourcePort -> tunnel
    private var currentProxy: ProxyInfo? = null
    private var currentRouteMode: RouteMode = RouteMode.SMART

    // 虚拟网络参数
    private val tunIp = "10.0.2.1"
    private val tunIpV6 = "fd00:2::1"
    private val dnsIp = "8.8.8.8"
    private val sessionId = AtomicLong(0)

    override fun onCreate() {
        super.onCreate()
        instance = this
        createNotificationChannel()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        // 关键修复：Android 12+ 通过 startForegroundService 启动后，
        // 必须在 5s 内调用 startForeground，否则抛 ForegroundServiceDidNotStartInTimeException 闪退。
        // 因此任何路径（包括 proxy 为空、已正在运行需要忽略）都先 ensureForeground。
        when (intent?.action) {
            ACTION_START -> {
                val proxy = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                    intent.getParcelableExtra(EXTRA_PROXY, ProxyInfo::class.java)
                } else {
                    @Suppress("DEPRECATION")
                    intent.getParcelableExtra(EXTRA_PROXY)
                }
                if (proxy != null) {
                    startVpn(proxy)
                } else {
                    // 缺少 proxy extra：先满足前台要求再自停，避免系统抛异常
                    ensureForegroundThenStop()
                }
            }
            ACTION_STOP -> {
                stopVpn()
                ensureForegroundThenStop()
            }
            null -> {
                // 系统回收后重启（START_STICKY）：意图为空，用上次的节点恢复；
                // 没有可用节点就干净退出，不占着通知栏假装在跑。
                val proxy = currentProxy
                if (proxy != null) {
                    startVpn(proxy)
                } else {
                    ensureForegroundThenStop()
                    return START_NOT_STICKY
                }
            }
        }
        // 有活跃隧道时要求系统在进程被回收后重启，避免"锁屏/清后台即断网"
        return if (vpnJob?.isActive == true) START_STICKY else START_NOT_STICKY
    }

    override fun onTaskRemoved(rootIntent: Intent?) {
        // 从最近任务里划掉应用不等于要断开代理：保持隧道，通知栏提供停止入口
        super.onTaskRemoved(rootIntent)
    }

    /**
     * 防御性兜底：先以一个最小通知满足 startForeground 契约，再 stopSelf。
     * 用于 ACTION_START 缺 proxy、ACTION_STOP、或 vpnJob 已 active 的早退路径。
     */
    private fun ensureForegroundThenStop() {
        runCatching {
            startForegroundCompat(NOTIF_ID, buildNotification(VpnStatus.IDLE, currentProxy))
        }
        stopSelf()
    }

    override fun onDestroy() {
        stopVpn()
        runCatching { serviceScope.cancel() }
        super.onDestroy()
        instance = null
    }

    override fun onRevoke() {
        stopVpn()
        super.onRevoke()
    }

    private fun startVpn(proxy: ProxyInfo) {
        // 幂等：已经用同一个节点连着，且 TUN 还在，就什么都不做。
        //
        // 3.7.5 真机：2 分钟里 TUN 被重建 7 次。除了指纹抖动，另一个来源是
        // 「重复的启动请求」——vpnJob 在连上后就已经结束（isActive=false），
        // 旧的「job 还活着就忽略」根本挡不住，于是每次重连提示都把整条隧道拆了重建。
        // 这里按「节点 + 状态 + TUN」判定，重复请求零副作用。
        if (tun != null &&
            VpnStateManager.state.value.status in listOf(VpnStatus.CONNECTED, VpnStatus.CONNECTING) &&
            currentProxy?.let { it.id == proxy.id && it.host == proxy.host && it.port == proxy.port } == true
        ) {
            VpnStateManager.appendLog(LogLevel.INFO, "已在连接中，忽略重复的启动请求（不重建隧道）")
            return
        }
        if (vpnJob?.isActive == true) {
            // 已有连接在进行：仍需满足 startForeground 契约，避免系统抛
            // ForegroundServiceDidNotStartInTimeException
            runCatching {
                startForegroundCompat(NOTIF_ID, buildNotification(VpnStatus.CONNECTING, proxy))
            }
            return
        }
        currentProxy = proxy
        VpnStateManager.update {
            copy(status = VpnStatus.CONNECTING, activeProxy = proxy, lastError = null,
                sessionStart = System.currentTimeMillis(), bytesIn = 0, bytesOut = 0)
        }
        bytesIn.set(0); bytesOut.set(0)
        lastSyncBytesIn = 0L; lastSyncBytesOut = 0L; lastSyncTime = 0L
        try {
            startForegroundCompat(NOTIF_ID, buildNotification(VpnStatus.CONNECTING, proxy))
        } catch (e: Exception) {
            android.util.Log.e("ProxyVpnService", "startForeground failed", e)
            VpnStateManager.update { copy(status = VpnStatus.ERROR, lastError = "前台服务启动失败: ${e.message}") }
            stopSelf()
            return
        }

        vpnJob = serviceScope.launch(Dispatchers.IO) {
            runCatching {
                val appCtx = application as? FreeProxyApp
                val prefs = appCtx?.userPrefs
                val mode = if (prefs != null) prefs.routeMode.first() else RouteMode.SMART
                currentRouteMode = mode
                // 内核按这个开关决定要不要加载 CN 规则集做分流。
                // 必须在 ensureForVpn（生成配置）之前定下来，否则生成的是旧模式的配置，
                // 指纹相同还会被判定「配置没变」直接复用。
                SingBoxManager.smartRouting = mode == RouteMode.SMART
                SingBoxManager.ensureRuleSets(this@ProxyVpnService)
                val excluded = if (prefs != null) prefs.excludedApps.first() else emptySet()

                // 加密节点必须拿到完整实体（含 configJson）才能生成正确的出站配置。
                // UI 列表流走轻量投影（防 CursorWindow 溢出，不含 configJson），
                // 若直接拿来启动 sing-box，Reality/UUID/传输层参数会丢失导致连接失败。
                val fullProxy = if (proxy.type.isEncryptedNode && proxy.configJson == null) {
                    appCtx?.repository?.getById(proxy.id) ?: proxy
                } else proxy
                currentProxy = fullProxy

                // 一次性把候选池部署进内核（连接中不再重载，探测只测已部署节点）
                val pool = runCatching {
                    appCtx?.repository?.topValid(SingBoxManager.MAX_FLEET_NODES - 1)
                }.getOrNull().orEmpty().filter { it.type.isEncryptedNode }

                // 加密节点：先启动本地 sing-box，保证 DNS/TCP 都走加密出站
                if (fullProxy.type.isEncryptedNode) {
                    val ok = SingBoxManager.ensureForVpn(fullProxy, this@ProxyVpnService, pool)
                    if (!ok) throw IllegalStateException(
                        "sing-box 启动失败: ${SingBoxManager.lastError ?: "未知错误"}")
                }
                // TUN 由 sing-box 内核在启动 tun inbound 时索取（openTunForKernel），
                // 这里不再自己 establish、也不再跑手写 TCP 栈：
                // 手写栈处理不了 TLS 握手与多段资源，症状就是「隧道已连接、
                // 浏览器全超时」。ensureRunning 内部会回调 openTunForKernel。
                //
                // 顺序很关键：先让内核起来（它在启动过程中要 fd），
                // 成功后才宣布 CONNECTED；失败就按失败处理，不假装连上。
                if (VpnStateManager.state.value.status == VpnStatus.CONNECTING) {
                    // 内核可能在 ensureRunning 里已经通过 openTunForKernel 建立了 TUN
                    // 并标记 CONNECTED；这里只兜底确认。
                }
                // 明文 SOCKS / HTTP 代理不经过 sing-box：内核里没有出站，
                // tun inbound 也不存在，只能由本机转发（这条路径保持原样）。
                if (!fullProxy.type.isEncryptedNode) {
                    val builder = Builder()
                        .setSession("Relay")
                        .addAddress(tunIp, 24)
                        .addDnsServer(dnsIp)
                        .addDisallowedApplication(packageName)
                        .setMtu(1400)
                    RoutePolicy.applyRoutes(builder, mode)
                    RoutePolicy.applyAppExclusions(builder, this@ProxyVpnService, excluded)
                    val newTun = builder.establish()
                        ?: throw IllegalStateException("VpnService.Builder.establish() returned null")
                    tun = newTun
                    VpnStateManager.update { copy(status = VpnStatus.CONNECTED, activeProxy = fullProxy) }
                    VpnStateManager.appendLog(
                        LogLevel.INFO, "VPN connected（明文节点，本机转发）proxy=${fullProxy.display()}",
                    )
                    startForegroundCompat(NOTIF_ID, buildNotification(VpnStatus.CONNECTED, fullProxy))
                    startTrafficSync()
                    runTunLoop(newTun, appCtx)
                    return@launch
                }
                if (tun == null) {
                    // 内核没有索取 tun fd：说明它仍在跑上一次「没有 tun 入站」的配置
                    // （指纹相同，ensure 直接早退了）。停掉重载一次，让它真正建 tun。
                    SingBoxManager.stop()
                    if (!SingBoxManager.ensureForVpn(fullProxy, this@ProxyVpnService, pool)) {
                        throw IllegalStateException(
                            "sing-box 启动失败: ${SingBoxManager.lastError ?: "未知错误"}")
                    }
                }
                if (tun == null) throw IllegalStateException("TUN 未建立：sing-box 没有索取 tun fd")
                startTrafficSync()
            }.onFailure { e ->
                VpnStateManager.appendLog(LogLevel.ERROR, "VPN start failed: ${e.message}")
                VpnStateManager.update {
                    copy(status = VpnStatus.ERROR, lastError = e.message ?: e.javaClass.simpleName)
                }
                stopSelf()
            }
        }
    }

    /**
     * 供 sing-box 内核索取 TUN fd。由 SingBoxManager.RelayPlatform.openTun 回调。
     *
     * 隧道参数以内核给的 [options] 为唯一来源（与官方 SFA / Hiddify 的做法一致）：
     * 地址、前缀、MTU、DNS、路由全部照它建，宿主不再硬编码另一份。内核要什么就建
     * 什么，两边不一致导致的「隧道在跑、包不进来 / 全都不通」从根上消除。
     *
     * options 为空（旧的明文转发路径或内核没有传参数）时退回本机固定参数。
     */
    fun openTunForKernel(options: TunOptions? = null): Int {
        // 每次内核启动/重载 tun inbound 都会重新索取 fd，而它已经关掉了上一份。
        // 旧实现「fd 还有效就直接复用」，重载后交回去的是已被关闭的描述符，
        // 内核读写全部 EBADF —— 表现就是「连接着，但一个包也发不出去」。
        runCatching { tun?.close() }
        tun = null
        val mode = currentRouteMode
        // openTunForKernel 由内核（非主线程）回调，这里同步取一次偏好即可。
        val excluded = runCatching {
            kotlinx.coroutines.runBlocking {
                (application as? FreeProxyApp)?.userPrefs?.excludedApps?.first()
            }
        }.getOrNull() ?: emptySet()
        val builder = Builder()
            .setSession("Relay")
            .addDisallowedApplication(packageName)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            runCatching { builder.setMetered(false) }
        }
        // ---- 隧道参数：优先照内核给的 TunOptions 建（与官方 SFA 同一套流程） ----
        var addrCount = 0
        var routeCount = 0
        var dnsCount = 0
        var mtu = SingBoxManager.TUN_MTU
        if (options != null) {
            runCatching {
                val v4 = options.inet4Address
                while (v4.hasNext()) {
                    val p = v4.next()
                    builder.addAddress(p.address(), p.prefix())
                    addrCount++
                }
                val v6 = options.inet6Address
                while (v6.hasNext()) {
                    val p = v6.next()
                    builder.addAddress(p.address(), p.prefix())
                    addrCount++
                }
                val asked = options.mtu
                if (asked in 1280..9000) mtu = asked
                runCatching {
                    val dns = options.dnsServerAddress
                    while (dns.hasNext()) {
                        val server = dns.next()
                        if (!server.isNullOrBlank()) {
                            builder.addDnsServer(server)
                            dnsCount++
                        }
                    }
                }
                val r4 = options.inet4RouteAddress
                while (r4.hasNext()) {
                    val p = r4.next()
                    builder.addRoute(p.address(), p.prefix())
                    routeCount++
                }
                val r6 = options.inet6RouteAddress
                while (r6.hasNext()) {
                    val p = r6.next()
                    builder.addRoute(p.address(), p.prefix())
                    routeCount++
                }
            }
        }
        if (addrCount == 0) builder.addAddress(SingBoxManager.TUN_IP, 24)
        builder.setMtu(mtu)
        // DNS 指向 TUN 自身地址：查询进隧道后由内核 dns 模块按域名分流。
        if (dnsCount == 0) builder.addDnsServer(SingBoxManager.TUN_IP)
        // 内核没有给出路由（auto_route 关闭时）：由本机全量收口，一个包都不漏。
        if (routeCount == 0) RoutePolicy.applyRoutes(builder, mode)
        RoutePolicy.applyAppExclusions(builder, this, excluded)
        val pfd = builder.establish()
            ?: throw IllegalStateException("VpnService.Builder.establish() returned null")
        tun = pfd
        VpnStateManager.update { copy(status = VpnStatus.CONNECTED, activeProxy = currentProxy) }
        VpnStateManager.appendLog(
            LogLevel.INFO,
            "TUN 已交给内核（来源=${if (addrCount > 0) "内核 TunOptions" else "本机参数"}, " +
                "地址=${addrCount}条, 路由=${if (routeCount > 0) "${routeCount}条" else "本机全量收口"}, " +
                "mtu=$mtu, mode=$mode, " +
                "分流=${if (mode == RouteMode.SMART && SingBoxManager.ruleSetReady) "国内直连/海外走节点" else "全局走节点"})",
        )
        runCatching {
            startForegroundCompat(NOTIF_ID, buildNotification(VpnStatus.CONNECTED, currentProxy))
        }
        return pfd.fd
    }

    private fun stopVpn() {
        // 停止本地 sing-box（加密节点出站）
        runCatching { SingBoxManager.stop() }
        VpnStateManager.update {
            val keepProxy = activeProxy
            copy(status = VpnStatus.DISCONNECTING, activeProxy = keepProxy)
        }
        runCatching { trafficSyncJob?.cancel() }
        trafficSyncJob = null
        runCatching { vpnJob?.cancel() }
        connections.values.forEach { runCatching { it.close() } }
        connections.clear()
        udpFlows.values.forEach { runCatching { it.close() } }
        udpFlows.clear()
        runCatching { tun?.close() }
        tun = null
        VpnStateManager.update { copy(status = VpnStatus.IDLE, activeProxy = null, bytesIn = 0, bytesOut = 0, rateIn = 0, rateOut = 0) }
        // stopForeground 参数兼容：STOP_FOREGROUND_REMOVE 需 API 33，低版本用旧版布尔
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            stopForeground(STOP_FOREGROUND_REMOVE)
        } else {
            @Suppress("DEPRECATION")
            stopForeground(true)
        }
    }

    // ==================== 流量同步：每秒把 bytesIn/bytesOut 同步到 UI，并计算实时速度 ====================

    private fun startTrafficSync() {
        trafficSyncJob?.cancel()
        // 流量统计换口径：内核（Go）直接读写 tun 与出站 socket，
        // Java 侧的 bytesIn/bytesOut 计数器永远不动——旧实现因此长期显示 0 B/s，
        // 让人误判「隧道没流量」。改按 UID 统计本进程全部网络收发（含加密开销），
        // 这是操作系统给出的真实数字。
        val uid = android.os.Process.myUid()
        var baseRx = -1L
        var baseTx = -1L
        var lastRx = 0L
        var lastTx = 0L
        var lastAt = System.currentTimeMillis()
        var tunSeen = false
        trafficSyncJob = serviceScope.launch(Dispatchers.IO) {
            while (true) {
                kotlinx.coroutines.delay(1000)
                val rx = runCatching { android.net.TrafficStats.getUidRxBytes(uid) }
                    .getOrDefault(-1L).takeIf { it >= 0 } ?: lastRx
                val tx = runCatching { android.net.TrafficStats.getUidTxBytes(uid) }
                    .getOrDefault(-1L).takeIf { it >= 0 } ?: lastTx
                if (baseRx < 0) {
                    // 首帧只做基线，不算速率。
                    // 旧实现让 lastRx 从 0 起算，第一秒把「开机以来累计字节」当成
                    // 一秒的增量 —— 界面出现过 6.25MB/s 与 ↓0B 同时显示的假象。
                    baseRx = rx
                    baseTx = tx
                    lastRx = rx
                    lastTx = tx
                    lastAt = System.currentTimeMillis()
                    continue
                }
                val now = System.currentTimeMillis()
                val dt = (now - lastAt).coerceAtLeast(1)
                val rateIn = ((rx - lastRx) * 1000 / dt).coerceAtLeast(0)
                val rateOut = ((tx - lastTx) * 1000 / dt).coerceAtLeast(0)
                lastRx = rx
                lastTx = tx
                lastAt = now
                VpnStateManager.update {
                    copy(
                        bytesIn = (rx - baseRx).coerceAtLeast(0),
                        bytesOut = (tx - baseTx).coerceAtLeast(0),
                        rateIn = rateIn,
                        rateOut = rateOut,
                    )
                }
                // TUN 是否真的在承载：内核日志里出现 inbound/tun 连接，
                // 说明系统的包确实进了隧道，而不是「界面已连接、链路是空的」。
                if (!tunSeen) {
                    val tail = runCatching { SingBoxManager.kernelLogTail(400) }.getOrDefault("")
                    if (tail.contains("inbound/tun")) {
                        tunSeen = true
                        VpnStateManager.appendLog(
                            LogLevel.INFO, "TUN 已承载流量（内核已处理隧道内的连接）",
                        )
                    }
                }
                if (VpnStateManager.state.value.status == VpnStatus.CONNECTED) {
                    runCatching {
                        getSystemService(NotificationManager::class.java)
                            .notify(NOTIF_ID, buildNotification(VpnStatus.CONNECTED, currentProxy, rateIn, rateOut))
                    }
                }
            }
        }
    }

    private fun formatRate(bps: Long): String = when {
        bps <= 0 -> "0 B/s"
        bps < 1024 -> "$bps B/s"
        bps < 1024 * 1024 -> String.format(Locale.US, "%.1f KB/s", bps / 1024.0)
        else -> String.format(Locale.US, "%.1f MB/s", bps / (1024.0 * 1024.0))
    }

    // ==================== TUN 读取 + 简易 IP/TCP/UDP 处理 ====================

    private fun runTunLoop(tunFd: ParcelFileDescriptor, appCtx: FreeProxyApp?) {
        val fis = FileInputStream(tunFd.fileDescriptor)
        val fos = FileOutputStream(tunFd.fileDescriptor)
        val buf = ByteBuffer.allocate(1500)
        val byteArr = ByteArray(1500)

        while (!Thread.interrupted()) {
            val n = try {
                fis.read(byteArr)
            } catch (e: java.io.IOException) {
                // stopVpn() 会先 vpnJob.cancel()（异步）再 tun.close()，
                // 正在阻塞的 read 因此经常被系统以 EBADF 打断——这是**正常停止**，
                // 不能当成 "VPN start failed" 报给用户，更不能触发 stopSelf 抖动状态。
                val fdValid = runCatching { tunFd.fileDescriptor.valid() }.getOrDefault(false)
                val msg = e.message.orEmpty()
                val expectedStop = !fdValid || msg.contains("EBADF", true) ||
                    msg.contains("Bad file descriptor", true) ||
                    msg.contains("Stream closed", true) ||
                    e is java.nio.channels.ClosedChannelException
                if (expectedStop) {
                    VpnStateManager.appendLog(LogLevel.DEBUG, "隧道已停止，TUN 读取结束: $msg")
                    break
                }
                VpnStateManager.appendLog(
                    LogLevel.ERROR,
                    "TUN 读取失败: ${e.javaClass.simpleName}: $msg (valid=$fdValid)",
                )
                throw e
            }
            // EOF（-1）说明 fd 已关闭；若 continue 会演化成 100% CPU 忙等循环
            if (n < 0) break
            if (n == 0) continue
            bytesIn.addAndGet(n.toLong())
            buf.clear()
            buf.put(byteArr, 0, n)
            buf.flip()
            handleIpPacket(buf, fos, appCtx)
        }
    }

    /**
     * 处理 IP 包：支持 IPv4 TCP (protocol=6) 与 UDP (protocol=17)。
     */
    private fun handleIpPacket(buf: ByteBuffer, tunOut: FileOutputStream, appCtx: FreeProxyApp?) {
        if (buf.remaining() < 20) return
        val start = buf.position()
        val version = (buf.get(start).toInt() shr 4) and 0xF
        if (version == 6) {
            handleIpv6Packet(buf, start, buf.remaining(), tunOut)
            return
        }
        if (version != 4) return
        val ihl = (buf.get(start).toInt() and 0xF) * 4
        if (ihl < 20) return
        val totalLen = buf.getShort(start + 2).toInt() and 0xFFFF
        if (totalLen < ihl || totalLen > buf.remaining()) return
        val protocol = buf.get(start + 9).toInt() and 0xFF
        val srcIpInt = buf.getInt(start + 12)
        val dstIpInt = buf.getInt(start + 16)

        when (protocol) {
            6 -> handleTcpPacket(buf, start, ihl, totalLen, srcIpInt, dstIpInt, tunOut)
            17 -> handleUdpPacket(buf, start, ihl, totalLen, srcIpInt, dstIpInt, tunOut, appCtx)
            // 其他协议静默 drop
        }
    }

    /**
     * IPv6 收编：GLOBAL 与 SMART 都把 v6 关进隧道，然后**立刻 RST**。
     *
     * 为什么必须做：国内运营商普遍给手机下发 IPv6，浏览器按 Happy Eyeballs 先连 v6。
     * 旧版本 TUN 只加了 0.0.0.0/0，v6 流量完全不进隧道，直接从真实网卡出去——那条路
     * 到境外是被墙的，于是「节点可用、App 里测也通，浏览器却 ERR_CONNECTION_TIMED_OUT」
     * （用户看到的 YouTube 骨架屏、google.com.hk 超时就是这个）。
     *
     * 处理策略刻意保守：
     *   - TCP：回 RST+ACK。浏览器在 250ms 内判定 v6 不可用并回落 v4，v4 走隧道即成功。
     *     静默丢包是不行的——那会让浏览器一路重传直到 30 秒超时。
     *   - 扩展头（0/43/44/60）：丢弃（建成代理级 v6 需要完整解析，收益不抵风险）。
     *   - TCP 校验和必须正确，否则内核会丢掉我们的 RST，等于没回。
     */
    private fun handleIpv6Packet(buf: ByteBuffer, start: Int, totalLen: Int, tunOut: FileOutputStream) {
        if (totalLen < 40) return
        val nextHeader = buf.get(start + 6).toInt() and 0xFF
        if (nextHeader != 6) return
        if (totalLen - 40 < 20) return
        val src = ByteArray(16)
        val dst = ByteArray(16)
        for (i in 0 until 16) {
            src[i] = buf.get(start + 8 + i)
            dst[i] = buf.get(start + 24 + i)
        }
        val tcp = start + 40
        val srcPort = buf.getShort(tcp).toInt() and 0xFFFF
        val dstPort = buf.getShort(tcp + 2).toInt() and 0xFFFF
        val seq = buf.getInt(tcp + 4).toLong() and 0xFFFFFFFFL
        val ack = buf.getInt(tcp + 8).toLong() and 0xFFFFFFFFL
        val flags = buf.get(tcp + 13).toInt() and 0xFF
        val dataOffset = ((buf.get(tcp + 12).toInt() and 0xF0) shr 4) * 4
        val payloadLen = if (dataOffset in 20..60) (totalLen - 40 - dataOffset).coerceAtLeast(0) else 0
        val syn = (flags and 0x02) != 0
        val fin = (flags and 0x01) != 0
        sendIpv6TcpReset(tunOut, src, dst, srcPort, dstPort, seq, ack, syn, fin, payloadLen)
    }

    private fun sendIpv6TcpReset(
        tunOut: FileOutputStream,
        clientIp: ByteArray, serverIp: ByteArray,
        clientPort: Int, serverPort: Int,
        seq: Long, ack: Long, syn: Boolean, fin: Boolean, payloadLen: Int,
    ) {
        val seg = ByteBuffer.allocate(20)
        seg.putShort(serverPort.toShort())        // 源端口 = 原来目标端口
        seg.putShort(clientPort.toShort())
        val rstSeq = if (syn) 0L else ack
        var rstAck = seq + 1L
        if (!syn) rstAck += payloadLen.toLong()
        if (fin) rstAck += 1L
        seg.putInt(rstSeq.toInt())
        seg.putInt(rstAck.toInt())
        seg.put((5 shl 4).toByte())               // dataOffset=5
        seg.put(0x14.toByte())                    // RST | ACK
        seg.putShort(0)                           // window
        seg.putShort(0)                           // checksum 占位
        seg.putShort(0)                           // urgent pointer
        val arr = seg.array()
        val csum = ipv6TcpChecksum(serverIp, clientIp, arr)
        arr[16] = ((csum shr 8) and 0xFF).toByte()
        arr[17] = (csum and 0xFF).toByte()

        val pkt = ByteBuffer.allocate(40 + arr.size)
        pkt.put((6 shl 4).toByte())
        pkt.put(0)                                // traffic class
        pkt.putShort(arr.size.toShort())           // payload length
        pkt.put(6.toByte())                       // next header: TCP
        pkt.put(64.toByte())                      // hop limit
        pkt.put(serverIp)
        pkt.put(clientIp)
        pkt.put(arr)
        runCatching { tunOut.write(pkt.array()) }
    }

    private fun ipv6TcpChecksum(src: ByteArray, dst: ByteArray, seg: ByteArray): Int {
        var sum = 0L
        fun addBytes(b: ByteArray) {
            val limit = b.size
            var i = 0
            while (i + 1 < limit) {
                sum += (((b[i].toInt() and 0xFF) shl 8) or (b[i + 1].toInt() and 0xFF)).toLong()
                i += 2
            }
            if (limit % 2 == 1) sum += ((b[limit - 1].toInt() and 0xFF) shl 8).toLong()
        }
        addBytes(src)
        addBytes(dst)
        sum += seg.size.toLong()                  // 上层长度（32 位，此处远小于 65536）
        sum += 6L                                 // next header
        addBytes(seg)
        while ((sum shr 16) != 0L) sum = (sum and 0xFFFF) + (sum shr 16)
        return sum.inv().toInt() and 0xFFFF
    }

    // ---------- TCP ----------

    private fun handleTcpPacket(
        buf: ByteBuffer, start: Int, ihl: Int, totalLen: Int,
        srcIpInt: Int, dstIpInt: Int, tunOut: FileOutputStream,
    ) {
        val tcpStart = start + ihl
        if (buf.remaining() - (tcpStart - start) < 20) return

        val srcPort = buf.getShort(tcpStart).toInt() and 0xFFFF
        val dstPort = buf.getShort(tcpStart + 2).toInt() and 0xFFFF
        val seqNum = buf.getInt(tcpStart + 4).toLong() and 0xFFFFFFFFL
        val ackNum = buf.getInt(tcpStart + 8).toLong() and 0xFFFFFFFFL
        val dataOffset = TunPacketCodec.tcpDataOffset(buf, tcpStart)
        val flags = buf.get(tcpStart + 13).toInt() and 0xFF
        // 读取 window (2 bytes)
        val windowRaw = buf.getShort(tcpStart + 14).toInt() and 0xFFFF
        val payloadStart = tcpStart + dataOffset * 4
        val payloadLen = totalLen - (payloadStart - start)

        val fin = (flags and 0x01) != 0
        val syn = (flags and 0x02) != 0
        val rst = (flags and 0x04) != 0
        val ackF = (flags and 0x10) != 0

        val key = srcPort

        if (rst || fin) {
            connections.remove(key)?.close()
            sendTcpReply(tunOut, dstIpInt, srcIpInt, dstPort, srcPort,
                seq = ackNum, ack = if (syn) seqNum + 1 else seqNum + payloadLen.coerceAtLeast(0),
                flags = 0x10 or if (fin) 0x01 else 0x04)
            return
        }

        if (syn) {
            // SMART 模式兜底分流：CN IP / 私有网段在 TUN 内做**直连桥接**
            // （protect socket 直连目标）。绝不能靠「丢 SYN 让系统重试真实网卡」——
            // Android 上包会持续重传进 TUN 形成黑洞，国内网站全挂。
            val directHit = currentRouteMode == RouteMode.SMART &&
                (ChinaIpList.isCn(dstIpInt) || ChinaIpList.isPrivateOrReserved(dstIpInt))
            val tunnel = connections[key] ?: run {
                val t = if (directHit) {
                    VpnStateManager.appendLog(LogLevel.INFO,
                        "DIRECT ${intToIp(dstIpInt)}:$dstPort")
                    Tunnel(srcIpInt, dstIpInt, srcPort, dstPort, initialSeq = seqNum, tunOut,
                        proxy = null, direct = true)
                } else {
                    Tunnel(srcIpInt, dstIpInt, srcPort, dstPort, initialSeq = seqNum, tunOut,
                        currentProxy ?: return, direct = false)
                }
                connections[key] = t
                t.startAsync(serviceScope)
                t
            }
            tunnel.gotSyn(seqNum)
            return
        }

        val tunnel = connections[key] ?: return
        if (payloadLen <= 0) {
            tunnel.gotAck(ackNum, windowRaw)
            return
        }

        val bytes = ByteArray(payloadLen)
        buf.position(payloadStart)
        buf.get(bytes)
        tunnel.feedPayload(bytes, seqNum, expectAckUpTo = seqNum + payloadLen, windowRaw)
    }

    // ---------- UDP DNS + 国内/局域网 UDP 直连转发 ----------

    private fun handleUdpPacket(
        buf: ByteBuffer, start: Int, ihl: Int, totalLen: Int,
        srcIpInt: Int, dstIpInt: Int, tunOut: FileOutputStream, appCtx: FreeProxyApp?,
    ) {
        val udpStart = start + ihl
        if (totalLen - (udpStart - start) < 8) return
        val srcPort = buf.getShort(udpStart).toInt() and 0xFFFF
        val dstPort = buf.getShort(udpStart + 2).toInt() and 0xFFFF
        val udpLen = buf.getShort(udpStart + 4).toInt() and 0xFFFF
        if (udpLen < 8) return

        val queryLen = udpLen - 8
        if (queryLen < 0) return

        if (dstPort == 53) {
            if (queryLen == 0) return
            val queryBytes = ByteArray(queryLen)
            buf.position(udpStart + 8)
            buf.get(queryBytes)

            val qnameAndType = DnsForwarder.parseQuery(queryBytes)
            val qname = qnameAndType?.first ?: "?"

            val okClient = appCtx?.okhttp ?: return
            val proxy = currentProxy

            serviceScope.launch(Dispatchers.IO) {
                val respBytes = DnsForwarder.resolve(okClient, proxy, queryBytes, 3000)
                if (respBytes == null || respBytes.isEmpty()) {
                    // 解析失败：回 SERVFAIL 让上层立即感知，而不是挂起等超时
                    VpnStateManager.appendLog(LogLevel.WARN, "DNS resolve failed: $qname")
                    runCatching {
                        sendUdpReply(tunOut,
                            srcIp = dstIpInt, dstIp = srcIpInt,
                            srcPort = dstPort, dstPort = srcPort,
                            payload = DnsForwarder.buildServfail(queryBytes))
                    }
                    return@launch
                }
                // 直接完整转发 DNS 响应。Android 解析器带 EDNS0（4096B 缓冲），
                // 任何 512B 截断都会把报文砍坏导致解析失败——这是「节点可用却上不了
                // Google」的直接原因之一，故绝不再截断。
                runCatching {
                    sendUdpReply(tunOut,
                        srcIp = dstIpInt, dstIp = srcIpInt,
                        srcPort = dstPort, dstPort = srcPort,
                        payload = respBytes)
                }
            }
            return
        }

        // 非 DNS UDP：
        //   SMART 模式下 CN/私有网段 → 直连 UDP 桥接（保证国内 App 的 QUIC/直播/游戏可用）；
        //   其余（海外 UDP）静默丢弃，应用层会回落 TCP（UDP over 代理需要 SOCKS5
        //   UDP ASSOCIATE，当前内核不支持，能力边界见路由模式说明）。
        if (currentRouteMode == RouteMode.SMART &&
            (ChinaIpList.isCn(dstIpInt) || ChinaIpList.isPrivateOrReserved(dstIpInt))) {
            val payload = ByteArray(queryLen)
            if (queryLen > 0) {
                buf.position(udpStart + 8)
                buf.get(payload)
            }
            forwardUdpDirect(srcIpInt, dstIpInt, srcPort, dstPort, payload, tunOut)
        }
    }

    // ---------- UDP 直连桥接（CN/局域网） ----------

    private data class UdpFlowKey(val srcIp: Int, val srcPort: Int, val dstIp: Int, val dstPort: Int)

    private inner class UdpFlow(
        val key: UdpFlowKey, val tunOut: FileOutputStream,
    ) : Closeable {
        private val sock = java.net.DatagramSocket()
        @Volatile private var closed = false
        @Volatile var lastActivityMs: Long = System.currentTimeMillis()

        init {
            protect(sock)
            sock.soTimeout = 1000
        }

        fun start(scope: CoroutineScope) {
            // TUN → 目标
            scope.launch(Dispatchers.IO) {
                while (!closed) {
                    val chunk = synchronized(queue) {
                        while (queue.isEmpty() && !closed) (queue as Object).wait(100)
                        if (closed && queue.isEmpty()) null else queue.removeFirstOrNull()
                    } ?: break
                    runCatching {
                        sock.send(java.net.DatagramPacket(chunk, chunk.size,
                            InetSocketAddress(intToIp(key.dstIp), key.dstPort)))
                    }
                    lastActivityMs = System.currentTimeMillis()
                }
            }
            // 目标 → TUN
            scope.launch(Dispatchers.IO) {
                val buf = ByteArray(64 * 1024)
                while (!closed) {
                    try {
                        val pkt = java.net.DatagramPacket(buf, buf.size)
                        sock.receive(pkt)
                        lastActivityMs = System.currentTimeMillis()
                        sendUdpReply(tunOut,
                            srcIp = key.dstIp, dstIp = key.srcIp,
                            srcPort = key.dstPort, dstPort = key.srcPort,
                            payload = pkt.data.copyOf(pkt.length))
                    } catch (_: java.net.SocketTimeoutException) {
                        continue
                    } catch (_: Throwable) {
                        break
                    }
                }
                close()
            }
            // 空闲 60s 回收
            scope.launch(Dispatchers.IO) {
                while (!closed) {
                    delay(5000)
                    if (System.currentTimeMillis() - lastActivityMs > 60_000L) {
                        close(); break
                    }
                }
            }
        }

        private val queue = ArrayDeque<ByteArray>()

        fun feed(bytes: ByteArray) {
            lastActivityMs = System.currentTimeMillis()
            synchronized(queue) {
                if (queue.size > 64) queue.removeFirstOrNull() // 防积压
                queue.addLast(bytes)
                (queue as Object).notifyAll()
            }
        }

        override fun close() {
            if (closed) return
            closed = true
            synchronized(queue) { (queue as Object).notifyAll() }
            runCatching { sock.close() }
            udpFlows.remove(key)
        }
    }

    private val udpFlows = ConcurrentHashMap<UdpFlowKey, UdpFlow>()

    private fun forwardUdpDirect(
        srcIp: Int, dstIp: Int, srcPort: Int, dstPort: Int,
        payload: ByteArray, tunOut: FileOutputStream,
    ) {
        val key = UdpFlowKey(srcIp, srcPort, dstIp, dstPort)
        val flow = udpFlows.getOrPut(key) {
            UdpFlow(key, tunOut).also { it.start(serviceScope) }
        }
        if (payload.isNotEmpty()) flow.feed(payload)
    }

    // ==================== 写回 TUN 工具函数 ====================

    private fun sendTcpReply(
        out: FileOutputStream,
        srcIp: Int, dstIp: Int, srcPort: Int, dstPort: Int,
        seq: Long, ack: Long, flags: Int,
        payload: ByteArray? = null,
        window: Short = 0x2000,
    ) {
        val pkt = TunPacketCodec.buildTcpReply(
            srcIp, dstIp, srcPort, dstPort, seq, ack, flags, payload, window,
            identification = sessionId.incrementAndGet().toInt(),
        )
        runCatching {
            synchronized(out) {
                out.write(pkt, 0, pkt.size)
                out.flush()
            }
            bytesOut.addAndGet(pkt.size.toLong())
        }
    }

    private fun sendUdpReply(
        out: FileOutputStream,
        srcIp: Int, dstIp: Int, srcPort: Int, dstPort: Int,
        payload: ByteArray,
    ) {
        val pkt = TunPacketCodec.buildUdpReply(
            srcIp, dstIp, srcPort, dstPort, payload,
            identification = sessionId.incrementAndGet().toInt(),
        )
        runCatching {
            synchronized(out) {
                out.write(pkt, 0, pkt.size)
                out.flush()
            }
            bytesOut.addAndGet(pkt.size.toLong())
        }
    }

    // ==================== Tunnel：把 app 的 TCP 流桥接到上游代理或直连目标 ====================

    private inner class Tunnel(
        val srcIp: Int, val dstIp: Int,
        val srcPort: Int, val dstPort: Int,
        initialSeq: Long,
        val tunOut: FileOutputStream,
        /** 代理节点；direct=true 时可为 null（直连桥接不走代理） */
        val proxy: ProxyInfo?,
        /** true=protect socket 直连目标（CN/局域网流量，不经代理） */
        val direct: Boolean = false,
    ) : Closeable {

        private val appToProxyQueue = ArrayDeque<ByteArray>()
        private val lock = Object()
        @Volatile private var closed = false

        // app -> VPN 侧：app 发过来的 seq 追踪
        private var appLastSeq = initialSeq
        private var ourLastAck = initialSeq

        // VPN -> app 侧：我们发回给 app 的 seq
        private var ourSeq = (System.currentTimeMillis() and 0xFFFFFFFFL) xor 0x12345678L

        // ===== T5.1.1 窗口控制 =====
        private var peerWindow: Int = 0x2000
        private var peerWindowUsed: Int = 0

        // ===== T5.1.3 ACK 合并 =====
        @Volatile private var pendingAck: Long? = null
        private var ackJob: Job? = null
        private val ackLock = Any()

        // ===== T5.1.4 空闲计时器活动时间 =====
        @Volatile var lastActivityMs: Long = System.currentTimeMillis()
        private var idleJob: Job? = null

        private var upstreamSocket: Socket? = null

        fun startAsync(scope: CoroutineScope) {
            scope.launch(Dispatchers.IO) { run() }
            // T5.1.4 空闲 15s 回收
            idleJob = scope.launch(Dispatchers.IO) {
                while (!closed) {
                    delay(5000)
                    if (System.currentTimeMillis() - lastActivityMs > 15_000L) {
                        runCatching { close() }
                        break
                    }
                }
            }
        }

        fun touchActivity() { lastActivityMs = System.currentTimeMillis() }

        fun gotSyn(seq: Long) {
            touchActivity()
            sendAckFlags(flags = 0x12, payload = null, seq = ourSeq, ack = seq + 1)
            ourSeq++
            appLastSeq = seq
            ourLastAck = seq + 1
        }

        fun gotAck(ack: Long, windowFromApp: Int = 0x2000) {
            touchActivity()
            // T5.1.1：刷新 peerWindow，推进已确认窗口
            val acked = (ack and 0xFFFFFFFFL)
            val ourBase = (ourSeq - peerWindowUsed) and 0xFFFFFFFFL
            val diff = (acked - ourBase) and 0xFFFFFFFFL
            if (diff in 0..0x7FFFFFFF) {
                peerWindowUsed = (peerWindowUsed - diff.toInt()).coerceAtLeast(0)
            }
            peerWindow = windowFromApp.coerceAtLeast(0x1000)
        }

        fun feedPayload(bytes: ByteArray, startSeq: Long, expectAckUpTo: Long, windowFromApp: Int) {
            touchActivity()
            peerWindow = windowFromApp.coerceAtLeast(0x1000)
            // T5.1.3 ACK 合并：不立刻 send ACK，用 pendingAck 延迟 50ms
            scheduleAck(expectAckUpTo)
            ourLastAck = expectAckUpTo
            synchronized(lock) {
                appToProxyQueue.addLast(bytes)
                (lock as Object).notifyAll()
            }
        }

        // T5.1.3 ACK 合并 coroutine
        private fun scheduleAck(ack: Long) {
            pendingAck = ack
            synchronized(ackLock) {
                if (ackJob?.isActive == true) return // 已有 delay，下次 delay 结束时会用最新 pendingAck
                ackJob = serviceScope.launch(Dispatchers.IO) {
                    delay(50)
                    val a = pendingAck ?: return@launch
                    pendingAck = null
                    if (!closed) {
                        sendAckFlags(flags = 0x10, payload = null,
                            seq = ourSeq, ack = a)
                    }
                }
            }
        }

        private fun run() {
            try {
                val dstHost = intToIp(dstIp)
                val sock = try {
                    if (direct) {
                        connectDirect(dstHost, dstPort, timeoutMs = 8000)
                    } else {
                        connectUpstream(proxy ?: throw IllegalStateException("代理节点缺失"),
                            dstHost, dstPort, timeoutMs = 8000)
                    }
                } catch (t: Throwable) {
                    // T5.1.4 握手失败：记日志 + 回送 RST
                    val reason = t.message ?: t.javaClass.simpleName
                    val via = if (direct) "direct" else (proxy?.display() ?: "?")
                    VpnStateManager.appendLog(LogLevel.ERROR,
                        "connectUpstream fail $dstHost:$dstPort via $via: $reason")
                    sendAckFlags(flags = 0x14, payload = null,
                        seq = ourSeq, ack = ourLastAck) // RST|ACK
                    return
                }
                upstreamSocket = sock
                val fromUpstream = sock.getInputStream()
                val toUpstream = sock.getOutputStream()

                val pumpUp = Thread {
                    try {
                        while (!closed) {
                            val chunk: ByteArray? = synchronized(lock) {
                                while (appToProxyQueue.isEmpty() && !closed)
                                    (lock as Object).wait(100)
                                if (closed && appToProxyQueue.isEmpty()) null
                                else appToProxyQueue.removeFirstOrNull()
                            }
                            if (chunk == null) break
                            toUpstream.write(chunk)
                            toUpstream.flush()
                            touchActivity()
                        }
                    } catch (_: Throwable) {
                    } finally { close() }
                }.apply { isDaemon = true; start() }

                // upstream->app：读 socket 数据，分片 + 窗口控制
                val buffer = ByteArray(8192)
                while (!closed) {
                    val n = fromUpstream.read(buffer)
                    if (n < 0) break
                    touchActivity()
                    var off = 0
                    var remaining = n
                    while (remaining > 0 && !closed) {
                        // T5.1.1 窗口检查：等待可用 peerWindow
                        var waited = 0
                        while (!closed && peerWindow - peerWindowUsed < 1) {
                            Thread.sleep(10)
                            waited += 10
                            if (waited > 5000) break // 超时硬发，避免死锁
                        }
                        if (closed) break
                        val avail = peerWindow - peerWindowUsed
                        if (avail <= 0) break
                        // T5.1.2 分片：单段不超过 1380 字节，并受窗口限制
                        val chunkSize = minOf(1380, remaining, avail)
                        val chunk = buffer.copyOfRange(off, off + chunkSize)
                        sendAckFlags(flags = 0x18, payload = chunk,
                            seq = ourSeq, ack = ourLastAck)
                        ourSeq = (ourSeq + chunkSize) and 0xFFFFFFFFL
                        peerWindowUsed += chunkSize
                        off += chunkSize
                        remaining -= chunkSize
                    }
                }
                pumpUp.interrupt()
            } catch (_: Throwable) {
            } finally {
                close()
                runCatching {
                    sendAckFlags(flags = 0x11, payload = null,
                        seq = ourSeq, ack = ourLastAck) // FIN|ACK
                }
            }
        }

        private fun sendAckFlags(flags: Int, payload: ByteArray?, seq: Long, ack: Long) {
            sendTcpReply(tunOut,
                srcIp = dstIp, dstIp = srcIp,
                srcPort = dstPort, dstPort = srcPort,
                seq = seq, ack = ack, flags = flags, payload = payload)
        }

        override fun close() {
            if (closed) return
            closed = true
            synchronized(lock) { (lock as Object).notifyAll() }
            runCatching { ackJob?.cancel() }
            runCatching { idleJob?.cancel() }
            runCatching { upstreamSocket?.close() }
            connections.remove(srcPort)
        }
    }

    // ==================== 代理上游连接握手 ====================

    /**
     * 直连目标（CN/局域网流量）：protect 后绕过 TUN 直接建立 TCP，
     * 不经任何代理。SMART 模式国内流量的默认路径。
     */
    private fun connectDirect(targetHost: String, targetPort: Int, timeoutMs: Int): Socket {
        val sock = Socket(JvmProxy.NO_PROXY)
        protect(sock)
        sock.connect(InetSocketAddress(targetHost, targetPort), timeoutMs)
        return sock
    }

    private fun connectUpstream(
        proxy: ProxyInfo, targetHost: String, targetPort: Int, timeoutMs: Int,
    ): Socket {
        val type = proxy.type
        // 加密节点：走本地 sing-box mixed 入站（复用 HTTP CONNECT 隧道）
        if (type.isEncryptedNode) {
            if (!SingBoxManager.ensureProbe(proxy, this)) {
                throw IllegalStateException(SingBoxManager.lastError ?: "sing-box 启动失败")
            }
            val localSock = Socket(JvmProxy.NO_PROXY)
            protect(localSock)
            localSock.connect(InetSocketAddress(SingBoxManager.LOCAL_HOST, SingBoxManager.LOCAL_PORT), timeoutMs)
            httpConnectHandshake(localSock, targetHost, targetPort, null, null)
            return localSock
        }
        val proxyAddr = InetSocketAddress(proxy.host, proxy.port)
        return when (type) {
            com.freeproxy.app.data.model.ProxyType.SOCKS4,
            com.freeproxy.app.data.model.ProxyType.SOCKS5 -> {
                val sock = Socket(JvmProxy.NO_PROXY)
                protect(sock)
                sock.connect(proxyAddr, timeoutMs)
                if (type == com.freeproxy.app.data.model.ProxyType.SOCKS4)
                    socks4Handshake(sock, proxyAddr, targetHost, targetPort, proxy.username)
                else
                    socks5Handshake(sock, targetHost, targetPort, proxy.username, proxy.password)
                sock
            }
            else -> {
                val sock = Socket(JvmProxy.NO_PROXY)
                protect(sock)
                sock.connect(proxyAddr, timeoutMs)
                httpConnectHandshake(sock, targetHost, targetPort, proxy.username, proxy.password)
                sock
            }
        }
    }

    private fun httpConnectHandshake(
        s: Socket, host: String, port: Int, user: String?, pass: String?,
    ) {
        val req = buildString {
            append("CONNECT $host:$port HTTP/1.1\r\n")
            append("Host: $host:$port\r\n")
            append("User-Agent: Relay/1.0\r\n")
            append("Proxy-Connection: Keep-Alive\r\n")
            if (!user.isNullOrBlank() && !pass.isNullOrBlank()) {
                val auth = android.util.Base64.encodeToString(
                    "$user:$pass".toByteArray(StandardCharsets.ISO_8859_1), android.util.Base64.NO_WRAP)
                append("Proxy-Authorization: Basic $auth\r\n")
            }
            append("\r\n")
        }
        val out = s.getOutputStream(); val ins = s.getInputStream()
        out.write(req.toByteArray(StandardCharsets.ISO_8859_1))
        out.flush()
        val sb = StringBuilder()
        val buf = ByteArray(1)
        while (true) {
            val n = ins.read(buf)
            if (n < 0) throw IllegalStateException("HTTP CONNECT: EOF")
            sb.append(String(buf, 0, n, StandardCharsets.ISO_8859_1))
            if (sb.endsWith("\r\n\r\n")) break
        }
        val firstLine = sb.lines().firstOrNull() ?: ""
        val code = firstLine.split(" ").getOrNull(1)?.toIntOrNull()
            ?: throw IllegalStateException("HTTP CONNECT: bad response $firstLine")
        if (code !in 200..299) throw IllegalStateException("HTTP CONNECT: $firstLine")
    }

    private fun socks5Handshake(
        s: Socket, host: String, port: Int, user: String?, pass: String?,
    ) {
        val out = s.getOutputStream(); val ins = s.getInputStream()
        val authNeeded = !user.isNullOrBlank()
        val methods = if (authNeeded) byteArrayOf(0x00, 0x02) else byteArrayOf(0x00)
        out.write(byteArrayOf(0x05, methods.size.toByte()) + methods)
        out.flush()
        val h = ByteArray(2); val n = ins.read(h)
        if (n < 2 || h[0] != 0x05.toByte()) throw IllegalStateException("SOCKS5: bad greeting")
        if (h[1] == 0x02.toByte()) {
            // 不能用 !!：authNeeded 只保证 user 非空，pass 仍可能为 null，
            // 服务端要求认证时直接 NPE 崩溃。这里显式校验并按协议拒绝。
            val u = user?.toByteArray()
                ?: throw IllegalStateException("SOCKS5: 服务端要求认证但未配置用户名")
            val p = pass?.toByteArray() ?: ByteArray(0)
            if (u.size > 255 || p.size > 255) throw IllegalStateException("SOCKS5: user/pass too long")
            out.write(byteArrayOf(0x01, u.size.toByte()) + u + byteArrayOf(p.size.toByte()) + p)
            out.flush()
            val ah = ByteArray(2); ins.read(ah)
            if (ah[0] != 0x01.toByte() || ah[1] != 0x00.toByte())
                throw IllegalStateException("SOCKS5: auth failed")
        } else if (h[1] != 0x00.toByte()) {
            throw IllegalStateException("SOCKS5: unsupported auth method ${h[1]}")
        }
        val addrType: Byte = 0x03
        val hb = host.toByteArray(StandardCharsets.ISO_8859_1)
        val req = ByteArray(10 + hb.size)
        req[0] = 0x05; req[1] = 0x01; req[2] = 0x00; req[3] = addrType
        req[4] = hb.size.toByte()
        System.arraycopy(hb, 0, req, 5, hb.size)
        req[5 + hb.size] = (port shr 8 and 0xFF).toByte()
        req[6 + hb.size] = (port and 0xFF).toByte()
        out.write(req, 0, 7 + hb.size); out.flush()
        val rh = ByteArray(4); if (ins.read(rh) < 4) throw IllegalStateException("SOCKS5: connect EOF")
        if (rh[1] != 0x00.toByte()) throw IllegalStateException("SOCKS5: connect failed code=${rh[1].toInt()}")
        when (rh[3].toInt()) {
            0x01 -> ins.skip(4)
            0x04 -> ins.skip(16)
            0x03 -> {
                val lb = ByteArray(1); ins.read(lb); ins.skip(lb[0].toLong())
            }
        }
        ins.skip(2)
    }

    private fun socks4Handshake(
        s: Socket, proxyAddr: InetSocketAddress, host: String, port: Int, user: String?,
    ) {
        val out = s.getOutputStream(); val ins = s.getInputStream()
        val userBytes = (user ?: "").toByteArray(StandardCharsets.ISO_8859_1)
        val hostBytes = host.toByteArray(StandardCharsets.ISO_8859_1)
        val ip = if (host.matches(Regex("""^\d{1,3}(\.\d{1,3}){3}$"""))) {
            host.split(".").map { it.toInt().toByte() }.toByteArray()
        } else ByteArray(4) { 0 }.apply { this[3] = 1 }
        val req = ByteArray(9 + userBytes.size + 1 + hostBytes.size + 1)
        req[0] = 0x04; req[1] = 0x01
        req[2] = (port shr 8 and 0xFF).toByte(); req[3] = (port and 0xFF).toByte()
        System.arraycopy(ip, 0, req, 4, 4)
        System.arraycopy(userBytes, 0, req, 8, userBytes.size)
        var off = 8 + userBytes.size
        req[off++] = 0
        if (!host.matches(Regex("""^\d{1,3}(\.\d{1,3}){3}$"""))) {
            System.arraycopy(hostBytes, 0, req, off, hostBytes.size)
            off += hostBytes.size
            req[off] = 0
        }
        out.write(req); out.flush()
        val resp = ByteArray(8); ins.readFully(resp)
        if (resp[1] != 0x5A.toByte()) throw IllegalStateException("SOCKS4: rejected status=${resp[1]}")
    }

    private fun intToIp(ip: Int): String =
        "${(ip ushr 24) and 0xFF}.${(ip ushr 16) and 0xFF}.${(ip ushr 8) and 0xFF}.${ip and 0xFF}"

    private fun java.io.InputStream.readFully(b: ByteArray) {
        var off = 0; val len = b.size
        while (off < len) {
            val n = read(b, off, len - off)
            if (n < 0) throw java.io.EOFException()
            off += n
        }
    }

    // ==================== Notification ====================

    /**
     * 兼容启动前台服务。
     * 注意：VPN 服务通过 BIND_VPN_SERVICE 权限豁免 foregroundServiceType 声明要求，
     * 不要传 type 参数，否则 Android 14+ 上若清单未声明对应 type 会抛
     * MissingForegroundServiceTypeException 导致闪退。
     */
    private fun startForegroundCompat(id: Int, notification: Notification) {
        // targetSdk=33：Android 14 设备走兼容路径，不强制 foregroundServiceType 声明，
        // 也无需在 startForeground 时传 type，避免本地 SDK 缺 vpn flag 的 AAPT 校验问题
        startForeground(id, notification)
    }

    private fun buildNotification(
        status: VpnStatus,
        proxy: ProxyInfo?,
        rateIn: Long = 0,
        rateOut: Long = 0,
    ): Notification {
        val title = getString(R.string.vpn_notification_title)
        val speed = if (status == VpnStatus.CONNECTED) {
            "  ↑ ${formatRate(rateOut)}  ↓ ${formatRate(rateIn)}"
        } else ""
        val text = when (status) {
            VpnStatus.CONNECTED ->
                getString(R.string.vpn_notification_connected) +
                    (proxy?.let { "  ${it.display()}(${it.type.value})" } ?: "") + speed
            VpnStatus.CONNECTING -> getString(R.string.vpn_notification_connecting)
            else -> getString(R.string.disconnected)
        }
        val click = PendingIntent.getActivity(
            this, 0, Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
        )
        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle(title)
            .setContentText(text)
            .setOngoing(true)
            .setContentIntent(click)
            .setPriority(NotificationCompat.PRIORITY_LOW)
            .setCategory(NotificationCompat.CATEGORY_SERVICE)
            .build()
    }

    private fun createNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val ch = NotificationChannel(
                CHANNEL_ID,
                getString(R.string.vpn_notification_channel),
                NotificationManager.IMPORTANCE_LOW,
            ).apply { setShowBadge(false) }
            getSystemService(NotificationManager::class.java).createNotificationChannel(ch)
        }
    }

    companion object {
        const val ACTION_START = "com.freeproxy.app.vpn.START"
        const val ACTION_STOP = "com.freeproxy.app.vpn.STOP"
        const val EXTRA_PROXY = "extra_proxy"

        private const val NOTIF_ID = 1001
        private const val CHANNEL_ID = "freeproxy_vpn"

        @Volatile var instance: ProxyVpnService? = null
            private set
    }
}
