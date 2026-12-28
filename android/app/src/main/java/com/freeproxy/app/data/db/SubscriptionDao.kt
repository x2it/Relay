package com.freeproxy.app.data.db

import androidx.room.Dao
import androidx.room.Insert
import androidx.room.OnConflictStrategy
import androidx.room.Query
import androidx.room.Update
import com.freeproxy.app.data.model.SubscriptionEntity
import kotlinx.coroutines.flow.Flow

/**
 * 已登记订阅 DAO：列表、增删、启停、刷新结果回写。
 * 与桌面端 core/feeds.py 同一组字段语义，便于跨端对照。
 */
@Dao
interface SubscriptionDao {

    @Query("SELECT * FROM subscriptions ORDER BY createdAt ASC")
    fun observeAll(): Flow<List<SubscriptionEntity>>

    @Query("SELECT * FROM subscriptions ORDER BY createdAt ASC")
    suspend fun getAll(): List<SubscriptionEntity>

    @Query("SELECT * FROM subscriptions WHERE id = :id")
    suspend fun getById(id: Long): SubscriptionEntity?

    @Query("SELECT * FROM subscriptions WHERE url = :url LIMIT 1")
    suspend fun getByUrl(url: String): SubscriptionEntity?

    @Query("SELECT COUNT(*) FROM subscriptions")
    suspend fun count(): Int

    @Insert(onConflict = OnConflictStrategy.IGNORE)
    suspend fun insert(entity: SubscriptionEntity): Long

    @Update
    suspend fun update(entity: SubscriptionEntity)

    @Query("DELETE FROM subscriptions WHERE id = :id")
    suspend fun deleteById(id: Long)

    @Query("UPDATE subscriptions SET enabled = :enabled WHERE id = :id")
    suspend fun setEnabled(id: Long, enabled: Boolean)

    @Query(
        "UPDATE subscriptions SET nodeCount = :count, format = :format, " +
            "lastRefreshAt = :at, lastStatus = :status, lastError = :error, " +
            "usedBytes = :usedBytes, totalBytes = :totalBytes, expireAt = :expireAt, " +
            "usageAt = :usageAt, resetText = :resetText WHERE id = :id"
    )
    suspend fun setRefreshResult(
        id: Long,
        count: Int,
        format: String,
        at: Long,
        status: String,
        error: String,
        usedBytes: Long = 0,
        totalBytes: Long = 0,
        expireAt: Long = 0,
        usageAt: Long = 0,
        resetText: String = "",
    )

    @Query(
        "UPDATE subscriptions SET nodeCount = :count, format = :format, " +
            "lastRefreshAt = :at, lastStatus = :status, lastError = :error, " +
            "usedBytes = :usedBytes, totalBytes = :totalBytes, expireAt = :expireAt, " +
            "usageAt = :usageAt, resetText = :resetText WHERE url = :url"
    )
    suspend fun setRefreshResultByUrl(
        url: String,
        count: Int,
        format: String,
        at: Long,
        status: String,
        error: String,
        usedBytes: Long = 0,
        totalBytes: Long = 0,
        expireAt: Long = 0,
        usageAt: Long = 0,
        resetText: String = "",
    )
}
