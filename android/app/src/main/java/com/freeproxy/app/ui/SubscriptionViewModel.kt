package com.freeproxy.app.ui

import android.app.Application
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import com.freeproxy.app.CrashLog
import com.freeproxy.app.FreeProxyApp
import com.freeproxy.app.data.ProxyRepository
import com.freeproxy.app.data.model.SubscriptionEntity
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * 订阅源页状态：已登记订阅列表 + 刷新进度 + 一句话结果。
 *
 * 与桌面端「配置 · 订阅源」一一对应：同样的 7 个字段（开关/名称/地址/节点/格式/上次刷新/状态），
 * 同样的 4 个动作（刷新选中/刷新全部/启停/移除），不在这里多造能力。
 */
class SubscriptionViewModel(app: Application) : AndroidViewModel(app) {

    private val appCtx = getApplication<FreeProxyApp>()
    private val repo: ProxyRepository = appCtx.repository

    val subs: StateFlow<List<SubscriptionEntity>> = repo.observeSubscriptions()
        .stateIn(viewModelScope, SharingStarted.Eagerly, emptyList())

    private val _refreshing = MutableStateFlow(false)
    val refreshing: StateFlow<Boolean> = _refreshing.asStateFlow()

    private val _progress = MutableStateFlow("")
    val progress: StateFlow<String> = _progress.asStateFlow()

    private val _toast = MutableStateFlow<String?>(null)
    val toast: StateFlow<String?> = _toast.asStateFlow()

    fun consumeToast() {
        _toast.value = null
    }

    private fun guarded(action: String, block: suspend () -> Unit) = viewModelScope.launch {
        runCatching { block() }.onFailure { t ->
            CrashLog.write(appCtx, "订阅源·$action", t)
            _toast.value = "$action 失败，已记录崩溃日志，请重试"
        }
    }

    fun refreshOne(sub: SubscriptionEntity) = viewModelScope.launch {
        if (_refreshing.value) return@launch
        _refreshing.value = true
        _progress.value = "刷新 ${sub.name}…"
        val r = withContext(Dispatchers.IO) { repo.refreshSubscription(sub) }
        _refreshing.value = false
        _progress.value = ""
        _toast.value = if (r.ok) {
            "${r.name}：${r.total} 个节点（新增 ${r.added}）"
        } else {
            "${r.name} 刷新失败：${r.error}"
        }
    }

    fun refreshAll() = viewModelScope.launch {
        if (_refreshing.value) return@launch
        _refreshing.value = true
        val total = subs.value.count { it.enabled }
        if (total == 0) {
            _refreshing.value = false
            _toast.value = "没有启用中的订阅"
            return@launch
        }
        var done = 0
        var okCount = 0
        var lastError = ""
        withContext(Dispatchers.IO) {
            repo.refreshSubscriptions { r ->
                done++
                if (r.ok) okCount++ else lastError = "${r.name}：${r.error}"
                _progress.value = "刷新中 $done/$total·${r.total} 个节点"
            }
        }
        _refreshing.value = false
        _progress.value = ""
        _toast.value = if (okCount == total) {
            "$total 条订阅全部刷新成功"
        } else {
            "$okCount/$total 成功，最后失败：$lastError"
        }
    }

    fun toggle(sub: SubscriptionEntity, enabled: Boolean) = guarded("启停订阅") {
        repo.setSubscriptionEnabled(sub.id, enabled)
    }

    /** 改名称/地址；被拒绝时把原因原样给用户看（不静默失败）。 */
    fun edit(sub: SubscriptionEntity, name: String, url: String) = guarded("编辑订阅") {
        val err = withContext(Dispatchers.IO) { repo.updateSubscription(sub.id, name, url) }
        _toast.value = err ?: "已保存 · 地址变了就点「刷新」重新拉一次"
    }

    fun remove(sub: SubscriptionEntity) = guarded("移除订阅") {
        repo.removeSubscription(sub.id)
        _toast.value = "已移除 ${sub.name}"
    }
}
