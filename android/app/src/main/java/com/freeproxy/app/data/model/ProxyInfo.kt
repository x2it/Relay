package com.freeproxy.app.data.model

import android.os.Parcelable
import androidx.room.ColumnInfo
import androidx.room.Entity
import androidx.room.Index
import androidx.room.PrimaryKey
import kotlinx.parcelize.Parcelize

/**
 * 代理类型
 * 明文代理：HTTP / HTTPS / SOCKS4 / SOCKS5
 * 加密节点：VMESS / TROJAN / VLESS / SHADOWSOCKS（配合 sing-box 连接）
 */
enum class ProxyType(val value: String) {
    HTTP("HTTP"),
    HTTPS("HTTPS"),
    SOCKS4("SOCKS4"),
    SOCKS5("SOCKS5"),
    VMESS("VMess"),
    TROJAN("Trojan"),
    VLESS("VLESS"),
    SHADOWSOCKS("Shadowsocks"),
    UNKNOWN("UNKNOWN");

    /** 是否加密节点（需要 sing-box 出站，不能用普通代理隧道） */
    val isEncryptedNode: Boolean
        get() = this == VMESS || this == TROJAN || this == VLESS || this == SHADOWSOCKS

    companion object {
        fun from(s: String?): ProxyType =
            values().firstOrNull { it.value.equals(s, true) }
                ?: if (s?.contains("socks5", true) == true) SOCKS5
                else if (s?.contains("socks4", true) == true) SOCKS4
                else if (s?.contains("https", true) == true) HTTPS
                else if (s?.contains("vmess", true) == true) VMESS
                else if (s?.contains("trojan", true) == true) TROJAN
                else if (s?.contains("vless", true) == true) VLESS
                else if (s?.contains("shadowsocks", true) == true ||
                    s?.contains("ss://", true) == true || s == "ss" ||
                    s?.contains("ssr", true) == true) SHADOWSOCKS
                else if (s?.contains("http", true) == true) HTTP
                else UNKNOWN
    }
}

/**
 * 匿名级别
 */
enum class AnonymityLevel(val value: String) {
    TRANSPARENT("透明"),   // 目标服务器知道你真实IP
    ANONYMOUS("匿名"),     // 不知道真实IP但知道用了代理
    ELITE("高匿"),         // 完全察觉不到代理
    UNKNOWN("未知");

    companion object {
        fun from(s: String?): AnonymityLevel =
            values().firstOrNull { it.value == s }
                ?: when {
                    s?.contains("elite", true) == true ||
                        s?.contains("high", true) == true -> ELITE
                    s?.contains("anonymous", true) == true -> ANONYMOUS
                    s?.contains("transparent", true) == true -> TRANSPARENT
                    else -> UNKNOWN
                }
    }
}

/**
 * 代理下载速度级别（单位 KB/s，来自实测下载）
 *
 * 延迟和速度是两件事：延迟是往返一次要多久，速度是一秒能搬多少数据。
 * 以前这里用 `fromLatency` 由延迟反推「快 / 中 / 慢」，于是 115ms 的节点被写成「快」，
 * 而它可能只有 80 KB/s；边上一列写着 400 KB/s 的节点反而标「中」。
 * 现在只认实测速度：没测到速度就是 UNKNOWN，界面不显示速度，也不冒充「快」。
 */
enum class SpeedLevel(val label: String) {
    FAST("快"),
    MEDIUM("中"),
    SLOW("慢"),
    UNKNOWN("—");

    companion object {
        /** 实测下载速度分级：>1.5 MB/s 快，>300 KB/s 中，其余慢 */
        fun fromKbps(kbps: Long?): SpeedLevel = when {
            kbps == null || kbps <= 0 -> UNKNOWN
            kbps >= 1536 -> FAST
            kbps >= 300 -> MEDIUM
            else -> SLOW
        }
    }
}

/**
 * 代理实体
 */
@Parcelize
@Entity(
    tableName = "proxies",
    indices = [Index(value = ["host", "port"], unique = true)]
)
data class ProxyInfo(
    @PrimaryKey(autoGenerate = true) val id: Long = 0,
    val host: String,
    val port: Int,
    val type: ProxyType = ProxyType.HTTP,
    val username: String? = null,
    val password: String? = null,
    val country: String? = null,
    val countryCode: String? = null,
    val anonymity: AnonymityLevel = AnonymityLevel.UNKNOWN,
    val https: Boolean = false,
    val latencyMs: Long? = null,      // 上次测得延迟
    val downloadKbps: Long? = null,   // 上次测得下载速度
    val speedLevel: SpeedLevel = SpeedLevel.UNKNOWN,
    val source: String? = null,       // 来自哪个代理源
    val lastChecked: Long = 0L,       // 最后检查时间戳
    val workCount: Int = 0,           // 成功次数
    val failCount: Int = 0,           // 失败次数
    val selected: Boolean = false,    // 用户是否选中
    val createdAt: Long = System.currentTimeMillis(),
    // ===== L1-L4 四层验证新增字段 =====
    val validGoogle: Boolean = false,    // L3 HTTPS Google 通过
    /** L4 GitHub 站点验证通过。DB 列名 validYoutube 为历史遗留，语义以本属性为准。 */
    @ColumnInfo(name = "validYoutube") val validGithub: Boolean = false,
    val validFacebook: Boolean = false,  // L4 www.facebook.com 通过
    val lastSitesOk: String = "",        // 逗号分隔，例如 "google,yt,fb"
    val failReason: String? = null,      // 规范化失败原因
    val httpsTunnel: Boolean = true,     // true=支持 HTTPS CONNECT；false=L2通L3败=仅HTTP明文
    // ===== v4：加密节点配置（VMess/Trojan/VLESS/SS）=====
    /** 节点显示名（分享链接 #name / vmess ps） */
    val nodeName: String? = null,
    /** 加密节点完整配置（JSON，供 sing-box 出站；明文代理为 null） */
    val configJson: String? = null,
) : Parcelable {
    fun display(): String = nodeName?.takeIf { it.isNotBlank() } ?: "$host:$port"

    /**
     * 列表标题：把订阅名里的方括号标签摘出去、中西文之间补一个空格。
     *
     * 订阅里常见的名字是「香港D[BGP]」这种写法：方括号里是线路属性，D 是线路代号，
     * 中文和拉丁字母又黏在一起。直接整串显示，标题栏像一段配置字符串；
     * 摘掉标签并在中西文之间留白，得到「香港 D」，属性另起一枚 chip。
     */
    fun displayTitle(): String {
        val raw = nodeName?.takeIf { it.isNotBlank() } ?: return "$host:$port"
        var s = peelTags().first.trim()
        // 中西文之间补空格：香港D -> 香港 D
        s = CJK_LATIN.replace(s, "$1 $2").replace(Regex("\\s{2,}"), " ").trim()
        return s.ifBlank { raw }
    }

    /** 标题里摘出来的属性标签（如 BGP、中转），最多两条，供列表以 chip 呈现 */
    fun displayTags(): List<String> = peelTags().second

    /**
     * 从名字结尾逐段摘方括号标签，返回「去掉标签后的名字」与「按原顺序排好的标签」。
     *
     * 必须一段一段剥：正则一次找到底只会在最后一个 `]` 处匹配，
     * 「日本B【中转】[IEPL]」会只剩 IEPL，标题里仍留着【中转】。
     */
    private fun peelTags(): Pair<String, List<String>> {
        val raw = nodeName?.takeIf { it.isNotBlank() } ?: return "$host:$port" to emptyList()
        var s = raw
        val tags = ArrayList<String>()
        while (tags.size < 2) {
            val m = TRAILING_TAG.find(s) ?: break
            val tag = m.groupValues[1].trim()
            if (tag.isEmpty() || tag.length > 8) break
            tags.add(0, tag)
            s = s.removeRange(m.range).trim()
        }
        return s to tags
    }

    /** 实测下载速度，未测到返回 null（界面据此不显示速度，而不是显示「快」） */
    fun speedText(): String? {
        val k = downloadKbps ?: return null
        if (k <= 0) return null
        return if (k < 1024) "$k KB/s"
        else String.format(java.util.Locale.US, "%.1f MB/s", k / 1024.0)
    }

    /**
     * 真正用来显示的两位地区码，三处（列表、国家筛选、国家选择器）共用这一个。
     *
     * 库里很多老节点是「地区字段为空、名字里写着 香港 / US」的状态：导入路径后来才加了
     * 名称推断，但已入库的旧行不会被重写，于是列表整片显示「地区未知」，而国家筛选里
     * 那些国家一个都点不出来。显示时按名称兜一次底，数字与可选项才对得上。
     */
    fun regionCode(): String? {
        countryCode?.trim()?.uppercase()?.takeIf { it.length == 2 }?.let { return it }
        country?.trim()?.uppercase()?.takeIf { it.length == 2 }?.let { return it }
        nodeName?.let { com.freeproxy.app.discover.CountryInfer.infer(it) }?.let { return it.code }
        return null
    }
    fun successRate(): Double =
        if (workCount + failCount == 0) 0.0
        else workCount.toDouble() / (workCount + failCount)

    /**
     * 是否可尝试连接。
     * 奥卡姆剃刀：用户已选中的代理视为可用，选择即意图，不再用历史失败次数拦截；
     * 未选中的代理按失败次数做弱过滤，阈值就是设置里的「最大失败次数」。
     *
     * 以前这里写死 5：用户把「最大失败次数」改成 8，选路按 8 走、这一层仍按 5 拦，
     * 同一个设置在两处各有一套阈值，界面上的数字就成了摆设。
     */
    fun isUsable(failLimit: Int = DEFAULT_FAIL_LIMIT): Boolean =
        host.isNotBlank() && port in 1..65535 && (failCount < failLimit || selected)

    companion object {
        /** 「最大失败次数」的出厂值，与 ReadyBar.DEFAULT_MAX_FAIL 保持一致 */
        const val DEFAULT_FAIL_LIMIT = 5

        /** 结尾的方括号标签：[BGP]、【中转】、（IEPL），group(1) 为标签正文 */
        private val TRAILING_TAG = Regex("""\s*[\[【（(]\s*([^\[\]【】（）()]{1,12}?)\s*[\]】）)]\s*$""")

        /** 中文紧跟拉丁字母或数字：香港D -> 香港 D */
        private val CJK_LATIN = Regex("""([\u4e00-\u9fa5])([A-Za-z0-9])""")
    }

    /**
     * 浏览器可用 = 能建 HTTPS 隧道（与桌面 `core.store.usable`、Web「HTTPS 可用」同义）。
     *
     * 「能连上」不等于「能上 Google」：公开源里大量节点 TCP 通、http:// 通，
     * 但 CONNECT 被拒（httpsTunnel=false）。这类节点只代理明文 HTTP，
     * 浏览器打不开任何 HTTPS 站点，不能对用户宣称「可用」。
     * 判据要求至少成功过一次（workCount>0），避免「刚导入、从未测」被算作可用。
     */
    fun tunnelReady(): Boolean = lastChecked > 0 && httpsTunnel && workCount > 0

    /** 仅 HTTP：能连、能代理明文 http，但建不了 HTTPS 隧道，浏览器用不了。 */
    fun httpOnly(): Boolean = lastChecked > 0 && !httpsTunnel && workCount > 0

    /**
     * 这条节点实测过、并且确实打开的站点名。
     *
     * 唯一来源是 lastSitesOk 里的站点键，外加「有独立布尔列且为真」的三个预设站。
     * 这里绝不允许出现没测过的站点名：旧界面把 validYoutube 列当作 YouTube 去展示，
     * 而 Android 从来没有探测过 youtube.com（这个列存的是 GitHub 的结论），
     * 于是「只选了 Google」的用户看到节点上写着「可达 Google · YouTube」。
     * 站点名只由真实键推导，键只由探测成功写入 —— 这两句话必须同时成立。
     */
    fun reachedSites(): List<String> {
        val keys = lastSitesOk.split(',').map { it.trim() }.filter { it.isNotEmpty() }
        val out = LinkedHashSet<String>()
        keys.forEach { k ->
            when {
                k == "google" -> out.add("Google")
                k == "youtube" || k == "github" -> out.add("GitHub")
                k == "facebook" -> out.add("Facebook")
                k == "x" -> out.add("X")
                k.startsWith("custom:") -> out.add(k.removePrefix("custom:"))
            }
        }
        if (validGoogle) out.add("Google")
        if (validGithub) out.add("GitHub")
        if (validFacebook) out.add("Facebook")
        return out.toList()
    }
}

/**
 * 连接状态（给VpnService/VPN UI用）
 */
enum class VpnStatus {
    IDLE, CONNECTING, CONNECTED, DISCONNECTING, ERROR
}
