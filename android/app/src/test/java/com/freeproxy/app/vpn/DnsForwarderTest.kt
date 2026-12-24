package com.freeproxy.app.vpn

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * DNS 分流与 SERVFAIL 构造的纯函数单测。
 * 覆盖「国内域名走国内 DoH、被污染域名绝不回退国内解析」的判定基础。
 */
class DnsForwarderTest {

    @Test
    fun cnDomainsAreDetected() {
        assertTrue(DnsForwarder.isCnDomain("www.baidu.com."))
        assertTrue(DnsForwarder.isCnDomain("mail.qq.com."))
        assertTrue(DnsForwarder.isCnDomain("taobao.com."))
        assertTrue(DnsForwarder.isCnDomain("anything.cn."))
        assertTrue(DnsForwarder.isCnDomain("news.sina.com.cn."))
        assertTrue(DnsForwarder.isCnDomain("1.2.3.4.in-addr.arpa."))
        assertTrue(DnsForwarder.isCnDomain("printer.local."))
        // 大小写不敏感
        assertTrue(DnsForwarder.isCnDomain("WWW.BAIDU.COM."))
    }

    @Test
    fun pollutedDomainsMustNotUseCnDns() {
        // 被污染/被墙目标必须走代理 DoH，判定为「非国内域名」
        assertFalse(DnsForwarder.isCnDomain("www.google.com."))
        assertFalse(DnsForwarder.isCnDomain("github.com."))
        assertFalse(DnsForwarder.isCnDomain("www.facebook.com."))
        assertFalse(DnsForwarder.isCnDomain("youtube.com."))
        assertFalse(DnsForwarder.isCnDomain("example.org."))
        // 前缀相似但不是国内域
        assertFalse(DnsForwarder.isCnDomain("notbaidu.com."))
    }

    @Test
    fun servfailCarriesQueryIdAndRcode2() {
        // 构造一个最小 DNS 查询：ID=0x1234，RD=1，QDCOUNT=1，question= a.cn A
        val qname = byteArrayOf(
            1, 'a'.code.toByte(), 2, 'c'.code.toByte(), 'n'.code.toByte(), 0,
        )
        val query = ByteArray(12 + qname.size + 4)
        query[0] = 0x12; query[1] = 0x34
        query[2] = 0x01; query[3] = 0x00 // RD=1
        query[5] = 1 // QDCOUNT=1
        System.arraycopy(qname, 0, query, 12, qname.size)
        val qEnd = 12 + qname.size
        query[qEnd] = 0; query[qEnd + 1] = 1 // QTYPE=A
        query[qEnd + 2] = 0; query[qEnd + 3] = 1 // QCLASS=IN

        val resp = DnsForwarder.buildServfail(query)
        assertEquals(query.size, resp.size)
        // ID 保留
        assertEquals(0x12, resp[0].toInt() and 0xFF)
        assertEquals(0x34, resp[1].toInt() and 0xFF)
        val flags = ((resp[2].toInt() and 0xFF) shl 8) or (resp[3].toInt() and 0xFF)
        assertEquals(1, (flags shr 15) and 1)   // QR=1
        assertEquals(1, (flags shr 7) and 1)    // RA=1
        assertEquals(2, flags and 0xF)          // RCODE=SERVFAIL
        // 计数清零（QDCOUNT 保留 1）
        assertEquals(1, resp[5].toInt() and 0xFF)
        assertEquals(0, resp[7].toInt() and 0xFF)
        assertEquals(0, resp[9].toInt() and 0xFF)
        assertEquals(0, resp[11].toInt() and 0xFF)
    }

    @Test
    fun parseQueryReadsQnameAndType() {
        val qname = byteArrayOf(
            6, 'g'.code.toByte(), 'o'.code.toByte(), 'o'.code.toByte(),
            'g'.code.toByte(), 'l'.code.toByte(), 'e'.code.toByte(),
            3, 'c'.code.toByte(), 'o'.code.toByte(), 'm'.code.toByte(), 0,
        )
        val query = ByteArray(12 + qname.size + 4)
        query[5] = 1 // QDCOUNT=1
        System.arraycopy(qname, 0, query, 12, qname.size)
        val qEnd = 12 + qname.size
        query[qEnd] = 0; query[qEnd + 1] = 1 // A

        val parsed = DnsForwarder.parseQuery(query)
        assertEquals("google.com.", parsed?.first)
        assertEquals(1, parsed?.second)
    }
}
