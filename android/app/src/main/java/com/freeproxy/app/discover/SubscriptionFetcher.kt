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
 * 自建订阅面板常用 IP 直连 + 自签名证书（证书签不出 IP），所以允许不校验证书；
 * 这只用于读取用户自己提供的订阅内容。失败返回 null，不做任何猜测性兜底。
 */
object SubscriptionFetcher {

    const val UA = "ClashForWindows/0.20.39 Relay/3.3"

    suspend fun fetch(ctx: Context, url: String): String? =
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
                    .sslSocketFactory(
                        sslCtx.socketFactory,
                        trustAll[0] as javax.net.ssl.X509TrustManager,
                    )
                    .hostnameVerifier { _, _ -> true }
                    .build()
                val req = Request.Builder().url(url)
                    // 用常见订阅客户端 UA，避免服务端按 UA 拒绝
                    .header("User-Agent", UA)
                    .header("Accept", "*/*")
                    .build()
                client.newCall(req).execute().use { resp ->
                    if (!resp.isSuccessful) null else resp.body?.string()
                }
            }.getOrNull()
        }

    /** 形如订阅地址（用于「地址 / 内容」二选一的智能识别） */
    fun looksLikeUrl(text: String): Boolean =
        text.startsWith("http://", true) || text.startsWith("https://", true)
}
