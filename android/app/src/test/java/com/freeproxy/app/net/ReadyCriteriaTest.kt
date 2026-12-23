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
}
