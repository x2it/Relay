package com.freeproxy.app.ui

import android.app.Application
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import com.freeproxy.app.FreeProxyApp
import com.freeproxy.app.data.ProxyRepository
import com.freeproxy.app.data.model.ProxySourceEntity
import com.freeproxy.app.discover.BuiltinSources
import com.freeproxy.app.discover.ProxyDiscoverer
import com.freeproxy.app.discover.ProxySource
import com.freeproxy.app.net.OkHttpFactory
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.flowOf
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

data class SourceItem(
    val entity: ProxySourceEntity?,
    val source: ProxySource,
) {
    val isBuiltin: Boolean get() = entity == null

    /** 只有用户自己加的源可删；内置源删掉会被内置清单补回来，那是假动作 */
    val deletable: Boolean get() = entity != null && entity.category == "CUSTOM"
}

/**
 * 配置 · 公开源。
 *
 * 三条硬规矩：
 *   1. 行内「N 条」= 这个源真实解析出多少条（限量前）；被单源上限截断时另标「采用 M」。
 *   2. 失败必须带原因（超时 / HTTP 404 / 解析 0 条…），不允许只有一个「失败」字。
 *   3. 内置源不可删、只可停用，删了会被内置清单补回来。
 */
class SourceViewModel(app: Application) : AndroidViewModel(app) {

    private val appCtx = getApplication<FreeProxyApp>()
    private val repo: ProxyRepository = appCtx.repository
    private val prefs = appCtx.userPrefs
    private val discoverer = ProxyDiscoverer(appCtx, appCtx.okhttp, repo)

    /** 单源上限：行内按它把「源内条数」换算成「实际采用条数」 */
    val perSourceCap: StateFlow<Int> = prefs.fetchPerSource
        .stateIn(viewModelScope, SharingStarted.Eagerly, 500)

    /** 入库源（含种子化内置）+ 未入库内置定义 合并展示，同 URL 入库优先 */
    val sources: StateFlow<List<SourceItem>> = combine(
        flowOf(BuiltinSources.default),
        repo.observeCustomSources(),
    ) { builtin, stored ->
        val storedUrls = stored.map { it.url }.toHashSet()
        val storedItems = stored.map { SourceItem(entity = it, source = it.toSource()) }
        val builtinItems = builtin
            .filterNot { it.url in storedUrls }
            .map { SourceItem(entity = null, source = it) }
        storedItems + builtinItems
    }.stateIn(viewModelScope, SharingStarted.Eagerly, emptyList())

    private val _toast = MutableStateFlow<String?>(null)
    val toast: StateFlow<String?> = _toast.asStateFlow()

    /** 正在测试的源 URL：行内显示「测试中」，避免重复点 */
    private val _testing = MutableStateFlow<String?>(null)
    val testing: StateFlow<String?> = _testing.asStateFlow()

    fun consumeToast() {
        _toast.value = null
    }

    /**
     * 统一执行数据库写操作：失败时如实提示，绝不让异常冒泡导致闪退。
     *
     * 源表有 URL 唯一索引，重复添加等操作会抛 SQLiteConstraintException；
     * 没有这层防护，用户点一下按钮就会直接退出 App。
     */
    private fun guarded(action: String, block: suspend () -> Unit) = viewModelScope.launch {
        runCatching { block() }.onFailure { t ->
            com.freeproxy.app.CrashLog.write(appCtx, "源管理·$action", t)
            _toast.value = "$action 失败：${reasonOf(t)}"
        }
    }

    /** 异常转成人能看懂的一句话，界面不出现英文类名 */
    private fun reasonOf(t: Throwable): String {
        val msg = (t.message ?: "").lowercase()
        return when {
            t is android.database.sqlite.SQLiteConstraintException -> "网址重复，列表里已经有它"
            msg.contains("unique") || msg.contains("constraint") -> "网址重复，列表里已经有它"
            msg.contains("disk") || msg.contains("full") -> "存储空间不足"
            else -> "数据库写入被系统拒绝，请重试"
        }
    }

    fun addSource(entity: ProxySourceEntity) = guarded("添加源") {
        repo.addSourceEntity(entity)
        _toast.value = "已添加「${entity.name}」"
    }

    fun updateSource(entity: ProxySourceEntity) = guarded("保存源") {
        repo.updateSourceEntity(entity)
        _toast.value = "已保存「${entity.name}」，下次抓取按新设置执行"
    }

    fun deleteSource(entity: ProxySourceEntity) = guarded("删除源") {
        if (entity.category != "CUSTOM") {
            _toast.value = "内置源不可删除，可在左侧开关停用"
            return@guarded
        }
        repo.deleteSourceEntity(entity)
        _toast.value = "已删除「${entity.name}」"
    }

    /**
     * 启停：入库源直接改；未入库内置源先落库再改（持久化用户对内置源的开关）
     */
    fun toggle(item: SourceItem, enabled: Boolean) = guarded("启停源") {
        val e = item.entity
        if (e != null) {
            repo.setSourceEnabled(e.id, enabled)
        } else {
            repo.addSourceEntity(
                ProxySourceEntity.fromSource(item.source).copy(enabled = enabled)
            )
        }
        _toast.value = if (enabled) "已启用「${item.source.name}」" else "已停用「${item.source.name}」"
    }

    /**
     * 只抓这一条源：真实发请求、真实解析，结果写回该行状态。
     * 内置源未入库时先落库，否则「测完状态存不住」，就成了假测试。
     */
    fun testOne(item: SourceItem) = viewModelScope.launch {
        if (_testing.value != null) return@launch
        _testing.value = item.source.url
        val raw = withContext(Dispatchers.IO) { fetchOnce(item.source) }
        _testing.value = null
        if (raw == null) {
            runCatching { repo.ensureSourceEntity(item.source); repo.setSourceStatus(item.source.url, false, 0, "连不上（主源与镜像均失败）") }
            _toast.value = "${item.source.name}：连不上（主源与镜像均失败）"
            return@launch
        }
        val (all, label) = discoverer.parseDetailed(raw, item.source)
        runCatching {
            repo.ensureSourceEntity(item.source)
            if (all.isEmpty()) repo.setSourceStatus(item.source.url, false, 0, "解析 0 条（识别为 $label）")
            else repo.setSourceStatus(item.source.url, true, all.size)
        }
        _toast.value = if (all.isEmpty()) {
            "${item.source.name}：识别为 $label，解析 0 条"
        } else {
            "${item.source.name}：识别为 $label，${all.size} 个节点"
        }
    }

    /** 单源抓取（主地址 + 镜像），失败返回 null */
    private fun fetchOnce(src: ProxySource): String? {
        val client = OkHttpFactory.perCall(appCtx.okhttp, src.timeoutMs)
        for (url in listOf(src.url) + src.mirrors) {
            val text = runCatching {
                val req = okhttp3.Request.Builder().url(url)
                    .header("User-Agent", "Mozilla/5.0 Relay/1.0").get().build()
                client.newCall(req).execute().use { r ->
                    if (r.isSuccessful) r.body?.string() else null
                }
            }.getOrNull()
            if (!text.isNullOrBlank()) return text
        }
        return null
    }

    /**
     * 清理失效源：自定义源直接删除；内置源只能停用（删了会被内置清单补回来）。
     * 提示里给的是真实处理条数。
     */
    fun removeFailed() = guarded("清理失效源") {
        val failed = sources.value.filter { it.entity?.lastStatus == "ERR" }
        if (failed.isEmpty()) {
            _toast.value = "没有处于「失败」状态的源"
            return@guarded
        }
        val customUrls = failed.filter { it.deletable }.map { it.source.url }
        val builtin = failed.filterNot { it.deletable }
        val removed = repo.deleteSourcesByUrls(customUrls)
        var disabled = 0
        for (it in builtin) {
            val e = it.entity ?: continue
            if (!e.enabled) continue
            repo.setSourceEnabled(e.id, false)
            disabled++
        }
        _toast.value = "已删除 $removed 个自定义失效源" +
            if (disabled > 0) "，停用 $disabled 个内置失效源" else ""
    }

    /** 补齐缺失的内置源（保留用户已改/已停用的现状，仅恢复缺失项） */
    fun restoreBuiltin() = guarded("恢复内置源") {
        val added = repo.restoreBuiltinSources()
        _toast.value = if (added > 0) "已恢复 $added 个缺失的内置源" else "内置源已齐全"
    }
}
