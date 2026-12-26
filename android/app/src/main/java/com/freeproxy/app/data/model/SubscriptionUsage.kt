package com.freeproxy.app.data.model

/**
 * 订阅服务端回的 `subscription-userinfo` 头解析（对齐桌面端 `core/feeds.py:parse_userinfo`）。
 *
 * 形态：`upload=123; download=456; total=102400; expire=1735660800`
 * - `total=0` 是「不限量」的约定，不是 0 字节可用；
 * - `expire=0` 是「不过期」；
 * - 没有这个头的订阅（公开链接）什么都不填，界面不显示用量行，绝不填 0 / 0 充数。
 */
object SubscriptionUsage {

    data class Usage(
        val usedBytes: Long = 0,
        val totalBytes: Long = 0,
        val expireAt: Long = 0,
    ) {
        val hasAny: Boolean get() = usedBytes > 0 || totalBytes > 0 || expireAt > 0
    }

    fun parse(header: String): Usage {
        if (header.isBlank()) return Usage()
        val map = mutableMapOf<String, Long>()
        header.split(';').forEach { raw ->
            val i = raw.indexOf('=')
            if (i <= 0) return@forEach
            val key = raw.substring(0, i).trim().lowercase()
            val value = raw.substring(i + 1).trim().toDoubleOrNull() ?: return@forEach
            map[key] = value.toLong()
        }
        val used = (map["upload"] ?: 0L) + (map["download"] ?: 0L)
        return Usage(
            usedBytes = used,
            totalBytes = map["total"] ?: 0L,
            expireAt = map["expire"] ?: 0L,
        )
    }
}
