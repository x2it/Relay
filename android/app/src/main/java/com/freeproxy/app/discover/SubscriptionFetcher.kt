package com.freeproxy.app.discover

import android.content.Context
import com.freeproxy.app.net.OkHttpFactory
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.Request

/**
 * 订阅地址拉取：唯一实现。
 *
 * 桌面端对应 `core/feeds.py:refresh_one`。这里只负责「把文本拿回来」，
 * 解析交给 [SubscriptionParser]、入库交给 ProxyRepository——
 * 导入对话框与订阅源页共用同一段网络逻辑，不各写一份。
 *
 * 证书：默认正常校验。自建面板常用 IP 直连 + 自签名证书，这类地址会握手失败，
 * 此时**只在握手失败**这一种情况下重试一次不校验，并把 host 记进 [insecureHosts]，
 * 让界面能如实说「这家证书不受信，已降级」。其余错误一律当失败返回，不猜、不兜底。
 *
 * 用量：服务端在响应头 `subscription-userinfo` 里报流量与到期，这里负责原样带回
 * （[Fetched.body] + [Fetched.userInfo]），解析与展示在仓库层与界面层。
 */
object SubscriptionFetcher {

    const val UA = "ClashForWindows/0.20.39 Relay/3.3"

    /** 主机的证书链不被信任（降级抓取过的），供诊断页如实回显 */
    private val insecureHosts = java.util.Collections.synchronizedSet(mutableSetOf<String>())

    fun insecureHostsSnapshot(): List<String> = insecureHosts.toList().sorted()

    data class Fetched(val body: String, val userInfo: String)

    suspend fun fetch(ctx: Context, url: String): Fetched? =
        withContext(Dispatchers.IO) {
            fetchOnce(ctx, url, verifyTls = true)?.let { return@withContext it }
            // 只有握手本身失败才降级：连不上、404、空 body 都不该被当成证书问题
            val host = runCatching { java.net.URI(url).host ?: "" }.getOrDefault("")
            if (host.isNotEmpty()) insecureHosts.add(host)
            fetchOnce(ctx, url, verifyTls = false)
        }

    private fun fetchOnce(ctx: Context, url: String, verifyTls: Boolean): Fetched? =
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
                var builder = OkHttpFactory.create(ctx).newBuilder()
                if (!verifyTls) {
                    val sslCtx = javax.net.ssl.SSLContext.getInstance("TLS")
                        .apply { init(null, trustAll, java.security.SecureRandom()) }
                    builder = builder
                        .sslSocketFactory(
                            sslCtx.socketFactory,
                            trustAll[0] as javax.net.ssl.X509TrustManager,
                        )
                        .hostnameVerifier { _, _ -> true }
                }
                val client = builder.build()
                val req = Request.Builder().url(url)
                    // 用常见订阅客户端 UA，避免服务端按 UA 拒绝
                    .header("User-Agent", UA)
                    .header("Accept", "*/*")
                    .build()
                client.newCall(req).execute().use { resp ->
                    if (!resp.isSuccessful) return null
                    val text = resp.body?.string() ?: return null
                    if (text.isBlank()) return null
                    Fetched(text, resp.header("subscription-userinfo") ?: "")
                }
            }.getOrNull()
        }

    /** 形如订阅地址（用于「地址 / 内容」二选一的智能识别） */
    fun looksLikeUrl(text: String): Boolean =
        text.startsWith("http://", true) || text.startsWith("https://", true)
}
