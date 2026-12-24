package com.freeproxy.app.vpn

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.net.InetAddress

/**
 * sing-box LocalDNSTransport 地址过滤单测。
 *
 * 对应 v1.14.3 platformTransport.Exchange 的同步契约：Go 侧以 "ip4"/"ip6"
 * 请求 A/AAAA，Java 侧必须在返回前给出该族的地址字符串（每行一个，供
 * ExchangeContext.Success 用 "\n" 分隔解析）。过滤错族或漏掉地址都会让
 * 内核判定「域名无解析结果」→ 节点全判无效。
 */
class SingBoxDnsTest {

    private val v4a: InetAddress = InetAddress.getByAddress(byteArrayOf(1, 2, 3, 4))
    private val v4b: InetAddress =
        InetAddress.getByAddress(byteArrayOf(64, 118, 131.toByte(), 28))
    private val v6: InetAddress = InetAddress.getByAddress(
        byteArrayOf(
            0x24, 0x06, 0x0d, 0xa0.toByte(), 0, 0, 0, 0,
            0, 0, 0, 0, 0, 0, 0, 0x01,
        )
    )

    @Test
    fun ip4QueryReturnsOnlyIpv4() {
        val out = SingBoxManager.filterAddresses("ip4", arrayOf(v4a, v6, v4b))
        assertEquals(listOf("1.2.3.4", "64.118.131.28"), out)
        assertTrue(out.none { it.contains(':') })
    }

    @Test
    fun ip6QueryReturnsOnlyIpv6() {
        val out = SingBoxManager.filterAddresses("ip6", arrayOf(v4a, v6))
        assertEquals(1, out.size)
        assertTrue(out[0].contains(":"))
        assertTrue(out.none { it.contains('.') })
    }

    @Test
    fun unknownNetworkReturnsAllFamilies() {
        val out = SingBoxManager.filterAddresses("", arrayOf(v4a, v6))
        assertEquals(2, out.size)
        assertTrue(out.contains("1.2.3.4"))
        assertTrue(out.any { it.contains(':') })
    }

    @Test
    fun emptyResultJoinsToEmptyString() {
        // 名字存在但无该族记录：必须返回空列表 → joinToString 得 ""（NOERROR 空应答）
        val out = SingBoxManager.filterAddresses("ip6", arrayOf(v4a))
        assertEquals(emptyList<String>(), out)
        assertEquals("", out.joinToString("\n"))
    }

    @Test
    fun noScopeSuffixInIpv6() {
        val out = SingBoxManager.filterAddresses("ip6", arrayOf(v6))
        assertTrue(out.isNotEmpty())
        assertTrue(out.all { !it.contains('%') })
    }
}
