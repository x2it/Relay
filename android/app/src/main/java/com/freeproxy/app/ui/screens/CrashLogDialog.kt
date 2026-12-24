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
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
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
import com.freeproxy.app.CrashLog
import com.freeproxy.app.ui.theme.OnSurface
import com.freeproxy.app.ui.theme.OnSurfaceDim
import com.freeproxy.app.ui.theme.Seed
import com.freeproxy.app.vpn.SingBoxManager
import com.freeproxy.app.vpn.VpnStateManager

/** 日志来源 */
private enum class LogTab(val title: String) {
    CRASH("崩溃日志"),
    KERNEL("内核日志"),
    REPORT("诊断报告"),
}

/**
 * 日志查看对话框：一键复制真实堆栈 / sing-box 内核日志 / 合并诊断报告。
 *
 * 单一滚动容器，避免嵌套滚动导致文字被截断或换行破碎。
 */
@Composable
fun CrashLogDialog(onDismiss: () -> Unit) {
    val ctx = LocalContext.current
    var tab by remember { mutableStateOf(LogTab.CRASH) }
    var version by remember { mutableStateOf(0) }

    fun crashText(): String = CrashLog.read(ctx)
    fun kernelText(): String = SingBoxManager.kernelLogTail(400)
    fun reportText(): String = buildString {
        append("===== Relay 诊断报告 =====\n")
        append("版本: ${com.freeproxy.app.BuildConfig.VERSION_NAME}\n")
        append(
            "生成时间: " + java.text.SimpleDateFormat(
                "yyyy-MM-dd HH:mm:ss", java.util.Locale.US,
            ).format(java.util.Date()) + "\n\n",
        )
        // 环境快照：设备/系统/内核状态。这是判断「内核到底起没起来」的第一眼依据，
        // 放在最前面，用户不必自己从一堆日志里找。
        append("===== 环境快照 =====\n")
        append(SingBoxManager.envSnapshot(ctx))
        append("\n===== sing-box 内核日志 =====\n")
        append(kernelText())
        // 运行日志读**落盘文件**而不是内存：进程重启后内存日志是空的，
        // 那正是 v3.3.21 真机报告「App 运行日志 (无)」的原因。
        append("\n\n===== App 运行日志 =====\n")
        val disk = com.freeproxy.app.AppLog.read(ctx)
        val mem = VpnStateManager.recentLogs.value
        if (disk.isBlank() && mem.isEmpty()) {
            append("(无：App 启动后尚未执行任何操作。\n")
            append(" 请先点一次「找可用」或「连接」，等它跑完再导出本报告。\n")
            append(" 报告为空时无法定位问题——这是取证步骤，不是已知结论。)\n")
        } else {
            if (disk.isNotBlank()) append(disk)
            if (mem.isNotEmpty()) {
                append("\n--- 当前进程内存日志（最近 ${mem.size} 条）---\n")
                mem.forEach { append(it.formatShort()).append('\n') }
            }
        }
        append("\n===== 崩溃堆栈 =====\n")
        append(crashText().ifBlank { "(无)" })
    }

    val content: String = remember(version, tab) {
        when (tab) {
            LogTab.CRASH -> crashText()
            LogTab.KERNEL -> kernelText()
            LogTab.REPORT -> reportText()
        }
    }

    fun copyLog() {
        if (content.isBlank()) return
        runCatching {
            val cm = ctx.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
            cm.setPrimaryClip(ClipData.newPlainText("Relay ${tab.title}", content))
            Toast.makeText(ctx, "${tab.title}已复制", Toast.LENGTH_SHORT).show()
        }.onFailure {
            Toast.makeText(ctx, "复制失败，请手动长按选择", Toast.LENGTH_SHORT).show()
        }
    }

    AlertDialog(
        onDismissRequest = onDismiss,
        containerColor = MaterialTheme.colorScheme.surface,
        title = {
            Text("日志与诊断", color = OnSurface, fontWeight = FontWeight.Bold)
        },
        text = {
            // 单一滚动容器，堆栈长文本可完整滚动与长按选择
            Column(
                Modifier
                    .fillMaxWidth()
                    .verticalScroll(rememberScrollState()),
            ) {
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
                if (content.isBlank()) {
                    Text(
                        when (tab) {
                            LogTab.CRASH -> "没有崩溃记录。App 发生闪退时，堆栈会自动保存在这里。"
                            LogTab.KERNEL -> "内核日志为空。启动一次连接或一次「找可用」后再来看。"
                            LogTab.REPORT -> "暂无诊断内容。"
                        },
                        color = OnSurfaceDim,
                        fontSize = 13.sp,
                    )
                } else {
                    Text(
                        when (tab) {
                            LogTab.CRASH -> "以下是最近一次或多次崩溃的真实堆栈，点「复制」后可直接粘贴反馈。"
                            LogTab.KERNEL -> "sing-box 内核的真实日志：节点域名解析失败、出站拨号失败、TLS 握手失败都会写在这里。"
                            LogTab.REPORT -> "环境快照 + 内核日志 + App 运行日志 + 崩溃堆栈的合并报告，点「复制」一次带走全部信息。"
                        },
                        color = OnSurfaceDim,
                        fontSize = 12.sp,
                    )
                    Spacer(Modifier.height(8.dp))
                    Text(
                        content,
                        color = OnSurface,
                        fontSize = 9.sp,
                        lineHeight = 12.sp,
                        fontFamily = FontFamily.Monospace,
                        modifier = Modifier.fillMaxWidth(),
                    )
                }
            }
        },
        confirmButton = {
            TextButton(onClick = onDismiss) {
                Text("关闭", color = Seed, fontWeight = FontWeight.Bold)
            }
        },
        dismissButton = {
            if (content.isNotBlank()) {
                Row {
                    TextButton(onClick = { copyLog() }) {
                        Text("复制", color = Seed, fontWeight = FontWeight.Bold)
                    }
                    Spacer(Modifier.width(4.dp))
                    TextButton(onClick = {
                        when (tab) {
                            LogTab.CRASH -> CrashLog.clear(ctx)
                            LogTab.KERNEL -> SingBoxManager.clearKernelLog()
                            LogTab.REPORT -> {
                                CrashLog.clear(ctx)
                                SingBoxManager.clearKernelLog()
                            }
                        }
                        version++
                    }) {
                        Text("清空", color = OnSurfaceDim)
                    }                }
            }
        },
    )
}
