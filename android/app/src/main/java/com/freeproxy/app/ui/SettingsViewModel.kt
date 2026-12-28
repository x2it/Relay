package com.freeproxy.app.ui

import android.app.Application
import android.content.pm.ApplicationInfo
import android.content.pm.PackageManager
import android.net.Uri
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import com.freeproxy.app.FreeProxyApp
import com.freeproxy.app.data.UserPreferences
import com.freeproxy.app.io.ProxyIo
import com.freeproxy.app.vpn.RouteMode
import com.freeproxy.app.vpn.SUGGESTED_EXCLUDED_PACKAGES
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

data class SettingsState(
    val testTimeoutMs: Int = 8000,
    val connectTimeoutMs: Int = 10000,
    val autoReconnect: Boolean = true,
    val maxFail: Int = 5,
    val busy: Boolean = false,
    val toast: String? = null,
)

class AppEntry(val pkg: String, val label: String, val isSystem: Boolean)

class SettingsViewModel(app: Application) : AndroidViewModel(app) {
    private val appCtx = getApplication<FreeProxyApp>()
    private val prefs: UserPreferences = appCtx.userPrefs
    private val io: ProxyIo = ProxyIo(appCtx, appCtx.repository)

    val customTargetUrl: Flow<String> = prefs.customTargetUrl
    val testTimeout: Flow<Int> = prefs.testTimeoutMs
    val connectTimeout: Flow<Int> = prefs.connectTimeoutMs
    val autoReconnect: Flow<Boolean> = prefs.autoReconnect
    val maxFail: Flow<Int> = prefs.maxFail
    val routeMode: Flow<RouteMode> = prefs.routeMode
    val excludedApps: Flow<Set<String>> = prefs.excludedApps
    val suggestedExcludedChecked: Flow<Boolean> = prefs.suggestedExcludedChecked
    val targetSite: Flow<String> = prefs.targetSite
    val readyMaxLatencyMs: Flow<Int> = prefs.readyMaxLatencyMs
    val fetchWorkers: Flow<Int> = prefs.fetchWorkers
    val fetchPerSource: Flow<Int> = prefs.fetchPerSource
    val fetchTotal: Flow<Int> = prefs.fetchTotal
    val readyMinKbps: Flow<Int> = prefs.readyMinKbps
    val readyNeedCount: Flow<Int> = prefs.readyNeedCount
    val keepReady: Flow<Boolean> = prefs.keepReady
    val keepReadyIntervalSec: Flow<Int> = prefs.keepReadyIntervalSec
    /** 验证并发：同时探测多少个节点 */
    val validationConcurrency: Flow<Int> = prefs.validationConcurrency
    /** 重测间隔（分钟）：上次验证未超此间隔的跳过 */
    val retestIntervalMin: Flow<Int> = prefs.retestIntervalMin
    /** 自动探测层级：L1 TCP / L2 HTTP / L3 目标站点 HTTPS */
    val autoTestLevels: Flow<Set<String>> = prefs.autoTestLevels
    /** 连接前自动挑最快的候选条数 */
    val autoPickTopN: Flow<Int> = prefs.autoPickTopN

    private val _toast = MutableStateFlow<String?>(null)
    val toast: StateFlow<String?> = _toast.asStateFlow()

    private val _busy = MutableStateFlow(false)
    val busy: StateFlow<Boolean> = _busy.asStateFlow()

    private val _appList = MutableStateFlow<List<AppEntry>>(emptyList())
    val appList: StateFlow<List<AppEntry>> = _appList.asStateFlow()

    private val _appListLoading = MutableStateFlow(false)
    val appListLoading: StateFlow<Boolean> = _appListLoading.asStateFlow()

    /**
     * 读不到应用列表时的真实原因（空串 = 读到了）。
     *
     * 以前只有「列表为空」这一个信号，于是界面只能猜「大概是没权限吧」，
     * 给的指引是把用户丢进应用详情页，那里根本没有「读取应用列表」这个开关，
     * Android 11 起它由清单里的 QUERY_ALL_PACKAGES 决定，从来不是运行时权限。
     * 现在把异常原样带出来，界面照着说白话，并且给「重试」而不是让用户空转。
     */
    private val _appListError = MutableStateFlow("")
    val appListError: StateFlow<String> = _appListError.asStateFlow()

    fun consumeToast() { _toast.value = null }

    fun setCustomTargetUrl(v: String) = viewModelScope.launch { prefs.setCustomTargetUrl(v) }
    fun setTestTimeout(v: Int) = viewModelScope.launch { prefs.setTestTimeout(v) }
    fun setConnectTimeout(v: Int) = viewModelScope.launch { prefs.setConnectTimeout(v) }
    fun setAutoReconnect(v: Boolean) = viewModelScope.launch { prefs.setAutoReconnect(v) }
    fun setMaxFail(v: Int) = viewModelScope.launch { prefs.setMaxFail(v) }
    fun setValidationConcurrency(v: Int) = viewModelScope.launch { prefs.setValidationConcurrency(v) }
    fun setRetestIntervalMin(v: Int) = viewModelScope.launch { prefs.setRetestIntervalMin(v) }
    fun setAutoTestLevels(v: Set<String>) = viewModelScope.launch { prefs.setAutoTestLevels(v) }
    fun setAutoPickTopN(v: Int) = viewModelScope.launch { prefs.setAutoPickTopN(v) }
    fun setRouteMode(m: RouteMode) = viewModelScope.launch { prefs.setRouteMode(m) }
    fun setTargetSite(v: String) = viewModelScope.launch { prefs.setTargetSite(v) }
    fun setReadyMaxLatencyMs(v: Int) = viewModelScope.launch { prefs.setReadyMaxLatencyMs(v) }
    fun setReadyMinKbps(v: Int) = viewModelScope.launch { prefs.setReadyMinKbps(v) }
    fun setReadyNeedCount(v: Int) = viewModelScope.launch { prefs.setReadyNeedCount(v) }
    fun setKeepReady(v: Boolean) = viewModelScope.launch { prefs.setKeepReady(v) }
    fun setKeepReadyIntervalSec(v: Int) = viewModelScope.launch { prefs.setKeepReadyIntervalSec(v) }
    fun setExcludedApps(apps: Set<String>) = viewModelScope.launch { prefs.setExcludedApps(apps) }
    fun setFetchWorkers(v: Int) = viewModelScope.launch { prefs.setFetchWorkers(v) }
    fun setFetchPerSource(v: Int) = viewModelScope.launch { prefs.setFetchPerSource(v) }
    fun setFetchTotal(v: Int) = viewModelScope.launch { prefs.setFetchTotal(v) }

    /**
     * 切换「应用建议排除」开关：
     *   - 打开：把 SUGGESTED_EXCLUDED_PACKAGES 并入 excludedApps
     *   - 关闭：从 excludedApps 中移除所有 SUGGESTED_EXCLUDED_PACKAGES（自定义排除保留）
     * 开关状态由 excludedApps 反推（见 UserPreferences.suggestedExcludedChecked），
     * 不再单独存一份布尔值，两份状态迟早对不上。
     */
    fun toggleSuggestedExcluded(checked: Boolean) = viewModelScope.launch {
        val now: Set<String> = try {
            prefs.excludedApps.first()
        } catch (_: Throwable) {
            emptySet()
        }
        val updated = if (checked) {
            now + SUGGESTED_EXCLUDED_PACKAGES
        } else {
            now - SUGGESTED_EXCLUDED_PACKAGES.toSet()
        }
        prefs.setExcludedApps(updated)
    }

    /** 异步加载已安装应用列表 */
    fun loadApps() {
        viewModelScope.launch(Dispatchers.IO) {
            _appListLoading.value = true
            _appListError.value = ""
            try {
                val list = listApps()
                _appList.value = list
                if (list.isEmpty()) {
                    // 读到了「零个应用」在真机上不可能，那是系统把清单查询掐了
                    _appListError.value = "系统没有返回任何应用：这台机器可能限制了应用列表读取"
                }
            } catch (t: Throwable) {
                // 枚举应用可能因系统限制抛异常，不能让它冒泡成闪退
                com.freeproxy.app.CrashLog.write(appCtx, "加载应用列表", t)
                _appList.value = emptyList()
                _appListError.value = t.javaClass.simpleName +
                    (t.message?.takeIf { it.isNotBlank() }?.let { "：$it" } ?: "")
            } finally {
                _appListLoading.value = false
            }
        }
    }

    /**
     * 列出手机上「能点开」的应用。
     *
     * 只要桌面上有入口的应用：`getInstalledApplications(MATCH_ALL)` 会把字体包、
     * 共享库、厂商服务全倒出来，那几百行谁也挑不明白。系统应用默认收起，
     * 需要时用勾选展开，勾选展开后仍然只显示可启动的那些。
     */
    fun listApps(): List<AppEntry> {
        val pm = appCtx.packageManager
        return pm.getInstalledApplications(PackageManager.MATCH_ALL)
            .asSequence()
            .mapNotNull { ai ->
                runCatching {
                    val launchable = pm.getLaunchIntentForPackage(ai.packageName) != null
                    if (!launchable) return@runCatching null
                    AppEntry(
                        pkg = ai.packageName,
                        label = pm.getApplicationLabel(ai).toString(),
                        isSystem = (ai.flags and ApplicationInfo.FLAG_SYSTEM) != 0,
                    )
                }.getOrNull()
            }
            .sortedWith(compareBy({ it.isSystem }, { it.label.lowercase() }))
            .toList()
    }

    /** 建议清单里「本机真的装了」的那几条：文案只报这个数，不报清单长度 */
    fun installedSuggested(): List<String> {
        val installed = _appList.value.map { it.pkg }.toSet()
        if (installed.isEmpty()) return emptyList()
        return SUGGESTED_EXCLUDED_PACKAGES.filter { it in installed }
    }

    fun doImport(uri: Uri) {
        viewModelScope.launch {
            _busy.value = true
            try {
                val n = io.importFromUri(uri)
                _toast.value = appCtx.getString(com.freeproxy.app.R.string.msg_import_done, n)
            } catch (t: Throwable) {
                // 之前没有 try/finally：读文件失败（如权限撤销、URI 失效）会让
                // _busy 永远停在 true（界面永久转圈）并把异常抛给主线程造成闪退。
                com.freeproxy.app.CrashLog.write(appCtx, "导入节点", t)
                _toast.value = "导入失败：${t.javaClass.simpleName}"
            } finally {
                _busy.value = false
            }
        }
    }

    fun doExport(uri: Uri, json: Boolean) {
        viewModelScope.launch {
            _busy.value = true
            try {
                val n = io.exportToUri(uri, if (json) ProxyIo.Format.JSON else ProxyIo.Format.TEXT,
                    onlyUsable = true)
                _toast.value = appCtx.getString(com.freeproxy.app.R.string.msg_export_done) +
                    " ($n 个)"
            } catch (t: Throwable) {
                com.freeproxy.app.CrashLog.write(appCtx, "导出节点", t)
                _toast.value = "导出失败：${t.javaClass.simpleName}"
            } finally {
                _busy.value = false
            }
        }
    }
}
