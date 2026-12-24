package com.freeproxy.app.data.model

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * 订阅地址脱敏与命名：订阅地址里的 token 等同密码（docs/15 隐私要求），
 * 界面上只允许露出域名与末段文件名。
 */
class SubscriptionMaskTest {

    @Test
    fun masksTokenInQuery() {
        val masked = SubscriptionEntity.maskUrl(
            "https://203.0.113.10:1000/config?token=abcdefghijklmnopqrstuvwxyz012345&flag=clash"
        )
        assertFalse(masked.contains("abcdefghijklmnopqrstuvwxyz012345"))
        assertTrue(masked.startsWith("https://203.0.113.10:1000"))
    }

    @Test
    fun masksTokenInPath() {
        val masked = SubscriptionEntity.maskUrl(
            "https://sub.example.com/api/v1/subscription-9f8e7d6c5b4a"
        )
        assertFalse(masked.contains("9f8e7d6c5b4a"))
        assertTrue(masked.startsWith("https://sub.example.com"))
    }

    @Test
    fun keepsShortLocalUrlReadable() {
        assertEquals(
            "http://127.0.0.1:8899/sub.txt",
            SubscriptionEntity.maskUrl("http://127.0.0.1:8899/sub.txt"),
        )
    }

    @Test
    fun guessesNameFromFileNameThenHost() {
        assertEquals("sub", SubscriptionEntity.guessName("https://a.com/link/sub.txt"))
        assertEquals("subscribe", SubscriptionEntity.guessName("https://example.com/api/v1/subscribe"))
        // 没有任何路径时退回域名，不编造名字
        assertEquals("example.com", SubscriptionEntity.guessName("https://example.com"))
    }
}
