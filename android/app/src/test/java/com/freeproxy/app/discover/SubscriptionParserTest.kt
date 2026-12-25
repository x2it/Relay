package com.freeproxy.app.discover

import com.freeproxy.app.data.model.ProxyType
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * 订阅解析器单元测试。
 *
 * 覆盖真实订阅里出现的全部形态，重点锁死两类回归：
 *  1. Reality 参数必须完整解析（缺了 vless 节点会全部连不上）；
 *  2. 格式识别必须准确（把 Clash YAML 误判成 base64 会导致「导入 0 个节点」）。
 */
class SubscriptionParserTest {

    // 一份与真实机场订阅同构的 Clash 片段：flow 风格条目 + 嵌套 ws-opts / reality-opts
    private val clashSample = """
        mixed-port: 7890
        allow-lan: true
        proxies:
          - { name: '剩余流量：193.9 GB', type: ss, server: edge.example.com, port: 21553, cipher: chacha20-ietf-poly1305, password: pw-123, udp: true }
          - { name: '🇭🇰 香港A[BGP]', type: ss, server: edge.example.com, port: 9060, cipher: aes-256-gcm, password: pw-456, udp: true }
          - { name: '🇺🇸 美国01[直连]', type: vless, server: us01.example.com, port: 8443, uuid: 00000000-0000-4000-8000-000000000001, alterId: 0, cipher: auto, udp: true, flow: xtls-rprx-vision, tls: true, servername: us.cdn.com, reality-opts: { public-key: PzyJcvgFu_4ueH9Kn98ON3QNyq-_k5XLu3idksyu7BY, short-id: 60319abe }, client-fingerprint: chrome }
          - { name: '🇯🇵 日本02', type: vmess, server: jp02.example.com, port: 443, uuid: uuid-jp, alterId: 0, cipher: auto, tls: true, servername: jp.cdn.com, network: ws, ws-opts: { path: /ws, headers: { Host: jp.cdn.com } } }
          - { name: '🇩🇪 德国', type: trojan, server: de.example.com, port: 443, password: tj-pw, sni: de.cdn.com }
        proxy-groups:
          - { name: PROXY, type: select, proxies: ['🇭🇰 香港A[BGP]'] }
    """.trimIndent()

    @Test
    fun detectsClashFormat() {
        assertEquals("clash", SubscriptionParser.detect(clashSample))
    }

    @Test
    fun parsesClashNodesWithCorrectTypes() {
        val r = SubscriptionParser.parse(clashSample, source = "t")
        assertEquals("clash", r.format)
        // 「剩余流量」信息伪节点被剔除，只留 4 个真实节点
        assertEquals(4, r.count)

        val types = r.proxies.map { it.type }
        assertTrue("应含 SS 节点", types.contains(ProxyType.SHADOWSOCKS))
        assertTrue("应含 VLESS 节点", types.contains(ProxyType.VLESS))
        assertTrue("应含 VMess 节点", types.contains(ProxyType.VMESS))
        assertTrue("应含 Trojan 节点", types.contains(ProxyType.TROJAN))
    }

    @Test
    fun parsesShadowsocksFields() {
        val r = SubscriptionParser.parse(clashSample, source = "t")
        val ss = r.proxies.first { it.type == ProxyType.SHADOWSOCKS }
        // 信息伪节点被剔除后，SS 首条是香港A
        assertEquals("edge.example.com", ss.host)
        assertEquals(9060, ss.port)
        assertEquals("aes-256-gcm", ss.username)
        assertEquals("pw-456", ss.password)
        val cfg = org.json.JSONObject(ss.configJson!!)
        assertEquals("shadowsocks", cfg.getString("type"))
        assertEquals("aes-256-gcm", cfg.getString("method"))
        assertEquals("pw-456", cfg.getString("password"))
    }

    @Test
    fun parsesVlessRealityCompletely() {
        // Reality 参数缺失会让 vless 节点全部连不上，这里逐项锁死
        val r = SubscriptionParser.parse(clashSample, source = "t")
        val vless = r.proxies.first { it.type == ProxyType.VLESS }
        assertEquals("us01.example.com", vless.host)
        assertEquals(8443, vless.port)
        val cfg = org.json.JSONObject(vless.configJson!!)
        assertEquals("vless", cfg.getString("type"))
        assertEquals("xtls-rprx-vision", cfg.getString("flow"))
        assertEquals("tls", cfg.getString("tls"))
        assertEquals("us.cdn.com", cfg.getString("sni"))
        assertEquals("chrome", cfg.getString("fp"))
        assertTrue("reality 必须标记为 true", cfg.getBoolean("reality"))
        assertEquals(
            "PzyJcvgFu_4ueH9Kn98ON3QNyq-_k5XLu3idksyu7BY",
            cfg.getString("publicKey")
        )
        assertEquals("60319abe", cfg.getString("shortId"))
    }

    @Test
    fun parsesVmessWsOptions() {
        val r = SubscriptionParser.parse(clashSample, source = "t")
        val vmess = r.proxies.first { it.type == ProxyType.VMESS }
        val cfg = org.json.JSONObject(vmess.configJson!!)
        assertEquals("ws", cfg.getString("network"))
        assertEquals("/ws", cfg.getString("path"))
        assertEquals("jp.cdn.com", cfg.getString("host"))
        assertEquals("tls", cfg.getString("tls"))
    }

    @Test
    fun parsesTrojanFields() {
        val r = SubscriptionParser.parse(clashSample, source = "t")
        val tj = r.proxies.first { it.type == ProxyType.TROJAN }
        val cfg = org.json.JSONObject(tj.configJson!!)
        assertEquals("tj-pw", cfg.getString("password"))
        assertEquals("de.cdn.com", cfg.getString("sni"))
        assertEquals("tls", cfg.getString("tls"))
    }

    @Test
    fun parsesShareLinks() {
        val links = """
            ss://YWVzLTI1Ni1nY206cHdvcmQ@1.2.3.4:8388#HK
            trojan://secret@5.6.7.8:443?sni=a.com#JP
        """.trimIndent()
        val r = SubscriptionParser.parse(links, source = "t")
        assertEquals("links", r.format)
        assertEquals(2, r.count)
        assertEquals(ProxyType.SHADOWSOCKS, r.proxies[0].type)
        assertEquals(ProxyType.TROJAN, r.proxies[1].type)
    }

    @Test
    fun parsesBase64Subscription() {
        val links = "ss://YWVzLTI1Ni1nY206cHdvcmQ@1.2.3.4:8388#HK"
        val b64 = java.util.Base64.getEncoder()
            .encodeToString(links.toByteArray(Charsets.UTF_8))
        val r = SubscriptionParser.parse(b64, source = "t")
        assertTrue("应识别为 base64 包装", r.format.startsWith("base64"))
        assertEquals(1, r.count)
    }

    @Test
    fun parsesSingBoxJson() {
        val json = """
            {"outbounds":[
              {"type":"selector","tag":"PROXY","outbounds":["a"]},
              {"type":"direct","tag":"direct"},
              {"type":"shadowsocks","tag":"HK","server":"1.2.3.4","server_port":8388,
               "method":"aes-256-gcm","password":"pw"},
              {"type":"vless","tag":"US","server":"5.6.7.8","server_port":8443,
               "uuid":"u-1","flow":"xtls-rprx-vision",
               "tls":{"enabled":true,"server_name":"s.com",
                      "reality":{"enabled":true,"public_key":"pk","short_id":"sid"},
                      "utls":{"enabled":true,"fingerprint":"chrome"}}}
            ]}
        """.trimIndent()
        val r = SubscriptionParser.parse(json, source = "t")
        assertEquals("singbox", r.format)
        // selector / direct 是结构性出站，不算节点
        assertEquals(2, r.count)
        val vless = r.proxies.first { it.type == ProxyType.VLESS }
        val cfg = org.json.JSONObject(vless.configJson!!)
        assertTrue(cfg.getBoolean("reality"))
        assertEquals("pk", cfg.getString("publicKey"))
        assertEquals("sid", cfg.getString("shortId"))
    }

    @Test
    fun reportsHtmlInsteadOfPretendingSuccess() {
        // 拿到网页时必须如实报告，不能假装导入成功
        val html = "<!DOCTYPE html><html><body>login</body></html>"
        val r = SubscriptionParser.parse(html, source = "t")
        assertEquals("html", r.format)
        assertEquals(0, r.count)
        assertTrue("必须给出原因", r.notes.isNotEmpty())
    }

    @Test
    fun reportsUnknownFormatHonestly() {
        val r = SubscriptionParser.parse("随便一段没有任何格式的文本内容", source = "t")
        assertEquals("unknown", r.format)
        assertEquals(0, r.count)
        assertTrue("必须给出原因", r.notes.isNotEmpty())
    }

    @Test
    fun recordsSkippedReasonsForUnsupportedProtocol() {
        val yaml = """
            proxies:
              - { name: 'HY2', type: hysteria2, server: h.example.com, port: 443, password: pw }
        """.trimIndent()
        val r = SubscriptionParser.parse(yaml, source = "t")
        assertEquals(0, r.count)
        assertTrue(
            "不支持的协议要说明原因，不能静默丢弃",
            r.skipped.any { it.contains("hysteria2") }
        )
    }

    @Test
    fun handlesNestedCommasInsideQuotes() {
        // 名称里带逗号时不能被切碎
        val yaml = """
            proxies:
              - { name: 'A, B, C', type: ss, server: s.example.com, port: 8388, cipher: aes-256-gcm, password: pw }
        """.trimIndent()
        val r = SubscriptionParser.parse(yaml, source = "t")
        assertEquals(1, r.count)
        assertEquals("A, B, C", r.proxies[0].nodeName)
    }

    @Test
    fun emptyInputIsReported() {
        val r = SubscriptionParser.parse("   ", source = "t")
        assertEquals("empty", r.format)
        assertEquals(0, r.count)
    }

    @Test
    fun summaryMentionsFormatAndCount() {
        val r = SubscriptionParser.parse(clashSample, source = "t")
        val s = r.summary()
        assertTrue(s.contains("clash"))
        assertTrue(s.contains("4"))
    }

    @Test
    fun allNodesHaveUsableHostAndPort() {
        val r = SubscriptionParser.parse(clashSample, source = "t")
        r.proxies.forEach {
            assertTrue("host 不能为空: ${it.display()}", it.host.isNotBlank())
            assertTrue("port 必须合法: ${it.port}", it.port in 1..65535)
            assertNotNull("加密节点必须带 configJson", it.configJson)
        }
    }

    @Test
    fun stopsAtProxyGroupsSection() {
        // proxy-groups 里的 select / url-test / fallback 没有 server/port，
        // 不是节点，不能被算进「跳过」或被当成节点。
        val yaml = """
            proxies:
              - { name: 'A', type: ss, server: a.example.com, port: 8388, cipher: aes-256-gcm, password: pw }
            proxy-groups:
              - { name: 'PROXY', type: select, proxies: ['A'] }
              - { name: 'AUTO', type: url-test, proxies: ['A'] }
              - { name: 'FAIL', type: fallback, proxies: ['A'] }
        """.trimIndent()
        val r = SubscriptionParser.parse(yaml, source = "t")
        assertEquals("只应解析出 proxies 段的 1 个节点", 1, r.count)
        assertTrue("分组不应计入跳过原因", r.skipped.isEmpty())
    }

    @Test
    fun infoPseudoNodesAreFiltered() {
        // 机场订阅开头常有「剩余流量/套餐到期/导航页」等伪装成 ss 节点的信息条目，
        // 它们会混进节点列表当假节点，必须在解析层剔除，并在 skipped 里如实记账。
        val yaml = """
            proxies:
              - { name: '剩余流量：193.9 GB', type: ss, server: e.example.com, port: 21553, cipher: chacha20-ietf-poly1305, password: pw }
              - { name: '套餐到期：2027-06-16', type: ss, server: e.example.com, port: 21553, cipher: chacha20-ietf-poly1305, password: pw }
              - { name: '🇭🇰 香港A[BGP]', type: ss, server: e.example.com, port: 21553, cipher: chacha20-ietf-poly1305, password: pw }
        """.trimIndent()
        val r = SubscriptionParser.parse(yaml, source = "t")
        assertEquals("信息伪节点应被剔除", 1, r.count)
        assertEquals("🇭🇰 香港A[BGP]", r.proxies.first().nodeName)
        assertTrue("剔除项应记账", r.skipped.any { it.contains("信息条目") })
    }

    @Test
    fun infersRegionFromNodeName() {
        // 订阅节点没有结构化国家字段，地区必须从节点名（旗帜/地名）推断，避免「地区未知」
        val yaml = """
            proxies:
              - { name: '🇭🇰 香港A[BGP]', type: ss, server: a.example.com, port: 1, cipher: aes-256-gcm, password: pw }
              - { name: '🇺🇸 美国01[直连]', type: ss, server: b.example.com, port: 2, cipher: aes-256-gcm, password: pw }
              - { name: '日本03', type: ss, server: c.example.com, port: 3, cipher: aes-256-gcm, password: pw }
        """.trimIndent()
        val r = SubscriptionParser.parse(yaml, source = "t")
        assertEquals(3, r.count)
        val byName = r.proxies.associateBy { it.nodeName }
        assertEquals("HK", byName["🇭🇰 香港A[BGP]"]?.countryCode)
        assertEquals("US", byName["🇺🇸 美国01[直连]"]?.countryCode)
        assertEquals("JP", byName["日本03"]?.countryCode)
        assertTrue("推断结果带中文地区名", byName["🇭🇰 香港A[BGP]"]?.country?.isNotBlank() == true)
    }

    @Test
    fun parsesRealWorldAirportSubscriptionShape() {
        // 与真实机场订阅同构：IP 直连域名 + reality + 中文名 + 提示条目（提示条目会被剔除）
        val yaml = """
            mixed-port: 7890
            allow-lan: true
            mode: rule
            proxies:
              - { name: '剩余流量：193.9 GB', type: ss, server: edge.example.com, port: 21553, cipher: chacha20-ietf-poly1305, password: uuid-0001, udp: true }
              - { name: '🇺🇸 美国01[直连]', type: vless, server: us01.example.com, port: 8443, uuid: uuid-0001, alterId: 0, cipher: auto, udp: true, flow: xtls-rprx-vision, tls: true, servername: us.cdn.com, reality-opts: { public-key: Pk123, short-id: 60319abe }, client-fingerprint: chrome }
              - { name: '🇩🇪 德国01[直连]', type: vless, server: de01.example.com, port: 443, uuid: uuid-0001, alterId: 0, cipher: auto, udp: true, tls: true, servername: dapp.cdn.com, reality-opts: { public-key: Pk456, short-id: 5f553442 }, client-fingerprint: safari }
            proxy-groups:
              - { name: '🔰 节点选择', type: select, proxies: ['🇺🇸 美国01[直连]'] }
            rules:
              - MATCH,PROXY
        """.trimIndent()
        val r = SubscriptionParser.parse(yaml, source = "t")
        assertEquals("clash", r.format)
        assertEquals("信息条目剔除后剩 2 个真实节点", 2, r.count)

        val vless = r.proxies.filter { it.type == ProxyType.VLESS }
        assertEquals(2, vless.size)
        vless.forEach {
            val cfg = org.json.JSONObject(it.configJson!!)
            assertTrue("reality 必须解析", cfg.getBoolean("reality"))
            assertTrue("publicKey 不能为空", cfg.getString("publicKey").isNotBlank())
            assertTrue("shortId 不能为空", cfg.getString("shortId").isNotBlank())
        }
    }
}
