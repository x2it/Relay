package com.freeproxy.app.data.model

import androidx.room.Entity
import androidx.room.Index
import androidx.room.PrimaryKey

/**
 * 已登记订阅（对齐桌面端 `core/feeds.py` 的 data/feeds.json 与 Web 端 `relay.feeds`）。
 *
 * 「导入」是动作，「订阅源」是配置域：用户把地址导进来之后，地址本身要被记住，
 * 才能再次刷新、临时停用或移除。只存地址不存节点内容，节点内容在 proxies 表里，
 * 刷新后按 (host, port) 幂等合并，不会重复堆积。
 */
@Entity(
    tableName = "subscriptions",
    indices = [Index(value = ["url"], unique = true)]
)
data class SubscriptionEntity(
    @PrimaryKey(autoGenerate = true) val id: Long = 0,
    val name: String,
    val url: String,
    val enabled: Boolean = true,
    /** 上次刷新解析出的节点数（0 = 还没成功刷新过） */
    val nodeCount: Int = 0,
    /** 上次刷新的内容格式：clash / singbox / base64 / links … */
    val format: String = "",
    /** 上次刷新时间（毫秒），0 = 从未刷新 */
    val lastRefreshAt: Long = 0,
    /** OK / ERR / N（未刷新） */
    val lastStatus: String = "N",
    /** 失败原因（成功时为空串），只用于如实回显，不做猜补 */
    val lastError: String = "",
    /**
     * 服务端在响应头 `subscription-userinfo` 里报的用量（字节）。
     * 0 表示服务端没说 / 不限量，两种情况都不猜：totalBytes=0 且 usedBytes>0 时按「不限量」展示，
     * 两者都 0 时这一行不显示（对齐桌面 core/feeds.py 的 userinfo_line）。
     */
    val usedBytes: Long = 0,
    val totalBytes: Long = 0,
    /** 到期时间（epoch 秒），0 = 不过期或服务端没说 */
    val expireAt: Long = 0,
    /** 用量数据的采集时间（毫秒），0 = 从未拿到过 */
    val usageAt: Long = 0,
    /**
     * 流量重置的说法（「每月 1 日 00:00」），空串 = 正文没写。
     * 与到期是两件事：到期决定还能不能用，重置决定这一周期的用量什么时候清零。
     */
    val resetText: String = "",
    val createdAt: Long = System.currentTimeMillis(),
) {
    companion object {
        /**
         * 用量 / 到期的一句话，与桌面端 `feeds.userinfo_line` 同一套规则、同一顺序：
         * 先流量（已用 / 总量 或「已用 · 不限量」），再到期（剩 N 天 / 今天到期 / 已过期 N 天）。
         * 没有数据就返回空串，界面不显示这一行，绝不填 0 / 0 充数。
         */
        fun usageLine(
            usedBytes: Long,
            totalBytes: Long,
            expireAt: Long,
            nowSec: Long = System.currentTimeMillis() / 1000,
        ): String = listOf(usagePart(usedBytes, totalBytes), expiryPart(expireAt, nowSec))
            .filter { it.isNotBlank() }
            .joinToString(" · ")

        /** 只要流量：窄屏一行放不下「用量 + 到期」时拆成两行，不用省略号砍断。 */
        fun usagePart(usedBytes: Long, totalBytes: Long): String = when {
            totalBytes > 0 -> {
                val pct = usedBytes * 100.0 / totalBytes
                "${fmtBytes(usedBytes)} / ${fmtBytes(totalBytes)}（${pct.toInt()}%）"
            }
            usedBytes > 0 -> "已用 ${fmtBytes(usedBytes)} · 不限量"
            else -> ""
        }

        /** 只要到期：说清是哪天，续费与对账才有着落。 */
        fun expiryPart(
            expireAt: Long,
            nowSec: Long = System.currentTimeMillis() / 1000,
        ): String {
            if (expireAt <= 0) return ""
            val days = ((expireAt - nowSec) / 86400L).toInt()
            val day = java.text.SimpleDateFormat("yyyy-MM-dd", java.util.Locale.getDefault())
                .format(java.util.Date(expireAt * 1000L))
            return when {
                days > 1 -> "$day 到期（剩 $days 天）"
                days == 1 -> "$day 到期（明天）"
                days == 0 -> "$day 到期（今天）"
                else -> "$day 已过期 ${-days} 天"
            }
        }

        /** 字节转人读：1024 进位，单位写 GiB 而不是 GB（差 7%，不糊弄）。 */
        fun fmtBytes(n: Long): String {
            var v = n.toDouble()
            for (unit in listOf("B", "KiB", "MiB", "GiB", "TiB")) {
                if (v < 1024 || unit == "TiB") {
                    return if (unit == "B") "${n} B" else String.format("%.1f %s", v, unit)
                }
                v /= 1024.0
            }
            return String.format("%.1f TiB", v)
        }

        /**
         * 地址脱敏：保留 scheme + host 首段 + 末段文件名，中间 token 一律打码。
         * 订阅地址里的 token 等同于密码，界面上不能明文铺开（docs/04 隐私要求）。
         */
        fun maskUrl(url: String): String {
            val schemeIdx = url.indexOf("://")
            val scheme = if (schemeIdx > 0) url.substring(0, schemeIdx + 3) else ""
            val rest = if (schemeIdx > 0) url.substring(schemeIdx + 3) else url
            val cut = rest.indexOfAny(charArrayOf('/', '?', '#'))
            val host = if (cut >= 0) rest.substring(0, cut) else rest
            val tail = if (cut >= 0) rest.substring(cut) else ""
            val tailShown = if (tail.length > 18) {
                "…/" + tail.trimStart('/', '?').takeLast(10)
            } else {
                tail
            }
            return "$scheme$host$tailShown"
        }

        /** 从地址推一个可读名称：取末段文件名（去扩展名），推不出就用域名 */
        fun guessName(url: String): String {
            val noHash = url.substringBefore('#')
            val path = noHash.substringAfter("://", noHash).substringAfter('/', "")
            val file = path.substringBefore('?').trim('/')
            val base = file.substringAfterLast('/').substringBefore('.')
            return base.ifBlank {
                val host = noHash.substringAfter("://").substringBefore('/')
                host.ifBlank { "订阅" }
            }
        }
    }
}
