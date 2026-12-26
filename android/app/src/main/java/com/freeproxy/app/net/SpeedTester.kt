package com.freeproxy.app.net

import com.freeproxy.app.data.model.ProxyInfo
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import okhttp3.OkHttpClient
import okhttp3.Request
import java.net.InetSocketAddress
import java.net.Socket
import kotlin.math.roundToLong

/**
 * 单个代理测试结果
 */
data class TestResult(
    val ok: Boolean,
    val latencyMs: Long? = null,
    val downloadKbps: Long? = null,
    val responseCode: Int? = null,
    val error: String? = null,
)

/**
 * 速度测试：延迟（TCP 握手）+ 真实 HTTP 请求（验证 + 下载速度）
 */
class SpeedTester(
    private val baseClient: OkHttpClient,
    /** 加密节点测速前的内核保障：返回 false 表示 sing-box 启动失败 */
    private val kernelGuard: suspend (ProxyInfo) -> Boolean = { true },
) {
    /** sing-box 单例单节点，加密节点的「切换内核 + 测速」原子化 */
    private val kernelLock = Mutex()

    /**
     * 仅测 TCP 握手延迟（快速、省流量）
     */
    suspend fun testTcpLatency(p: ProxyInfo, timeoutMs: Int = 5000): Long? =
        withContext(Dispatchers.IO) {
            runCatching {
                val sock = Socket()
                val t0 = System.currentTimeMillis()
                sock.connect(InetSocketAddress(p.host, p.port), timeoutMs)
                val dt = System.currentTimeMillis() - t0
                runCatching { sock.close() }
                dt
            }.getOrNull()
        }

    /**
     * 通过代理发起 HTTP 请求，同时测握手+响应+下载速度
     * 下载速度仅在 response.body 存在且较小时计算（用一个可配置的小文件URL或GET target取前N字节）
     */
    suspend fun testHttp(
        p: ProxyInfo,
        targetUrl: String,
        timeoutMs: Int = 8000,
        downloadMaxBytes: Long = 64 * 1024, // 默认最多读 64KB 推算速度
    ): TestResult {
        // 加密节点经本机 sing-box 出站，必须先以该节点启动内核，否则全测死路
        if (p.type.isEncryptedNode) {
            kernelLock.withLock {
                if (!kernelGuard(p)) {
                    return TestResult(
                        false,
                        error = com.freeproxy.app.vpn.SingBoxManager.reloadBlockedReason()
                            ?: "内核启动失败，无法测速",
                    )
                }
                // 必须走这个节点自己的探测端口。经 2080 测的是当前 VPN 出口，
                // 测出来的数字和被测节点毫无关系——那才是「速度列全是同一个值」的来源。
                val port = com.freeproxy.app.vpn.SingBoxManager.probePortOrNull(p)
                    ?: return TestResult(
                        false,
                        error = com.freeproxy.app.vpn.SingBoxManager.reloadBlockedReason()
                            ?: "未部署进内核（配置残缺），无法测速",
                    )
                return doTestHttp(p, targetUrl, timeoutMs, downloadMaxBytes, port)
            }
        }
        return doTestHttp(p, targetUrl, timeoutMs, downloadMaxBytes, null)
    }

    private suspend fun doTestHttp(
        p: ProxyInfo,
        targetUrl: String,
        timeoutMs: Int,
        downloadMaxBytes: Long,
        probePort: Int?,
    ): TestResult = withContext(Dispatchers.IO) {
        runCatching {
            // 测速同样摘掉 callTimeout：这里的目的就是量「读完 N 字节要多久」，
            // 把整段下载也套进 timeoutMs 会让慢节点直接报超时、测不出真实速率。
            // 单次读超时仍是 timeoutMs（卡死照样断），外层另有硬超时兜底。
            val client = OkHttpFactory
                .clientWithProxy(baseClient, p, timeoutMs, probePort = probePort)
                .newBuilder()
                .callTimeout(0, java.util.concurrent.TimeUnit.MILLISECONDS)
                .build()
            val req = Request.Builder().url(targetUrl)
                .header("User-Agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0 Safari/537.36 Relay/1.0")
                .header("Cache-Control", "no-cache")
                .build()
            val t0 = System.currentTimeMillis()
            client.newCall(req).execute().use { resp ->
                val latency = System.currentTimeMillis() - t0
                if (!resp.isSuccessful) {
                    return@use TestResult(false, latencyMs = latency, responseCode = resp.code,
                        error = "HTTP ${resp.code}")
                }
                val body = resp.body
                var kbps: Long? = null
                if (body != null) {
                    val contentLength = body.contentLength()
                    val t1 = System.currentTimeMillis()
                    // 读到一半断流/读超时：已读字节仍然算数，按已读量算速率，
                    // 而不是把整条测速判失败——慢节点最需要的正是这个数字。
                    var partial = 0L
                    runCatching {
                        body.byteStream().use { input ->
                            val buf = ByteArray(8192)
                            var n = input.read(buf)
                            while (n != -1 && partial < downloadMaxBytes) {
                                partial += n
                                n = input.read(buf)
                            }
                        }
                    }
                    val read = partial
                    val elapsed = (System.currentTimeMillis() - t1).coerceAtLeast(1L)
                    val sizeToUse = if (contentLength in 1..downloadMaxBytes) contentLength else read
                    // (size KB) / (elapsed s)
                    val seconds = elapsed / 1000.0
                    kbps = if (seconds > 0) ((sizeToUse / 1024.0) / seconds).roundToLong() else null
                }
                TestResult(ok = true, latencyMs = latency, downloadKbps = kbps,
                    responseCode = resp.code)
            }
        }.getOrElse { e ->
            TestResult(false, error = e.message ?: e.javaClass.simpleName)
        }
    }
}
