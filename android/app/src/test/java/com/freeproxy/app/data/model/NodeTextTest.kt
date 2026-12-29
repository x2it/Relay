package com.freeproxy.app.data.model

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * 节点卡片文案与语义回归。
 *
 * 三件事必须被钉住：
 *  1. 延迟不等于速度 —— 档位只能由实测下载速度得出，115ms 不许写成「快」；
 *  2. 订阅名里的方括号标签要摘成 chip，中文与拉丁字母之间要有空格；
 *  3. 失败原因类别码必须译成中文，不能把 timeout / code:502 原样印在界面上。
 */
class NodeTextTest {

    private fun node(
        name: String? = null,
        kbps: Long? = null,
        latency: Long? = null,
        fail: String? = null,
    ) = ProxyInfo(
        host = "1.2.3.4",
        port = 8080,
        nodeName = name,
        downloadKbps = kbps,
        latencyMs = latency,
        failReason = fail,
    )

    // ---------------- 速度档位 ----------------

    @Test
    fun speedComesFromDownloadOnly() {
        assertEquals(SpeedLevel.UNKNOWN, SpeedLevel.fromKbps(null))
        assertEquals(SpeedLevel.UNKNOWN, SpeedLevel.fromKbps(0))
        assertEquals(SpeedLevel.SLOW, SpeedLevel.fromKbps(120))
        assertEquals(SpeedLevel.MEDIUM, SpeedLevel.fromKbps(434))
        assertEquals(SpeedLevel.FAST, SpeedLevel.fromKbps(2000))
    }

    @Test
    fun fastLatencyIsNotSpeed() {
        // 115ms 且没有实测速度：不许出现任何「快」的结论
        val p = node(latency = 115, kbps = null)
        assertNull(p.speedText())
    }

    @Test
    fun speedTextReadsAsMeasuredRate() {
        assertEquals("434 KB/s", node(kbps = 434).speedText())
        assertEquals("2.5 MB/s", node(kbps = 2560).speedText())
        assertNull(node(kbps = 0).speedText())
    }

    // ---------------- 名称规范化 ----------------

    @Test
    fun bracketedTagLeavesTitle() {
        assertEquals("香港 D", node(name = "香港D[BGP]").displayTitle())
        assertEquals(listOf("BGP"), node(name = "香港D[BGP]").displayTags())
    }

    @Test
    fun twoTagsAreBothLifted() {
        val p = node(name = "日本B【中转】[IEPL]")
        assertEquals("日本 B", p.displayTitle())
        assertEquals(listOf("中转", "IEPL"), p.displayTags())
    }

    @Test
    fun plainHostKeepsAddress() {
        val p = node()
        assertEquals("1.2.3.4:8080", p.displayTitle())
        assertTrue(p.displayTags().isEmpty())
    }

    @Test
    fun cjkAndLatinGetOneSpace() {
        assertEquals("美国 C", node(name = "美国C").displayTitle())
        // 本来就带空格的不重复加
        assertEquals("美国 C", node(name = "美国 C").displayTitle())
    }

    @Test
    fun nameWithoutTagIsUntouchedApartFromSpacing() {
        assertEquals("新加坡 · 直连", node(name = "新加坡 · 直连").displayTitle())
    }

    // ---------------- 失败原因 ----------------

    @Test
    fun reasonCodesBecomeChinese() {
        assertEquals("连接超时", FailText.of("timeout"))
        assertEquals("连接被重置", FailText.of("reset@21007"))
        assertEquals("站点返回 HTTP 502", FailText.of("code:502"))
        assertEquals("需要认证", FailText.of("auth"))
        assertEquals("证书异常", FailText.of("cert"))
        assertNull(FailText.of("   "))
    }

    @Test
    fun reasonWordPassesThrough() {
        assertEquals("服务器连不上", FailText.of("服务器连不上"))
        assertFalse(FailText.of("服务器连不上")!!.contains("timeout"))
    }

    // ---------------- 站点标记的前提 ----------------

    @Test
    fun httpOnlyNodeCannotClaimSites() {
        val p = ProxyInfo(
            host = "1.2.3.4", port = 80,
            workCount = 1, lastChecked = 1L, httpsTunnel = false,
            validGoogle = true, validGithub = true,
        )
        assertTrue("隧道不通时这些旧标记不可当证据", p.httpOnly())
        assertFalse("隧道不通却宣布可达三站是自相矛盾", p.tunnelReady())
    }
}
