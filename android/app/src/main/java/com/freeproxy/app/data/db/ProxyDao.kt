package com.freeproxy.app.data.db

import androidx.room.Dao
import androidx.room.Delete
import androidx.room.Insert
import androidx.room.OnConflictStrategy
import androidx.room.Query
import androidx.room.Update
import com.freeproxy.app.data.model.AnonymityLevel
import com.freeproxy.app.data.model.ProxyCore
import com.freeproxy.app.data.model.ProxyInfo
import com.freeproxy.app.data.model.ProxyType
import com.freeproxy.app.data.model.SpeedLevel
import kotlinx.coroutines.flow.Flow

@Dao
interface ProxyDao {

    /** 列表实时流：只投影 UI 所需列并限量，避免 CursorWindow 2MB 溢出 */
    @Query("""
        SELECT id, host, port, type, username, password, country, countryCode,
               anonymity, https, latencyMs, downloadKbps, speedLevel, source,
               lastChecked, workCount, failCount, selected, createdAt,
               validGoogle, validYoutube, validFacebook, httpsTunnel, nodeName
        FROM proxies
        ORDER BY selected DESC,
                 CASE WHEN validGoogle=1 OR validYoutube=1 OR validFacebook=1 THEN 0 ELSE 1 END,
                 CASE WHEN latencyMs IS NULL THEN 1 ELSE 0 END,
                 latencyMs ASC,
                 workCount DESC
        LIMIT :limit
    """)
    fun observeCore(limit: Int): Flow<List<ProxyCore>>

    /** 分页读取轻量投影（内部全量遍历用，不会触发 CursorWindow 溢出） */
    @Query("""
        SELECT id, host, port, type, username, password, country, countryCode,
               anonymity, https, latencyMs, downloadKbps, speedLevel, source,
               lastChecked, workCount, failCount, selected, createdAt,
               validGoogle, validYoutube, validFacebook, httpsTunnel, nodeName
        FROM proxies
        ORDER BY selected DESC,
                 CASE WHEN validGoogle=1 OR validYoutube=1 OR validFacebook=1 THEN 0 ELSE 1 END,
                 CASE WHEN latencyMs IS NULL THEN 1 ELSE 0 END,
                 latencyMs ASC,
                 workCount DESC
        LIMIT :limit OFFSET :offset
    """)
    suspend fun getCorePage(limit: Int, offset: Int): List<ProxyCore>

    /** 分页读取完整实体（含 configJson），仅用于全量备份导出 */
    @Query("""
        SELECT * FROM proxies
        ORDER BY id ASC
        LIMIT :limit OFFSET :offset
    """)
    suspend fun getFullPage(limit: Int, offset: Int): List<ProxyInfo>

    @Query("SELECT COUNT(*) FROM proxies")
    fun observeCount(): Flow<Int>

    /**
     * 全库「可用」条数（= 隧道实测通过：lastChecked>0 且 httpsTunnel 且 workCount>0）。
     *
     * 为什么不复用界面那份列表来数：UI 列表有 1500 条展示上限，库里 3000 条时
     * 按列表数出来的「可用」只算了前 1500 条，是假数。计数必须走 SQL 聚合。
     */
    @Query("""
        SELECT COUNT(*) FROM proxies
        WHERE lastChecked > 0 AND httpsTunnel = 1 AND workCount > 0
          AND (failReason IS NULL OR failReason != 'cert')
    """)
    fun observeUsableCount(): Flow<Int>

    /** 全库「仅 HTTP」条数（能代理明文、建不了 HTTPS 隧道），同样是 SQL 聚合。 */
    @Query("""
        SELECT COUNT(*) FROM proxies
        WHERE lastChecked > 0 AND httpsTunnel = 0 AND workCount > 0
          AND (failReason IS NULL OR failReason != 'cert')
    """)
    fun observeHttpOnlyCount(): Flow<Int>

    /** 证书被中间人换掉的条数：能建隧道，但浏览器会报「连接不是专用连接」，单列一档。 */
    @Query("SELECT COUNT(*) FROM proxies WHERE lastChecked > 0 AND failReason = 'cert'")
    fun observeCertBadCount(): Flow<Int>

    @Query("""
        SELECT * FROM proxies WHERE selected = 1
        ORDER BY CASE WHEN latencyMs IS NULL THEN 1 ELSE 0 END,
                 latencyMs ASC LIMIT 1
    """)
    suspend fun getSelected(): ProxyInfo?

    @Query("SELECT * FROM proxies WHERE id = :id")
    suspend fun getById(id: Long): ProxyInfo?

    @Query("SELECT COUNT(*) FROM proxies")
    suspend fun count(): Int

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun insert(proxy: ProxyInfo): Long

    @Insert(onConflict = OnConflictStrategy.IGNORE)
    suspend fun insertAll(list: List<ProxyInfo>): List<Long>

    @Update
    suspend fun update(proxy: ProxyInfo)

    @Update
    suspend fun updateAll(list: List<ProxyInfo>)

    @Delete
    suspend fun delete(proxy: ProxyInfo)

    @Delete
    suspend fun deleteList(list: List<ProxyInfo>)

    /** 按 id 批量删除：池限额淘汰/清理失效走单条 SQL，避免逐条 delete 触发大量 Flow 重算 */
    @Query("DELETE FROM proxies WHERE id IN (:ids)")
    suspend fun deleteByIds(ids: List<Long>)

    @Query("DELETE FROM proxies WHERE id = :id")
    suspend fun deleteById(id: Long)

    @Query("DELETE FROM proxies")
    suspend fun deleteAll()

    @Query("DELETE FROM proxies WHERE failCount >= :maxFail")
    suspend fun deleteBad(maxFail: Int = 5)

    @Query("UPDATE proxies SET selected = (id = :id)")
    suspend fun setSelected(id: Long)

    @Query("UPDATE proxies SET selected = 0")
    suspend fun clearSelected()

    /** 搜索过滤 */
    @Query("""
        SELECT * FROM proxies
        WHERE (:type IS NULL OR type = :type)
          AND (:anon IS NULL OR anonymity = :anon)
          AND (:country IS NULL OR country LIKE '%' || :country || '%')
          AND (:host IS NULL OR host LIKE '%' || :host || '%')
          -- 速度档位按实测下载速度判定（单位 KB/s），与界面 SpeedLevel.fromKbps 同口径；
          -- 不再读库里存的档位字段，否则旧行由延迟推导出的「快」会筛出一批并不快的节点
          AND (:speed IS NULL OR CASE :speed
                WHEN 'FAST'   THEN downloadKbps >= 1536
                WHEN 'MEDIUM' THEN downloadKbps >= 300 AND downloadKbps < 1536
                WHEN 'SLOW'   THEN downloadKbps > 0 AND downloadKbps < 300
                ELSE 0 END)
        ORDER BY selected DESC,
                 CASE WHEN latencyMs IS NULL THEN 1 ELSE 0 END,
                 latencyMs ASC,
                 workCount DESC
    """)
    fun filter(
        type: ProxyType? = null,
        anon: AnonymityLevel? = null,
        country: String? = null,
        host: String? = null,
        speed: SpeedLevel? = null,
    ): Flow<List<ProxyInfo>>

    // ===== L1-L4 验证相关查询 =====

    /** 批量更新四层验证结果字段（按 id） */
    @Query("""
        UPDATE proxies SET
            validGoogle=:g,
            validYoutube=:y,
            validFacebook=:f,
            lastSitesOk=:sites,
            failReason=:reason,
            httpsTunnel=:https
        WHERE id=:id
    """)
    suspend fun updateValidation(
        id: Long,
        g: Int, y: Int, f: Int,
        sites: String,
        reason: String?,
        https: Int,
    )

    /** 按失败次数阈值删除坏代理（与已有 deleteBad 同义，作为显式别名） */
    @Query("DELETE FROM proxies WHERE failCount >= :maxFail")
    suspend fun deleteBadByFail(maxFail: Int)

    /** 连续失败已达上限的条数：用于「本轮验证完还剩多少可清」，不落删除动作。 */
    @Query("SELECT COUNT(*) FROM proxies WHERE failCount >= :maxFail")
    suspend fun countBad(maxFail: Int): Int

    /** 返回 L3/L4 验证通过（至少有一个站点 ok）的 TOP n 条，按 workCount 降序 + 延迟升序 */
    @Query("""
        SELECT * FROM proxies
        WHERE (validGoogle=1 OR validYoutube=1 OR validFacebook=1)
        ORDER BY workCount DESC, latencyMs ASC
        LIMIT :n
    """)
    suspend fun topValid(n: Int): List<ProxyInfo>

    /** 返回需要验证的代理：从未验证过，或超过 retestIntervalMs 未验证 */
    @Query("""
        SELECT * FROM proxies
        WHERE lastChecked IS NULL OR :now - lastChecked > :retestIntervalMs
        ORDER BY selected DESC,
                 CASE WHEN latencyMs IS NULL THEN 1 ELSE 0 END,
                 workCount DESC
        LIMIT :limit
    """)
    suspend fun getPendingValidation(now: Long, retestIntervalMs: Long, limit: Int): List<ProxyInfo>
}
