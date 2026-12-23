package com.freeproxy.app.ui.screens

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.freeproxy.app.FreeProxyApp
import com.freeproxy.app.net.LinkSelfTest
import com.freeproxy.app.net.SelfTestReport
import com.freeproxy.app.ui.theme.Bad
import com.freeproxy.app.ui.theme.Good
import com.freeproxy.app.ui.theme.OnSurface
import com.freeproxy.app.ui.theme.OnSurfaceDim
import kotlinx.coroutines.withTimeoutOrNull

/** 链路自检弹窗：用真实隧道探测回答「配置对不对」，并给出下一步建议。 */
@Composable
fun SelfTestDialog(onDismiss: () -> Unit) {
    val app = LocalContext.current.applicationContext as FreeProxyApp
    var report by remember { mutableStateOf<SelfTestReport?>(null) }
    var running by remember { mutableStateOf(true) }
    var stopped by remember { mutableStateOf(false) }

    // running 变化即重建协程：点「停止」可真正取消探测，不会残留后台任务
    LaunchedEffect(running) {
        if (!running) return@LaunchedEffect
        val r = withTimeoutOrNull(90_000L) {
            LinkSelfTest(app.repository, app.validationTester).run()
        }
        report = r ?: SelfTestReport(
            node = "—",
            items = emptyList(),
            passed = false,
            conclusion = "自检超时",
            advice = "探测超过 90 秒未完成。可先在节点页执行「分批探测」，再回来重试。",
        )
        running = false
    }

    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("链路自检", color = OnSurface, fontWeight = FontWeight.SemiBold) },
        text = {
            val r = report
            if (r == null) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    CircularProgressIndicator(modifier = Modifier.size(18.dp), strokeWidth = 2.dp)
                    Spacer(Modifier.width(12.dp))
                    Text(
                        if (stopped) "已停止" else "正在逐级探测节点…",
                        color = OnSurfaceDim,
                        fontSize = 13.sp,
                    )
                }
            } else {
                Column {
                    Text(
                        r.conclusion,
                        color = if (r.passed) Good else Bad,
                        fontSize = 16.sp,
                        fontWeight = FontWeight.SemiBold,
                    )
                    Spacer(Modifier.height(6.dp))
                    Text("候选：${r.node}", color = OnSurfaceDim, fontSize = 12.sp)
                    r.items.forEach { item ->
                        Spacer(Modifier.height(8.dp))
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Box(
                                Modifier.size(8.dp).clip(CircleShape)
                                    .background(if (item.ok) Good else Bad)
                            )
                            Spacer(Modifier.width(8.dp))
                            Text(item.stage, color = OnSurface, fontSize = 13.sp)
                            Spacer(Modifier.width(8.dp))
                            Text(
                                if (item.ok) "通过 · ${item.detail}" else "未通过 · ${item.detail}",
                                color = if (item.ok) Good else OnSurfaceDim,
                                fontSize = 12.sp,
                            )
                        }
                    }
                    Spacer(Modifier.height(12.dp))
                    Text(
                        r.advice,
                        color = OnSurface,
                        style = MaterialTheme.typography.bodySmall,
                    )
                }
            }
        },
        confirmButton = {
            if (report == null && running) {
                TextButton(onClick = { stopped = true; running = false }) {
                    Text("停止", color = OnSurfaceDim)
                }
            } else {
                TextButton(onClick = onDismiss) { Text("关闭") }
            }
        },
    )
}
