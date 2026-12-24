package com.freeproxy.app

import android.content.Context
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/**
 * App 运行日志落盘。
 *
 * 为什么必须有它：内存环形日志（VpnStateManager.recentLogs）随进程一起消失。
 * 用户导出诊断报告的时机常常是「重启 App 之后」——那一刻内存日志是空的，
 * 报告里就只剩「(无)」，什么也定位不了（v3.3.21 真机报告就是这个状态）。
 * 这里把每条日志同步写文件，报告永远有内容，且跨进程不丢。
 */
object AppLog {
    private const val FILE_NAME = "relay-app.log"
    private const val MAX_BYTES = 512 * 1024L
    private const val KEEP_TAIL_LINES = 800
    private val stamp = SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.US)
    private val lock = Any()

    @Volatile private var dir: File? = null

    /** Application.onCreate 里调用一次即可；未初始化时写入静默跳过。 */
    fun init(ctx: Context) {
        synchronized(lock) { dir = ctx.filesDir }
    }

    fun write(level: String, msg: String) {
        val d = synchronized(lock) { dir } ?: return
        synchronized(lock) {
            runCatching {
                val f = File(d, FILE_NAME)
                if (f.exists() && f.length() > MAX_BYTES) {
                    val kept = f.readLines().takeLast(KEEP_TAIL_LINES)
                    f.writeText(kept.joinToString("\n") + "\n")
                }
                f.appendText("${stamp.format(Date())} $level $msg\n")
            }
        }
    }

    fun read(ctx: Context): String = runCatching {
        val f = File(ctx.filesDir, FILE_NAME)
        if (!f.exists()) "" else f.readText().takeLast(256 * 1024)
    }.getOrDefault("")

    fun clear(ctx: Context) {
        runCatching { File(ctx.filesDir, FILE_NAME).delete() }
    }

    fun hasLog(ctx: Context): Boolean =
        runCatching { File(ctx.filesDir, FILE_NAME).exists() }.getOrDefault(false)
}
