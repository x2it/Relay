package com.freeproxy.app.discover

import com.freeproxy.app.data.model.ProxyInfo
import com.freeproxy.app.data.model.ProxyType
import org.json.JSONObject

/**
 * 订阅内容解析器：把「一份订阅文本」智能识别并转成节点列表。
 *
 * 识别顺序（命中即用，不硬编码任何具体订阅地址或协议白名单之外的行为）：
 *   1. clash     Clash / mihomo YAML（含 proxies: 段，支持 flow 风格与嵌套 ws-opts/reality-opts）
 *   2. singbox   sing-box / Hiddify JSON（{"outbounds": [...]}）
 *   3. base64    整段 base64（订阅最常见形态），解码后递归识别
 *   4. links     分享链接逐行（ss:// vmess:// vless:// trojan://）
 *   5. html      拿到的是网页而非订阅 → 如实报告，绝不假装导入成功
 *
 * 与桌面端 core/importer.py 同口径，保证同一份订阅在两端解析出同样的节点。
 *
 * 设计原则：**不猜错、要说话**。跳过的条目带原因计入 [Result.skipped]，
 * 调用方可以直接展示给用户，而不是静默丢弃。
 */
object SubscriptionParser {

    /** 解析结果：识别到的格式 + 节点 + 跳过原因。 */
    data class Result(
        val format: String,
        val proxies: List<ProxyInfo>,
        val skipped: List<String> = emptyList(),
        val notes: List<String> = emptyList(),
    ) {
        val count: Int get() = proxies.size

        fun summary(): String = buildString {
            append("识别为 $format，解析出 $count 个节点")
            if (skipped.isNotEmpty()) append("，跳过：${skipped.take(3).joinToString("、")}")
        }
    }

    /** 自动识别并解析。 */
    fun parse(text: String, source: String? = null): Result {
        val raw = text.trim()
        if (raw.isEmpty()) return Result("empty", emptyList(), notes = listOf("内容为空"))

        val fmt = detect(raw)
        return when (fmt) {
            "html" -> Result(
                "html", emptyList(),
                notes = listOf("拿到的是网页而不是订阅：多半是 token 失效、需要登录，或地址少了订阅路径")
            )
            "clash" -> parseClash(raw, source)
            "singbox" -> parseSingBox(raw, source)
            "base64" -> {
                val decoded = tryDecodeBase64(raw)
                    ?: return Result("base64", emptyList(), notes = listOf("base64 解码失败"))
                val inner = parse(decoded, source)
                inner.copy(format = "base64 → ${inner.format}")
            }
            "links" -> parseLinks(raw, source)
            else -> Result(
                "unknown", emptyList(),
                notes = listOf("无法识别的格式：请粘贴订阅内容、分享链接，或 Clash / sing-box 配置")
            )
        }
    }

    /** 只做格式判定，不解析。 */
    fun detect(text: String): String {
        val t = text.trim()
        if (t.isEmpty()) return "empty"
        val low = t.lowercase()
        if (low.startsWith("<!doctype html") || low.startsWith("<html") ||
            (low.contains("<html") && low.contains("</html>"))
        ) return "html"
        if (Regex("""(?m)^\s*proxies\s*:""").containsMatchIn(t) ||
            (low.contains("proxy-groups:") && low.contains("proxies:"))
        ) return "clash"
        if (t.startsWith("{") || t.startsWith("[")) {
            val hasOutbounds = Regex(""""outbounds"\s*:""").containsMatchIn(t)
            if (hasOutbounds) return "singbox"
        }
        if (LINK_PREFIXES.any { p -> t.lineSequence().any { it.trim().startsWith(p, ignoreCase = true) } }) {
            return "links"
        }
        if (tryDecodeBase64(t) != null) return "base64"
        return "unknown"
    }

    private val LINK_PREFIXES = listOf(
        "ss://", "vmess://", "vless://", "trojan://",
        "socks://", "socks5://", "http://", "https://"
    )

    // =====================================================================
    // 分享链接
    // =====================================================================

    private fun parseLinks(text: String, source: String?): Result {
        val out = mutableListOf<ProxyInfo>()
        val skipped = mutableListOf<String>()
        for (line in text.lineSequence()) {
            val s = line.trim()
            if (s.isEmpty() || s.startsWith("#") || s.startsWith(";")) continue
            if (LINK_PREFIXES.none { s.startsWith(it, ignoreCase = true) }) continue
            val node = ShareLinkParser.parse(s, source)
            if (node == null) {
                val scheme = s.substringBefore("://")
                val reason = "$scheme 解析失败"
                if (reason !in skipped) skipped.add(reason)
            } else {
                out.add(node)
            }
        }
        return Result("links", out, skipped)
    }

    // =====================================================================
    // Clash / mihomo YAML
    // =====================================================================

    /**
     * 解析 proxies: 段。
     *
     * 不引入 YAML 依赖：机场订阅的 proxies 段绝大多数是「每行一个 flow 映射」，
     * 这里按行解析并支持嵌套的 ws-opts / reality-opts / grpc-opts。
     */
    private fun parseClash(text: String, source: String?): Result {
        val items = parseClashProxies(text)
        val out = mutableListOf<ProxyInfo>()
        val skipped = mutableListOf<String>()
        for (item in items) {
            val node = clashItemToProxy(item, source, skipped)
            if (node != null) out.add(node)
        }
        if (items.isEmpty()) {
            return Result("clash", out, skipped, listOf("没有找到 proxies 段"))
        }
        return Result("clash", out, skipped)
    }

    /** 取出 proxies: 段的原始条目行。 */
    private fun parseClashProxies(text: String): List<String> {
        val lines = text.lines()
        var start = -1
        for (i in lines.indices) {
            if (Regex("""^\s*proxies\s*:\s*$""").matches(lines[i])) {
                start = i + 1
                break
            }
        }
        if (start < 0) return emptyList()
        val out = mutableListOf<String>()
        for (i in start until lines.size) {
            val line = lines[i]
            if (line.isBlank() || line.trimStart().startsWith("#")) continue
            val indent = line.length - line.trimStart().length
            if (indent == 0 && !line.trimStart().startsWith("-")) break  // proxies 段结束
            val trimmed = line.trim()
            if (trimmed.startsWith("- ")) out.add(trimmed.removePrefix("- ").trim())
        }
        return out
    }

    /** 把一条 Clash 条目（flow 映射字符串）转成节点。 */
    private fun clashItemToProxy(
        body: String,
        source: String?,
        skipped: MutableList<String>,
    ): ProxyInfo? {
        val map = parseFlowMapping(body)
        if (map.isEmpty()) {
            skipped.add("Clash 条目无法解析")
            return null
        }
        val type = (map["type"] ?: "").toString().lowercase()
        val server = (map["server"] ?: map["address"] ?: "").toString()
        val port = (map["port"] ?: "").toString().toIntOrNull()
        if (server.isBlank() || port == null || port !in 1..65535) {
            skipped.add("Clash 条目缺 server/port")
            return null
        }
        val name = (map["name"] ?: "").toString()
        // 机场订阅常把「剩余流量/套餐到期/导航页」等信息条目伪装成节点，必须剔除，
        // 否则它们会混进列表当假节点（如「剩余流量：193.6 GB」）。
        if (isInfoPseudoNode(name)) {
            skipped.add("信息条目「${name.take(16)}」")
            return null
        }
        val ws = map["ws-opts"] as? Map<*, *>
        val headers = ws?.get("headers") as? Map<*, *>
        val grpc = map["grpc-opts"] as? Map<*, *>
        val reality = map["reality-opts"] as? Map<*, *>
        val network = (map["network"] ?: "tcp").toString().lowercase()

        val base: ProxyInfo? = when (type) {
            "ss", "shadowsocks" -> {
                val cfg = JSONObject()
                    .put("type", "shadowsocks")
                    .put("server", server)
                    .put("server_port", port)
                    .put("method", (map["cipher"] ?: "aes-256-gcm").toString())
                    .put("password", (map["password"] ?: "").toString())
                ProxyInfo(
                    host = server, port = port, type = ProxyType.SHADOWSOCKS,
                    username = (map["cipher"] ?: "").toString(),
                    password = (map["password"] ?: "").toString(),
                    nodeName = name.ifBlank { "$server:$port" },
                    configJson = cfg.toString(),
                    source = source ?: "clash",
                )
            }

            "vmess" -> {
                val cfg = JSONObject()
                    .put("type", "vmess")
                    .put("server", server)
                    .put("server_port", port)
                    .put("uuid", (map["uuid"] ?: "").toString())
                    .put("alterId", (map["alterId"] ?: "0").toString().toIntOrNull() ?: 0)
                    .put("security", (map["cipher"] ?: "auto").toString())
                    .put("network", network)
                    .put("tls", if (truthy(map["tls"])) "tls" else "none")
                    .put("sni", (map["servername"] ?: map["sni"] ?: "").toString())
                    .put("host", (headers?.get("Host") ?: headers?.get("host") ?: "").toString())
                    .put("path", (ws?.get("path") ?: "/").toString())
                ProxyInfo(
                    host = server, port = port, type = ProxyType.VMESS,
                    username = (map["uuid"] ?: "").toString(), password = null,
                    nodeName = name.ifBlank { "$server:$port" },
                    configJson = cfg.toString(),
                    source = source ?: "clash",
                )
            }

            "vless" -> {
                val cfg = JSONObject()
                    .put("type", "vless")
                    .put("server", server)
                    .put("server_port", port)
                    .put("uuid", (map["uuid"] ?: "").toString())
                    .put("flow", (map["flow"] ?: "").toString())
                    .put("network", network)
                    .put("tls", if (truthy(map["tls"]) || reality != null) "tls" else "none")
                    .put("sni", (map["servername"] ?: map["sni"] ?: "").toString())
                    .put("host", (headers?.get("Host") ?: headers?.get("host") ?: "").toString())
                    .put("path", (ws?.get("path") ?: grpc?.get("grpc-service-name") ?: "").toString())
                    .put("fp", (map["client-fingerprint"] ?: "").toString())
                    .put("encryption", "none")
                // Reality：没有它，订阅里的 vless 节点会全部连不上
                if (reality != null) {
                    cfg.put("reality", true)
                        .put("publicKey", (reality["public-key"] ?: "").toString())
                        .put("shortId", (reality["short-id"] ?: "").toString())
                }
                ProxyInfo(
                    host = server, port = port, type = ProxyType.VLESS,
                    username = (map["uuid"] ?: "").toString(), password = null,
                    nodeName = name.ifBlank { "$server:$port" },
                    configJson = cfg.toString(),
                    source = source ?: "clash",
                )
            }

            "trojan" -> {
                val cfg = JSONObject()
                    .put("type", "trojan")
                    .put("server", server)
                    .put("server_port", port)
                    .put("password", (map["password"] ?: "").toString())
                    .put("sni", (map["sni"] ?: map["servername"] ?: "").toString())
                    .put("network", network)
                    .put("tls", "tls")
                    .put("host", (headers?.get("Host") ?: headers?.get("host") ?: "").toString())
                    .put("path", (ws?.get("path") ?: "").toString())
                    .put("fp", (map["client-fingerprint"] ?: "").toString())
                ProxyInfo(
                    host = server, port = port, type = ProxyType.TROJAN,
                    username = (map["password"] ?: "").toString(), password = null,
                    nodeName = name.ifBlank { "$server:$port" },
                    configJson = cfg.toString(),
                    source = source ?: "clash",
                )
            }

            "http", "https" -> ProxyInfo(
                host = server, port = port,
                type = if (truthy(map["tls"]) || type == "https") ProxyType.HTTPS else ProxyType.HTTP,
                username = (map["username"] ?: "").toString().ifBlank { null },
                password = (map["password"] ?: "").toString().ifBlank { null },
                nodeName = name.ifBlank { "$server:$port" },
                source = source ?: "clash",
            )

            "socks5" -> ProxyInfo(
                host = server, port = port, type = ProxyType.SOCKS5,
                username = (map["username"] ?: "").toString().ifBlank { null },
                password = (map["password"] ?: "").toString().ifBlank { null },
                nodeName = name.ifBlank { "$server:$port" },
                source = source ?: "clash",
            )

            else -> {
                val reason = "Clash 协议 $type 不支持"
                if (reason !in skipped) skipped.add(reason)
                null
            }
        }
        return base?.let { enrichRegion(it, name) }
    }

    /** 订阅里的流量/到期/导航信息条目（伪装成 ss 节点），不是真实代理。 */
    private val INFO_PSEUDO = Regex(
        "(剩余流量|已用流量|套餐到期|距离下次|到期时间|导航页|官网地址|流量重置|重置时间|过期时间)",
    )

    private fun isInfoPseudoNode(name: String): Boolean {
        val n = name.trim()
        return n.isEmpty() ||
            INFO_PSEUDO.containsMatchIn(n) ||
            n.startsWith("http://") || n.startsWith("https://")
    }

    /** 从节点名推断国家/地区，补齐订阅节点缺失的结构化地区字段。 */
    private fun enrichRegion(node: ProxyInfo, name: String): ProxyInfo {
        if (!node.countryCode.isNullOrBlank()) return node
        val r = CountryInfer.infer(name) ?: return node
        return node.copy(country = r.country, countryCode = r.code)
    }

    private fun truthy(v: Any?): Boolean = when (v) {
        null -> false
        is Boolean -> v
        is Number -> v.toInt() != 0
        else -> {
            val s = v.toString().lowercase()
            s == "true" || s == "1" || s == "yes"
        }
    }

    /**
     * 解析 `{ k: v, k2: { a: b } }` 这种单行 flow 映射。
     * 引号、花括号、方括号内的逗号不会被切分。
     */
    private fun parseFlowMapping(body: String): Map<String, Any> {
        var s = body.trim()
        if (s.startsWith("{")) s = s.substring(1)
        if (s.endsWith("}")) s = s.substring(0, s.length - 1)
        val out = mutableMapOf<String, Any>()
        for (part in splitTopLevel(s)) {
            val idx = part.indexOf(':')
            if (idx < 0) continue
            val key = part.substring(0, idx).trim().trim('"', '\'')
            val rawVal = part.substring(idx + 1).trim()
            if (key.isEmpty()) continue
            out[key] = parseValue(rawVal)
        }
        return out
    }

    private fun parseValue(v: String): Any {
        val t = v.trim()
        if (t.isEmpty()) return ""
        if (t.length >= 2 && (t[0] == '"' || t[0] == '\'') && t[t.length - 1] == t[0]) {
            return t.substring(1, t.length - 1)
        }
        if (t.startsWith("{") && t.endsWith("}")) return parseFlowMapping(t)
        if (t.startsWith("[") && t.endsWith("]")) {
            val inner = t.substring(1, t.length - 1)
            return splitTopLevel(inner).map { parseValue(it) }
        }
        return t
    }

    /** 按逗号切分，忽略引号 / 花括号 / 方括号内的逗号。 */
    private fun splitTopLevel(body: String): List<String> {
        val parts = mutableListOf<String>()
        val buf = StringBuilder()
        var depth = 0
        var quote: Char? = null
        for (ch in body) {
            if (quote != null) {
                buf.append(ch)
                if (ch == quote) quote = null
                continue
            }
            when (ch) {
                '"', '\'' -> {
                    quote = ch
                    buf.append(ch)
                }
                '{', '[' -> {
                    depth++
                    buf.append(ch)
                }
                '}', ']' -> {
                    depth--
                    buf.append(ch)
                }
                ',' -> if (depth == 0) {
                    parts.add(buf.toString())
                    buf.setLength(0)
                } else {
                    buf.append(ch)
                }
                else -> buf.append(ch)
            }
        }
        if (buf.toString().isNotBlank()) parts.add(buf.toString())
        return parts.map { it.trim() }.filter { it.isNotEmpty() }
    }

    // =====================================================================
    // sing-box / Hiddify JSON
    // =====================================================================

    private fun parseSingBox(text: String, source: String?): Result {
        val root = runCatching { org.json.JSONObject(text) }.getOrNull()
            ?: return Result("singbox", emptyList(), notes = listOf("JSON 解析失败"))
        val outs = root.optJSONArray("outbounds")
            ?: return Result("singbox", emptyList(), notes = listOf("没有 outbounds 段"))
        val list = mutableListOf<ProxyInfo>()
        val skipped = mutableListOf<String>()
        for (i in 0 until outs.length()) {
            val o = outs.optJSONObject(i) ?: continue
            val type = o.optString("type").lowercase()
            // 结构性出站（组/直连/黑洞）不是节点，静默跳过
            if (type in setOf("selector", "urltest", "direct", "block", "dns", "wireguard")) continue
            val node = singboxOutboundToProxy(o, source, skipped)
            if (node != null) list.add(node)
        }
        return Result("singbox", list, skipped)
    }

    private fun singboxOutboundToProxy(
        o: JSONObject,
        source: String?,
        skipped: MutableList<String>,
    ): ProxyInfo? {
        val type = o.optString("type").lowercase()
        val server = o.optString("server")
        val port = o.optInt("server_port", o.optInt("port", 0))
        if (server.isBlank() || port !in 1..65535) {
            skipped.add("sing-box 出站缺 server/port")
            return null
        }
        val tag = o.optString("tag")
        val tls = o.optJSONObject("tls")
        val transport = o.optJSONObject("transport")
        val net = transport?.optString("type")?.ifBlank { "tcp" } ?: "tcp"
        val headers = transport?.optJSONObject("headers")
        val host = headers?.optString("Host")?.ifBlank { null }
        val path = transport?.optString("path")?.ifBlank { null }
        val sni = tls?.optString("server_name")?.ifBlank { "" } ?: ""
        val tlsOn = tls?.optBoolean("enabled", false) ?: false

        return when (type) {
            "shadowsocks" -> {
                val cfg = JSONObject()
                    .put("type", "shadowsocks")
                    .put("server", server)
                    .put("server_port", port)
                    .put("method", o.optString("method"))
                    .put("password", o.optString("password"))
                ProxyInfo(
                    host = server, port = port, type = ProxyType.SHADOWSOCKS,
                    username = o.optString("method"), password = o.optString("password"),
                    nodeName = tag.ifBlank { "$server:$port" },
                    configJson = cfg.toString(), source = source ?: "singbox",
                )
            }

            "vmess" -> {
                val cfg = JSONObject()
                    .put("type", "vmess").put("server", server).put("server_port", port)
                    .put("uuid", o.optString("uuid"))
                    .put("alterId", o.optInt("alter_id", 0))
                    .put("security", o.optString("security").ifBlank { "auto" })
                    .put("network", net)
                    .put("tls", if (tlsOn) "tls" else "none")
                    .put("sni", sni)
                    .put("host", host).put("path", path)
                ProxyInfo(
                    host = server, port = port, type = ProxyType.VMESS,
                    username = o.optString("uuid"), password = null,
                    nodeName = tag.ifBlank { "$server:$port" },
                    configJson = cfg.toString(), source = source ?: "singbox",
                )
            }

            "vless" -> {
                val reality = tls?.optJSONObject("reality")
                val utls = tls?.optJSONObject("utls")
                val cfg = JSONObject()
                    .put("type", "vless").put("server", server).put("server_port", port)
                    .put("uuid", o.optString("uuid"))
                    .put("flow", o.optString("flow"))
                    .put("network", net)
                    .put("tls", if (tlsOn) "tls" else "none")
                    .put("sni", sni)
                    .put("host", host).put("path", path)
                    .put("fp", utls?.optString("fingerprint")?.ifBlank { null })
                    .put("encryption", "none")
                if (reality != null && reality.optBoolean("enabled", false)) {
                    cfg.put("reality", true)
                        .put("publicKey", reality.optString("public_key"))
                        .put("shortId", reality.optString("short_id"))
                }
                ProxyInfo(
                    host = server, port = port, type = ProxyType.VLESS,
                    username = o.optString("uuid"), password = null,
                    nodeName = tag.ifBlank { "$server:$port" },
                    configJson = cfg.toString(), source = source ?: "singbox",
                )
            }

            "trojan" -> {
                val cfg = JSONObject()
                    .put("type", "trojan").put("server", server).put("server_port", port)
                    .put("password", o.optString("password"))
                    .put("sni", sni).put("network", net).put("tls", "tls")
                    .put("host", host).put("path", path)
                ProxyInfo(
                    host = server, port = port, type = ProxyType.TROJAN,
                    username = o.optString("password"), password = null,
                    nodeName = tag.ifBlank { "$server:$port" },
                    configJson = cfg.toString(), source = source ?: "singbox",
                )
            }

            "http", "https" -> ProxyInfo(
                host = server, port = port,
                type = if (tlsOn || type == "https") ProxyType.HTTPS else ProxyType.HTTP,
                username = o.optString("username").ifBlank { null },
                password = o.optString("password").ifBlank { null },
                nodeName = tag.ifBlank { "$server:$port" },
                source = source ?: "singbox",
            )

            "socks", "socks5" -> ProxyInfo(
                host = server, port = port, type = ProxyType.SOCKS5,
                username = o.optString("username").ifBlank { null },
                password = o.optString("password").ifBlank { null },
                nodeName = tag.ifBlank { "$server:$port" },
                source = source ?: "singbox",
            )

            else -> {
                val reason = "sing-box 协议 $type 不支持"
                if (reason !in skipped) skipped.add(reason)
                null
            }
        }
    }

    // =====================================================================
    // base64
    // =====================================================================

    /** 整段 base64 解码；解码后必须含 "://" 才认可，避免把普通文本误当 base64。 */
    private fun tryDecodeBase64(text: String): String? {
        val compact = text.filter { !it.isWhitespace() }
        if (compact.length < 16) return null
        if (compact.any { !(it.isLetterOrDigit() || it in "+/=-_") }) return null
        return runCatching {
            val normalized = compact.replace('-', '+').replace('_', '/')
            val pad = normalized.length % 4
            val padded = if (pad != 0) normalized + "=".repeat(4 - pad) else normalized
            // 用 java.util.Base64 而非 android.util.Base64：前者是 JDK 标准实现，
            // 在 Android 与 JVM 单元测试里行为一致，可直接被测试覆盖。
            val decoded = String(
                java.util.Base64.getDecoder().decode(padded),
                Charsets.UTF_8
            )
            if (decoded.contains("://") || decoded.contains("proxies:")) decoded else null
        }.getOrNull()
    }
}
