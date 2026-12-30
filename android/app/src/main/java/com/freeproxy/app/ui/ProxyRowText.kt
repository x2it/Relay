package com.freeproxy.app.ui

import androidx.compose.ui.graphics.Color
import com.freeproxy.app.data.model.FailText
import com.freeproxy.app.data.model.ProxyInfo
import com.freeproxy.app.data.model.SpeedLevel
import com.freeproxy.app.ui.theme.Bad
import com.freeproxy.app.ui.theme.Good
import com.freeproxy.app.ui.theme.OnSurfaceDim
import com.freeproxy.app.ui.theme.Warn

/**
 * 一张节点卡要显示的全部文字，按节点缓存一次。
 *
 * 为什么单独拎出来：`displayTitle()` / `displayTags()` 走正则，`speedText()` 走格式化，
 * 行内标注还要拼字符串。以前这些都在组合函数体里直接算，等于每帧、每一行都重新算一遍。
 * 1500 条的列表在滚动时组合函数每帧都要跑，这些短命字符串与正则匹配对象是纯粹的 GC 噪音；
 * 堆本来就紧的时候（验证大批节点、日志堆积），噪音就是压垮主线程的那一下。
 *
 * 这里用 `remember(p, failLimit)` 缓存：节点不变就不重算，节点更新（延迟、速度、
 * 可达站点变了）会拿到新的 ProxyInfo，equals 不同，自然重算。
 */
class ProxyRowText private constructor(
    val title: String,
    /** 标题本身是 host:port 时用等宽字体，中文名不用 */
    val monospaceTitle: Boolean,
    /** 协议与属性合成的一句灰字，如「Shadowsocks · BGP」 */
    val meta: String,
    val latency: String,
    /** 实测下载速率；没测过为 null，界面据此不画比例条 */
    val speed: String?,
    /** 比例条填充比例（对数，0.14–1）；没有速度时为 0 */
    val speedRatio: Float,
    val speedLevel: SpeedLevel,
    /** 第三行标注：仅 HTTP 明文、证书异常、站点可达、失败原因 */
    val marks: List<Mark>,
) {
    class Mark(val text: String, val tint: Color)

    companion object {
        fun of(p: ProxyInfo, failLimit: Int, siteLabel: String = "Google"): ProxyRowText {
            val plain = p.nodeName.isNullOrBlank()
            val meta = buildList {
                add(p.type.value)
                addAll(p.displayTags())
            }.joinToString(" · ")

            val marks = buildList {
                if (p.httpOnly()) add(Mark("仅 HTTP 明文", Warn))
                if (p.failReason == "cert") add(Mark("证书异常", Bad))
                // 站点可达的前提是 HTTPS 隧道成立：仅 HTTP 节点上残留的旧标记不可当证据
                if (p.httpsTunnel) {
                    // 只报「判定站点」这一项：设置里目标是单选，卡面列一串站点
                    // 会让人以为卡片没跟着设置走。其它站点证据在长按详情里。
                    val sites = p.reachedSites()
                    if (sites.isNotEmpty()) {
                        val hit = sites.firstOrNull { it.equals(siteLabel, ignoreCase = true) }
                        if (hit != null) {
                            add(Mark("可达 $hit", Good))
                        } else {
                            add(Mark("$siteLabel 未通过", OnSurfaceDim))
                        }
                    }
                }
                FailText.of(p.failReason)?.takeIf { it != "证书异常" }?.let {
                    add(Mark(it.take(20), Warn))
                }
            }

            val kbps = p.downloadKbps ?: 0L
            val speed = p.speedText()
            return ProxyRowText(
                title = p.displayTitle(),
                monospaceTitle = plain,
                meta = meta,
                latency = p.latencyMs?.let { "${it}ms" } ?: "未测",
                speed = speed,
                speedRatio = if (speed == null) 0f else ratio(kbps),
                speedLevel = SpeedLevel.fromKbps(kbps),
                marks = marks,
            )
        }

        /** 对数比例：以 2048 KB/s 为满格，夹到 0.14–1，让 300 KB/s 与 1 MB/s 也看得出差距 */
        fun ratio(kbps: Long): Float {
            if (kbps <= 0L) return 0f
            val full = kotlin.math.ln(2048.0)
            val r = (kotlin.math.ln(kbps.coerceAtMost(8192).toDouble()) / full).toFloat()
            return r.coerceIn(0.14f, 1f)
        }
    }
}
