package com.freeproxy.app.data

import android.content.Context
import com.freeproxy.app.CrashLog
import com.freeproxy.app.data.db.AppDatabase
import com.freeproxy.app.data.db.ProxyDao
import com.freeproxy.app.data.db.SourceDao
import com.freeproxy.app.data.db.SubscriptionDao
import com.freeproxy.app.data.model.AnonymityLevel
import com.freeproxy.app.data.model.ProxyInfo
import com.freeproxy.app.data.model.ProxySourceEntity
import com.freeproxy.app.data.model.ProxyType
import com.freeproxy.app.data.model.SpeedLevel
import com.freeproxy.app.data.model.SubscriptionEntity
import com.freeproxy.app.data.model.SubscriptionUsage
import com.freeproxy.app.discover.BuiltinSources
import com.freeproxy.app.discover.ProxySource
import com.freeproxy.app.discover.SubscriptionFetcher
import com.freeproxy.app.discover.SubscriptionParser
import com.freeproxy.app.net.ValResult
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.map

/**
 * 代理仓库：统一操作代理列表
 */
class ProxyRepository(ctx: Context) {
    private val appContext: Context = ctx.applicationContext
    private val dao: ProxyDao = AppDatabase.get(appContext).proxyDao()
    private val sourceDao: SourceDao = AppDatabase.get(appContext).sourceDao()
    private val subDao: SubscriptionDao = AppDatabase.get(appContext).subscriptionDao()

    companion object {
        /** 单批 SQL 绑定参数上限内安全写入条数（proxies 约 26 列，200×26=5200 < 999/32766） */
        const val DB_BATCH_SIZE = 200
        /** 单页读取条数：远低于 CursorWindow 2MB 上限 */
        const val PAGE_SIZE = 500
        /** 列表实时流展示上限：按「已选中/已验证/低延迟」优先取前 1500 条 */
        const val UI_LIST_LIMIT = 1500

        /** 池保留硬上限：与「本次总量」取小，防止误设成几十万条把手机撑爆。 */
        const val SAFE_POOL_CAP = 50_000
    }

    /** UI 列表流：轻量投影 + 限量，杜绝 CursorWindow 2MB 溢出闪退 */
    fun observeAll(): Flow<List<ProxyInfo>> = dao.observeCore(UI_LIST_LIMIT)
        .map { rows -> rows.map { it.toProxyInfo() } }

    /** 库中节点真实总数（不受 UI 展示上限影响） */
    fun observeCount(): Flow<Int> = dao.observeCount()

    /**
     * 全库可用条数（SQL 聚合，不受 UI 展示上限影响）。
     *
     * 与「浏览器能不能用」同一口径：隧道通、证书可信、至少成功过一次。
     */
    fun observeUsableCount(): Flow<Int> = dao.observeUsableCount()

    /** 全库仅 HTTP 条数（SQL 聚合，不受 UI 展示上限影响）：证书异常的节点不算在内。 */
    fun observeHttpOnlyCount(): Flow<Int> = dao.observeHttpOnlyCount()

    /** 全库证书异常条数：隧道通但证书被换，浏览器会拦。 */
    fun observeCertBadCount(): Flow<Int> = dao.observeCertBadCount()

    /** 分页遍历轻量实体（不含 configJson），供去重/验证/测速等内部逻辑使用 */
    suspend fun getAll(): List<ProxyInfo> {
        val out = mutableListOf<ProxyInfo>()
        var offset = 0
        while (true) {
            val page = dao.getCorePage(PAGE_SIZE, offset)
            if (page.isEmpty()) break
            out.addAll(page.map { it.toProxyInfo() })
            if (page.size < PAGE_SIZE) break
            offset += PAGE_SIZE
        }
        return out
    }

    /** 分页遍历完整实体（含 configJson），仅用于全量备份导出 */
    suspend fun getAllFull(): List<ProxyInfo> {
        val out = mutableListOf<ProxyInfo>()
        var offset = 0
        while (true) {
            val page = dao.getFullPage(PAGE_SIZE, offset)
            if (page.isEmpty()) break
            out.addAll(page)
            if (page.size < PAGE_SIZE) break
            offset += PAGE_SIZE
        }
        return out
    }

    suspend fun getSelected(): ProxyInfo? = dao.getSelected()

    suspend fun getById(id: Long): ProxyInfo? = dao.getById(id)

    suspend fun count(): Int = dao.count()

    suspend fun addOrUpdate(p: ProxyInfo): Long = dao.insert(p)

    /**
     * 批量新增（忽略冲突），返回新增数量。
     *
     * 分批入库：Room 的 @Insert 会把整批展开成单条 SQL 的绑定参数，
     * 一次塞入数千条会触发 SQLite 变量上限 / 大事务内存峰值，
     * 且长时间持有写事务会让 observeAll() 的重排堆积，是抓取收尾闪退的主因之一。
     * 去重键与表唯一索引 (host, port) 保持一致，避免无谓的 IGNORE 冲突。
     */
    suspend fun addAllIfAbsent(list: List<ProxyInfo>): Int {
        val unique = list.filter { it.host.isNotBlank() && it.port in 1..65535 }
            .distinctBy { "${it.host.lowercase()}:${it.port}" }
        var added = 0
        for (batch in unique.chunked(DB_BATCH_SIZE)) {
            val rows = runCatching { dao.insertAll(batch) }.getOrElse { t ->
                CrashLog.write(appContext, "批量入库(${batch.size}条)", t)
                return@getOrElse emptyList()
            }
            added += rows.count { it != -1L }
        }
        return added
    }

    suspend fun updateResult(id: Long, ok: Boolean, latencyMs: Long? = null, kbps: Long? = null) {
        val p = dao.getById(id) ?: return
        // 速度级别只由实测下载速度决定；延迟不再兼任速度（见 SpeedLevel 注释）。
        // 本次没测速就沿用库里已测到的速度重算，绝不让旧档位继续冒充现在的速度。
        val level = SpeedLevel.fromKbps(kbps ?: p.downloadKbps)
        dao.update(
            p.copy(
                // 失败就清掉旧延迟：留着上一次的「90ms · 快」会让用户以为节点还活着，
                // 而这正是「列表全绿、浏览器全打不开」的直接来源。
                latencyMs = if (ok) (latencyMs ?: p.latencyMs) else latencyMs,
                downloadKbps = if (ok) (kbps ?: p.downloadKbps) else kbps,
                speedLevel = if (ok) level else SpeedLevel.UNKNOWN,
                lastChecked = System.currentTimeMillis(),
                workCount = p.workCount + (if (ok) 1 else 0),
                failCount = p.failCount + (if (ok) 0 else 1),
            )
        )
    }

    /**
     * 把 ValidationTester.ValResult 写回数据库：
     *   - L3/L4 站点标记 → validGoogle/Youtube/Facebook + lastSitesOk
     *   - 失败原因 → failReason（仅本次失败才覆盖，成功保留原值）
     *   - HTTPS 隧道能力 → httpsTunnel
     *   顺带复用 updateResult 更新延迟/下载速度/统计
     */
    suspend fun updateValidation(id: Long, r: ValResult) {
        val p = dao.getById(id) ?: return
        val keys = buildSet {
            // 只有真的打开过才写键。旧写法是 `r.okL3 || r.targetKey == "google"`，
            // 于是一次失败的验证也会把 "google" 记成「可达」，节点卡随后就一直宣称
            // 可达一个根本没打通的站点。键是「证据」，不能当作「试过」的记录。
            if (r.okL3) add("google")
            if (r.okGithub) add("github")
            if (r.okFb) add("facebook")
            // X 走站点键而不是布尔列：验证过一次就把 "x" 留在 lastSitesOk 里，
            // 下次选路复用结果，不必重复探测。
            if (r.ok && r.targetKey == "x") add("x")
            if (r.ok && r.targetKey?.startsWith("custom:") == true) add(r.targetKey)
            p.lastSitesOk.split(',').map { it.trim() }.filter { it.isNotEmpty() }.forEach { add(it) }
        }
        dao.updateValidation(
            id = id,
            g = if ("google" in keys || p.validGoogle) 1 else 0,
            y = if ("github" in keys || p.validGithub) 1 else 0,
            f = if ("facebook" in keys || p.validFacebook) 1 else 0,
            sites = keys.joinToString(","),
            reason = if (r.ok) p.failReason else (r.failReason ?: p.failReason),
            https = if (r.httpsTunnel) 1 else 0,
        )
        // 顺便把延迟/下载速度/统计也更新
        updateResult(
            id = id,
            ok = r.ok,
            latencyMs = r.latencyMs,
            kbps = r.downloadKbps,
        )
    }

    suspend fun setSelected(id: Long) = dao.setSelected(id)
    suspend fun clearSelected() = dao.clearSelected()

    suspend fun delete(p: ProxyInfo) = dao.delete(p)

    /** 批量删除（去重/清理场景），单事务执行，避免逐条 IO 造成长时间无响应 */
    suspend fun deleteAll(list: List<ProxyInfo>) {
        if (list.isEmpty()) return
        dao.deleteList(list)
    }
    suspend fun deleteById(id: Long) = dao.deleteById(id)
    suspend fun deleteAll() = dao.deleteAll()
    suspend fun deleteBad(maxFail: Int = 5) = dao.deleteBad(maxFail)

    /** 按失败次数阈值删除坏代理（DAO 显式别名） */
    suspend fun deleteBadByFail(maxFail: Int) = dao.deleteBadByFail(maxFail)

    suspend fun countBad(maxFail: Int): Int = dao.countBad(maxFail)

    /**
     * 池限额淘汰（对标桌面 core/pool.py）：公开源持续累积会撑到数万条，
     * 造成列表卡顿与验证耗时失控。已选中、已验证可用、自备订阅节点始终保留，
     * 其余按「测过且延迟低 → 新抓取」保留前 cap 条，返回淘汰数量。
     */
    suspend fun trimPool(cap: Int = 3000): Int {
        val all = getAll()
        if (all.size <= cap) return 0
        val protected = all.filter {
            it.selected ||
                it.workCount > 0 ||
                it.validGoogle || it.validGithub || it.validFacebook ||
                it.lastSitesOk.split(',').any { k -> k.trim() == "x" } ||
                it.source?.let { s -> s.contains("sub", true) || s.contains("own", true) } == true
        }
        val protectedIds = protected.map { it.id }.toSet()
        val disposable = all.filter { it.id !in protectedIds }
        val keep = disposable.sortedWith(
            compareByDescending<ProxyInfo> { it.latencyMs != null }
                .thenBy { it.latencyMs ?: Long.MAX_VALUE }
                .thenByDescending { it.createdAt }
        ).take((cap - protected.size).coerceAtLeast(0))
        val keepIds = protectedIds + keep.map { it.id }
        val toDelete = all.filter { it.id !in keepIds }
        // 批量按 id 删除：逐条 delete 会触发 N 次 Room invalidation → observeAll()
        // 反复发射 → 列表全量重排堆积，是抓取收尾卡顿/闪退的另一主因。
        for (ids in toDelete.map { it.id }.chunked(DB_BATCH_SIZE)) {
            runCatching { dao.deleteByIds(ids) }.onFailure { t ->
                CrashLog.write(appContext, "池限额淘汰(${ids.size}条)", t)
            }
        }
        return toDelete.size
    }

    /** 返回 L3/L4 至少一个站点验证通过的 TOP n 条（按 workCount 降、延迟升） */
    suspend fun topValid(n: Int): List<ProxyInfo> = dao.topValid(n)

    /** 返回需要验证的代理：从未验证过，或超过 retestIntervalMs 未验证 */
    suspend fun getPendingValidation(retestIntervalMs: Long, limit: Int = 600): List<ProxyInfo> =
        dao.getPendingValidation(System.currentTimeMillis(), retestIntervalMs, limit)

    fun filter(
        type: ProxyType? = null,
        anon: AnonymityLevel? = null,
        country: String? = null,
        host: String? = null,
        speed: SpeedLevel? = null,
    ): Flow<List<ProxyInfo>> = dao.filter(type, anon, country, host, speed)

    // ========================================================================
    // 公开源：内置 + 自定义统一入库（proxy_sources 表）
    // ========================================================================

    fun observeCustomSources(): Flow<List<ProxySourceEntity>> = sourceDao.observeAll()

    suspend fun customSources(): List<ProxySourceEntity> = sourceDao.getAll()

    /** 内置 + 自定义合并（自定义优先，同 URL 覆盖内置） */
    suspend fun allSources(): List<ProxySource> {
        val custom = sourceDao.getAll().map { it.toSource() }
        val customUrls = custom.map { it.url }.toHashSet()
        return custom + BuiltinSources.default.filterNot { it.url in customUrls }
    }

    suspend fun addSourceEntity(e: ProxySourceEntity): Long = sourceDao.insert(e)
    suspend fun updateSourceEntity(e: ProxySourceEntity) = sourceDao.update(e)
    suspend fun deleteSourceEntity(e: ProxySourceEntity) = sourceDao.delete(e)
    suspend fun setSourceEnabled(id: Long, enabled: Boolean) = sourceDao.setEnabled(id, enabled)

    /**
     * 抓取后回写源状态。count 是「源内解析条数」（限量前），error 是失败原因。
     * 成功时 error 必须清空，否则失败过的源会一直挂着旧原因。
     */
    suspend fun setSourceStatus(url: String, ok: Boolean, count: Int, error: String = "") {
        sourceDao.setStatus(
            url = url,
            status = if (ok) "OK" else "ERR",
            count = count,
            error = if (ok) "" else error.ifBlank { "原因未知" },
            fetchedAt = System.currentTimeMillis(),
        )
    }

    /** 内置源未入库时先落库再测试/停用，避免「测了但状态存不住」的假动作 */
    suspend fun ensureSourceEntity(src: ProxySource): ProxySourceEntity {
        sourceDao.getByUrl(src.url)?.let { return it }
        val id = sourceDao.insert(ProxySourceEntity.fromSource(src))
        return sourceDao.getById(id) ?: ProxySourceEntity.fromSource(src, id)
    }

    /** 按 url 批量删除入库源（清理失效只动自定义源，内置源由内置清单兜底重新落库） */
    suspend fun deleteSourcesByUrls(urls: List<String>): Int {
        var n = 0
        for (u in urls) {
            sourceDao.getByUrl(u)?.let {
                sourceDao.delete(it)
                n++
            }
        }
        return n
    }

    /** 补齐缺失的内置源（保留用户已改/已停用项，仅恢复被删的） */
    suspend fun restoreBuiltinSources(): Int {
        var added = 0
        for (src in com.freeproxy.app.discover.BuiltinSources.default) {
            if (sourceDao.getByUrl(src.url) == null) {
                sourceDao.insert(ProxySourceEntity.fromSource(src))
                added++
            }
        }
        return added
    }

    /**
     * 首次启动种子化：把内置源写入库（url 冲突忽略，保留用户已改/已删后的现状）。
     * 返回本次新增条数。
     */
    suspend fun seedBuiltinSourcesIfEmpty(): Int {
        if (sourceDao.count() > 0) return 0
        var added = 0
        for (s in BuiltinSources.default) {
            val id = sourceDao.insert(ProxySourceEntity.fromSource(s))
            if (id > 0) added++
        }
        return added
    }

    // ========================================================================
    // 订阅源（已登记订阅）：登记 / 刷新 / 停用 / 移除
    // 字段语义对齐桌面 core/feeds.py，能力 id 对齐 relay.feeds
    // ========================================================================

    fun observeSubscriptions(): Flow<List<SubscriptionEntity>> = subDao.observeAll()

    suspend fun subscriptions(): List<SubscriptionEntity> = subDao.getAll()

    /** 登记订阅地址（已存在则原样返回既有记录，不重复占位） */
    suspend fun registerSubscription(url: String, name: String? = null): Long {
        val exist = subDao.getByUrl(url)
        if (exist != null) return exist.id
        return subDao.insert(
            SubscriptionEntity(
                name = name?.takeIf { it.isNotBlank() } ?: SubscriptionEntity.guessName(url),
                url = url,
            )
        )
    }

    /**
     * 导入成功即回写状态：地址被登记，且「上次刷新」就是这一次导入，
     * 用户进订阅源页看到的数字与刚才的导入结果一致，不需要再点一次刷新才对上。
     */
    suspend fun markSubscriptionImported(
        url: String,
        count: Int,
        format: String,
        userInfo: String = "",
    ) {
        val id = registerSubscription(url)
        if (id <= 0) return
        val u = SubscriptionUsage.parse(userInfo)
        subDao.setRefreshResultByUrl(
            url = url, count = count, format = format,
            at = System.currentTimeMillis(), status = "OK", error = "",
            usedBytes = u.usedBytes, totalBytes = u.totalBytes,
            expireAt = u.expireAt, usageAt = System.currentTimeMillis(),
        )
    }

    suspend fun setSubscriptionEnabled(id: Long, enabled: Boolean) = subDao.setEnabled(id, enabled)

    /**
     * 改名称/地址：机场换域名、token 重置时不必删了重加（删了启用状态和命名都会丢）。
     * 返回 null 表示成功，否则是可读的拒绝原因；换地址会清掉旧的刷新结论。
     */
    suspend fun updateSubscription(id: Long, name: String?, url: String?): String? {
        val cur = subDao.getById(id) ?: return "这条订阅已经不在了"
        val newUrl = url?.trim().takeUnless { it.isNullOrBlank() } ?: cur.url
        if (!newUrl.startsWith("http://") && !newUrl.startsWith("https://")) {
            return "订阅地址需以 http:// 或 https:// 开头"
        }
        if (newUrl != cur.url) {
            val other = subDao.getByUrl(newUrl)
            if (other != null && other.id != id) return "这个地址已经登记过了"
        }
        val changedUrl = newUrl != cur.url
        subDao.update(
            cur.copy(
                name = name?.trim().takeUnless { it.isNullOrBlank() }
                    ?: if (changedUrl) SubscriptionEntity.guessName(newUrl) else cur.name,
                url = newUrl,
                nodeCount = if (changedUrl) 0 else cur.nodeCount,
                format = if (changedUrl) "" else cur.format,
                lastStatus = if (changedUrl) "" else cur.lastStatus,
                lastError = if (changedUrl) "" else cur.lastError,
                lastRefreshAt = if (changedUrl) 0L else cur.lastRefreshAt,
            )
        )
        return null
    }

    suspend fun removeSubscription(id: Long) = subDao.deleteById(id)

    /** 一次刷新的结果：成功给出新增条数，失败给出可读原因（不猜补） */
    data class FeedRefresh(
        val id: Long,
        val name: String,
        val added: Int,
        val total: Int,
        val format: String,
        val error: String,
    ) {
        val ok: Boolean get() = error.isEmpty()
    }

    /**
     * 刷新一条订阅：拉取 → 解析 → 幂等合并入池 → 回写状态。
     * 全程不抛异常给界面，失败写 lastStatus=ERR 与 lastError，让用户看到真实原因。
     */
    suspend fun refreshSubscription(sub: SubscriptionEntity): FeedRefresh {
        val fetched = SubscriptionFetcher.fetch(appContext, sub.url)
        val body = fetched?.body
        val usage = SubscriptionUsage.parse(fetched?.userInfo ?: "")
        // 到期与流量重置分开取：头里通常只有到期，重置写在正文注释里
        val meta = if (body != null) {
            com.freeproxy.app.discover.SubscriptionMeta.parse(body)
        } else {
            com.freeproxy.app.discover.SubscriptionMeta()
        }
        if (body == null) {
            subDao.setRefreshResult(
                id = sub.id, count = 0, format = "", at = System.currentTimeMillis(),
                status = "ERR", error = "拉取失败：地址不可达或服务端拒绝",
            )
            return FeedRefresh(
                sub.id, sub.name, 0, 0, "",
                "拉取失败：地址不可达或服务端拒绝",
            )
        }
        val result = SubscriptionParser.parse(body, source = "sub")
        if (result.count == 0) {
            val why = result.notes.firstOrNull()
                ?: result.skipped.take(2).joinToString("、").ifBlank { "内容里没有可识别的节点" }
            subDao.setRefreshResult(
                id = sub.id, count = 0, format = result.format, at = System.currentTimeMillis(),
                status = "ERR", error = why,
            )
            return FeedRefresh(sub.id, sub.name, 0, 0, result.format, why)
        }
        val added = addAllIfAbsent(result.proxies)
        subDao.setRefreshResult(
            id = sub.id, count = result.count, format = result.format,
            at = System.currentTimeMillis(), status = "OK", error = "",
            usedBytes = usage.usedBytes, totalBytes = usage.totalBytes,
            expireAt = if (usage.expireAt > 0) usage.expireAt else meta.expireAt,
            usageAt = System.currentTimeMillis(), resetText = meta.resetText,
        )
        return FeedRefresh(sub.id, sub.name, added, result.count, result.format, "")
    }

    /** 批量刷新（只跑启用中的订阅；ids 为空 = 全部启用项） */
    suspend fun refreshSubscriptions(
        ids: Set<Long>? = null,
        onEach: (FeedRefresh) -> Unit = {},
    ): List<FeedRefresh> {
        val targets = subDao.getAll().filter { it.enabled && (ids == null || it.id in ids) }
        val out = mutableListOf<FeedRefresh>()
        for (t in targets) {
            val r = runCatching { refreshSubscription(t) }.getOrElse { e ->
                FeedRefresh(t.id, t.name, 0, 0, "", "刷新异常：${e.javaClass.simpleName}")
            }
            out += r
            onEach(r)
        }
        return out
    }
}
