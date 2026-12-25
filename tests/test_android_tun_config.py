# -*- coding: utf-8 -*-
"""Android TUN 配置不变式守卫。

这里锁定的每一条都对应一次真机上的「连上就断网 / 数字不可信」：
如果有人把其中一条改回去，CI 必须红，而不是等用户发现打不开再回头查。

只做源码结构断言，不需要 Android SDK。
"""
import io
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VPN = os.path.join(ROOT, "android", "app", "src", "main", "java", "com", "freeproxy", "app", "vpn")
NET = os.path.join(ROOT, "android", "app", "src", "main", "java", "com", "freeproxy", "app", "net")


def _read(base, name):
    with io.open(os.path.join(base, name), encoding="utf-8") as f:
        return f.read()


def _cfg_body():
    """buildFleetConfig 的函数体（到 buildOutbound 之前）。"""
    src = _read(VPN, "SingBoxManager.kt")
    start = src.index("private fun buildFleetConfig")
    end = src.index("private fun buildOutbound")
    return src[start:end]


def test_sniff_before_hijack_dns():
    """必须先嗅探出 dns 协议，hijack-dns 才可能命中。

    少了 sniff，发往 10.0.2.1:53 的查询会被当普通 UDP 交给节点，
    节点侧没有这个地址 → 全机域名解析失败 → DNS_PROBE_FINISHED_NO_INTERNET。
    """
    body = _cfg_body()
    sniff = body.index('"sniff"')
    hijack = body.index('"hijack-dns"')
    assert sniff < hijack, "sniff 必须排在 hijack-dns 之前"


def test_tun_address_is_ipv4_only():
    """TUN 只挂 v4 地址：挂 v6 而节点是 v4，浏览器优先 v6 就一直转圈。"""
    body = _cfg_body()
    assert '.put("address", JSONArray().put("$TUN_IP/24"))' in body
    assert "TUN_IPV6" not in body, "TUN 地址里不得再出现 IPv6"


def test_default_domain_resolver_goes_through_node():
    """域名必须经节点解析；指到系统解析器会拿到投毒 IP。"""
    body = _cfg_body()
    assert '"default_domain_resolver"' in body
    assert '"dns-remote"' in body


def test_ipv6_is_rejected_not_blackholed():
    """v6 必须显式 reject：黑洞会让浏览器等到超时才回落 v4。"""
    body = _cfg_body()
    assert '.put("ip_version", 6)' in body
    assert 'reject' in body


def test_quic_rejected_to_force_tcp():
    """SS/VLESS 的 UDP relay 普遍不通，QUIC 卡死比快速回 TCP 更糟。"""
    body = _cfg_body()
    assert '.put("network", "udp")' in body
    assert '.put("port", 443)' in body


def test_open_tun_always_reestablishes():
    """内核每次重建 tun inbound 都会重新索取 fd，旧 fd 已失效，复用即黑洞。"""
    src = _read(VPN, "ProxyVpnService.kt")
    start = src.index("fun openTunForKernel")
    body = src[start:start + 4200]
    assert "tun?.close()" in body, "索取 fd 前必须先关掉旧 fd"
    assert "establish()" in body


def test_vpn_start_keeps_fleet():
    """连接不得把常驻 fleet 缩成单节点，否则探测端口全部消失。"""
    src = _read(VPN, "SingBoxManager.kt")
    assert "fun ensureForVpn" in src
    assert "fun ensureProbe" in src
    # VPN 启动路径必须走 ensureForVpn
    svc = _read(VPN, "ProxyVpnService.kt")
    assert "ensureForVpn(fullProxy" in svc


def test_measurements_never_fall_back_to_vpn_exit():
    """测速 / 验证必须用节点自己的探测端口，绝不能落到 2080。

    2080 是当前 VPN 出口：出口好则全部判活、出口坏则全部判死，
    两种结论都和被测节点无关。
    """
    val = _read(NET, "ValidationTester.kt")
    assert "probePortOrNull" in val
    assert "未部署进内核" in val
    speed = _read(NET, "SpeedTester.kt")
    assert "probePortOrNull" in speed
    assert "未部署进内核" in speed


def test_no_kernel_reload_while_connected():
    """连接中禁止重载内核。

    真机 3.7.3 日志：4 分钟重载 62 次，每次重载都关闭并重建 tun inbound，
    所有在途连接当场断掉 —— 用户看到的就是「一连上就断网」。
    """
    src = _read(VPN, "SingBoxManager.kt")
    assert "allowVpnReload" in src
    assert "appendReloadBlocked" in src
    # 连接中拦截点必须存在
    assert "!allowVpnReload && activeVpnNode() != null" in src
    # 连接路径必须显式放行
    assert "allowVpnReload = true" in src
    # 连接时一次性部署候选池，连接后不必再重载
    svc = _read(VPN, "ProxyVpnService.kt")
    assert "topValid(SingBoxManager.MAX_FLEET_NODES - 1)" in svc


def test_smart_mode_splits_cn_before_proxy():
    """智能模式必须在国内域名/IP 上直连，且排在「inbound→节点」之前。

    3.7.2 为了压住 DNS 投毒把 SMART 做成了全量走节点，名字叫智能、行为是全局：
    国内站从境外节点回源被拒或极慢，国内域名还被境外 DoH 解析成境外 CDN。
    用户的真机结论是「连上之后连 www.baidu.com 都打不开」。
    """
    src = _read(VPN, "SingBoxManager.kt")
    assert 'RULESET_GEOSITE_CN = "geosite-cn"' in src
    assert 'RULESET_GEOIP_CN = "geoip-cn"' in src
    body = _cfg_body()
    assert "splitReady" in body
    geo = body.index(".put(\"rule_set\", JSONArray().put(RULESET_GEOSITE_CN))")
    ip = body.index(".put(\"rule_set\", JSONArray().put(RULESET_GEOIP_CN))")
    via = body.index('.put("outbound", VPN_OUT_TAG)')
    assert geo < via and ip < via, "国内直连规则必须排在「inbound→节点」之前"


def test_smart_mode_uses_domestic_dns_for_cn_domains():
    """国内域名由国内解析器回答：境外 DoH 对 CN 域名给的是给境外用户排的 CDN。"""
    body = _cfg_body()
    assert '"223.5.5.5"' in body
    assert "DNS_CN_TAG" in body
    assert '.put("domain_resolver", DNS_CN_TAG)' in body


def test_rule_sets_are_bundled_and_released_to_files():
    """规则集必须随包发布并在启动时释放到 filesDir，不联网拉取。

    内核的 rule_set(local) 只认真实文件路径；联网拉取会让「机场挂了就打不开」。
    """
    assets = os.path.join(ROOT, "android", "app", "src", "main", "assets", "ruleset")
    for name in ("geosite-cn.srs", "geoip-cn.srs"):
        path = os.path.join(assets, name)
        assert os.path.isfile(path), "缺少打包的规则集 %s" % name
        assert os.path.getsize(path) > 1024, "规则集 %s 内容异常" % name
    src = _read(VPN, "SingBoxManager.kt")
    assert "fun ensureRuleSets" in src


def test_global_mode_has_no_cn_split():
    """全局模式不得掺入国内分流：那是另一条产品语义，不能靠规则偷偷改。"""
    body = _cfg_body()
    assert "val splitReady = smart && ruleSets != null" in body


def test_exit_is_selector_not_index():
    """出口必须是 selector：换节点只改指向，不重建配置。

    3.7.5 真机：2 分钟里 TUN 被重建 7 次，最后 4 次 fleet 与 vpnIndex 完全相同，
    差别只在顺序 —— 指纹按下标拼，顺序一变就整份重载、TUN 重建，
    在途连接全部断掉，用户看到的是一直播报「脱机」。
    """
    src = _read(VPN, "SingBoxManager.kt")
    assert 'VPN_OUT_TAG = "vpn-out"' in src
    assert '"selector"' in src
    assert "fun selectExit(" in src
    body = _cfg_body()
    assert 'put("final", if (vpnIndex in fleet.indices) VPN_OUT_TAG else DIRECT_TAG)' in body
    # 指纹不得包含顺序或出口下标
    assert "sorted()" in src, "指纹必须按集合计算，不能依赖顺序"
    assert '.append("#").append(vpnIndex)' not in src, "出口下标不得进入指纹"


def test_selected_exit_switch_does_not_reload():
    """连接中换出口不得重载内核。"""
    src = _read(VPN, "SingBoxManager.kt")
    assert "tunReady" in src
    svc = _read(VPN, "ProxyVpnService.kt")
    assert "val tunReady" in svc
    assert "忽略重复的启动请求" in svc, "重复启动必须幂等，否则会把隧道拆掉重建"


def test_open_tun_follows_kernel_tun_options():
    """TUN 参数只能有一份来源：内核给的 TunOptions。

    宿主自己再硬编码一份（地址/MTU/DNS/路由）就会和内核不一致，
    表现是「隧道在跑、包不进来」或整机脱机。官方 SFA / Hiddify 都是照
    openTun(options) 建 VpnService 的，这里固化成测试。
    """
    svc = _read(VPN, "ProxyVpnService.kt")
    assert "fun openTunForKernel(options: TunOptions? = null)" in svc
    start = svc.index("fun openTunForKernel")
    body = svc[start:start + 3000]
    for probe in ("options.inet4Address", "options.inet6Address", "options.mtu",
                  "options.dnsServerAddress", "options.inet4RouteAddress"):
        assert probe in body, f"必须照内核给的值建 TUN：{probe}"
    # 内核没给值时才允许退回本机固定参数
    assert "if (addrCount == 0)" in body
    assert "if (routeCount == 0)" in body
    mgr = _read(VPN, "SingBoxManager.kt")
    assert "svc.openTunForKernel(options)" in mgr
