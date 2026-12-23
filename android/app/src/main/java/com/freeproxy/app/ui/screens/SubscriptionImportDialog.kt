package com.freeproxy.app.ui.screens

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.freeproxy.app.data.ProxyRepository
import com.freeproxy.app.discover.SubscriptionParser
import com.freeproxy.app.net.OkHttpFactory
import com.freeproxy.app.ui.theme.Bad
import com.freeproxy.app.ui.theme.OnSurface
import com.freeproxy.app.ui.theme.OnSurfaceDim
import com.freeproxy.app.ui.theme.Outline
import com.freeproxy.app.ui.theme.Seed
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import okhttp3.Request

/**
 * 订阅导入对话框。
 *
 * 两种输入方式，都做**智能识别**，不要求用户先判断格式：
 *   1. 订阅地址（http/https URL）—— 自动拉取后识别内容格式；
 *   2. 直接粘贴订阅内容 —— Clash YAML / sing-box JSON / base64 / 分享链接均可。
 *
 * 识别结果如实回显：格式、节点数、跳过的条目及原因。解析不出节点就明确说失败，
 * 绝不假装导入成功（见 docs/18 真实性要求）。
 */
@Composable
fun SubscriptionImportDialog(
    ctx: android.content.Context,
    repo: ProxyRepository,
    onDismiss: () -> Unit,
    onImported: (count: Int, format: String) -> Unit,
) {
    var input by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var message by remember { mutableStateOf<String?>(null) }
    var failed by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()

    fun run() {
        val text = input.trim()
        if (text.isBlank()) {
            message = "请先粘贴订阅地址或订阅内容"
            failed = true
            return
        }
        busy = true
        failed = false
        message = null
        scope.launch {
            val result = withContext(Dispatchers.IO) {
                // 形如 URL 就先拉取内容；否则按内容直接解析
                val isUrl = text.startsWith("http://", true) || text.startsWith("https://", true)
                val body = if (isUrl) fetchSubscription(ctx, text) else text
                if (body == null) {
                    SubscriptionParser.Result("fetch-failed", emptyList())
                } else {
                    SubscriptionParser.parse(body, source = "subscription")
                }
            }
            busy = false
            when {
                result.format == "fetch-failed" -> {
                    failed = true
                    message = "订阅地址拉取失败：请检查网络、地址是否完整，或 token 是否有效"
                }
                result.count == 0 -> {
                    failed = true
                    val why = result.notes.firstOrNull()
                        ?: result.skipped.take(3).joinToString("、").ifBlank { "内容里没有可识别的节点" }
                    message = "没有取到节点（识别为 ${result.format}）。$why"
                }
                else -> {
                    val added = withContext(Dispatchers.IO) { repo.addAllIfAbsent(result.proxies) }
                    val skip = if (result.skipped.isNotEmpty()) {
                        "\n跳过：${result.skipped.take(3).joinToString("、")}"
                    } else ""
                    message = "识别为 ${result.format}，解析 ${result.count} 个节点，新增 $added 个$skip"
                    failed = false
                    onImported(added, result.format)
                }
            }
        }
    }

    AlertDialog(
        onDismissRequest = { if (!busy) onDismiss() },
        containerColor = MaterialTheme.colorScheme.surface,
        title = {
            Text(
                "订阅导入",
                color = OnSurface,
                fontWeight = FontWeight.Bold,
            )
        },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState())) {
                Text(
                    "粘贴订阅地址，或直接粘贴订阅内容。Clash / sing-box / base64 / 分享链接都会自动识别。",
                    color = OnSurfaceDim,
                    fontSize = 13.sp,
                )
                Spacer(Modifier.height(10.dp))
                OutlinedTextField(
                    value = input,
                    onValueChange = { input = it },
                    enabled = !busy,
                    modifier = Modifier.fillMaxWidth().heightIn(min = 96.dp, max = 220.dp),
                    placeholder = {
                        Text(
                            "https://example.com/sub?token=…  或粘贴订阅内容",
                            color = OnSurfaceDim,
                            fontSize = 12.sp,
                            fontFamily = FontFamily.Monospace,
                        )
                    },
                    textStyle = MaterialTheme.typography.bodyMedium.copy(
                        fontFamily = FontFamily.Monospace,
                        fontSize = 12.sp,
                    ),
                    colors = OutlinedTextFieldDefaults.colors(
                        focusedBorderColor = Seed,
                        unfocusedBorderColor = Outline,
                        focusedTextColor = OnSurface,
                        unfocusedTextColor = OnSurface,
                    ),
                )
                if (busy) {
                    Spacer(Modifier.height(12.dp))
                    Row(
                        Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.Center,
                    ) {
                        CircularProgressIndicator(color = Seed)
                    }
                }
                message?.let {
                    Spacer(Modifier.height(12.dp))
                    Text(
                        it,
                        color = if (failed) Bad else OnSurface,
                        fontSize = 13.sp,
                    )
                }
            }
        },
        confirmButton = {
            TextButton(onClick = { run() }, enabled = !busy) {
                Text(if (busy) "导入中…" else "导入", color = Seed, fontWeight = FontWeight.Bold)
            }
        },
        dismissButton = {
            TextButton(onClick = onDismiss, enabled = !busy) {
                Text(if (message != null && !failed) "完成" else "取消", color = OnSurfaceDim)
            }
        },
    )
}

/**
 * 拉取订阅文本。失败返回 null —— 不做任何猜测性兜底。
 *
 * 自建订阅面板常用 IP 直连 + 自签名证书（否则证书签不出 IP），
 * 因此这里允许证书不校验；这只用于读取用户自己提供的订阅内容。
 */
private suspend fun fetchSubscription(ctx: android.content.Context, url: String): String? =
    withContext(Dispatchers.IO) {
        runCatching {
            val trustAll = arrayOf<javax.net.ssl.TrustManager>(
                object : javax.net.ssl.X509TrustManager {
                    override fun checkClientTrusted(
                        chain: Array<java.security.cert.X509Certificate>?, authType: String?,
                    ) = Unit

                    override fun checkServerTrusted(
                        chain: Array<java.security.cert.X509Certificate>?, authType: String?,
                    ) = Unit

                    override fun getAcceptedIssuers(): Array<java.security.cert.X509Certificate> =
                        emptyArray()
                }
            )
            val sslCtx = javax.net.ssl.SSLContext.getInstance("TLS")
                .apply { init(null, trustAll, java.security.SecureRandom()) }
            val client = OkHttpFactory.create(ctx).newBuilder()
                .sslSocketFactory(sslCtx.socketFactory, trustAll[0] as javax.net.ssl.X509TrustManager)
                .hostnameVerifier { _, _ -> true }
                .build()
            val req = Request.Builder().url(url)
                // 用常见订阅客户端 UA，避免服务端按 UA 拒绝
                .header("User-Agent", "ClashForWindows/0.20.39 Relay/3.3")
                .header("Accept", "*/*")
                .build()
            client.newCall(req).execute().use { resp ->
                if (!resp.isSuccessful) null else resp.body?.string()
            }
        }.getOrNull()
    }
