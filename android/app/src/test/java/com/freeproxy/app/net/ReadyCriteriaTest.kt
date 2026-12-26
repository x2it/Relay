package com.freeproxy.app.net

import com.freeproxy.app.data.model.ProxyInfo
import com.freeproxy.app.data.model.ProxyType
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class ReadyCriteriaTest {

    @Test
    fun defaultBarIsGooglePreset() {
        val bar = ReadyBar()
        assertEquals(TargetSite.GOOGLE, bar.site)
        assertEquals("https://www.google.com/", bar.targetUrl)
        assertEquals(200L, bar.minKbps)
        assertEquals(2, bar.needCount)
        assertEquals("google", bar.targetKey)
    }

    @Test
    fun githubReplacesYoutube() {
        val bar = ReadyBar(site = TargetSite.GITHUB)
        assertEquals("https://github.com/", bar.targetUrl)
        assertEquals("github", bar.targetKey)
        assertFalse(TargetSite.values().any { it.name == "YOUTUBE" })
    }

    @Test
    fun customUrlIsFirstClassTarget() {
        val bar = ReadyBar(
            site = TargetSite.CUSTOM,
            url = "https://example.org/login",
        ).normalized()
        assertEquals("https://example.org/login", bar.targetUrl)
        assertEquals("custom:example.org", bar.targetKey)

        val node = ProxyInfo(
            host = "1.2.3.4", port = 443, type = ProxyType.VLESS,
            latencyMs = 600, downloadKbps = 1500,
            lastSitesOk = "custom:example.org",
        )
        assertTrue(node.reaches(bar))
        assertTrue(node.meetsBar(bar))

        val slow = node.copy(downloadKbps = 50)
        assertFalse(slow.meetsBar(bar))
    }

    @Test
    fun untestedSpeedDoesNotDisqualify() {
        // 网页小样测速噪声大：未测速（null / 0）不淘汰，已实测明显慢的才淘汰
        val bar = ReadyBar()
        val noSpeed = ProxyInfo(
            host = "1.2.3.4", port = 443, type = ProxyType.VLESS,
            latencyMs = 300, downloadKbps = null,
            validGoogle = true,
        )
        assertTrue(noSpeed.meetsBar(bar))

        val zeroSpeed = noSpeed.copy(downloadKbps = 0)
        assertTrue(zeroSpeed.meetsBar(bar))

        val slow = noSpeed.copy(downloadKbps = 50)
        assertFalse(slow.meetsBar(bar))

        val fast = noSpeed.copy(downloadKbps = 800)
        assertTrue(fast.meetsBar(bar))
    }

    @Test
    fun latencyAndSiteAreHardGates() {
        val bar = ReadyBar()
        // 未验证站点可达 → 不达标
        val noReach = ProxyInfo(
            host = "1.2.3.4", port = 443, type = ProxyType.VLESS,
            latencyMs = 300, downloadKbps = 1000,
        )
        assertFalse(noReach.meetsBar(bar))
        // 超延迟上限 → 不达标（默认上限 3000ms，与桌面「最大延迟」同值）
        val tooSlow = ProxyInfo(
            host = "1.2.3.4", port = 443, type = ProxyType.VLESS,
            latencyMs = 3200, downloadKbps = 1000,
            validGoogle = true,
        )
        assertFalse(tooSlow.meetsBar(bar))
        val justInTime = tooSlow.copy(latencyMs = 3000)
        // 正好等于上限要放行，边界不能两头卡
        assertTrue(justInTime.meetsBar(bar))
    }

    @Test
    fun failStreakDisqualifiesEvenIfFast() {
        // 失败次数到门槛的节点不再入选：200ms 但反复连不上，只会让「已连接」变成反复掉线
        val bar = ReadyBar(maxFail = 5)
        val flaky = ProxyInfo(
            host = "1.2.3.4", port = 443, type = ProxyType.VLESS,
            latencyMs = 200, downloadKbps = 900,
            validGoogle = true, failCount = 5,
        )
        assertTrue(flaky.reaches(bar))
        assertFalse(flaky.meetsBar(bar))
        assertTrue(flaky.copy(failCount = 4).meetsBar(bar))
    }

    @Test
    fun describeMentionsEveryGate() {
        val text = ReadyBar(site = TargetSite.GOOGLE, maxFail = 7).describe()
        assertTrue(text.contains("延迟"))
        assertTrue(text.contains("速度"))
        assertTrue(text.contains("失败 ≥ 7"))
    }
}
