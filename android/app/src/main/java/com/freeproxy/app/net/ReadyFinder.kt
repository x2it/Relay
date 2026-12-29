package com.freeproxy.app.net

import com.freeproxy.app.data.ProxyRepository
import com.freeproxy.app.data.model.ProxyInfo
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.sync.Semaphore
import kotlinx.coroutines.sync.withPermit
import kotlinx.coroutines.withContext

/**
 * 「够用即停」查找器。
 *
 * 回答用户的真实问题：**我要访问 X，帮我找一个能用的**，而不是「把几万个代理全测一遍」。
 *
 * 三段式，代价从低到高：
 *  1. **复用**：库里已有达标节点 → 直接返回，零探测（TTL 内不重测）；
 *  2. **探测**：按优先级分批并发探测，**达标数量一满立即停止**，不跑完整轮次；
 *  3. **维持**：连接后由 [ReadyWatchdog] 周期复测，失效时秒切到下一个已达标节点。
 */
class ReadyFinder(
    private val repo: ProxyRepository,
    private val tester: ValidationTester,
    /** 每批探测前一次性部署全部节点到单内核（零切换，与 VPN 隔离） */
    private val fleetGuard: suspend (List<ProxyInfo>) -> Boolean = { true },
) {
    companion object {
        /**
         * 首批样本：先测这么多条，够用就停。
         *
         * 以前这里叫 MAX_PROBE 并把候选**截断**在 480 条：1500 条节点池里
         * 第 481 条之后的节点永远不会被看一眼，界面上却写「探测 480 条后仍无节点」。
         * 更糟的是它和「本次总量」完全脱钩，用户把总量调到 3000，找可用实际只测 480。
         * 现在它是**起步窗口**，不够就扩样（×2）直到候选全量，一条不漏。
         */
        const val FIRST_SAMPLE = 480

        /** 扩样倍率：窗口不够就翻倍，避免一轮加几十条地磨。 */
        const val SAMPLE_GROWTH = 2
    }

    /** 统一探测层级：L3 按目标网址真实访问（支持预设与自定义网址），不再硬编码站点集合。 */
    private val levels: Set<ValLevel> = setOf(
        ValLevel.L1_TCP, ValLevel.L2_HTTP, ValLevel.L3_HTTPS_GOOGLE,
    )

    /**
     * 库里已经达标的节点（不产生任何网络开销）。
     * 返回前用 getById 补全完整实体：轻量投影不含 configJson，
     * 加密节点若直接拿去连接会因缺 Reality/UUID 等参数启动失败。
     */
    suspend fun readyFromPool(bar: ReadyBar, excludeId: Long = 0L): List<ProxyInfo> =
        withContext(Dispatchers.IO) {
            val picked = repo.getAll()
                .asSequence()
                .filter { it.id != excludeId && it.meetsBar(bar) }
                .sortedByDescending { it.readyScore() }
                .toList()
            picked.mapNotNull { repo.getById(it.id) }
        }

    /**
     * 一键找可用：先复用，够数就返回；不够再探测，达标数一满立即停止。
     *
     * 契约：无论探测成败都**写回验证结果**（[ValidationTester.validate] 超时/异常
     * 一律转 ValResult 返回），否则节点永远停在「未检测」，复用与筛选全部失效。
     *
     * @param onProgress 进度回调（文案, 百分比, 已达标数）
     */
    suspend fun findReady(
        barIn: ReadyBar,
        concurrency: Int = 8,
        timeoutMs: Int = 5000,
        retestIntervalMs: Long = 30 * 60_000L,
        scope: CoroutineScope,
        onProgress: (String, Int, Int) -> Unit = { _, _, _ -> },
    ): ReadyOutcome {
        val bar = barIn.normalized()
        val need = bar.needCount

        // 1) 复用：已有达标节点直接用，不花一次网络请求
        val reused = readyFromPool(bar)
        if (reused.size >= need) {
            val picked = reused.take(need)
            onProgress("已复用 ${picked.size} 个可用节点，无需重新探测", 100, picked.size)
            return ReadyOutcome(
                ready = picked, probed = 0, reused = picked.size, stoppedEarly = true,
                message = "库中已有 ${picked.size} 个可访问 ${bar.site.label} 的节点（${bar.describe()}），直接复用",
            )
        }

        // 2) 探测：只测还没验证或已过期的，按「更可能可用」排序
        val candidates = withContext(Dispatchers.IO) {
            val pending = repo.getPendingValidation(retestIntervalMs)
            // 加密节点（订阅导入的付费节点）**强制重测**，不受 TTL 限制。
            // 原因：历史一次误判 + 30 分钟 TTL 跳过 = 有效节点永久失联。
            // 真机证据：31 个 SS 节点因历史失败记录被 TTL 跳过，从未真正测过 L2，
            // 于是「打标 0 / 可用 0」被固化成了历史结论，而不是当前事实。
            val encrypted = repo.getAll().filter { it.type.isEncryptedNode }
            val merged = (pending + encrypted).distinctBy { it.id }
            merged.asSequence()
                .filter { !it.meetsBar(bar) }
                .sortedWith(
                    compareByDescending<ProxyInfo> { it.type.isEncryptedNode }
                        .thenByDescending { it.reaches(bar) }
                        .thenByDescending { it.workCount > 0 }
                        .thenBy { it.latencyMs ?: Long.MAX_VALUE }
                        .thenByDescending { it.createdAt }
                )
                // 不再截断：候选全量留在这里，探测阶段按「起步样本 → 扩样 → 全量」推进。
                // 截断会让「本次总量 3000」形同虚设，也让「一条不漏」变成谎话。
                .toList()
        }

        if (candidates.isEmpty()) {
            val all = reused
            return ReadyOutcome(
                ready = all, probed = 0, reused = all.size, stoppedEarly = false,
                message = if (all.isEmpty()) {
                    "没有可探测的候选节点，请先抓取或导入节点"
                } else {
                    "已复用 ${all.size} 个可用节点（不足 $need 个），暂无更多候选可探测"
                },
            )
        }

        val ready = reused.toMutableList()
        var probed = 0
        // covers = 这一轮真正可能去测的候选总量（受「本次总量」限制），
        // window = 当前打算测到第几条。起步只测 FIRST_SAMPLE，不够就翻倍扩样，
        // 直到 covers 全量。这样「快速」与「不漏」是同一套逻辑的两个阶段，
        // 不需要用户先去设置里选一个模式。
        val covers = candidates.size
        var window = minOf(FIRST_SAMPLE, covers)
        var rounds = 1
        // 收集每个节点的失败原因，最后按类别汇总给用户看。
        // 39 条一模一样的「unknown」等于没说；「DNS 解析失败 12 条 / 超时 27 条」
        // 才能直接指出问题在哪一层。
        val failReasons = java.util.Collections.synchronizedList(mutableListOf<String>())

        // 批次大小 = 内核 fleet 上限：一次把全部候选常驻进同一个内核。
        // 旧实现按并发数（8）分批 → 每批都要 reload 内核 → 反复重启，
        // 既打断用户正在用的 VPN 出口，又把前几批的内核日志抹掉。
        // 并发闸门：整批留驻内核，但同时在跑的探测数不超过用户设定
        val gate = Semaphore(concurrency.coerceAtLeast(1))
        var cursor = 0
        while (cursor < covers) {
            scope.ensureActive()
            if (cursor >= window) {
                // 窗口用完还没够数：扩样，而不是收工。
                // 「只测了 480 条就说没有」是错的结论；候选有多少就测到多少。
                val grown = minOf(covers,
                    maxOf(window * SAMPLE_GROWTH, cursor + com.freeproxy.app.vpn.SingBoxManager.MAX_FLEET_NODES))
                if (grown <= window) break
                window = grown
                rounds++
                onProgress(
                    "起步 $FIRST_SAMPLE 条没找到够用的，扩样到 $window 条（候选 $covers）",
                    (cursor * 100 / covers).coerceAtMost(99), ready.size,
                )
            }
            val end = minOf(window, cursor + com.freeproxy.app.vpn.SingBoxManager.MAX_FLEET_NODES)
            val chunk = candidates.subList(cursor, end)
            cursor = end
            // 一次性把本批节点常驻内核，探测全程不切换、不打断 VPN
            // 只有「本批里有还没进内核的加密节点」才需要重载内核。
            // 连接中该重载会被拦下（重载会重建 TUN，打断当前所有连接），
            // 这时已部署的节点照常探测，没部署的如实标原因，不再一律判成「内核启动失败」。
            val needsReload = chunk.any {
                it.type.isEncryptedNode &&
                    com.freeproxy.app.vpn.SingBoxManager.probePortOrNull(it) == null
            }
            if (needsReload && !fleetGuard(chunk)) {
                val why = com.freeproxy.app.vpn.SingBoxManager.reloadBlockedReason()
                    ?: "内核启动失败"
                for (p in chunk) {
                    if (com.freeproxy.app.vpn.SingBoxManager.probePortOrNull(p) != null) continue
                    runCatching {
                        repo.updateValidation(
                            p.id,
                            com.freeproxy.app.net.ValResult(ok = false, failReason = why),
                        )
                    }
                }
            }
            // 同时在探测的条数由「同时探测的节点」决定。此前这里把整批一次全发出去，
            // 设置项调了没有任何作用（用户看到的 24 只影响另一个动作，这里是 64 条齐发）。
            // 现在整批仍然常驻同一个内核（避免反复重载），但真正并发的探测数受闸门约束。
            val defs = chunk.map { p ->
                scope.async(Dispatchers.IO) {
                    // validate 不抛超时/网络异常（一律转 ValResult）；只有协程取消会抛出
                    val r = gate.withPermit { tester.validate(
                        p, levels, timeoutMs,
                        targetUrl = bar.targetUrl, targetKey = bar.targetKey,
                        useProbePort = true,
                    ) }
                    runCatching { repo.updateValidation(p.id, r) }
                    r.failReason?.let { failReasons.add(it) }
                    r
                }
            }
            for (d in defs) {
                d.await()
                probed++
            }
            // 一批结束后统一刷新这批节点并判定
            val refreshed = withContext(Dispatchers.IO) {
                chunk.mapNotNull { repo.getById(it.id) }
            }
            for (p in refreshed) {
                if (p.meetsBar(bar) && ready.none { it.id == p.id }) ready.add(p)
            }
            val pct = (cursor * 100 / covers).coerceAtMost(99)
            onProgress(
                "探测中 $probed/$window（候选 $covers，第 $rounds 轮）· " +
                    "可用 ${ready.size}/$need（${bar.site.label}）",
                pct, ready.size,
            )
            if (ready.size >= need) {
                val top = ready.sortedByDescending { it.readyScore() }.take(need)
                return ReadyOutcome(
                    ready = top, probed = probed, reused = reused.size, stoppedEarly = true,
                    message = "已找到 ${top.size} 个可访问 ${bar.site.label} 的节点" +
                        "（探测 $probed 条即够数，停止搜寻）" + summarizeFailures(failReasons),
                )
            }
        }

        val picked = ready.sortedByDescending { it.readyScore() }
        val head = if (picked.isEmpty()) {
            val covered = if (probed < covers) {
                "已测 $probed 条（候选 $covers 条，共 $rounds 轮）后停止"
            } else {
                "候选 $covers 条已全部测完（$rounds 轮）"
            }
            "$covered，仍无节点满足「${bar.describe()}」。" +
                "下一步：在「设置」里放宽延迟上限或更换目标站点，或导入自己的订阅后重新抓取。"
        } else {
            "找到 ${picked.size} 个可用节点（不足 $need 个），已全部保留。"
        }
        return ReadyOutcome(
            ready = picked, probed = probed, reused = reused.size, stoppedEarly = false,
            message = head + summarizeFailures(failReasons),
        )
    }

    /**
     * 把失败原因按类别汇总成一句白话。
     *
     * 原因里可能带端口后缀（reset@21007）与状态码（code:502），这里只取类别维度，
     * 目的是让用户一眼看出「问题出在哪一层」，而不是看到 39 条相同的 unknown。
     */
    private fun summarizeFailures(reasons: List<String>): String {
        if (reasons.isEmpty()) return ""
        val label = mapOf(
            "dns" to "DNS 解析失败",
            "timeout" to "连接超时",
            "reset" to "连接被重置",
            "TLS" to "TLS 握手失败",
            "code" to "目标站返回异常状态码",
            "auth" to "代理认证失败",
            "proxy_refused" to "代理拒绝转发",
            "unknown" to "原因未知",
            "内核启动失败" to "内核启动失败",
            "内核启动失败，无法验证加密节点" to "内核启动失败",
        )
        val groups = reasons
            .map { it.substringBefore('@').substringBefore(':') }
            .groupingBy { it }.eachCount()
            .entries.sortedByDescending { it.value }
        return groups.joinToString(prefix = "｜失败原因：", separator = "、") {
            "${label[it.key] ?: it.key} ${it.value} 条"
        }
    }

    /** 用真实隧道复测单个节点是否仍达标（维持用）。 */
    suspend fun verifyStillReady(
        p: ProxyInfo,
        barIn: ReadyBar,
        timeoutMs: Int = 5000,
    ): Boolean = withContext(Dispatchers.IO) {
        val bar = barIn.normalized()
        val r = tester.validate(
            p, levels, timeoutMs,
            targetUrl = bar.targetUrl, targetKey = bar.targetKey,
        )
        runCatching { repo.updateValidation(p.id, r) }
        r.ok
    }
}
