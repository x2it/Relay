package com.freeproxy.app.vpn

import com.freeproxy.app.data.model.ProxyInfo
import com.freeproxy.app.data.model.ProxyType
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * TUN 组包语义回归。
 *
 * 这里每一条都对应一次真机上的「连上就断网」，断言的是**生成出来的 JSON**，
 * 不是源码里有没有某个字符串——改坏了立刻红，不会等到用户装包才发现。
 */
class FleetConfigTest {

    private fun node(host: String = "1.2.3.4", port: Int = 8388) = ProxyInfo(
        host = host,
        port = port,
        type = ProxyType.SHADOWSOCKS,
        configJson = """{"method":"aes-256-gcm","password":"x"}""",
    )

    private fun cfg(tunActive: Boolean = true, count: Int = 2, vpnIndex: Int = 1): JSONObject {
        val fleet = (1..count).map { node("1.2.3.$it", 8000 + it) }
        val text = SingBoxManager.buildFleetConfig(fleet, vpnIndex, tunActive)
        assertNotNull(text)
        return JSONObject(text!!)
    }

    private fun ruleIndexes(obj: JSONObject, key: String, value: String): Int {
        val rules = obj.getJSONObject("route").getJSONArray("rules")
        for (i in 0 until rules.length()) {
            val r = rules.getJSONObject(i)
            if (r.optString(key) == value) return i
        }
        return -1
    }

    @Test
    fun `嗅探必须排在 DNS 劫持之前`() {
        val o = cfg()
        val sniff = ruleIndexes(o, "action", "sniff")
        val hijack = ruleIndexes(o, "action", "hijack-dns")
        assertTrue("缺少 sniff 规则", sniff >= 0)
        assertTrue("缺少 hijack-dns 规则", hijack >= 0)
        assertTrue("sniff 必须在 hijack-dns 之前，否则 DNS 永远不被接管", sniff < hijack)
    }

    @Test
    fun `IPv6 显式拒绝而不是留黑洞`() {
        val rules = cfg().getJSONObject("route").getJSONArray("rules")
        var found = false
        for (i in 0 until rules.length()) {
            val r = rules.getJSONObject(i)
            if (r.optInt("ip_version", -1) == 6 && r.optString("action") == "reject") found = true
        }
        assertTrue("缺少 ip_version=6 的 reject 规则", found)
    }

    @Test
    fun `QUIC 被拒绝以强制回落到 TCP`() {
        val rules = cfg().getJSONObject("route").getJSONArray("rules")
        var found = false
        for (i in 0 until rules.length()) {
            val r = rules.getJSONObject(i)
            if (r.optString("network") == "udp" && r.optInt("port", -1) == 443 &&
                r.optString("action") == "reject"
            ) found = true
        }
        assertTrue("缺少 UDP-443 的 reject 规则", found)
    }

    @Test
    fun `TUN 只挂 IPv4 地址`() {
        val inbounds = cfg().getJSONArray("inbounds")
        val tun = (0 until inbounds.length())
            .map { inbounds.getJSONObject(it) }
            .first { it.optString("type") == "tun" }
        val addr = tun.getJSONArray("address")
        assertEquals(1, addr.length())
        assertEquals("10.0.2.1/24", addr.getString(0))
        assertEquals("gvisor", tun.optString("stack"))
        assertFalse("路由由 VpnService 负责，内核不得再改", tun.optBoolean("auto_route", true))
    }

    @Test
    fun `域名解析走节点且只要 A 记录`() {
        val dns = cfg().getJSONObject("dns")
        assertEquals("ipv4_only", dns.optString("strategy"))
        assertEquals("dns-remote", dns.optString("final"))
        val servers = dns.getJSONArray("servers")
        val remote = (0 until servers.length())
            .map { servers.getJSONObject(it) }
            .first { it.optString("tag") == "dns-remote" }
        assertEquals("https", remote.optString("type"))
        assertEquals(
            "DoH 必须经当前节点，否则会拿到投毒结果",
            "n_1",
            remote.optString("detour"),
        )
        assertEquals(
            "dns-remote",
            cfg().getJSONObject("route").optString("default_domain_resolver"),
        )
    }

    @Test
    fun `主入站与 TUN 都指向选中节点`() {
        val o = cfg()
        assertEquals("n_1", o.getJSONObject("route").optString("final"))
        val rules = o.getJSONObject("route").getJSONArray("rules")
        var routed = false
        for (i in 0 until rules.length()) {
            val r = rules.getJSONObject(i)
            if (r.optString("outbound") != "n_1") continue
            val inb = r.optJSONArray("inbound") ?: continue
            val tags = (0 until inb.length()).map { inb.getString(it) }
            if (tags.contains(SingBoxManager.TUN_INBOUND_TAG) && tags.contains("vpn")) routed = true
        }
        assertTrue("TUN 与 2080 必须都路由到 n_1", routed)
    }

    @Test
    fun `VPN 未运行时不得注入 tun 入站`() {
        // 探测阶段：内核里没有 VPN 服务、没有出口节点
        val o = cfg(tunActive = false, vpnIndex = -1)
        val inbounds = o.getJSONArray("inbounds")
        val hasTun = (0 until inbounds.length())
            .any { inbounds.getJSONObject(it).optString("type") == "tun" }
        assertFalse("探测阶段不能带 tun 入站，否则整轮探测会被内核报错废掉", hasTun)
        assertEquals("dns-local", o.getJSONObject("dns").optString("final"))
        assertEquals("direct", o.getJSONObject("route").optString("final"))
    }

    @Test
    fun `每个节点都有自己的探测端口`() {
        val o = cfg(count = 3)
        val inbounds = o.getJSONArray("inbounds")
        val ports = (0 until inbounds.length())
            .map { inbounds.getJSONObject(it) }
            .filter { it.optString("tag").startsWith("probe_") }
            .map { it.getInt("listen_port") }
        assertEquals(listOf(21001, 21002, 21003), ports)
    }
}
