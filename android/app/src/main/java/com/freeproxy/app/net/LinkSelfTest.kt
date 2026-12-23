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

/** 自检报告：结论只有三种人话，不伪造「已连接」。 */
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
                        .filter { it.workCount > 0 || it.validGoogle || it.validYoutube || it.validFacebook }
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
                val items = listOf(
                    SelfTestItem("节点连通", r.okL1, if (r.okL1) (latency ?: "已连通") else (r.failReason ?: "不可达")),
                    SelfTestItem("HTTP 转发", r.okL2, if (r.okL2) (latency ?: "已连通") else (r.failReason ?: "未通过")),
                    SelfTestItem("HTTPS 隧道", r.okL3, if (r.okL3) (latency ?: "已连通") else (r.failReason ?: "未通过")),
                )
                lastItems = items
                tried.add("${p.display()}（${r.failReason ?: "通过"}）")
                if (r.ok) {
                    return@withContext SelfTestReport(
                        node = p.display(),
                        items = items,
                        passed = true,
                        conclusion = "链路可用",
                        advice = "返回首页点「连接」建立 VPN 隧道",
                    )
                }
            }
            SelfTestReport(
                node = tried.joinToString(" · "),
                items = lastItems,
                passed = false,
                conclusion = "节点失效",
                advice = "点「抓取」更新节点，或导入自备订阅后重试",
            )
        }
}
