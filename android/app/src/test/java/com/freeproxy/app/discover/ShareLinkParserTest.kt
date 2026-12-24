package com.freeproxy.app.discover

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * 分享链接解析回归。
 *
 * 背景：订阅文本里的 vless:// 节点经 ShareLinkParser 入库，
 * 其 configJson 必须与 SingBoxManager.buildVless 读取的键
 * （reality / publicKey / shortId）严格对齐——丢一段 Reality 参数，
 * 付费节点就会全部 TLS 握手失败，表现是「可用 0、连上没流量」。
 */
class ShareLinkParserTest {

    private fun cfgOf(link: String): JSONObject {
        val node = ShareLinkParser.parse(link)
        assertNotNull("解析不应失败: $link", node)
        return JSONObject(node!!.configJson)
    }

    @Test
    fun vlessRealityParamsSurvive() {
        val link = "vless://12345678-1234-1234-1234-123456789abc@1.2.3.4:443" +
            "?encryption=none&flow=xtls-rprx-vision&security=reality" +
            "&sni=www.microsoft.com&fp=chrome&pbk=PUBLIC_KEY/with+plus=" +
            "&sid=abcd1234#HK01"
        val cfg = cfgOf(link)

        assertTrue("reality 标记必须落盘", cfg.optBoolean("reality"))
        assertEquals("PUBLIC_KEY/with+plus=", cfg.optString("publicKey"))
        assertEquals("abcd1234", cfg.optString("shortId"))
        assertEquals("tls", cfg.optString("tls"))
        assertEquals("www.microsoft.com", cfg.optString("sni"))
        assertEquals("xtls-rprx-vision", cfg.optString("flow"))
        assertEquals("chrome", cfg.optString("fp"))
    }

    @Test
    fun vlessPlusInBase64IsNotTurnedIntoSpace() {
        // URLDecoder 的表单语义会把 '+' 解成空格，Reality 公钥的 base64 就毁了
        val link = "vless://u@h:443?security=reality&pbk=aa+bb/cc+dd=&sid=1+2"
        val cfg = cfgOf(link)
        assertEquals("aa+bb/cc+dd=", cfg.optString("publicKey"))
        assertEquals("1+2", cfg.optString("shortId"))
    }

    @Test
    fun vlessPlainTlsHasNoRealityBlock() {
        val cfg = cfgOf("vless://u@h:443?encryption=none&security=tls&sni=h#n")
        assertFalse(cfg.optBoolean("reality"))
        assertEquals("", cfg.optString("publicKey"))
        assertEquals("tls", cfg.optString("tls"))
    }

    @Test
    fun vlessSecurityNoneStaysNone() {
        val cfg = cfgOf("vless://u@h:443?encryption=none&security=none#n")
        assertFalse(cfg.optBoolean("reality"))
        assertEquals("none", cfg.optString("tls"))
    }

    @Test
    fun trojanPasswordPercentDecodeKeepsPlus() {
        val cfg = cfgOf("trojan://pa%2Bss+word@h:443?security=tls&fp=chrome#n")
        assertEquals("pa+ss+word", cfg.optString("password"))
        assertEquals("chrome", cfg.optString("fp"))
        assertEquals("tls", cfg.optString("tls"))
    }

    @Test
    fun ssPasswordWithSpecialCharsSurvives() {
        // ss://BASE64(method:password)@host:port
        val userInfo = java.util.Base64.getEncoder()
            .encodeToString("aes-256-gcm:p+ss/w0rd".toByteArray())
        val cfg = cfgOf("ss://$userInfo@1.2.3.4:8388#n")
        assertEquals("aes-256-gcm", cfg.optString("method"))
        assertEquals("p+ss/w0rd", cfg.optString("password"))
    }
}
