package com.freeproxy.app.net

import com.freeproxy.app.data.ProxyRepository
import com.freeproxy.app.data.model.ProxyInfo
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/** 自检单项：阶段名与桌面 core/selftest.py 对齐。 */
data class SelfTestItem(
    val stage: String,
    val ok: Boolean,
    val detail: String,
)

/** 自检报告：结论只有三种白话，不伪造「已连接」。 */
data class SelfTestReport(
    val node: String,
    val items: List<SelfTestItem>,
    val passed: Boolean,
    val conclusion: String,
    val advice: String,
)

/**
 * 链路自检：回答「配置对不对」。
 *
 * 对应桌面 `Relay.exe --selftest` / `relayctl doctor` 与 Web `/api/v1/health`：
 * 按选路口径取已选节点或最多 3 个候选，用 ValidationTester 逐级真隧道探测
 * （L1 TCP → L2 HTTP → L3 HTTPS CONNECT），杜绝直连假阳性。
 */
class LinkSelfTest(
    private val repo: ProxyRepository,
    private val tester: ValidationTester,
) {
    companion object {
        /**
         * 与桌面 core/egress.py 的 SITES 逐项对齐（顺序也一致）。
         * 改这里就要一起改那边，否则四端对「出口可用」的理解会分叉。
         */
        val SITES: List<Pair<String, String>> = listOf(
            "google" to "https://www.google.com/",
            "youtube" to "https://www.youtube.com/",
            "facebook" to "https://www.facebook.com/",
            "github" to "https://github.com/",
            "twitter" to "https://twitter.com/",
            "x" to "https://x.com/",
            "wikipedia" to "https://www.wikipedia.org/",
        )

        /** 判定「页面真的打开了」的最小字节数，与桌面 MIN_BYTES 同量级。 */
        private const val SITE_MIN_BYTES = 2L * 1024
    }

    suspend fun run(selectedId: Long = 0, timeoutMs: Int = 5000): SelfTestReport =
        withContext(Dispatchers.IO) {
            val all = repo.getAll()
            if (all.isEmpty()) {
                return@withContext SelfTestReport(
                    node = "—",
                    items = emptyList(),
                    passed = false,
                    conclusion = "未发现节点",
                    advice = "点「抓取」获取公开节点，或导入自备订阅",
                )
            }
            val selected = all.firstOrNull { it.id == selectedId }
            val candidates = buildList<ProxyInfo> {
                selected?.let { add(it) }
                addAll(
                    all.asSequence()
                        .filter { it.workCount > 0 || it.validGoogle || it.validGithub || it.validFacebook }
                        .sortedBy { it.latencyMs ?: Long.MAX_VALUE }
                        .take(4)
                )
                addAll(all.asSequence().take(2))
            }.distinctBy { it.id }.take(3)

            val tried = mutableListOf<String>()
            var lastItems: List<SelfTestItem> = emptyList()
            for (p in candidates) {
                val r = tester.validate(
                    p,
                    setOf(ValLevel.L1_TCP, ValLevel.L2_HTTP, ValLevel.L3_HTTPS_GOOGLE),
                    timeoutMs,
                    retries = 1,
                )
                val latency = r.latencyMs?.let { "${it}ms" }
                val base = listOf(
                    SelfTestItem("节点连通", r.okL1, if (r.okL1) (latency ?: "已连通") else (r.failReason ?: "不可达")),
                    SelfTestItem("HTTP 转发", r.okL2, if (r.okL2) (latency ?: "已连通") else (r.failReason ?: "未通过")),
                    SelfTestItem("HTTPS 隧道", r.okL3, if (r.okL3) (latency ?: "已连通") else (r.failReason ?: "未通过")),
                )
                // 隧道通了才值得花流量去开真实网站：四个目标与桌面 core/egress.SITES 一致
                val sites = if (r.okL3) {
                    tester.checkSites(p, SITES, timeoutMs, minBytesOk = SITE_MIN_BYTES)
                        .map { SelfTestItem("打开 ${it.site}", it.ok, it.detail) }
                } else {
                    SITES.map { SelfTestItem("打开 ${it.first}", false, "隧道未通，跳过") }
                }
                val items = base + sites
                lastItems = items
                tried.add("${p.display()}（${r.failReason ?: "通过"}）")
                // 与桌面同口径：隧道通 + Google/Facebook 至少一个真打开，才算出口可用。
                // 只有隧道通却打不开站点的，如实说「隧道通、打不开网站」，不冒充通过。
                val coreOk = sites.any {
                    it.ok && (it.stage == "打开 google" || it.stage == "打开 facebook")
                }
                if (r.okL3 && coreOk) {
                    return@withContext SelfTestReport(
                        node = p.display(),
                        items = items,
                        passed = true,
                        conclusion = "出口可用",
                        advice = "返回首页点「连接」建立 VPN 隧道",
                    )
                }
                if (r.okL3) {
                    lastItems = items
                }
            }
            val tunnelOnly = lastItems.any { it.stage == "HTTPS 隧道" && it.ok }
            SelfTestReport(
                node = tried.joinToString(" · "),
                items = lastItems,
                passed = false,
                conclusion = if (tunnelOnly) "隧道通，但打不开网站" else "节点失效",
                advice = if (tunnelOnly) {
                    "换一个节点再自检：隧道通不代表站点可访问"
                } else {
                    "点「抓取」更新节点，或导入自备订阅后重试"
                },
            )
        }
}
