package com.freeproxy.app.vpn

import com.freeproxy.app.data.model.ProxyInfo
import com.freeproxy.app.net.OkHttpFactory
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import java.io.DataInputStream
import java.io.DataOutputStream
import java.net.InetSocketAddress
import java.net.Socket
import java.nio.ByteBuffer
import java.util.concurrent.TimeUnit

/**
 * 最小化 DNS 二进制解析 + DoH 分流解析（无 TCP DNS 回退，见下方分流原则）。
 * 不引入 dnsjava 等三方依赖。
 *
 * 分流原则（针对国内被污染/被封锁的真实网络环境）：
 *   - 国内域名（.cn 及常见国内大站）→ 国内 DoH 直连优先（准确且快），代理 DoH 兜底；
 *   - 其余域名（Google/GitHub/Facebook 等被污染目标）→ **代理 DoH 优先**，
 *     失败直接 SERVFAIL，**绝不回退国内 DoH**——被墙域名经国内解析会拿到
 *     污染 IP，上层连污染 IP 必然失败，比明确失败更糟。
 */
internal object DnsForwarder {

    data class Answer(val rcode: Int, val answers: List<DnsRR>)
    data class DnsRR(val name: String, val type: Int, val ttl: Long, val data: ByteArray)

    private val DNS_MESSAGE_TYPE = "application/dns-message".toMediaType()
    private const val DOH_URL = "https://dns.google/dns-query"
    /** 国内 DoH：8.8.8.8 直连在国内网络必然超时，dns.google 也常不可达；国内域名走它准确且快 */
    private const val DOH_CN_URL = "https://dns.alidns.com/dns-query"
    /**
     * 备用 DoH（同样经代理）。只认一个上游时，那个上游被针对性阻断就等于全网解析失败：
     * 现场日志里 35 个节点都「可用」，网页却全部提示没有联网，DNS 全部 SERVFAIL。
     * 两个上游都在代理隧道里取结果，不存在被污染的风险。
     */
    private const val DOH_URL_BACKUP = "https://cloudflare-dns.com/dns-query"

    /**
     * 常见国内域名后缀/主体（含子域）。命中即视为「国内域名」，走国内 DoH。
     * 列表按「后缀命中」判断：qname 以任一条目结尾即命中（含主域与全部子域）。
     */
    private val CN_DOMAIN_SUFFIXES: List<String> = listOf(
        // 注册域后缀
        ".cn", ".com.cn", ".net.cn", ".org.cn", ".gov.cn", ".edu.cn", ".ac.cn",
        // 常见国内大站（覆盖其子域）
        ".qq.com", ".weixin.qq.com", ".taobao.com", ".tmall.com", ".alipay.com",
        ".baidu.com", ".jd.com", ".163.com", ".126.com", ".netease.com",
        ".bilibili.com", ".zhihu.com", ".weibo.com", ".sina.com.cn",
        ".aliyun.com", ".alicdn.com", ".tencent.com", ".gtimg.cn", ".myqcloud.com",
        ".iqiyi.com", ".youku.com", ".douyin.com", ".kuaishou.com", ".xiaohongshu.com",
        ".pinduoduo.com", ".meituan.com", ".dianping.com", ".douban.com",
        ".csdn.net", ".cnblogs.com", ".oschina.net", ".gitee.com",
        ".huawei.com", ".vmall.com", ".mi.com", ".xiaomi.com", ".oppo.com", ".vivo.com",
        ".10086.cn", ".10010.com", ".189.cn", ".ctrip.com", ".qunar.com",
        ".amap.com", ".didiglobal.com", ".sf-express.com", ".zto.com", ".kuaidi100.com",
        ".xinhuanet.com", ".people.com.cn", ".cctv.com", ".thepaper.cn",
        ".360.cn", ".sogou.com", ".so.com", ".sm.cn", ".uc.cn", ".ucweb.com",
        ".iqiyi.com", ".letv.com", ".le.com", ".acfun.cn", ".huya.com",
        ".xunlei.com", ".kingsoft.com", ".wps.cn", ".feishu.cn", ".dingtalk.com",
        ".yuque.com", ".aliwork.com", ".alimama.com", ".alibaba.com", ".1688.com",
        ".ele.me", ".dianping.com", ".yangkeduo.com", ".ximalaya.com", ".fm.cn",
        ".nowcoder.com", ".jianshu.com", ".segmentfault.com", ".v2ex.com",
        ".smzdm.com", ".mafengwo.cn", ".qyer.com", ".ly.com", ".fliggy.com",
        ".chinapost.com.cn", ".ems.com.cn", ".yto.net.cn", ".zto.com",
        ".onlinedown.net", ".crsky.com", ".duote.com", ".pc6.com",
    )

    /** 是否国内域名（qname 为带尾点小写，如 "www.baidu.com."） */
    internal fun isCnDomain(qname: String): Boolean {
        val q = qname.lowercase().trimEnd('.')
        if (q.isEmpty()) return true
        // 反解（in-addr.arpa）交国内 DoH 足够
        if (q.endsWith(".in-addr.arpa") || q.endsWith(".ip6.arpa")) return true
        // 内网/特殊域：无公共解析意义，按国内直连处理（拿不到就 SERVFAIL）
        if (q.endsWith(".local") || q.endsWith(".lan") || q.endsWith(".home") ||
            q.endsWith(".internal") || q.endsWith(".intranet")) return true
        val dotted = ".$q"
        return CN_DOMAIN_SUFFIXES.any { dotted.endsWith(it) }
    }

    /** 解析 QNAME：一串长度前缀标签，以 0x00 结尾。返回带尾点的域名如 "google.com." */
    private fun readQName(bytes: ByteArray, offset: Int): Pair<String, Int> {
        var pos = offset
        val labels = mutableListOf<String>()
        // 最大跳转数防止指针循环
        var jumps = 0
        var returnedPos = -1
        while (jumps < 10) {
            if (pos >= bytes.size) break
            val len = bytes[pos].toInt() and 0xFF
            if (len == 0) {
                pos++
                break
            }
            if ((len and 0xC0) == 0xC0) {
                // compression pointer
                if (pos + 1 >= bytes.size) break
                val ptr = ((len and 0x3F) shl 8) or (bytes[pos + 1].toInt() and 0xFF)
                if (returnedPos < 0) returnedPos = pos + 2
                pos = ptr
                jumps++
                continue
            }
            if (len > 63 || pos + 1 + len > bytes.size) break
            labels.add(String(bytes, pos + 1, len, Charsets.US_ASCII))
            pos += 1 + len
        }
        val finalPos = if (returnedPos >= 0) returnedPos else pos
        return (labels.joinToString(".") + ".") to finalPos
    }

    /**
     * 解析一个原始 UDP DNS 查询字节，拿到 QNAME + QTYPE。
     * 返回 qname("google.com.") + qtype（A=1, AAAA=28, ...）
     */
    fun parseQuery(bytes: ByteArray): Pair<String, Int>? {
        try {
            if (bytes.size < 12) return null
            val buf = ByteBuffer.wrap(bytes)
            /* val id = */ buf.short
            val flags = buf.short.toInt() and 0xFFFF
            val qr = (flags shr 15) and 1
            if (qr != 0) return null // 不是查询
            val qdcount = buf.short.toInt() and 0xFFFF
            /* val ancount = */ buf.short
            /* val nscount = */ buf.short
            /* val arcount = */ buf.short
            if (qdcount <= 0) return null

            var pos = 12
            val (qname, afterQname) = readQName(bytes, pos)
            pos = afterQname
            if (pos + 4 > bytes.size) return null
            val qtype = (bytes[pos].toInt() and 0xFF shl 8) or (bytes[pos + 1].toInt() and 0xFF)
            return qname to qtype
        } catch (_: Throwable) {
            return null
        }
    }

    /**
     * 构造 SERVFAIL 响应（RCODE=2）：保留原查询的 ID 与 question，
     * 让客户端立即收到明确失败，而不是挂起等待超时。
     */
    fun buildServfail(queryBytes: ByteArray): ByteArray {
        val resp = queryBytes.copyOf()
        if (resp.size < 12) return resp
        // flags：置 QR=1、RA=1、RCODE=2；保留 opcode/RD
        val flags = ((resp[2].toInt() and 0xFF) shl 8) or (resp[3].toInt() and 0xFF)
        val newFlags = ((flags or 0x8080) and 0xFFF0) or 0x0002
        resp[2] = (newFlags shr 8).toByte()
        resp[3] = newFlags.toByte()
        // ANCOUNT/NSCOUNT/ARCOUNT 清零
        resp[6] = 0; resp[7] = 0
        resp[8] = 0; resp[9] = 0
        resp[10] = 0; resp[11] = 0
        return resp
    }

    /**
     * 按域名分流解析：
     *   国内域名 → 国内 DoH（直连）→ 代理 DoH 兜底；
     *   其他域名 → 代理 DoH → （代理 DoH 失败时）SERVFAIL，绝不回退国内 DoH。
     * 返回 null 表示解析彻底失败（调用方应回 SERVFAIL）。
     */
    suspend fun resolve(
        baseOkHttpClient: okhttp3.OkHttpClient,
        selectedProxy: ProxyInfo?,
        queryBytes: ByteArray,
        timeoutMs: Int = 3000,
    ): ByteArray? = withContext(Dispatchers.IO) {
        val qname = parseQuery(queryBytes)?.first ?: ""
        val cnDomain = isCnDomain(qname)

        if (cnDomain) {
            // 国内域名：国内 DoH 直连优先（准确、快、不依赖代理），代理 DoH 兜底
            dohPost(baseOkHttpClient, null, DOH_CN_URL, queryBytes, timeoutMs)?.let { return@withContext it }
            return@withContext dohPost(baseOkHttpClient, selectedProxy, DOH_URL, queryBytes, timeoutMs)
        }

        // 非国内域名（Google/GitHub/Facebook 等被污染目标）：
        // 必须经代理 DoH 拿真实解析结果。代理 DoH 失败时宁可明确失败（SERVFAIL），
        // 也绝不回退国内 DoH / TCP 8.8.8.8 直连——那只会拿到污染 IP，把
        // 「解析失败」变成「连上假 IP 后超时」，更难排查且必然不可用。
        // 两个上游平分总超时，避免「主上游卡满 3 秒、备用再来 3 秒」把一次解析拖到 6 秒。
        dohPost(baseOkHttpClient, selectedProxy, DOH_URL, queryBytes, (timeoutMs * 2) / 3)
            ?: dohPost(baseOkHttpClient, selectedProxy, DOH_URL_BACKUP, queryBytes, timeoutMs / 2)
    }

    /** DoH（POST）请求；经代理时走 OkHttp 代理隧道并 protect 防环回。 */
    private fun dohPost(
        baseOkHttpClient: okhttp3.OkHttpClient,
        selectedProxy: ProxyInfo?,
        url: String,
        queryBytes: ByteArray,
        timeoutMs: Int,
    ): ByteArray? = runCatching {
        val client = if (selectedProxy != null)
            OkHttpFactory.clientWithProxy(
                baseOkHttpClient, selectedProxy, timeoutMs,
                socketProtector = { sock: java.net.Socket ->
                    ProxyVpnService.instance?.protect(sock) ?: false
                },
            )
        else
            baseOkHttpClient.newBuilder()
                .connectTimeout(timeoutMs.toLong(), TimeUnit.MILLISECONDS)
                .readTimeout(timeoutMs.toLong(), TimeUnit.MILLISECONDS)
                .writeTimeout(timeoutMs.toLong(), TimeUnit.MILLISECONDS)
                .callTimeout(timeoutMs.toLong(), TimeUnit.MILLISECONDS)
                .build()

        val body = queryBytes.toRequestBody(DNS_MESSAGE_TYPE)
        val req = Request.Builder().url(url).post(body).build()
        client.newCall(req).execute().use { resp ->
            if (!resp.isSuccessful) return@use null
            resp.body?.bytes()
        }
    }.getOrNull()?.takeIf { it.size >= 12 }
}
