package com.freeproxy.app.data

import android.content.Context
import com.freeproxy.app.CrashLog
import com.freeproxy.app.data.db.AppDatabase
import com.freeproxy.app.data.db.ProxyDao
import com.freeproxy.app.data.db.SourceDao
import com.freeproxy.app.data.model.AnonymityLevel
import com.freeproxy.app.data.model.ProxyInfo
import com.freeproxy.app.data.model.ProxySourceEntity
import com.freeproxy.app.data.model.ProxyType
import com.freeproxy.app.data.model.SpeedLevel
import com.freeproxy.app.discover.BuiltinSources
import com.freeproxy.app.discover.ProxySource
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

    companion object {
        /** 单批 SQL 绑定参数上限内安全写入条数（proxies 约 26 列，200×26=5200 < 999/32766） */
        const val DB_BATCH_SIZE = 200
        /** 单页读取条数：远低于 CursorWindow 2MB 上限 */
        const val PAGE_SIZE = 500
        /** 列表实时流展示上限：按「已选中/已验证/低延迟」优先取前 1500 条 */
        const val UI_LIST_LIMIT = 1500
    }

    /** UI 列表流：轻量投影 + 限量，杜绝 CursorWindow 2MB 溢出闪退 */
    fun observeAll(): Flow<List<ProxyInfo>> = dao.observeCore(UI_LIST_LIMIT)
        .map { rows -> rows.map { it.toProxyInfo() } }

    /** 库中节点真实总数（不受 UI 展示上限影响） */
    fun observeCount(): Flow<Int> = dao.observeCount()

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
        val level = if (latencyMs != null) SpeedLevel.fromLatency(latencyMs) else p.speedLevel
        dao.update(
            p.copy(
                latencyMs = latencyMs ?: p.latencyMs,
                downloadKbps = kbps ?: p.downloadKbps,
                speedLevel = level,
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
            if (r.okL3 || r.targetKey == "google") add("google")
            if (r.okYt || r.targetKey == "github") add("github")
            if (r.okFb || r.targetKey == "facebook") add("facebook")
            if (r.targetKey?.startsWith("custom:") == true) add(r.targetKey)
            p.lastSitesOk.split(',').map { it.trim() }.filter { it.isNotEmpty() }.forEach { add(it) }
        }
        dao.updateValidation(
            id = id,
            g = if ("google" in keys || p.validGoogle) 1 else 0,
            y = if ("github" in keys || p.validYoutube) 1 else 0,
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

    /**
     * 池限额淘汰（对标桌面 core/pool.py）：公开源持续累积会撑到数万条，
     * 造成列表卡顿与验证耗时失控。已选中、已验证可用、自备订阅节点始终保留，
     * 其余按「测过且延迟低 → 新抓取」保留前 cap 条，返回淘汰数量。
     */
    suspend fun trimPool(cap: Int = 1500): Int {
        val all = getAll()
        if (all.size <= cap) return 0
        val protected = all.filter {
            it.selected ||
                it.workCount > 0 ||
                it.validGoogle || it.validYoutube || it.validFacebook ||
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
    // 数据源：内置 + 自定义统一入库（proxy_sources 表）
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

    /** 抓取后回写源状态（OK/ERR + 条数），数据源页可视化 */
    suspend fun setSourceStatus(url: String, ok: Boolean, count: Int) {
        sourceDao.setStatus(
            url = url,
            status = if (ok) "OK" else "ERR",
            count = count,
            fetchedAt = System.currentTimeMillis(),
        )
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
}
