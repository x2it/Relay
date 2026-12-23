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

/**
 * 崩溃日志查看对话框：一键复制真实堆栈，便于反馈与定位。
 * 单一滚动容器，避免嵌套滚动导致文字被截断或换行破碎。
 */
@Composable
fun CrashLogDialog(onDismiss: () -> Unit) {
    val ctx = LocalContext.current
    var content by remember { mutableStateOf(CrashLog.read(ctx)) }

    fun copyLog() {
        if (content.isBlank()) return
        runCatching {
            val cm = ctx.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
            cm.setPrimaryClip(ClipData.newPlainText("Relay 崩溃日志", content))
            Toast.makeText(ctx, "崩溃日志已复制", Toast.LENGTH_SHORT).show()
        }.onFailure {
            Toast.makeText(ctx, "复制失败，请手动长按选择", Toast.LENGTH_SHORT).show()
        }
    }

    AlertDialog(
        onDismissRequest = onDismiss,
        containerColor = MaterialTheme.colorScheme.surface,
        title = {
            Text("崩溃日志", color = OnSurface, fontWeight = FontWeight.Bold)
        },
        text = {
            // 单一滚动容器，堆栈长文本可完整滚动与长按选择
            Column(
                Modifier
                    .fillMaxWidth()
                    .verticalScroll(rememberScrollState()),
            ) {
                if (content.isBlank()) {
                    Text(
                        "没有崩溃记录。App 发生闪退时，堆栈会自动保存在这里。",
                        color = OnSurfaceDim,
                        fontSize = 13.sp,
                    )
                } else {
                    Text(
                        "以下是最近一次或多次崩溃的真实堆栈，点「复制」后可直接粘贴反馈。",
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
                        CrashLog.clear(ctx)
                        content = ""
                    }) {
                        Text("清空", color = OnSurfaceDim)
                    }
                }
            }
        },
    )
}
