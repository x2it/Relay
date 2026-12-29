package com.freeproxy.app.ui.screens

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.widget.Toast
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.freeproxy.app.AppLog
import com.freeproxy.app.BuildConfig
import com.freeproxy.app.CrashLog
import com.freeproxy.app.ui.theme.OnSurface
import com.freeproxy.app.ui.theme.OnSurfaceDim
import com.freeproxy.app.ui.theme.Seed
import com.freeproxy.app.vpn.SingBoxManager
import com.freeproxy.app.vpn.VpnStateManager

/** 日志来源：三份真实数据各一页；不再另设「合并报告」页把这三份再拼一遍 */
private enum class LogTab(val title: String) {
    CRASH("崩溃"),
    KERNEL("内核"),
    APP("运行"),
}

/**
 * 日志查看对话框。
 *
 * 为什么按行放进 LazyColumn，而不是一节 Text：这里的内容是几万到几十万字符的堆栈。
 * 旧实现在 `verticalScroll` 里用一个 Text 渲染整份文本，Compose 要把整段做一次文字布局，
 * 长英文路径与中文都会展开成大量字形与行框 —— 打开这个对话框本身就足以把 256MB 的堆吃干净，
 * 表现就是「点一下日志、或者下拉一下就闪退」，堆栈里只剩一帧 doFrame，看不出是谁。
 * 现在每行一个 Text，只排版屏幕上那几十行。
 */
@Composable
fun CrashLogDialog(onDismiss: () -> Unit) {
    val ctx = LocalContext.current
    var tab by remember { mutableStateOf(LogTab.CRASH) }
    var version by remember { mutableStateOf(0) }

    // 每页只展示尾部若干行：完整内容仍在文件里，需要带走时点「复制全部」
    val shownLines = 320

    val raw: String = remember(version, tab) {
        when (tab) {
            LogTab.CRASH -> CrashLog.read(ctx)
            LogTab.KERNEL -> SingBoxManager.kernelLogTail(400)
            LogTab.APP -> AppLog.read(ctx)
        }
    }
    val lines: List<String> = remember(raw) { raw.lines().takeLast(shownLines) }
    val hidden: Int = remember(raw) { (raw.lines().size - shownLines).coerceAtLeast(0) }

    /** 一次性带走全部现场：环境快照 + 内核 + 运行 + 崩溃。只在点了复制时才拼。 */
    fun fullReport(): String = buildString {
        append("===== Relay 诊断报告 =====\n")
        append("版本: ${BuildConfig.VERSION_NAME}\n")
        append(
            "生成时间: " + java.text.SimpleDateFormat(
                "yyyy-MM-dd HH:mm:ss", java.util.Locale.US,
            ).format(java.util.Date()) + "\n\n",
        )
        append("===== 环境快照 =====\n")
        append(SingBoxManager.envSnapshot(ctx))
        append("\n===== sing-box 内核日志 =====\n")
        append(SingBoxManager.kernelLogTail(400))
        append("\n\n===== App 运行日志 =====\n")
        val disk = AppLog.read(ctx)
        val mem = VpnStateManager.recentLogs.value
        if (disk.isBlank() && mem.isEmpty()) {
            append("(无：App 启动后尚未执行任何操作。\n")
            append(" 请先点一次「找可用」或「连接」，等它跑完再导出本报告。\n")
            append(" 报告为空时无法定位问题，这是取证步骤，不是已知结论。)\n")
        } else {
            if (disk.isNotBlank()) append(disk)
            if (mem.isNotEmpty()) {
                append("\n--- 当前进程内存日志（最近 ${mem.size} 条）---\n")
                mem.forEach { append(it.formatShort()).append('\n') }
            }
        }
        append("\n===== 崩溃堆栈 =====\n")
        append(CrashLog.read(ctx).ifBlank { "(无)" })
    }

    fun copyText(text: String, what: String) {
        if (text.isBlank()) return
        runCatching {
            val cm = ctx.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
            cm.setPrimaryClip(ClipData.newPlainText("Relay $what", text))
            Toast.makeText(ctx, "${what}已复制", Toast.LENGTH_SHORT).show()
        }.onFailure {
            Toast.makeText(ctx, "复制失败，请手动长按选择", Toast.LENGTH_SHORT).show()
        }
    }

    AlertDialog(
        onDismissRequest = onDismiss,
        containerColor = MaterialTheme.colorScheme.surface,
        title = {
            Row(Modifier.fillMaxWidth()) {
                LogTab.values().forEach { t ->
                    TextButton(onClick = { tab = t; version++ }) {
                        Text(
                            if (t == tab) "● ${t.title}" else "○ ${t.title}",
                            color = if (t == tab) Seed else OnSurfaceDim,
                            fontWeight = if (t == tab) FontWeight.Bold else FontWeight.Normal,
                            fontSize = 12.sp,
                        )
                    }
                }
            }
        },
        text = {
            Column(Modifier.fillMaxWidth()) {
                Text(
                    when (tab) {
                        LogTab.CRASH -> "闪退时自动保存的真实堆栈，同一崩溃只留一份"
                        LogTab.KERNEL -> "sing-box 内核日志：域名解析、出站拨号、TLS 握手失败都写在这里"
                        LogTab.APP -> "App 运行日志：抓取、验证、连接各步骤的落盘记录"
                    },
                    color = OnSurfaceDim,
                    fontSize = 11.sp,
                )
                Spacer(Modifier.height(6.dp))
                if (lines.isEmpty()) {
                    Text(
                        when (tab) {
                            LogTab.CRASH -> "没有崩溃记录。App 发生闪退时，堆栈会自动保存在这里。"
                            LogTab.KERNEL -> "内核日志为空。启动一次连接或一次「找可用」后再来看。"
                            LogTab.APP -> "运行日志为空。先跑一次「找可用」或「连接」再来看。"
                        },
                        color = OnSurfaceDim,
                        fontSize = 13.sp,
                    )
                } else {
                    if (hidden > 0) {
                        Text(
                            "只显示最后 ${lines.size} 行（另有 $hidden 行未展示）。要完整内容请点「复制全部」。",
                            color = OnSurfaceDim,
                            fontSize = 10.sp,
                        )
                        Spacer(Modifier.height(4.dp))
                    }
                    LazyColumn(Modifier.fillMaxWidth().heightIn(max = 380.dp)) {
                        items(lines) { ln ->
                            Text(
                                ln,
                                color = OnSurface,
                                fontSize = 9.sp,
                                lineHeight = 12.sp,
                                fontFamily = FontFamily.Monospace,
                                modifier = Modifier.fillMaxWidth(),
                            )
                        }
                    }
                }
            }
        },
        confirmButton = {
            TextButton(onClick = onDismiss) {
                Text("关闭", color = Seed, fontWeight = FontWeight.Bold)
            }
        },
        dismissButton = {
            Row {
                TextButton(onClick = { copyText(raw, tab.title + "日志") }) {
                    Text("复制", color = Seed)
                }
                Spacer(Modifier.width(2.dp))
                TextButton(onClick = { copyText(fullReport(), "诊断报告") }) {
                    Text("复制全部", color = Seed)
                }
                Spacer(Modifier.width(2.dp))
                TextButton(onClick = {
                    when (tab) {
                        LogTab.CRASH -> CrashLog.clear(ctx)
                        LogTab.KERNEL -> SingBoxManager.clearKernelLog()
                        LogTab.APP -> AppLog.clear(ctx)
                    }
                    version++
                }) {
                    Text("清空", color = OnSurfaceDim)
                }
            }
        },
    )
}
