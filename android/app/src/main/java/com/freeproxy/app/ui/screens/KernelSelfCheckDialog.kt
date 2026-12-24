package com.freeproxy.app.ui.screens

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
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
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.freeproxy.app.ui.theme.Good
import com.freeproxy.app.ui.theme.OnSurface
import com.freeproxy.app.ui.theme.OnSurfaceDim
import com.freeproxy.app.vpn.SingBoxManager
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/**
 * 内核自检：不需要任何节点，只回答「sing-box 内核在这台设备上到底能不能起来」。
 *
 * 为什么单独做：链路自检（SelfTestDialog）依赖库里已有节点，
 * 而真机故障常常发生在「内核根本没起来」这一步——那时链路自检也会一并失败，
 * 两边一起失败无法区分是内核问题还是节点问题。这里把内核层单独拎出来。
 */
@Composable
fun KernelSelfCheckDialog(onDismiss: () -> Unit) {
    val ctx = LocalContext.current
    var busy by remember { mutableStateOf(true) }
    var result by remember { mutableStateOf("") }

    LaunchedEffect(Unit) {
        val ok = withContext(Dispatchers.IO) { SingBoxManager.bootstrap(ctx) }
        val snapshot = SingBoxManager.envSnapshot(ctx)
        val log = SingBoxManager.kernelLogTail(80)
        result = buildString {
            append(if (ok) "内核初始化：成功\n" else "内核初始化：失败\n")
            append('\n').append(snapshot)
            append("\n\n===== 内核日志（尾部 80 行）=====\n").append(log)
        }
        busy = false
    }

    AlertDialog(
        onDismissRequest = onDismiss,
        containerColor = MaterialTheme.colorScheme.surface,
        title = { Text("内核自检", color = OnSurface, fontWeight = FontWeight.Bold) },
        text = {
            Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState())) {
                if (busy) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        CircularProgressIndicator(modifier = Modifier.size(18.dp), strokeWidth = 2.dp)
                        Spacer(Modifier.width(12.dp))
                        Text("正在初始化 sing-box 内核…", color = OnSurfaceDim, fontSize = 13.sp)
                    }
                } else {
                    Text(
                        result,
                        color = OnSurface,
                        fontSize = 10.sp,
                        lineHeight = 14.sp,
                        fontFamily = FontFamily.Monospace,
                        modifier = Modifier.fillMaxWidth(),
                    )
                }
                Spacer(Modifier.height(8.dp))
                Text(
                    "结果已同时写入日志，可在「日志与诊断」里查看与导出。",
                    color = OnSurfaceDim,
                    fontSize = 11.sp,
                )
            }
        },
        confirmButton = {
            TextButton(onClick = onDismiss) {
                Text(if (busy) "关闭" else "完成", color = Good, fontWeight = FontWeight.Bold)
            }
        },
    )
}
