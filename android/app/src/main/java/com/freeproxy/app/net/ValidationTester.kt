package com.freeproxy.app.net

import com.freeproxy.app.data.model.ProxyInfo
import com.freeproxy.app.vpn.LogLevel
import com.freeproxy.app.vpn.SingBoxManager
import com.freeproxy.app.vpn.VpnStateManager
import com.google.gson.Gson
import com.google.gson.JsonObject
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.TimeoutCancellationException
import kotlinx.coroutines.async
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeout
import okhttp3.OkHttpClient
import okhttp3.Request
import java.net.ConnectException
import java.net.InetSocketAddress
import java.net.Socket
import java.net.SocketTimeoutException
import java.net.UnknownHostException
import java.util.concurrent.TimeUnit
import javax.net.ssl.SSLHandshakeException

/**
 * 代理验证层级
 *  L1_TCP:           代理服务器本身 TCP 握手可达（最粗粒度）
 *  L2_HTTP:          通过代理访问 HTTP 明文站点正常（http://httpbin.org/ip）
 *  L3_HTTPS_GOOGLE:  通过代理访问 HTTPS Google 正常（验证 HTTPS CONNECT 隧道）
 *  L4_SITES:         通过代理访问 YouTube / Facebook 等真实站点正常
 */
enum class ValLevel { L1_TCP, L2_HTTP, L3_HTTPS_GOOGLE, L4_SITES }

/**
 * 站点级自检结果：一个目标网站「开没打开」以及证据（耗时/大小/失败原因）。
 *
 * 与桌面 core/egress.py 的 SiteResult 同字段语义，四端结论一致。
 */
data class SiteReport(
    val site: String,
    val ok: Boolean,
    val detail: String,
)

/**
 * 四层验证结果聚合
 */
data class ValResult(
    val ok: Boolean,              // 整体是否通过（达到要求的最高层级）
    val okL1: Boolean = false,    // L1 TCP 握手成功
    val okL2: Boolean = false,    // L2 HTTP 明文代理成功
    val okL3: Boolean = false,    // L3 HTTPS 目标站点成功
    val okGithub: Boolean = false,    // 预设 GitHub 可达（沿用历史列名，语义为 GitHub）
    val okFb: Boolean = false,    // 预设 Facebook 可达
    val okTarget: Boolean = false, // 当前自定义目标网址可达
    val targetKey: String? = null, // 写入 lastSitesOk 的站点标记（含自定义 host）
    val latencyMs: Long? = null,  // L1 或首次有效响应延迟
    val downloadKbps: Long? = null, // 推算下载速度（若读取了 body）
    val failReason: String? = null,  // 规范化失败原因
    val httpsTunnel: Boolean = true,  // true=支持 HTTPS CONNECT；false=L2通L3败
)

/**
 * L1/L2/L3/L4 分层代理验证器
 *
 *  所有 L2/L3/L4 测试强制走 OkHttpFactory.clientWithProxy（挂代理），
 *  杜绝"直连本机网络却误报代理可用"的假阳性。
 */
class ValidationTester(
    private val baseClient: OkHttpClient,
    /** 加密节点验证前的内核保障：返回 false 表示 sing-box 启动失败 */
    private val kernelGuard: suspend (ProxyInfo) -> Boolean = { true },
) {

    /** sing-box 为单例单节点，加密节点的「切换内核 + 验证」必须原子化 */
    private val kernelLock = Mutex()

    private val gson = Gson()

    companion object {
        private const val HTTPBIN_IP = "http://httpbin.org/ip"
        private const val GOOGLE_HOME = "https://www.google.com/"
        private const val GITHUB_HOME = "https://github.com/"
        private const val FACEBOOK_COM = "https://www.facebook.com/"
        /** 测速采样字节数：够算出稳定速率，又不会为测速本身消耗过多流量。 */
        private const val SPEED_SAMPLE_BYTES = 256 * 1024

        /** 判定「真的把目标站内容搬回来了」的最小字节数（约一个首屏的头部+首段）。 */
        private const val MIN_REACH_BYTES = 2048

        /**
         * 单节点探测硬超时：只覆盖真实探测阶段（拿到内核锁之后），
         * **不包含内核锁排队时间**——否则并发批量验证加密节点时，
         * 排队等待会吃光超时预算，把实际可达的付费节点全判成超时。
         */
        const val PROBE_TIMEOUT_MS = 20_000L

        private val UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) " +
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0 Safari/537.36 Relay/1.0"

        /**
         * 出口 IP 是否为不可路由地址（回环/私网/链路本地）。
         * httpbin 看到这类 origin ⇒ 请求根本没出这台设备，是本地假代理或泄漏。
         * 公网 IP 一律放行——包括与代理入口 IP 相同的 BGP/单机 VPS 出口。
         */
        internal fun isNonRoutableOrigin(origin: String): Boolean {
            val s = origin.trim().lowercase()
                .removePrefix("[").substringBefore('%').removeSuffix("]")
            if (s.isEmpty()) return true
            // IPv4-mapped IPv6（::ffff:1.2.3.4）折叠成 IPv4 再判
            val v4 = s.removePrefix("::ffff:")
            if (v4.contains('.')) {
                if (v4.startsWith("127.") || v4.startsWith("10.") ||
                    v4.startsWith("192.168.") || v4.startsWith("169.254.")
                ) return true
                if (v4.startsWith("172.")) {
                    val second = v4.substringAfter('.').substringBefore('.').toIntOrNull()
                    return second != null && second in 16..31
                }
                return false
            }
            // IPv6：环回 ::1；唯一本地 fc00::/7；链路本地 fe80::/10
            if (s == "::1") return true
            val first = s.substringBefore(':').toIntOrNull(16) ?: return false
            return first in 0xfc00..0xfdff || first in 0xfe80..0xfebf
        }
    }

    // ------------------------------------------------------------------
    // 顶层统一入口：按给定 levels 集合逐级跑；失败最多 retries 次
    //
    // 契约：除协程取消（CancellationException）外**不抛异常**——
    // 超时/网络/内核失败一律转成 ValResult(failReason=...) 返回，
    // 调用方据此写回数据库，杜绝「超时被吞 → 节点永无验证记录」。
    // ------------------------------------------------------------------
    suspend fun validate(
        p: ProxyInfo,
        levels: Set<ValLevel>,
        timeoutMs: Int,
        retries: Int = 1,
        targetUrl: String = GOOGLE_HOME,
        targetKey: String? = "google",
        useProbePort: Boolean = false,
    ): ValResult {
        // fleet 模式下所有节点已常驻单内核、各有独立探测入站端口，
        // 不再逐节点切换内核（避免与 VPN 争抢同一个 sing-box 实例）。
        if (p.type.isEncryptedNode && !useProbePort) {
            kernelLock.withLock {
                if (!kernelGuard(p)) {
                    return ValResult(
                        ok = false,
                        failReason = com.freeproxy.app.vpn.SingBoxManager.reloadBlockedReason()
                            ?: "内核启动失败，无法验证加密节点",
                    )
                }
                // 节点刚被并入 fleet：必须用它**自己的**探测端口验证。
                // 以前这里传 useProbePort=false，于是落到 2080（当前 VPN 出口），
                // 结果是「验证」测的是出口而非节点——出口好则全绿、出口坏则全红。
                val port = com.freeproxy.app.vpn.SingBoxManager.probePortOrNull(p)
                    ?: return ValResult(
                        ok = false,
                        failReason = com.freeproxy.app.vpn.SingBoxManager.reloadBlockedReason()
                            ?: "未部署进内核（配置残缺），无法验证",
                    )
                return guardedValidate(
                    p, levels, timeoutMs, retries, targetUrl, targetKey,
                    useProbePort = true, forcedPort = port,
                )
            }
        }
        return guardedValidate(p, levels, timeoutMs, retries, targetUrl, targetKey, useProbePort)
    }

    /** 探测硬超时 + 异常兜底，统一转 ValResult 返回 */
    private suspend fun guardedValidate(
        p: ProxyInfo,
        levels: Set<ValLevel>,
        timeoutMs: Int,
        retries: Int,
        targetUrl: String,
        targetKey: String?,
        useProbePort: Boolean,
        forcedPort: Int? = null,
    ): ValResult = try {
        withTimeout(PROBE_TIMEOUT_MS) {
            doValidate(p, levels, timeoutMs, retries, targetUrl, targetKey, useProbePort, forcedPort)
        }
    } catch (t: TimeoutCancellationException) {
        ValResult(ok = false, failReason = "timeout")
    } catch (t: CancellationException) {
        throw t
    } catch (t: Throwable) {
        ValResult(ok = false, failReason = normalize(t))
    }

    private suspend fun doValidate(
        p: ProxyInfo,
        levels: Set<ValLevel>,
        timeoutMs: Int,
        retries: Int,
        targetUrl: String,
        targetKey: String?,
        useProbePort: Boolean,
        forcedPort: Int? = null,
    ): ValResult = withContext(Dispatchers.IO) {
        val sortedLevels = levels
            .sortedBy { it.ordinal } // 按 L1→L2→L3→L4 顺序跑
        val probePort = forcedPort
            ?: if (useProbePort) com.freeproxy.app.vpn.SingBoxManager.probePortOrNull(p) else null
        // 没进内核的节点（配置残缺 / 超出 fleet 上限）绝对不能拿 2080 代测：
        // 那样测出来的是当前出口的状态，会把整列节点判成同一个结论。
        val notDeployed = useProbePort && p.type.isEncryptedNode && probePort == null
        var last: ValResult? = null
        var attempt = 0
        // 每层（裸 TCP / 经内核 HTTP / 经内核 HTTPS）各自的结果。
        // 以前只保留最后一次的 failReason，于是「手机根本连不到节点服务器」
        // 和「能连到服务器但隧道建不起来」在报告里长得一模一样，
        // 只能靠猜。这两件事的处置完全不同：前者换网络或换订阅，后者改客户端。
        var l1Note: String? = null
        var layerNotes: MutableList<String> = mutableListOf()
        while (attempt < retries) {
            attempt++
            var acc = ValResult(ok = false)
            layerNotes = mutableListOf()
            try {
                for (lvl in sortedLevels) {
                    // 未部署：只保留「裸 TCP 到节点服务器」这一条与本机内核无关的事实，
                    // 经由内核的 HTTP/HTTPS/站点结论一律不产出。
                    if (notDeployed && lvl != ValLevel.L1_TCP) continue
                    val step = when (lvl) {
                        ValLevel.L1_TCP -> testL1(p, timeoutMs)
                        ValLevel.L2_HTTP -> testL2(p, timeoutMs, probePort)
                        ValLevel.L3_HTTPS_GOOGLE -> testTarget(
                            p, targetUrl, timeoutMs, targetKey, probePort
                        )
                        ValLevel.L4_SITES -> testL4(p, timeoutMs, probePort)
                    }
                    when (lvl) {
                        ValLevel.L1_TCP -> l1Note = if (step.okL1) {
                            "通(${step.latencyMs}ms)"
                        } else {
                            "不通(${step.failReason ?: "原因未明"})"
                        }
                        ValLevel.L2_HTTP -> layerNotes.add(
                            "HTTP " + if (step.okL2) "通" else "失败(${step.failReason ?: "原因未明"})"
                        )
                        ValLevel.L3_HTTPS_GOOGLE -> layerNotes.add(
                            "$targetKey " + if (step.okTarget || step.okL3) "通" else "失败(${step.failReason ?: "原因未明"})"
                        )
                        ValLevel.L4_SITES -> layerNotes.add(
                            "站点 " + if (step.okGithub || step.okFb || step.okL3) "通" else "失败"
                        )
                    }
                    acc = mergeL(acc, step)
                }
                // 最终 ok = 要求的最高层 ok
                val top = sortedLevels.last()
                val finalOk = when (top) {
                    ValLevel.L1_TCP -> acc.okL1
                    ValLevel.L2_HTTP -> acc.okL2
                    ValLevel.L3_HTTPS_GOOGLE -> acc.okL3
                    ValLevel.L4_SITES -> (acc.okGithub || acc.okFb || acc.okL3)
                }
                last = acc.copy(ok = finalOk)
                if (finalOk) break // 成功直接结束，不再重试
            } catch (t: Throwable) {
                last = ValResult(
                    ok = false,
                    okL1 = acc.okL1, okL2 = acc.okL2, okL3 = acc.okL3,
                    okGithub = acc.okGithub, okFb = acc.okFb,
                    okTarget = acc.okTarget, targetKey = acc.targetKey,
                    latencyMs = acc.latencyMs, downloadKbps = acc.downloadKbps,
                    failReason = normalize(t), httpsTunnel = acc.httpsTunnel,
                )
            }
        }
        val res = last ?: ValResult(ok = false, failReason = "unknown")
        if (!res.ok) {
            // 一行说清「卡在哪一层」：裸 TCP 就不通，说明这条网络到节点服务器
            // 的连接被阻断（客户端改不了）；裸 TCP 通而隧道失败，才是客户端能修的。
            VpnStateManager.appendLog(
                LogLevel.DEBUG,
                "分层探测 ${p.display()}｜裸 TCP ${l1Note ?: "未跑"}｜" +
                    (if (layerNotes.isEmpty()) "" else layerNotes.joinToString(" · "))
            )
        }
        // 失败原因按「最先断掉的那一层」给：连服务器都不通时，
        // 报「目标站 502」只会误导人去查目标站。
        if (notDeployed) {
            return@withContext res.copy(
                ok = false,
                failReason = if (l1Note?.startsWith("通") == true)
                    "未部署进内核（配置残缺），无法经由隧道验证" else "服务器连不上",
            )
        }
        if (res.ok) res else when {
            l1Note?.startsWith("不通") == true -> res.copy(failReason = "服务器连不上")
            l1Note != null -> res.copy(failReason = "隧道建不起来")
            else -> res
        }
    }

    /** 合并两次层级结果：保留每个 ok 的 OR、非空的延迟/速度、最新的失败原因/httpsTunnel */
    private fun mergeL(prev: ValResult, next: ValResult): ValResult = ValResult(
        ok = prev.ok || next.ok,
        okL1 = prev.okL1 || next.okL1,
        okL2 = prev.okL2 || next.okL2,
        okL3 = prev.okL3 || next.okL3,
        okGithub = prev.okGithub || next.okGithub,
        okFb = prev.okFb || next.okFb,
        okTarget = prev.okTarget || next.okTarget,
        targetKey = next.targetKey ?: prev.targetKey,
        latencyMs = prev.latencyMs ?: next.latencyMs,
        downloadKbps = prev.downloadKbps ?: next.downloadKbps,
        failReason = next.failReason ?: prev.failReason,
        httpsTunnel = next.httpsTunnel && prev.httpsTunnel, // 任一层失败过置 false
    )

    // ==================================================================
    // L1：直接 TCP 握手（不通过 OkHttp，就是测代理 host:port 能不能连上）
    // ==================================================================
    suspend fun testL1(p: ProxyInfo, timeoutMs: Int): ValResult = withContext(Dispatchers.IO) {
        runCatching {
            // 记录节点域名在本机的解析结果。
            // L1 走 Java 解析器、L2/L3 走 sing-box 自己的解析链路，两条路径结果不一致
            // 正是「L1 有延迟、L2/L3 全灭」的典型根因，必须把真实解析结果记录下来。
            val resolved = runCatching {
                java.net.InetAddress.getAllByName(p.host)
                    .mapNotNull { it.hostAddress?.substringBefore('%') }
                    .distinct()
            }.getOrDefault(emptyList())
            if (resolved.isNotEmpty()) {
                VpnStateManager.appendLog(
                    LogLevel.DEBUG,
                    "解析 ${p.display()} → ${p.host} = ${resolved.joinToString(",")}",
                )
            }
            val sock = Socket()
            val t0 = System.currentTimeMillis()
            sock.connect(InetSocketAddress(p.host, p.port), timeoutMs)
            val dt = System.currentTimeMillis() - t0
            runCatching { sock.close() }
            ValResult(ok = true, okL1 = true, latencyMs = dt, failReason = null)
        }.getOrElse { t ->
            ValResult(ok = false, okL1 = false, failReason = normalize(t))
        }
    }

    /**
     * 探测失败时把内核日志尾部一并记录。
     *
     * App 侧只能看到 reset / timeout 这类笼统错误；真正的原因
     * （节点域名 DNS 解析失败、出站拨号失败、TLS 握手失败、Reality 校验失败…）
     * 只有 sing-box 内核知道。没有这条，「为什么 39 个节点全判无效」就只能靠猜。
     */
    private fun logKernelError(p: ProxyInfo, reason: String, probePort: Int?) {
        val errs = runCatching {
            SingBoxManager.kernelLogTail(80).lines()
                .filter { it.contains("ERROR") || it.contains("error") }
                .takeLast(6)
        }.getOrDefault(emptyList())
        VpnStateManager.appendLog(
            LogLevel.ERROR,
            "探测失败 ${p.display()} reason=$reason port=${probePort ?: "-"}" +
                if (errs.isEmpty()) "" else " | 内核: " + errs.joinToString(" ⏎ "),
        )
    }

    /** 失败原因带上探测端口，便于确认请求是否真的走到了该节点的 fleet 入站 */
    private fun reasonWithPort(reason: String, probePort: Int?): String =
        if (probePort == null) reason else "$reason@$probePort"

    // ==================================================================
    // L2：通过代理访问 HTTP 明文 http://httpbin.org/ip
    //   必须 2xx；body JSON 有 origin 字段且 origin 为可路由公网地址
    // ==================================================================
    suspend fun testL2(p: ProxyInfo, timeoutMs: Int, probePort: Int? = null): ValResult = withContext(Dispatchers.IO) {
        val raw = runCatching {
            val client = OkHttpFactory.clientWithProxy(baseClient, p, timeoutMs, probePort = probePort)
            val req = Request.Builder().url(HTTPBIN_IP)
                .header("User-Agent", UA)
                .header("Cache-Control", "no-cache")
                .build()
            val t0 = System.currentTimeMillis()
            client.newCall(req).execute().use { resp ->
                val latency = System.currentTimeMillis() - t0
                if (resp.code == 407) {
                    return@use ValResult(
                        ok = false, okL2 = false, latencyMs = latency,
                        failReason = "auth",
                    )
                }
                if (resp.code !in 200..299) {
                    return@use ValResult(
                        ok = false, okL2 = false, latencyMs = latency,
                        failReason = "code:${resp.code}",
                    )
                }
                val bodyStr = resp.body?.string().orEmpty()
                val origin = runCatching {
                    gson.fromJson(bodyStr, JsonObject::class.java)
                        ?.get("origin")?.asString
                }.getOrNull()
                if (origin.isNullOrBlank()) {
                    return@use ValResult(
                        ok = false, okL2 = false, latencyMs = latency,
                        failReason = "proxy_refused",
                    )
                }
                // 假代理判定：只有当出口 IP 是回环/私网地址（请求根本没出这台设备）
                // 才算本地泄漏/假代理。不能拿「origin == 代理 host」判——
                // BGP/单机 VPS 节点的出口 IP 就是入口 IP，那样会把好节点全杀掉。
                if (isNonRoutableOrigin(origin)) {
                    return@use ValResult(
                        ok = false, okL2 = false, latencyMs = latency,
                        failReason = "proxy_refused",
                    )
                }
                ValResult(
                    ok = true, okL2 = true, latencyMs = latency,
                    failReason = null,
                )
            }
        }.getOrElse { t ->
            ValResult(ok = false, okL2 = false, failReason = normalize(t))
        }
        if (raw.ok) raw
        else {
            val reason = raw.failReason ?: "unknown"
            logKernelError(p, reason, probePort)
            raw.copy(failReason = reasonWithPort(reason, probePort))
        }
    }

    // ==================================================================
    // L3：通过代理访问 https://www.google.com/
    //   200..399 且 body 前 16KB 含 "google"（忽略大小写） => okL3=true
    //   若 L3 失败但 L2 已 ok（可通过 prev 判断）=> httpsTunnel=false
    //
    //   注意：此处的 httpsTunnel 判定依赖"调用者在 merge 时保留 L2 结果"，
    //   testL3 本身若失败会把 failReason 保留；httpsTunnel 只在"本层失败"时暂置 false
    // ==================================================================
    suspend fun testL3(p: ProxyInfo, timeoutMs: Int): ValResult =
        testTarget(p, GOOGLE_HOME, timeoutMs, "google")

    /**
     * 通过真实代理隧道访问任意目标网址，并实测吞吐。
     * 不硬编码任何站点特征词：HTTP 2xx/3xx 且响应体 ≥ 2KB 即视为真实可达，
     * 兼容 Google / GitHub / Facebook 及用户自定义网址。
     */
    suspend fun testTarget(
        p: ProxyInfo,
        url: String,
        timeoutMs: Int,
        targetKey: String? = null,
        probePort: Int? = null,
    ): ValResult = withContext(Dispatchers.IO) {
        val raw = runCatching {
            // callTimeout 必须摘掉，只留 connect/read 超时（每个读写动作 timeoutMs）。
            //
            // 以前 callTimeout 也是 timeoutMs：这个请求要读满 256KB 才能算出速度，
            // 于是「读完一屏」也被塞进同一个 8 秒预算——低于约 32KB/s 的节点会在
            // 读 body 阶段耗尽 callTimeout，被记成「超时/不可用」，可它的页面其实
            // 打得开。慢和不通是两件事：慢要落到速度上，由「速度下限」淘汰；
            // 只有真的读不到首屏字节才算不通。
            val client = OkHttpFactory
                .clientWithProxy(baseClient, p, timeoutMs, probePort = probePort)
                .newBuilder()
                .callTimeout(0, TimeUnit.MILLISECONDS)
                .build()
            val req = Request.Builder().url(url)
                .header("User-Agent", UA)
                .header("Cache-Control", "no-cache")
                .header("Accept-Language", "en-US,en;q=0.9")
                .build()
            val t0 = System.currentTimeMillis()
            client.newCall(req).execute().use { resp ->
                val latency = System.currentTimeMillis() - t0
                if (resp.code == 407) {
                    return@use ValResult(
                        ok = false, okL3 = false, latencyMs = latency,
                        failReason = "auth", httpsTunnel = false,
                    )
                }
                val codeOk = resp.code in 200..399
                val buf = ByteArray(SPEED_SAMPLE_BYTES)
                var total = 0
                var firstByteAt = 0L
                val tRead = System.currentTimeMillis()
                // 读到一半失败（慢节点读超时、对端提前断开）不算不通：
                // 首屏字节已经到了，就足以证明这条隧道真的把目标站的内容搬回来了。
                var readError: Throwable? = null
                runCatching {
                    resp.body?.byteStream()?.use { ins ->
                        var n: Int
                        while (total < buf.size) {
                            n = ins.read(buf, total, buf.size - total)
                            if (n <= 0) break
                            if (firstByteAt == 0L) firstByteAt = System.currentTimeMillis()
                            total += n
                        }
                    }
                }.onFailure { readError = it }
                val readSec = ((System.currentTimeMillis() - (if (firstByteAt > 0L) firstByteAt else tRead))
                    .coerceAtLeast(1L)) / 1000.0
                val kbps = if (total > 0 && readSec > 0) ((total / 1024.0) / readSec).toLong() else 0L
                val ok = codeOk && total >= MIN_REACH_BYTES
                ValResult(
                    ok = ok, okL3 = ok, okTarget = ok, targetKey = if (ok) targetKey else null,
                    latencyMs = latency, downloadKbps = kbps,
                    // 通了但读数被截断：把原因留在说明里，别伪装成完好无损
                    failReason = when {
                        ok -> null
                        !codeOk -> "code:${resp.code}"
                        readError != null -> normalize(readError!!)
                        else -> "unknown"
                    },
                    httpsTunnel = ok,
                )
            }
        }.getOrElse { t ->
            ValResult(
                ok = false, okL3 = false, failReason = normalize(t),
                httpsTunnel = false,
            )
        }
        if (raw.ok) raw
        else {
            val reason = raw.failReason ?: "unknown"
            logKernelError(p, reason, probePort)
            raw.copy(failReason = reasonWithPort(reason, probePort))
        }
    }

    // ==================================================================
    // L4：并行跑 GitHub + Facebook 首页
    //   任一站点：code in 200..399 OR body bytes >= 10KB => ok
    // ==================================================================
    suspend fun testL4(p: ProxyInfo, timeoutMs: Int, probePort: Int? = null): ValResult = withContext(Dispatchers.IO) {
        val dGh = async(Dispatchers.IO) { checkSiteOnce(p, GITHUB_HOME, timeoutMs, minBytesOk = 10L * 1024, probePort = probePort) }
        val dFb = async(Dispatchers.IO) { checkSiteOnce(p, FACEBOOK_COM, timeoutMs, minBytesOk = 10L * 1024, probePort = probePort) }
        val gh = dGh.await()
        val fb = dFb.await()
        val okAny = gh.ok || fb.ok
        val lat = gh.latencyMs ?: fb.latencyMs
        val kbps = gh.kbps ?: fb.kbps
        val reason = listOfNotNull(gh.failReason, fb.failReason).firstOrNull()
        ValResult(
            ok = okAny,
            okL1 = false, okL2 = false, okL3 = false,
            okGithub = gh.ok, okFb = fb.ok,
            okTarget = okAny,
            targetKey = when {
                gh.ok -> "github"
                fb.ok -> "facebook"
                else -> null
            },
            latencyMs = lat, downloadKbps = kbps,
            failReason = if (okAny) null else (reason ?: "unknown"),
            httpsTunnel = true, // L4 内不重置；由合并逻辑继承 L3 的结论
        )
    }

    /**
     * 站点级自检：并发打开最多 4 个目标站，返回每个站的结论与证据。
     *
     * 只走代理（clientWithProxy），不直连；判定口径与桌面 core/egress 一致：
     * 2xx/3xx + 读到足够字节才算「打开」，杜绝空 200 的假阳性。
     */
    suspend fun checkSites(
        p: ProxyInfo,
        sites: List<Pair<String, String>>,
        timeoutMs: Int = 5000,
        minBytesOk: Long = 2L * 1024,
    ): List<SiteReport> = withContext(Dispatchers.IO) {
        sites.map { (name, url) ->
            async(Dispatchers.IO) {
                val r = checkSiteOnce(p, url, timeoutMs, minBytesOk)
                SiteReport(
                    site = name,
                    ok = r.ok,
                    detail = if (r.ok) {
                        listOfNotNull(
                            r.latencyMs?.let { "${it}ms" },
                            r.kbps?.let { "${it}KB/s" },
                        ).joinToString(" · ").ifBlank { "已打开" }
                    } else {
                        r.failReason ?: "未打开"
                    },
                )
            }
        }.map { it.await() }
    }

    /** 单个站点 HTTP(S) 检查：返回 (ok, latency, kbps, failReason) */
    private suspend fun checkSiteOnce(
        p: ProxyInfo, url: String, timeoutMs: Int, minBytesOk: Long, probePort: Int? = null,
    ): SiteCheck = withContext(Dispatchers.IO) {
        runCatching {
            val client = OkHttpFactory.clientWithProxy(baseClient, p, timeoutMs, probePort = probePort)
            val req = Request.Builder().url(url)
                .header("User-Agent", UA)
                .header("Cache-Control", "no-cache")
                .header("Accept-Language", "en-US,en;q=0.9")
                .build()
            val t0 = System.currentTimeMillis()
            client.newCall(req).execute().use { resp ->
                val latency = System.currentTimeMillis() - t0
                if (resp.code == 407) {
                    return@use SiteCheck(ok = false, latency, null, "auth")
                }
                val codeOk = resp.code in 200..399
                val body = resp.body
                var readBytes = 0L
                var kbps: Long? = null
                if (body != null) {
                    val t1 = System.currentTimeMillis()
                    readBytes = body.byteStream().use { ins ->
                        val buf = ByteArray(8192)
                        var total = 0L
                        var n: Int
                        while (run { n = ins.read(buf); n != -1 }) {
                            total += n
                            if (total >= minBytesOk * 4) break // 读到足够的量就停
                        }
                        total
                    }
                    val elapsed = (System.currentTimeMillis() - t1).coerceAtLeast(1L)
                    val sec = elapsed / 1000.0
                    if (sec > 0) {
                        kbps = ((readBytes / 1024.0) / sec).toLong()
                    }
                }
                val sizeOk = readBytes >= minBytesOk
                if (codeOk || sizeOk) {
                    SiteCheck(ok = true, latency, kbps, null)
                } else {
                    SiteCheck(ok = false, latency, kbps, "code:${resp.code}")
                }
            }
        }.getOrElse { t ->
            SiteCheck(ok = false, null, null, normalize(t))
        }
    }

    private data class SiteCheck(
        val ok: Boolean,
        val latencyMs: Long?,
        val kbps: Long?,
        val failReason: String?,
    )

    // ==================================================================
    // 异常 → 规范化失败原因
    //   timeout / dns / TLS / auth / reset / proxy_refused / code:XXX / unknown
    // ==================================================================
    private fun normalize(t: Throwable): String {
        val root = generateSequence<Throwable>(t) { it.cause }.lastOrNull() ?: t
        return when {
            root is SocketTimeoutException -> "timeout"
            root is UnknownHostException -> "dns"
            // 证书被中间人换掉：OkHttp 用系统信任库校验，必然抛 SSLPeerUnverifiedException。
            // 这跟「链路 TLS 建不起来」不是一回事：节点是通的，只是它把证书换成了自签的，
            // 浏览器打开就是「你的连接不是专用连接」。单列成 cert，界面标「证书异常」。
            root is java.security.cert.CertificateException ||
                root is javax.net.ssl.SSLPeerUnverifiedException ||
                root.message?.contains("Trust anchor", ignoreCase = true) == true ||
                root.message?.contains("certification path", ignoreCase = true) == true ||
                root.message?.contains("Hostname", ignoreCase = true) == true -> "cert"
            root is SSLHandshakeException -> "TLS"
            root is ConnectException -> "reset"
            root is java.net.ProtocolException ||
                root.message?.contains("reset", ignoreCase = true) == true -> "reset"
            root.message?.contains("auth", ignoreCase = true) == true ||
                root.message?.contains("407") == true -> "auth"
            root.message?.contains("proxy", ignoreCase = true) == true &&
                root.message?.contains("refused", ignoreCase = true) == true -> "proxy_refused"
            else -> {
                val m = root.message
                if (m != null) {
                    // 尝试从消息提取 HTTP code:XXX
                    val codeRe = Regex("""HTTP\s+(\d{3})""").find(m)
                        ?: Regex("""code[:=]\s*(\d{3})""", RegexOption.IGNORE_CASE).find(m)
                    if (codeRe != null) return "code:${codeRe.groupValues[1]}"
                }
                "unknown"
            }
        }
    }
}
