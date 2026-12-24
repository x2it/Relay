package com.freeproxy.app.data.model

import androidx.room.ColumnInfo

/**
 * 代理列表轻量投影：排除 configJson / failReason / lastSitesOk 等长文本字段。
 *
 * Android 的 CursorWindow 单个上限只有 2MB，SELECT * 读取数万条节点时，
 * 会在游标填充阶段溢出并抛出
 * `IllegalStateException: Couldn't read row N, col 1 from CursorWindow`。
 * 列表展示、去重、测速、够用标准筛选都不需要完整的 configJson，
 * 只有真正建立 VPN 连接与导出全量备份时才按需读取单条/分页完整实体。
 */
data class ProxyCore(
    val id: Long,
    val host: String,
    val port: Int,
    val type: ProxyType,
    val username: String?,
    val password: String?,
    val country: String?,
    val countryCode: String?,
    val anonymity: AnonymityLevel,
    val https: Boolean,
    val latencyMs: Long?,
    val downloadKbps: Long?,
    val speedLevel: SpeedLevel,
    val source: String?,
    val lastChecked: Long,
    val workCount: Int,
    val failCount: Int,
    val selected: Boolean,
    val createdAt: Long,
    val validGoogle: Boolean,
    /** L4 GitHub 站点验证结果；DB 列名 validYoutube 为历史遗留 */
    @ColumnInfo(name = "validYoutube") val validGithub: Boolean,
    val validFacebook: Boolean,
    val httpsTunnel: Boolean,
    val nodeName: String?,
) {
    fun toProxyInfo(): ProxyInfo = ProxyInfo(
        id = id,
        host = host,
        port = port,
        type = type,
        username = username,
        password = password,
        country = country,
        countryCode = countryCode,
        anonymity = anonymity,
        https = https,
        latencyMs = latencyMs,
        downloadKbps = downloadKbps,
        speedLevel = speedLevel,
        source = source,
        lastChecked = lastChecked,
        workCount = workCount,
        failCount = failCount,
        selected = selected,
        createdAt = createdAt,
        validGoogle = validGoogle,
        validGithub = validGithub,
        validFacebook = validFacebook,
        httpsTunnel = httpsTunnel,
        nodeName = nodeName,
    )
}
