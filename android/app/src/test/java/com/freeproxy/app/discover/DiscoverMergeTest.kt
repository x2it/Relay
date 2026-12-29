package com.freeproxy.app.discover

import com.freeproxy.app.data.model.ProxyInfo
import com.freeproxy.app.data.model.ProxyType
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * 抓取收尾合并逻辑回归：去重、有效性过滤与单次上限截断。
 * 公开源动辄返回数千条，收尾阶段若不去重/不设上限，
 * 批量入库与列表重排会叠加撑爆内存并导致闪退。
 */
class DiscoverMergeTest {

    private fun proxy(
        host: String,
        port: Int = 8080,
        type: ProxyType = ProxyType.HTTP,
        source: String = "public",
        workCount: Int = 0,
    ) = ProxyInfo(host = host, port = port, type = type, source = source, workCount = workCount)

    @Test
    fun dedupByHostPortAndFilterInvalid() {
        val results = listOf(
            listOf(
                proxy("1.1.1.1", 8080),
                proxy("1.1.1.1", 8080, type = ProxyType.SOCKS5), // 同 host:port，唯一索引冲突
                proxy("", 8080),
                proxy("2.2.2.2", 0),
                proxy("3.3.3.3", 70000),
            ),
            listOf(
                proxy("1.1.1.1", 8081),
                proxy("1.1.1.1", 8080), // 跨源重复
            ),
        )
        val (merged, truncated, _) = ProxyDiscoverer.mergeResults(results)
        assertEquals(0, truncated)
        assertEquals(2, merged.size)
        assertEquals(setOf("1.1.1.1:8080", "1.1.1.1:8081"), merged.map { "${it.host}:${it.port}" }.toSet())
    }

    @Test
    fun limitKeepsEncryptedAndVerifiedFirst() {
        val results = listOf(
            (1..10).map { proxy("plain$it.example", 8080) },
            listOf(
                proxy("subscribed.example", 443, type = ProxyType.VLESS, source = "sub:own"),
                proxy("verified.example", 8080, workCount = 3),
            ),
        )
        val (merged, truncated, _) = ProxyDiscoverer.mergeResults(results, limit = 3)
        assertEquals(9, truncated)
        assertEquals(3, merged.size)
        assertTrue("加密节点必须优先保留", merged.any { it.host == "subscribed.example" })
        assertTrue("已验证节点必须优先保留", merged.any { it.host == "verified.example" })
    }

    @Test
    fun emptyAndExactLimit() {
        val (empty, cut0, _) = ProxyDiscoverer.mergeResults(emptyList())
        assertEquals(0, empty.size)
        assertEquals(0, cut0)

        val items = (1..5).map { proxy("h$it.example") }
        val (exact, cut1, _) = ProxyDiscoverer.mergeResults(listOf(items), limit = 5)
        assertEquals(5, exact.size)
        assertEquals(0, cut1)
    }

    @Test
    fun dropsReservedAndPortScanHosts() {
        val results = listOf(
            listOf(
                proxy("192.168.1.9", 8080),              // 保留地址，抓回来等于扫内网
                proxy("10.0.0.5", 3128),
                proxy("1.1.1.1", 8080),
            ),
            (1..(ProxyDiscoverer.MAX_PORTS_PER_HOST + 1)).map { proxy("9.9.9.9", 8000 + it) },
        )
        val (merged, _, fanout) = ProxyDiscoverer.mergeResults(results)
        assertEquals(setOf("1.1.1.1:8080"), merged.map { "${it.host}:${it.port}" }.toSet())
        assertEquals(1, fanout)
    }

    @Test
    fun shareLinkNameIsUrlDecoded() {
        val link = "vless://12345678-1234-1234-1234-123456789abc@1.2.3.4:443" +
            "?encryption=none&security=tls#US%20East%20%F0%9F%87%A8%F0%9F%87%BA"
        val node = ShareLinkParser.parse(link)
        assertEquals("US East 🇨🇺", node?.nodeName)

        // 截断的 percent-encoded emoji 不应留下替换字符乱码
        val truncated = "vless://12345678-1234-1234-1234-123456789abc@1.2.3.4:443" +
            "?encryption=none&security=tls#HK%20%F0%9F%87%A8%F0%"
        val name = ShareLinkParser.parse(truncated)?.nodeName.orEmpty()
        assertFalse("不应包含替换字符", name.contains('\uFFFD'))
        assertFalse("不应残留百分号编码", name.contains('%'))
    }
}
