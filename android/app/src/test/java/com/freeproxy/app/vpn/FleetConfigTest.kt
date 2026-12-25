package com.freeproxy.app.vpn

import com.freeproxy.app.data.model.ProxyInfo
import com.freeproxy.app.data.model.ProxyType
import java.io.File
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
        // 与官方 SFA / Hiddify 一致：内核自己算地址/MTU/DNS/路由，经 openTun(TunOptions)
        // 交给宿主；宿主照单建 VpnService，不再硬编码第二份参数。
        assertTrue("auto_route 必须打开，隧道参数以内核给的 TunOptions 为准", tun.optBoolean("auto_route", false))
    }

    @Test
    fun `域名解析走节点且只要 A 记录`() {
        val dns = cfgWith(smart = true, rs = ruleSets()).getJSONObject("dns")
        assertEquals("ipv4_only", dns.optString("strategy"))
        // A/AAAA 走假地址、立刻返回（真解析推迟到拨号时经节点做），
        // 与 FlClash / Hiddify 的默认行为一致；final 仍是真解析器
        // （sing-box 不允许 fakeip 当默认服务器）。
        assertEquals("dns-remote", dns.optString("final"))
        val dnsRules = dns.getJSONArray("rules")
        val fakeRule = (0 until dnsRules.length())
            .map { dnsRules.getJSONObject(it) }
            .first { it.optString("server") == "dns-fake" }
        assertEquals("A", fakeRule.getJSONArray("query_type").getString(0))
        assertEquals("AAAA", fakeRule.getJSONArray("query_type").getString(1))
        val servers = dns.getJSONArray("servers")
        val remote = (0 until servers.length())
            .map { servers.getJSONObject(it) }
            .first { it.optString("tag") == "dns-remote" }
        assertEquals("https", remote.optString("type"))
        assertEquals(
            "DoH 必须经出口，否则会拿到投毒结果",
            "vpn-out",
            remote.optString("detour"),
        )
        assertEquals(
            "dns-remote",
            cfgWith(smart = true, rs = ruleSets()).getJSONObject("route")
                .optString("default_domain_resolver"),
        )
        val fake = (0 until servers.length())
            .map { servers.getJSONObject(it) }
            .first { it.optString("tag") == "dns-fake" }
        assertEquals("fakeip", fake.optString("type"))
        assertEquals("198.18.0.0/15", fake.optString("inet4_range"))
        assertEquals("fc00::/18", fake.optString("inet6_range"))
    }

    @Test
    fun `主入站与 TUN 都指向出口选择器`() {
        val o = cfg()
        assertEquals("vpn-out", o.getJSONObject("route").optString("final"))
        val rules = o.getJSONObject("route").getJSONArray("rules")
        var routed = false
        for (i in 0 until rules.length()) {
            val r = rules.getJSONObject(i)
            if (r.optString("outbound") != "vpn-out") continue
            val inb = r.optJSONArray("inbound") ?: continue
            val tags = (0 until inb.length()).map { inb.getString(it) }
            if (tags.contains(SingBoxManager.TUN_INBOUND_TAG) && tags.contains("vpn")) routed = true
        }
        assertTrue("TUN 与 2080 必须都路由到 vpn-out", routed)
    }

    @Test
    fun `出口是选择器 —— 换节点不需要重建配置`() {
        val o = cfg(count = 3, vpnIndex = 1)
        val outs = o.getJSONArray("outbounds")
        val sel = (0 until outs.length())
            .map { outs.getJSONObject(it) }
            .first { it.optString("tag") == "vpn-out" }
        assertEquals("selector", sel.optString("type"))
        assertEquals("n_1", sel.optString("default"))
        val members = sel.getJSONArray("outbounds")
        assertEquals(3, members.length())
        // clash_api 必须只监听本地且带 secret，否则换出口这条路就是敞开的
        val api = o.getJSONObject("experimental").getJSONObject("clash_api")
        assertTrue(api.optString("external_controller").startsWith("127.0.0.1:"))
        assertTrue(api.optString("secret").isNotEmpty())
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

    // ---------- 智能分流（3.7.5）----------
    // 「连上之后国内网站也打不开」的根因不是 IP，而是 SMART 被做成了全量走节点：
    // 国内站从境外节点回源被拒/极慢，国内域名还被境外 DoH 解析成境外 CDN。
    // 下面四条断言的是：分流规则在、顺序对、DNS 分开解析、全局模式不掺和。

    private fun ruleSets(): Pair<File, File> {
        val a = File.createTempFile("geosite-cn", ".srs").apply { writeBytes(ByteArray(8)) }
        val b = File.createTempFile("geoip-cn", ".srs").apply { writeBytes(ByteArray(8)) }
        return a to b
    }

    private fun cfgWith(smart: Boolean, rs: Pair<File, File>?, vpnIndex: Int = 1): JSONObject {
        val fleet = (1..2).map { node("1.2.3.$it", 8000 + it) }
        val text = SingBoxManager.buildFleetConfig(fleet, vpnIndex, true, smart, rs)
        assertNotNull(text)
        return JSONObject(text!!)
    }

    private fun rules(o: JSONObject) = o.getJSONObject("route").getJSONArray("rules")

    private fun firstRuleWithRuleSet(o: JSONObject, tag: String): Int {
        val r = rules(o)
        for (i in 0 until r.length()) {
            val set = r.getJSONObject(i).optJSONArray("rule_set") ?: continue
            if ((0 until set.length()).any { set.getString(it) == tag }) return i
        }
        return -1
    }

    private fun nodeRouteIndex(o: JSONObject): Int {
        val r = rules(o)
        for (i in 0 until r.length()) {
            val row = r.getJSONObject(i)
            val inb = row.optJSONArray("inbound") ?: continue
            if (row.optString("outbound") == "vpn-out" &&
                (0 until inb.length()).any { inb.getString(it) == SingBoxManager.TUN_INBOUND_TAG }
            ) return i
        }
        return -1
    }

    @Test
    fun `智能模式国内域名与国内 IP 必须排在走节点之前`() {
        val o = cfgWith(smart = true, rs = ruleSets())
        val geo = firstRuleWithRuleSet(o, "geosite-cn")
        val ip = firstRuleWithRuleSet(o, "geoip-cn")
        val viaNode = nodeRouteIndex(o)
        assertTrue("缺少 geosite-cn 直连规则", geo >= 0)
        assertTrue("缺少 geoip-cn 直连规则", ip >= 0)
        assertTrue("国内规则必须先于「inbound→节点」", geo < viaNode && ip < viaNode)
        assertEquals(
            "direct",
            rules(o).getJSONObject(geo).optString("outbound"),
        )
    }

    @Test
    fun `规则集必须是本地文件且路径来自调用方`() {
        val rs = ruleSets()
        val o = cfgWith(smart = true, rs = rs)
        val defs = o.getJSONObject("route").getJSONArray("rule_set")
        val paths = (0 until defs.length()).map { defs.getJSONObject(it) }
        assertEquals(2, paths.size)
        paths.forEach {
            assertEquals("local", it.optString("type"))
            assertEquals("binary", it.optString("format"))
            assertTrue("必须是真实绝对路径", it.optString("path").startsWith("/"))
        }
        assertTrue(paths.any { it.optString("path") == rs.first.absolutePath })
    }

    @Test
    fun `国内域名由国内解析器回答`() {
        val dns = cfgWith(smart = true, rs = ruleSets()).getJSONObject("dns")
        val servers = dns.getJSONArray("servers")
        val cn = (0 until servers.length())
            .map { servers.getJSONObject(it) }
            .first { it.optString("tag") == "dns-cn" }
        assertEquals("udp", cn.optString("type"))
        assertEquals("223.5.5.5", cn.optString("server"))
        assertEquals("国内解析必须直连，不能经节点", "direct", cn.optString("detour"))
        val dr = dns.getJSONArray("rules")
        val hit = (0 until dr.length()).map { dr.getJSONObject(it) }
            .any { r ->
                (0 until (r.optJSONArray("rule_set")?.length() ?: 0))
                    .any { r.getJSONArray("rule_set").getString(it) == "geosite-cn" } &&
                    r.optString("server") == "dns-cn"
            }
        assertTrue("缺少「国内域名→dns-cn」的解析规则", hit)
        // A/AAAA 走假地址、立刻返回（真解析推迟到拨号时经节点做），
        // 与 FlClash / Hiddify 的默认行为一致；final 仍是真解析器
        // （sing-box 不允许 fakeip 当默认服务器）。
        assertEquals("dns-remote", dns.optString("final"))
        val dnsRules = dns.getJSONArray("rules")
        val fakeRule = (0 until dnsRules.length())
            .map { dnsRules.getJSONObject(it) }
            .first { it.optString("server") == "dns-fake" }
        assertEquals("A", fakeRule.getJSONArray("query_type").getString(0))
        assertEquals("AAAA", fakeRule.getJSONArray("query_type").getString(1))
    }

    @Test
    fun `全局模式不得掺入国内分流`() {
        val o = cfgWith(smart = false, rs = ruleSets())
        assertEquals(-1, firstRuleWithRuleSet(o, "geosite-cn"))
        assertEquals(-1, firstRuleWithRuleSet(o, "geoip-cn"))
        assertTrue(o.getJSONObject("route").optJSONArray("rule_set") == null)
        assertTrue(o.getJSONObject("dns").optJSONArray("rules") == null)
    }

    @Test
    fun `没有规则集时不得引用不存在的文件`() {
        val o = cfgWith(smart = true, rs = null)
        assertTrue(o.getJSONObject("route").optJSONArray("rule_set") == null)
        assertEquals(-1, firstRuleWithRuleSet(o, "geosite-cn"))
    }
}
