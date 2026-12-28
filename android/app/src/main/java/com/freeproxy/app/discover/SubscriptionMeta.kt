package com.freeproxy.app.discover

import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/**
 * 订阅正文里的账号信息：到期时间与流量重置时间是两件事。
 *
 * 它们通常不在响应头里（`subscription-userinfo` 只带 upload / download / total / expire），
 * 而是被机场写成一行注释或一个伪装成节点的信息条目：
 *   `# 套餐到期：2027-06-16`
 *   `# 流量重置：每月 1 日 00:00`
 *   `# 距离下次重置剩余：3 天`
 *   `- { name: '套餐到期：2027-06-16', type: ss, ... }`
 * 这里只做提取，不做推断：没写就留空，界面不显示这一行。
 */
data class SubscriptionMeta(
    /** 套餐到期（epoch 秒），0 = 正文没写 */
    val expireAt: Long = 0,
    /** 重置说法原样保留（「每月 1 日 00:00」「每 30 天」），空串 = 正文没写 */
    val resetText: String = "",
) {
    companion object {
        private val EXPIRE = Regex("(?:套餐到期|到期时间|过期时间)\\s*[:：]?\\s*(\\d{4}-\\d{2}-\\d{2})")
        private val RESET = Regex("(?:流量重置|重置时间)\\s*[:：]?\\s*([^\\n'\"}]{1,32})")
        private val RESET_LEFT = Regex("距离下次重置剩余\\s*[:：]?\\s*(\\d+)\\s*天")

        fun parse(text: String): SubscriptionMeta {
            if (text.isBlank()) return SubscriptionMeta()
            var expire = 0L
            EXPIRE.find(text)?.groupValues?.get(1)?.let { day ->
                expire = runCatching {
                    SimpleDateFormat("yyyy-MM-dd", Locale.getDefault()).parse(day)!!.time / 1000L
                }.getOrDefault(0L)
            }
            val reset = RESET.find(text)?.groupValues?.get(1)?.trim()?.trimEnd('，', ',', '。')
                ?.takeIf { it.isNotBlank() && !it.contains("剩") }
            val left = RESET_LEFT.find(text)?.groupValues?.get(1)?.toIntOrNull()
            val resetText = reset ?: left?.let { "$it 天后重置" } ?: ""
            return SubscriptionMeta(expireAt = expire, resetText = resetText)
        }
    }
}
