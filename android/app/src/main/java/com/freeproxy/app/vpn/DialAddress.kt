package com.freeproxy.app.vpn

import java.net.Inet4Address
import java.net.InetAddress
import java.util.concurrent.ConcurrentHashMap

/**
 * 出站拨号地址：域名落成 IPv4 字面量。
 *
 * ## 为什么需要这一层
 *
 * 设备普遍 IPv4/IPv6 双栈，Android 的系统解析器按 RFC 6724 把 IPv6 排在前面。
 * 我们观察到的真机日志是：
 *
 * ```
 * outbound/vless[n_0]: outbound connection to dns.google:443
 * ERROR connection: open connection to dns.google:443 using outbound/vless[n_0]:
 *   read tcp [240e:...]:48526->[2406:da18:...]:8443: read: connection reset by peer
 * ```
 *
 * 即：**到节点的 IPv6 路径在 500~600ms 后统一被 RST**，于是内核里所有出站
 * 一起失败，界面显示「隧道已连接」、测速也「可用」，但浏览器里是
 * 「你没有联网」。故障点不在 TUN、不在 DNS 劫持，而在「连哪个地址」。
 *
 * 这里只改「连哪」：有 IPv4 就用 IPv4，没有才把域名交回内核。
 * SNI / `Host` 头仍用原域名，TLS 与 Reality 校验完全不受影响。
 *
 * ## 为什么放在 App 侧而不是内核配置里
 *
 * 内核的 `dns.servers: [{type: local}]` 用的是系统解析器，
 * `dns.strategy: prefer_ipv4` 对系统解析器的返回顺序**不生效**（它只约束
 * 内核自己的 DNS 上游）。而让内核改用 DoH 上游解析节点域名，会形成
 * 「解析节点域名 → 需要代理 → 需要解析节点域名」的循环。
 * App 进程里解析一次、落成字面量，既不循环，也不受系统 IPv6 偏好影响。
 */
internal object DialAddress {

    /**
     * 解析硬超时。
     *
     * 真机事故：一条节点的主机名解析卡在系统解析器里，验证任务停在「解析」这一步，
     * 进度停在 0/39 不动，任务因此永不结束，busy 一直为真，点什么都像没反应，
     * 只能大退。解析必须有自己的时限，超时就退回原域名交给内核处理。
     */
    private const val RESOLVE_TIMEOUT_MS = 3_000L

    private val resolverPool = java.util.concurrent.Executors.newFixedThreadPool(2) { r ->
        Thread(r, "relay-dns").apply { isDaemon = true }
    }

    /** 域名 → 拨号地址。同一进程内域名解析结果基本不变，缓存避免每个 outbound 都解析一次。 */
    private val cache = ConcurrentHashMap<String, String>()

    /** 可注入，便于单测不依赖真实 DNS。返回该域名的全部地址（IPv4/IPv6 混排）。 */
    @Volatile
    internal var resolver: (String) -> List<String> = { host ->
        InetAddress.getAllByName(host).mapNotNull { it.hostAddress?.substringBefore('%') }
    }

    /**
     * 返回用于 `server` 字段的地址。
     *
     * - 已是 IP 字面量：原样返回（用户手填 IP 时不做任何猜测）。
     * - 有 IPv4：返回第一个 IPv4。
     * - 只有 IPv6：返回域名，交给内核按自己的策略处理（不在这里硬塞 IPv6）。
     */
    fun forDial(host: String): String {
        val h = host.trim().removePrefix("[").removeSuffix("]")
        if (h.isEmpty()) return host
        if (isIpLiteral(h)) return h
        cache[h]?.let { return it }
        val resolved = resolveWithTimeout(h)
        // 解析失败（超时）不写缓存：下轮还能再试，不至于把一次网络抖动固化成本进程的死地址
        if (resolved != h) cache[h] = resolved
        return resolved
    }

    private fun resolveWithTimeout(host: String): String = runCatching {
        resolverPool.submit<String> { resolvePreferred(host) }
            .get(RESOLVE_TIMEOUT_MS, java.util.concurrent.TimeUnit.MILLISECONDS)
    }.getOrDefault(host)

    private fun resolvePreferred(host: String): String = runCatching {
        val all = resolver(host)
        all.firstOrNull { isIpv4Literal(it) } ?: host
    }.getOrDefault(host)

    /** 是否 IP 字面量（IPv4 点分十进制或 IPv6 冒号形式）。 */
    internal fun isIpLiteral(value: String): Boolean {
        val h = value.trim().removePrefix("[").removeSuffix("]")
        if (h.isEmpty()) return false
        if (h.contains(':')) return h.all { it.isDigit() || it in "abcdefABCDEF:." }
        return isIpv4Literal(h)
    }

    private fun isIpv4Literal(value: String): Boolean {
        val h = value.trim()
        val parts = h.split('.')
        if (parts.size != 4) return false
        return parts.all { p ->
            p.isNotEmpty() && p.length <= 3 && p.all(Char::isDigit) && p.toInt() in 0..255
        }
    }

    /** 便于测试与诊断：返回「域名 → 实际拨号地址」，未命中缓存返回 null。 */
    internal fun cached(host: String): String? = cache[host.trim().removePrefix("[").removeSuffix("]")]

    internal fun clearCache() = cache.clear()

    /** 单测用：判断某字符串确实是 IPv4 字面量。 */
    internal fun looksIpv4(value: String): Boolean = isIpv4Literal(value)

    /** 单测用：确认走的是 Inet4Address 分支（避免依赖字符串判断的边界情况）。 */
    internal fun isInet4(address: String): Boolean = runCatching {
        InetAddress.getByName(address) is Inet4Address
    }.getOrDefault(false)
}
