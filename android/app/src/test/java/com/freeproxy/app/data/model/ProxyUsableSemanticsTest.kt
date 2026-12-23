package com.freeproxy.app.data.model

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * 「可用」= 能建 HTTPS 隧道（与桌面 core.store.usable、Web「HTTPS 可用」同义）。
 * 公开源里大量节点 TCP 通、http 通、CONNECT 被拒——它们不能算可用。
 */
class ProxyUsableSemanticsTest {

    private fun p(
        httpsTunnel: Boolean,
        workCount: Int = 1,
        lastChecked: Long = 1_700_000_000_000L,
    ) = ProxyInfo(
        host = "1.2.3.4",
        port = 8080,
        httpsTunnel = httpsTunnel,
        workCount = workCount,
        lastChecked = lastChecked,
    )

    @Test
    fun tunnelPassedIsUsable() {
        assertTrue(p(httpsTunnel = true).tunnelReady())
        assertFalse(p(httpsTunnel = true).httpOnly())
    }

    @Test
    fun httpOnlyIsNotUsable() {
        val onlyHttp = p(httpsTunnel = false)
        assertFalse(onlyHttp.tunnelReady())
        assertTrue(onlyHttp.httpOnly())
        // 仅 HTTP 仍然「可尝试连接」，但不可宣称可用
        assertTrue(onlyHttp.isUsable())
    }

    @Test
    fun neverCheckedIsNeither() {
        val fresh = p(httpsTunnel = true, workCount = 0, lastChecked = 0L)
        assertFalse(fresh.tunnelReady())
        assertFalse(fresh.httpOnly())
    }
}
