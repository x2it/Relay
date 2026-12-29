package com.freeproxy.app.net

import com.freeproxy.app.data.PrefRange
import com.freeproxy.app.data.model.AnonymityLevel
import com.freeproxy.app.data.model.ProxyInfo
import kotlin.math.log2
import kotlin.math.max

/**
 * 目标站点：用户真正想访问的网站。
 *
 * 「能不能用」以目标站点为准，而不是以「代理通不通」为准：
 * 代理只是手段，达标即停，不必为了找代理而找代理。
 * 每个预设自带真实检测网址；选「自定义」时可填写任意网址，
 * 不再需要单独维护一个重复的 test url 设置。
 */
enum class TargetSite(val id: String, val label: String, val defaultUrl: String) {
    GOOGLE("google", "Google", "https://www.google.com/"),
    GITHUB("github", "GitHub", "https://github.com/"),
    FACEBOOK("facebook", "Facebook", "https://www.facebook.com/"),
    X("x", "X", "https://x.com/"),
    CUSTOM("custom", "自定义", "");

    companion object {
        fun from(id: String?): TargetSite = values().firstOrNull { it.id == id } ?: GOOGLE
    }
}

/**
 * 够用标准（satisficing bar）：达到即视为可用，不再继续搜寻。
 *
 * 默认值必须为「能正常访问 Google」预设好，用户不需要填任何参数：
 * - 目标站点默认 Google；
 * - 延迟上限 3000ms，与桌面「最大延迟」同值，两端看到的是同一个数；
 * - 速度下限 200 KB/s，**实测参考线**：已测速且明显低于该值的节点淘汰，
 *   未测速（网页小样测速噪声大）不淘汰，速度用于达标节点排序；
 * - 需要 2 个，留一个冗余，失效时可直接切换不必重新搜寻。
 */
data class ReadyBar(
    val site: TargetSite = TargetSite.GOOGLE,
    val url: String = site.defaultUrl,
    val maxLatencyMs: Long = DEFAULT_MAX_LATENCY_MS,
    val minKbps: Long = DEFAULT_MIN_KBPS,
    val needCount: Int = DEFAULT_NEED,
    /** 失败次数上限：连续失败到这个数的节点不再进入选路（与「清理失效」同源）。 */
    val maxFail: Int = DEFAULT_MAX_FAIL,
) {
    /** 实际检测网址：自定义站取用户输入，预设站取内置网址 */
    val targetUrl: String get() = if (site == TargetSite.CUSTOM) url.trim() else site.defaultUrl

    /** 写入 lastSitesOk 的站点标记，用于复用已达标的探测结果 */
    val targetKey: String
        get() = if (site == TargetSite.CUSTOM) "custom:${hostOf(targetUrl)}" else site.id

    fun normalized(): ReadyBar = copy(
        url = targetUrl,
        // 三处共用一套区间：设置界面的上下限、这里归一化、写入存储的钳位。
        // 速度下限不允许归一化成 0：0 会被误当成「不限」而放行实测慢节点，
        // 所以区间从 100 起，界面也不再提供 0 这个看似能设、实际被抬回去的值。
        maxLatencyMs = maxLatencyMs.coerceIn(
            PrefRange.READY_LATENCY.first.toLong(), PrefRange.READY_LATENCY.last.toLong(),
        ),
        minKbps = minKbps.coerceIn(
            PrefRange.READY_MIN_KBPS.first.toLong(), PrefRange.READY_MIN_KBPS.last.toLong(),
        ),
        needCount = needCount.coerceIn(PrefRange.READY_NEED.first, PrefRange.READY_NEED.last),
        maxFail = maxFail.coerceIn(PrefRange.MAX_FAIL.first, PrefRange.MAX_FAIL.last),
    )

    fun describe(): String = buildString {
        append("目标 ${if (site == TargetSite.CUSTOM) targetUrl else site.label}")
        append(" · 延迟 ≤ ${maxLatencyMs}ms")
        append(" · 实测速度 ≥ ${minKbps}KB/s（未测速不淘汰）")
        append(" · 需要 $needCount 个")
        append(" · 失败 ≥ $maxFail 次不选")
    }

    companion object {
        // 默认值与设置页、存储三处同源，不各写一个数
        const val DEFAULT_MAX_LATENCY_MS = 3_000L
        const val DEFAULT_MIN_KBPS = 200L
        const val DEFAULT_NEED = 2
        const val DEFAULT_MAX_FAIL = ProxyInfo.DEFAULT_FAIL_LIMIT

        fun hostOf(url: String): String = runCatching {
            java.net.URI(url).host
        }.getOrNull()?.lowercase().orEmpty()
    }
}

/** 节点是否真实可达目标站点（读库中已有的验证结果，不重复探测）。 */
fun ProxyInfo.reaches(bar: ReadyBar): Boolean {
    val keys = lastSitesOk.split(',').map { it.trim() }.toSet()
    return when (bar.site) {
        TargetSite.GOOGLE -> validGoogle || "google" in keys
        TargetSite.GITHUB -> validGithub || "github" in keys
        TargetSite.FACEBOOK -> validFacebook || "facebook" in keys
        // X 没有独立的布尔列（库表只留了 google/youtube/facebook 三个常用位），
        // 只看实测写入的站点键：targetKey 对预设站就是 site.id，所以是 "x"。
        TargetSite.X -> "x" in keys
        TargetSite.CUSTOM -> bar.targetKey.isNotBlank() && bar.targetKey in keys
    }
}

/**
 * 节点是否达到「够用标准」。
 *
 * 判定：站点实测可达 + 延迟 ≤ 上限（硬条件）；
 * 速度为**实测参考线**：已测速且低于下限才淘汰，未测速（null/0）不淘汰，
 * 网页小样测速（首屏几 KB~几十 KB）噪声极大，把「没测速/测速偏小」当成
 * 「不够快」会把大量真实可用节点误判出局。速度对排序的影响见 [readyScore]。
 */
fun ProxyInfo.meetsBar(bar: ReadyBar): Boolean {
    if (!reaches(bar)) return false
    // 反复失败过的节点不再入选：失败是比延迟更强的信号，一个 200ms 但连不上的节点
    // 只会让「已连接」变成反复掉线。阈值就是设置里的「最大失败次数」。
    if (failCount >= bar.maxFail) return false
    val lat = latencyMs ?: return false
    if (lat > bar.maxLatencyMs) return false
    val kbps = downloadKbps
    if (kbps != null && kbps > 0 && kbps < bar.minKbps) return false
    return true
}

/**
 * 就绪评分：把「更有价值的参数」合成一个可比较的分数（0~1）。
 */
fun ProxyInfo.readyScore(): Double {
    val siteBonus = (if (validGoogle) 0.34 else 0.0) +
        (if (validGithub) 0.33 else 0.0) +
        (if (validFacebook) 0.33 else 0.0)
    val total = workCount + failCount
    val rate = if (total == 0) 0.0 else workCount.toDouble() / total
    val confidence = (total.coerceAtMost(10) / 10.0)
    val stability = rate * confidence + 0.5 * (1 - confidence)
    // 与「延迟上限」同一把尺子：3000ms 之外一律 0 分，不再用 2000 这种第二套刻度
    val cap = ReadyBar.DEFAULT_MAX_LATENCY_MS.toDouble()
    val lat = latencyMs?.let { ((cap - it) / cap).coerceIn(0.0, 1.0) } ?: 0.0
    val sp = (log2(max(downloadKbps ?: 0L, 1L).toDouble()) / 12.0).coerceIn(0.0, 1.0)
    val privacy = (if (anonymity == AnonymityLevel.ELITE) 0.6 else 0.0) +
        (if (type.isEncryptedNode) 0.4 else 0.0)
    return siteBonus * 0.35 + stability * 0.30 + lat * 0.20 + sp * 0.10 + privacy * 0.05
}

/** 一键找可用的结果。 */
data class ReadyOutcome(
    val ready: List<ProxyInfo>,
    val probed: Int,
    val reused: Int,
    val stoppedEarly: Boolean,
    val message: String,
) {
    val best: ProxyInfo? get() = ready.firstOrNull()
}
