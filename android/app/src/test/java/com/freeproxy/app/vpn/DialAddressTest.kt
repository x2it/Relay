package com.freeproxy.app.vpn

import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * 回归测试：出站拨号必须优先 IPv4。
 *
 * 真机现场（Android 17 / OPPO PHY110，3.6.0）：
 *
 * ```
 * outbound/vless[n_0]: outbound connection to dns.google:443
 * ERROR open connection to dns.google:443 using outbound/vless[n_0]:
 *   read tcp [240e:...]:48526->[2406:da18:...]:8443: read: connection reset by peer
 * ```
 *
 * 系统解析器把节点域名的 IPv6 排在前面，内核照着连 IPv6，500~600ms 后被 RST，
 * 于是「隧道已连接」但所有网页都打不开。这组用例把「有 IPv4 就用 IPv4」钉住，
 * 同时保证用户手填的 IP（含 IPv6 字面量）不被改写。
 */
class DialAddressTest {

    private val original = DialAddress.resolver

    @After
    fun tearDown() {
        DialAddress.resolver = original
        DialAddress.clearCache()
    }

    private fun resolverOf(vararg addrs: String) {
        DialAddress.resolver = { addrs.toList() }
        DialAddress.clearCache()
    }

    @Test
    fun `域名解析出 IPv6 在前时仍取 IPv4`() {
        resolverOf("2406:da18:1461:ce00:967:888b:6cad:5827", "47.129.199.57", "18.141.206.153")
        assertEquals("47.129.199.57", DialAddress.forDial("sgp02.example.com"))
    }

    @Test
    fun `只有 IPv6 时保持域名交给内核`() {
        resolverOf("2406:da18:1461:ce00:967:888b:6cad:5827")
        assertEquals("sgp02.example.com", DialAddress.forDial("sgp02.example.com"))
    }

    @Test
    fun `解析失败时保持域名`() {
        DialAddress.resolver = { throw java.net.UnknownHostException("no dns") }
        DialAddress.clearCache()
        assertEquals("broken.example.com", DialAddress.forDial("broken.example.com"))
    }

    @Test
    fun `IPv4 字面量原样返回且不做解析`() {
        DialAddress.resolver = { throw AssertionError("字面量不应触发解析") }
        DialAddress.clearCache()
        assertEquals("1.2.3.4", DialAddress.forDial("1.2.3.4"))
    }

    @Test
    fun `IPv6 字面量原样返回`() {
        DialAddress.resolver = { throw AssertionError("字面量不应触发解析") }
        DialAddress.clearCache()
        assertEquals("2406:da18::1", DialAddress.forDial("2406:da18::1"))
    }

    @Test
    fun `带方括号的 IPv6 去掉括号`() {
        assertEquals("2406:da18::1", DialAddress.forDial("[2406:da18::1]"))
    }

    @Test
    fun `IP 字面量判定覆盖边界`() {
        assertTrue(DialAddress.isIpLiteral("1.2.3.4"))
        assertTrue(DialAddress.isIpLiteral("::1"))
        assertTrue(!DialAddress.isIpLiteral("1.2.3"))
        assertTrue(!DialAddress.isIpLiteral("256.1.1.1"))
        assertTrue(!DialAddress.isIpLiteral("example.com"))
        assertTrue(!DialAddress.isIpLiteral(""))
    }

    @Test
    fun `结果被缓存`() {
        var calls = 0
        DialAddress.resolver = { calls++; listOf("9.9.9.9") }
        DialAddress.clearCache()
        DialAddress.forDial("cache.example.com")
        DialAddress.forDial("cache.example.com")
        assertEquals(1, calls)
        assertEquals("9.9.9.9", DialAddress.cached("cache.example.com"))
    }
}
