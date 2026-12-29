package com.freeproxy.app

import android.app.Application
import com.freeproxy.app.data.ProxyRepository
import com.freeproxy.app.data.UserPreferences
import com.freeproxy.app.discover.ProxyDiscoverer
import com.freeproxy.app.io.TailFile
import com.freeproxy.app.net.OkHttpFactory
import com.freeproxy.app.net.SpeedTester
import com.freeproxy.app.net.ValidationTester
import kotlinx.coroutines.CoroutineExceptionHandler
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

class FreeProxyApp : Application() {
    // 协程异常统一落盘：没有它，后台任务崩溃既无提示也无记录，
    // 用户只会看到「闪退」而无法定位原因。
    private val crashHandler = CoroutineExceptionHandler { _, t ->
        CrashLog.write(this, "协程未捕获异常", t)
    }
    val appScope = CoroutineScope(SupervisorJob() + Dispatchers.Default + crashHandler)
    val okhttp by lazy { OkHttpFactory.create(this) }
    val repository by lazy { ProxyRepository(this) }
    val userPrefs by lazy { UserPreferences(this) }
    val discoverer by lazy { ProxyDiscoverer(this, okhttp, repository) }
    val speedTester by lazy {
        SpeedTester(okhttp) { p -> ensureKernel(p) }
    }
    val validationTester by lazy {
        ValidationTester(okhttp) { p -> ensureKernel(p) }
    }

    /**
     * 加密节点内核保障：轻量投影（UI 列表流，无 configJson）拿去启动 sing-box
     * 会丢 Reality/UUID/传输层参数导致连接失败，统一在入口补全完整实体再启动。
     * 15 秒超时兜底：sing-box 内部偶发卡死时不让扫描整体冻结。
     */
    private suspend fun ensureKernel(p: com.freeproxy.app.data.model.ProxyInfo): Boolean {
        val full = if (p.configJson == null) {
            runCatching { repository.getById(p.id) }.getOrNull() ?: p
        } else p
        return kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
            kotlinx.coroutines.withTimeoutOrNull(15_000) {
                com.freeproxy.app.vpn.SingBoxManager.ensureProbe(full, this@FreeProxyApp)
            } ?: false
        }
    }

    /**
     * 批量探测前一次性把整批节点常驻单内核，VPN 主入站继续指向当前连接节点。
     * 探测走各自 21001+ 端口，全程零切换、不打断用户正在使用的 VPN。
     */
    suspend fun readyFleet(nodes: List<com.freeproxy.app.data.model.ProxyInfo>): Boolean {
        val full = nodes.map { p ->
            if (p.configJson == null) runCatching { repository.getById(p.id) }.getOrNull() ?: p else p
        }
        val vpnNode = com.freeproxy.app.vpn.VpnStateManager.state.value.activeProxy
        return kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
            kotlinx.coroutines.withTimeoutOrNull(25_000) {
                com.freeproxy.app.vpn.SingBoxManager.ensureFleet(full, vpnNode, this@FreeProxyApp)
            } ?: false
        }
    }

    override fun onCreate() {
        super.onCreate()
        instance = this
        installCrashGuard()
        // 运行日志落盘通道：内存环形日志随进程消失，进程重启后诊断报告会变成空报告
        AppLog.init(this)
        // 进程启动即初始化内核并写环境快照。
        // 这样「设置 → 日志与诊断 → 诊断报告」里永远有内容：
        // 环境快照、内核 setup 结果、以及后续所有操作日志。
        appScope.launch {
            com.freeproxy.app.vpn.SingBoxManager.bootstrap(this@FreeProxyApp)
        }
        // 首次启动把内置公开源种子化到数据库（自定义源功能的基础）
        appScope.launch {
            runCatching { repository.seedBuiltinSourcesIfEmpty() }
        }
    }

    /**
     * 安装崩溃守卫：把未捕获异常写入本地文件后再交给系统默认处理。
     *
     * 只记录、不吞掉，崩溃仍然照常发生（不掩盖问题），
     * 但用户可以在「设置 · 崩溃日志」里看到真实的堆栈，便于反馈与修复。
     */
    private fun installCrashGuard() {
        val previous = Thread.getDefaultUncaughtExceptionHandler()
        Thread.setDefaultUncaughtExceptionHandler { thread, throwable ->
            runCatching { CrashLog.write(this, "未捕获异常(${thread.name})", throwable) }
            // 交给系统默认处理，保留原有崩溃行为
            previous?.uncaughtException(thread, throwable)
        }
    }

    companion object {
        lateinit var instance: FreeProxyApp
            private set
    }
}

/**
 * 崩溃日志：把异常堆栈落盘，供用户反馈时附带。
 *
 * 只保留有限体积，避免无限增长；不收集任何隐私信息。
 */
object CrashLog {
    private const val FILE_NAME = "relay-crash.log"
    private const val MAX_BYTES = 256 * 1024L

    private val stamp = SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.US)

    @Synchronized
    fun write(ctx: android.content.Context, label: String, t: Throwable) {
        runCatching {
            val file = File(ctx.filesDir, FILE_NAME)
            if (file.exists() && file.length() > MAX_BYTES) {
                // 超限时只保留尾部。裁剪也必须流式：这一刻进程往往正处在 OOM 里，
                // 旧写法 readLines() 会把整份文件读进内存，等于在火里再浇一桶油。
                TailFile.trimTo(file, (MAX_BYTES / 2).toInt())
            }
            // 同一个崩溃在一次运行里会重复触发很多次（每帧一次 OOM 就是一条），
            // 旧日志里因此出现整段整段一样的记录，用户复制反馈时九成内容是重复。
            // 同一签名已在尾部出现就跳过，只保留第一次的完整堆栈。
            // 只按「异常类型 + 栈顶帧」判重：OOM 的 message 里带着每次不同的剩余字节数，
            // 连 message 一起比就永远比不中，日志照样一屏一屏地刷。
            val type = t.javaClass.name
            val head = t.stackTrace.firstOrNull()?.toString() ?: ""
            val tailNow = TailFile.readTail(file, 4096)
            if (head.isNotEmpty() && tailNow.contains(type) && tailNow.contains(head)) {
                return@runCatching
            }
            // 堆已经贴底时不许再拼大字符串：OOM 发生时最主要的失败原因就是
            // 「处理 OOM 的代码自己再分配内存」。这时只留一行摘要，够定位机型与类型。
            val tight = runCatching {
                val rt = Runtime.getRuntime()
                (rt.maxMemory() - (rt.totalMemory() - rt.freeMemory())) < 8L * 1024 * 1024
            }.getOrDefault(true)
            if (tight) {
                file.appendText("\n===== " + stamp.format(Date()) + " | " + label +
                    " =====\n" + t.javaClass.name + " (堆内存紧张，省略堆栈)\n")
                return@runCatching
            }
            val sb = StringBuilder()
            sb.append("\n===== ").append(stamp.format(Date())).append(" | ").append(label)
                .append(" =====\n")
            sb.append(t.javaClass.name).append(": ").append(t.message ?: "(no message)")
                .append("\n")
            for (el in t.stackTrace.take(60)) sb.append("    at ").append(el).append("\n")
            var cause = t.cause
            var depth = 0
            while (cause != null && depth < 5) {
                sb.append("Caused by: ").append(cause.javaClass.name).append(": ")
                    .append(cause.message ?: "(no message)").append("\n")
                for (el in cause.stackTrace.take(30)) sb.append("    at ").append(el).append("\n")
                cause = cause.cause
                depth++
            }
            file.appendText(sb.toString())
        }
    }

    /** 读取日志内容（供设置页展示）；没有记录时返回空串。 */
    fun read(ctx: android.content.Context): String = runCatching {
        val file = File(ctx.filesDir, FILE_NAME)
        if (!file.exists()) "" else TailFile.readTail(file, 64 * 1024)
    }.getOrDefault("")

    /** 清空日志。 */
    fun clear(ctx: android.content.Context) {
        runCatching { File(ctx.filesDir, FILE_NAME).delete() }
    }

    fun hasLog(ctx: android.content.Context): Boolean =
        runCatching { File(ctx.filesDir, FILE_NAME).exists() }.getOrDefault(false)
}
