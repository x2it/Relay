package com.freeproxy.app.data.model

import androidx.room.Entity
import androidx.room.Index
import androidx.room.PrimaryKey

/**
 * 已登记订阅（对齐桌面端 `core/feeds.py` 的 data/feeds.json 与 Web 端 `relay.feeds`）。
 *
 * 「导入」是动作，「订阅源」是配置域：用户把地址导进来之后，地址本身要被记住，
 * 才能再次刷新、临时停用或移除。只存地址不存节点内容——节点内容在 proxies 表里，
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
    val createdAt: Long = System.currentTimeMillis(),
) {
    companion object {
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
