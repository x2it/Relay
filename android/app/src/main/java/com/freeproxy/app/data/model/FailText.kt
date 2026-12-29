package com.freeproxy.app.data.model

/**
 * 失败原因的中文归一。
 *
 * 验证层记录的是类别码（timeout / reset / dns / TLS / auth / proxy_refused / code:403），
 * 这些码写进数据库是对的，但直接铺到界面上就是「timeout」和「code:502」两串英文，
 * 夹在一排中文里既割裂也不合格。这里只在显示层翻译，数据库保持原值，
 * 便于统计和后续判定；过长的原因截断在调用方做，不在这里丢信息。
 */
object FailText {
    /** 原因类别 → 中文。已入库的中文原因（服务器连不上 / 隧道建不起来）原样返回。 */
    private val LABELS = mapOf(
        "dns" to "DNS 解析失败",
        "timeout" to "连接超时",
        "reset" to "连接被重置",
        "tls" to "TLS 握手失败",
        "auth" to "需要认证",
        "proxy_refused" to "代理拒绝转发",
        "cert" to "证书异常",
        "unknown" to "未能验证",
    )

    fun of(reason: String?): String? {
        val raw = reason?.trim()?.takeIf { it.isNotEmpty() } ?: return null
        // 原因可能带端口后缀（reset@21007）或状态码（code:502）；类别取冒号与 @ 之前的部分
        val head = raw.substringBefore('@')
        val kind = head.substringBefore(':').lowercase()
        if (kind == "code") {
            val code = head.substringAfter(':').substringBefore(':').trim()
            return if (code.isEmpty()) "站点返回异常状态码" else "站点返回 HTTP $code"
        }
        return LABELS[kind] ?: raw
    }
}
