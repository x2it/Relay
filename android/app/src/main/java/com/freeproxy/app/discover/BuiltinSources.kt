package com.freeproxy.app.discover

import com.freeproxy.app.data.model.ProxyType

/**
 * 一个代理源：定义从 URL 抓取并解析出 ProxyInfo 列表
 */
data class ProxySource(
    val name: String,
    val url: String,
    val format: Format = Format.AUTO,
    val schemeHint: ProxyType? = null,
    val timeoutMs: Int = 15_000,
    val enabled: Boolean = true,
    val mirrors: List<String> = emptyList(),
    val category: Category = Category.B, // A=JSON原生API, B=GitHub RAW, C=HTML表, D=TXT/CSV镜像池, E=订阅(share-link/Base64)
) {
    enum class Format { AUTO, JSON, PLAIN, CSV, HTML, CLASH }
    enum class Category { A, B, C, D, E, CUSTOM }
}

/**
 * GitHub RAW URL 镜像工厂：把 raw.githubusercontent.com 的 URL 转成两个镜像
 * （fastgit / ghproxy.com 已停服，换用存活的 gh 前缀镜像）
 * mirrors[0] = gh-proxy.com 前缀包装
 * mirrors[1] = ghfast.top 前缀包装
 */
private fun ghMirrors(url: String): List<String> {
    val origin = "https://raw.githubusercontent.com/"
    if (!url.startsWith(origin)) return emptyList()
    val suffix = url.removePrefix(origin) // USER/REPO/BRANCH/PATH
    return listOf(
        "https://gh-proxy.com/https://raw.githubusercontent.com/$suffix",
        "https://ghfast.top/https://raw.githubusercontent.com/$suffix",
    )
}

/**
 * 内置的公开免费代理源（36 个，与桌面端 config.DEFAULT_SOURCES 一一对应）。
 * 2026-12 实测审计后已剔除超时/404/零产出/极低产源，避免无效等待与池子膨胀。
 * A: JSON/API 原生源
 * B: GitHub RAW（HTTP/HTTPS/SOCKS4/SOCKS5）
 * D: TXT/CSV 镜像池
 * E: 订阅源（分享链接 / Base64 → ShareLinkParser 解析为 VMess/Trojan/VLESS/SS）
 */
object BuiltinSources {

    private const val GH = "https://raw.githubusercontent.com/"

    private fun ghPlain(name: String, suffix: String, type: ProxyType) = ProxySource(
        name = name,
        url = GH + suffix,
        format = ProxySource.Format.PLAIN,
        schemeHint = type,
        category = ProxySource.Category.B,
        timeoutMs = 20_000,
        mirrors = ghMirrors(GH + suffix),
    )

    private fun ghSub(name: String, suffix: String) = ProxySource(
        name = name,
        url = GH + suffix,
        format = ProxySource.Format.AUTO,
        category = ProxySource.Category.E,
        timeoutMs = 25_000,
        mirrors = ghMirrors(GH + suffix),
    )

    val default: List<ProxySource> = buildList {

        // ============== A 类：JSON/API 源 (1) ==============
        add(
            ProxySource(
                name = "proxy-list.download HTTP",
                url = "https://www.proxy-list.download/api/v1/get?type=http",
                format = ProxySource.Format.PLAIN,
                schemeHint = ProxyType.HTTP,
                category = ProxySource.Category.A,
            )
        )

        // ============== B 类：GitHub RAW (24) ==============
        add(ghPlain("github/TheSpeedX HTTP", "TheSpeedX/PROXY-List/master/http.txt", ProxyType.HTTP))
        add(ghPlain("github/TheSpeedX SOCKS4", "TheSpeedX/PROXY-List/master/socks4.txt", ProxyType.SOCKS4))
        add(ghPlain("github/TheSpeedX SOCKS5", "TheSpeedX/PROXY-List/master/socks5.txt", ProxyType.SOCKS5))
        add(ghPlain("github/ShiftyTR HTTP", "ShiftyTR/Proxy-List/master/http.txt", ProxyType.HTTP))
        add(ghPlain("github/ShiftyTR HTTPS", "ShiftyTR/Proxy-List/master/https.txt", ProxyType.HTTPS))
        add(ghPlain("github/hookzof SOCKS5", "hookzof/socks5_list/master/proxy.txt", ProxyType.SOCKS5))
        add(ghPlain("github/clarketm", "clarketm/proxy-list/master/proxy-list-raw.txt", ProxyType.HTTP))
        add(ghPlain("github/monosans HTTP", "monosans/proxy-list/main/proxies/http.txt", ProxyType.HTTP))
        add(ghPlain("github/monosans SOCKS4", "monosans/proxy-list/main/proxies/socks4.txt", ProxyType.SOCKS4))
        add(ghPlain("github/monosans SOCKS5", "monosans/proxy-list/main/proxies/socks5.txt", ProxyType.SOCKS5))
        add(ghPlain("github/prxchk HTTP", "prxchk/proxy-list/main/http.txt", ProxyType.HTTP))
        add(ghPlain("github/prxchk SOCKS4", "prxchk/proxy-list/main/socks4.txt", ProxyType.SOCKS4))
        add(ghPlain("github/prxchk SOCKS5", "prxchk/proxy-list/main/socks5.txt", ProxyType.SOCKS5))
        add(ghPlain("github/jetkai HTTP", "jetkai/proxy-list/main/online-proxies/txt/proxies-http.txt", ProxyType.HTTP))
        add(ghPlain("github/jetkai SOCKS4", "jetkai/proxy-list/main/online-proxies/txt/proxies-socks4.txt", ProxyType.SOCKS4))
        add(ghPlain("github/jetkai SOCKS5", "jetkai/proxy-list/main/online-proxies/txt/proxies-socks5.txt", ProxyType.SOCKS5))
        add(ghPlain("github/ALIILAPRO HTTP", "ALIILAPRO/Proxy/main/http.txt", ProxyType.HTTP))
        add(ghPlain("github/zloi-user HTTP", "zloi-user/hideip.me/main/http.txt", ProxyType.HTTP))
        add(ghPlain("github/zloi-user HTTPS", "zloi-user/hideip.me/main/https.txt", ProxyType.HTTPS))
        add(ghPlain("github/zloi-user SOCKS4", "zloi-user/hideip.me/main/socks4.txt", ProxyType.SOCKS4))
        add(ghPlain("github/zloi-user SOCKS5", "zloi-user/hideip.me/main/socks5.txt", ProxyType.SOCKS5))
        add(ghPlain("github/roosterkid HTTPS", "roosterkid/openproxylist/main/HTTPS_RAW.txt", ProxyType.HTTPS))
        add(ghPlain("github/vakhov HTTP", "vakhov/fresh-proxy-list/master/http.txt", ProxyType.HTTP))
        add(ghPlain("github/vakhov SOCKS5", "vakhov/fresh-proxy-list/master/socks5.txt", ProxyType.SOCKS5))

        // ============== D 类：TXT/CSV 镜像池 (2) ==============
        add(
            ProxySource(
                name = "openproxylist.xyz HTTP",
                url = "https://openproxylist.xyz/http.txt",
                format = ProxySource.Format.PLAIN,
                schemeHint = ProxyType.HTTP,
                category = ProxySource.Category.D,
            )
        )
        add(
            ProxySource(
                name = "openproxylist.xyz SOCKS5",
                url = "https://openproxylist.xyz/socks5.txt",
                format = ProxySource.Format.PLAIN,
                schemeHint = ProxyType.SOCKS5,
                category = ProxySource.Category.D,
            )
        )

        // ============== E 类：订阅源（分享链接/Base64 → VMess/Trojan/VLESS/SS） ==============
        add(ghSub("sub/haiwanai 每日实测", "haiwanai/free-nodes/main/sub.yaml"))
        add(ghSub("sub/anaer", "anaer/Sub/main/clash.yaml"))
        add(ghSub("sub/ermaozi", "ermaozi/get_subscribe/main/subscribe/v2ray.txt"))
        add(ghSub("sub/ALIILAPRO", "ALIILAPRO/v2rayNG-Config/main/sub.txt"))
        add(ghSub("sub/mahdibland", "mahdibland/ShadowsocksAggregator/master/Eternity"))
        add(ghSub("sub/roosterkid", "roosterkid/openproxylist/main/V2RAY_RAW.txt"))
        add(ghSub("sub/NoMoreWalls", "peasoft/NoMoreWalls/master/list.txt"))
        add(ghSub("sub/V2RayAggregator", "mahdibland/V2RayAggregator/master/sub/sub_merge.txt"))
        add(
            ProxySource(
                name = "sub/v2rayfree.cc",
                url = "https://v2rayfree.cc/sub/clash.yaml",
                format = ProxySource.Format.AUTO,
                category = ProxySource.Category.E,
                timeoutMs = 25_000,
            )
        )
    }

    /**
     * 按 category 分组统计，方便调试
     */
    fun stats(): Map<ProxySource.Category, Int> {
        val result = mutableMapOf<ProxySource.Category, Int>()
        for (c in ProxySource.Category.values()) result[c] = 0
        for (s in default) result[s.category] = (result[s.category] ?: 0) + 1
        return result
    }
}
