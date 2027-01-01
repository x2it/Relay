package com.freeproxy.app.ui.screens

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.withTimeoutOrNull
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.freeproxy.app.data.PrefRange
import com.freeproxy.app.ui.AppEntry
import com.freeproxy.app.ui.RelayRadio
import com.freeproxy.app.ui.SettingsViewModel
import com.freeproxy.app.ui.theme.Bad
import com.freeproxy.app.ui.theme.Good
import com.freeproxy.app.ui.theme.OnSurface
import com.freeproxy.app.ui.theme.OnSurfaceDim
import com.freeproxy.app.ui.theme.OnSurfaceMute
import com.freeproxy.app.ui.theme.Outline
import com.freeproxy.app.ui.theme.Seed
import com.freeproxy.app.ui.theme.SeedText
import com.freeproxy.app.ui.theme.Surface2
import com.freeproxy.app.ui.theme.Surface3
import com.freeproxy.app.ui.theme.Warn
import com.freeproxy.app.vpn.RouteMode
import com.freeproxy.app.vpn.SUGGESTED_EXCLUDED_PACKAGES

/**
 * 设置页：按功能域分层（docs/03），版本号取自 BuildConfig.VERSION_NAME 单一来源。
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SettingsScreen(
    vm: SettingsViewModel,
    autoPick: Boolean,
    onAutoPickToggle: (Boolean) -> Unit,
    localProxyRunning: Boolean,
    localProxyPort: Int?,
    onStartLocalProxy: () -> Unit,
    onStopLocalProxy: () -> Unit,
    onImport: () -> Unit,
    onExportJson: () -> Unit,
    onExportTxt: () -> Unit,
    onOpenSources: () -> Unit,
    onOpenSubscriptions: () -> Unit,
) {
    val ctx = androidx.compose.ui.platform.LocalContext.current
    // 对话框所需状态提升到函数顶层（两个 AlertDialog 渲染在 Column 之外）
    val excluded by vm.excludedApps.collectAsState(initial = emptySet())
    // 「建议直连应用」要报「本机装了几个」，所以进设置页就把列表读一次；
    // 读不到时保持空表 + 原因，文案随之降级，绝不把清单长度说成已经生效的数量。
    val allApps by vm.appList.collectAsStateWithLifecycle()
    val allAppsLoading by vm.appListLoading.collectAsStateWithLifecycle()
    val appListError by vm.appListError.collectAsStateWithLifecycle()
    LaunchedEffect(Unit) { if (allApps.isEmpty() && !allAppsLoading) vm.loadApps() }
    // 「读完了」= 不在读，且（读到了东西 或 已经拿到失败原因）
    val allAppsLoaded = !allAppsLoading && (allApps.isNotEmpty() || appListError.isNotEmpty())
    var showAppPicker by remember { mutableStateOf(false) }
    val customTargetUrl by vm.customTargetUrl.collectAsState(initial = "")
    val targetSite by vm.targetSite.collectAsState(initial = "google")
    var showUrlEdit by remember { mutableStateOf(false) }
    var showCrashLog by remember { mutableStateOf(false) }
    var showKernelCheck by remember { mutableStateOf(false) }
    val shownUrl = when (targetSite) {
        "github" -> "https://github.com/"
        "facebook" -> "https://www.facebook.com/"
        "x" -> "https://x.com/"
        "custom" -> customTargetUrl.ifBlank { "https://" }
        else -> "https://www.google.com/"
    }

    Column(Modifier.fillMaxSize()) {
        TopAppBar(
            title = {
                Text(
                    "设置",
                    style = MaterialTheme.typography.titleLarge,
                    color = OnSurface,
                    fontFamily = FontFamily.Monospace,
                )
            },
            colors = TopAppBarDefaults.topAppBarColors(containerColor = Color.Transparent),
        )
        Column(
            Modifier
                .fillMaxSize()
                .padding(horizontal = 18.dp)
                .verticalScroll(rememberScrollState()),
        ) {
            // ==================== 导入导出 ====================
            GroupHeader("导入导出")
            TNav("导入", "JSON / TXT", onImport)
            TNav("导出备份", "全量 JSON", onExportJson)
            TNav("导出通用链接", "TXT", onExportTxt)
            TNav("订阅源", "已登记订阅 · 刷新或停用", onOpenSubscriptions)
            TNav("公开源", "管理公开源", onOpenSources)

            // ==================== 分流 ====================
            GroupHeader("分流")
            val routeMode by vm.routeMode.collectAsState(initial = RouteMode.SMART)
            Row(
                Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(6.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                RouteMode.entries.forEach { m ->
                    val sel = routeMode == m
                    val short = m.label
                    Text(
                        short,
                        fontFamily = FontFamily.Monospace,
                        fontSize = 12.sp,
                        fontWeight = if (sel) FontWeight.Bold else FontWeight.Normal,
                        color = if (sel) Seed else OnSurfaceDim,
                        modifier = Modifier
                            .clip(RoundedCornerShape(8.dp))
                            .background(if (sel) Seed.copy(alpha = 0.12f) else Color.Transparent)
                            .border(
                                width = if (sel) 1.dp else 0.5.dp,
                                color = if (sel) Seed else Outline.copy(alpha = 0.4f),
                                shape = RoundedCornerShape(8.dp),
                            )
                            .clickable { vm.setRouteMode(m) }
                            .padding(horizontal = 12.dp, vertical = 6.dp),
                    )
                }
            }
            Text(
                routeMode.desc + " · 改完需重连生效",
                fontFamily = FontFamily.Monospace,
                fontSize = 10.sp,
                color = OnSurfaceMute,
                modifier = Modifier.padding(start = 4.dp, top = 2.dp, bottom = 2.dp),
            )
            // 三层关系一次讲完：分流管「进隧道之后怎么走」，应用直连管「谁不进隧道」，
            // 断开连接则是「整条隧道都不存在」。用户以前把三者当成同一件事。
            Text(
                "分流＝进了隧道之后怎么走；应用直连＝这些应用的流量根本不进隧道；" +
                    "断开连接＝隧道整个关掉，全部走本机网络",
                fontSize = 11.sp,
                color = OnSurfaceMute,
                modifier = Modifier.padding(start = 4.dp, top = 2.dp, bottom = 6.dp),
            )

            val suggestChecked by vm.suggestedExcludedChecked.collectAsState(initial = true)
            // 清单是内置的包名，本机不一定装了；装了才敢说「这几个直连」。
            val installedSuggested = remember(allAppsLoaded) { vm.installedSuggested() }
            TSwitch(
                label = "建议直连应用",
                sub = when {
                    !allAppsLoaded -> "内置建议 ${SUGGESTED_EXCLUDED_PACKAGES.size} 项 · 正在读本机应用"
                    installedSuggested.isEmpty() -> "内置建议 ${SUGGESTED_EXCLUDED_PACKAGES.size} 项 · 本机一个都没装"
                    else -> "内置建议 ${SUGGESTED_EXCLUDED_PACKAGES.size} 项 · 本机装了 ${installedSuggested.size} 个"
                },
                checked = suggestChecked,
                color = Good,
                onChange = vm::toggleSuggestedExcluded,
            )

            TNav(
                "应用直连",
                if (excluded.isEmpty()) "未设置" else "${excluded.size} 个应用不进隧道",
                onClick = { showAppPicker = true },
            )

            // ==================== 网络 ====================
            GroupHeader("网络")
            val testTimeout by vm.testTimeout.collectAsState(initial = PrefRange.TEST_TIMEOUT_DEFAULT)
            val connTimeout by vm.connectTimeout.collectAsState(initial = PrefRange.CONNECT_TIMEOUT_DEFAULT)
            val autoReconnect by vm.autoReconnect.collectAsState(initial = true)
            val maxFail by vm.maxFail.collectAsState(initial = PrefRange.MAX_FAIL_DEFAULT)

            TStepper(
                label = "检测超时",
                value = testTimeout,
                unit = "ms",
                range = PrefRange.TEST_TIMEOUT,
                step = 2000,
                color = Seed,
                onChange = vm::setTestTimeout,
            )
            TStepper(
                label = "连接超时",
                value = connTimeout,
                unit = "ms",
                range = PrefRange.CONNECT_TIMEOUT,
                step = 3000,
                color = Warn,
                onChange = vm::setConnectTimeout,
            )
            TStepper(
                label = "最大失败次数",
                value = maxFail,
                unit = "次",
                range = PrefRange.MAX_FAIL,
                step = 1,
                color = Bad,
                onChange = vm::setMaxFail,
            )
            Text(
                "检测超时＝单次探测的连接与读取上限；连接超时＝本地代理与切换节点时等上游建连的" +
                    "上限；最大失败次数＝失败累计到它就不再选它，也是「清理失效」的删除线",
                fontSize = 11.sp,
                color = OnSurfaceMute,
                modifier = Modifier.padding(start = 4.dp, top = 2.dp, bottom = 6.dp),
            )
            TSwitch(
                label = "断线自动重连",
                sub = "意外断开后自动重连（2s/4s/8s 退避，最多 3 次）",
                checked = autoReconnect,
                color = Good,
                onChange = vm::setAutoReconnect,
            )

            // ==================== 抓取量 ====================
            GroupHeader("抓取量 · 抓多少条")
            val fetchWorkers by vm.fetchWorkers.collectAsState(initial = PrefRange.FETCH_WORKERS_DEFAULT)
            val fetchPerSource by vm.fetchPerSource.collectAsState(initial = PrefRange.FETCH_PER_SOURCE_DEFAULT)
            val fetchTotal by vm.fetchTotal.collectAsState(initial = PrefRange.FETCH_TOTAL_DEFAULT)
            TStepper(
                label = "同时抓取的源",
                value = fetchWorkers,
                unit = " 个源",
                range = PrefRange.FETCH_WORKERS,
                step = 1,
                color = Seed,
                onChange = vm::setFetchWorkers,
            )
            TStepper(
                label = "单源上限",
                value = fetchPerSource,
                unit = " 条",
                range = PrefRange.FETCH_PER_SOURCE,
                step = 100,
                color = Seed,
                onChange = vm::setFetchPerSource,
            )
            TStepper(
                label = "本次总量",
                value = fetchTotal,
                unit = " 条",
                range = PrefRange.FETCH_TOTAL,
                step = 500,
                color = Seed,
                onChange = vm::setFetchTotal,
            )
            Text(
                "源由「公开源」页的开关决定，这三项只决定一次抓多少：单源上限超过总量时以总量为准。" +
                    "本次总量同时是节点池的保留上限，超出部分抓完即清，节点页「库内」报清理后的真实条数。" +
                    "「找可用」不受并发源数影响：先测 480 条起步样本，够数即停，不够就翻倍扩样直到测完候选。",
                fontSize = 11.sp,
                color = OnSurfaceMute,
                modifier = Modifier.padding(start = 4.dp, top = 2.dp, bottom = 4.dp),
            )

            // ==================== 检测与并发 ====================
            GroupHeader("检测与并发 · 每次测多少、隔多久再测")
            val concurrency by vm.validationConcurrency.collectAsState(initial = PrefRange.CONCURRENCY_DEFAULT)
            val retestMin by vm.retestIntervalMin.collectAsState(initial = PrefRange.RETEST_MIN_DEFAULT)
            val topN by vm.autoPickTopN.collectAsState(initial = PrefRange.AUTO_PICK_N_DEFAULT)
            val levels by vm.autoTestLevels.collectAsState(
                initial = setOf("L1_TCP", "L2_HTTP", "L3_HTTPS_GOOGLE")
            )
            TStepper(
                label = "同时探测的节点",
                value = concurrency,
                unit = " 个",
                range = PrefRange.CONCURRENCY,
                step = 1,
                color = Seed,
                onChange = vm::setValidationConcurrency,
            )
            Text(
                "上限 64 来自内核能同时挂载的节点数，再调高不会有额外收益；候选少于设定值时按候选数探测，" +
                    "不会空转。按钮可以按住连加。",
                fontSize = 11.sp,
                color = OnSurfaceMute,
                modifier = Modifier.padding(start = 4.dp, top = 0.dp, bottom = 2.dp),
            )
            TStepper(
                label = "重测间隔",
                value = retestMin,
                unit = " 分钟",
                range = PrefRange.RETEST_MIN,
                step = 5,
                color = Seed,
                onChange = vm::setRetestIntervalMin,
            )
            Text(
                "自动探测层级：验证待测、全部重测、找可用共用这三档；关掉某一档就不再跑它。",
                fontSize = 11.sp,
                color = OnSurfaceMute,
                modifier = Modifier.padding(start = 4.dp, top = 6.dp, bottom = 2.dp),
            )
            Row(
                Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(6.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                listOf(
                    "L1_TCP" to "TCP 连通",
                    "L2_HTTP" to "HTTP 明文",
                    "L3_HTTPS_GOOGLE" to "目标站点 HTTPS",
                ).forEach { (id, label) ->
                    val sel = id in levels
                    Text(
                        label,
                        fontSize = 12.sp,
                        fontWeight = if (sel) FontWeight.Bold else FontWeight.Normal,
                        color = if (sel) Seed else OnSurfaceDim,
                        modifier = Modifier
                            .clip(RoundedCornerShape(8.dp))
                            .background(if (sel) Seed.copy(alpha = 0.12f) else Color.Transparent)
                            .border(
                                width = if (sel) 1.dp else 0.5.dp,
                                color = if (sel) Seed else Outline.copy(alpha = 0.4f),
                                shape = RoundedCornerShape(8.dp),
                            )
                            .clickable {
                                // 三层是层层递进的判据，允许只留低层做快筛
                                vm.setAutoTestLevels(if (sel) levels - id else levels + id)
                            }
                            .padding(horizontal = 10.dp, vertical = 6.dp),
                    )
                }
            }
            Text(
                "同时探测的节点可以设到列表条数：39 条就设 39，一批测完；上限 64 是内核能同时挂载的节点数。" +
                    "数值越高越快，也越吃网络与内存。重测间隔内已验证过的节点会跳过，「全部重测」会无视它。",
                fontSize = 11.sp,
                color = OnSurfaceMute,
                modifier = Modifier.padding(start = 4.dp, top = 2.dp, bottom = 4.dp),
            )

            // ==================== 够用标准 ====================
            GroupHeader("够用标准 · 够数即停")
            val readyMaxLatency by vm.readyMaxLatencyMs.collectAsState(initial = PrefRange.READY_LATENCY_DEFAULT)
            val readyMinKbps by vm.readyMinKbps.collectAsState(initial = PrefRange.READY_MIN_KBPS_DEFAULT)
            val readyNeed by vm.readyNeedCount.collectAsState(initial = PrefRange.READY_NEED_DEFAULT)
            val keepReady by vm.keepReady.collectAsState(initial = true)
            val keepInterval by vm.keepReadyIntervalSec.collectAsState(initial = PrefRange.KEEP_INTERVAL_DEFAULT)

            Row(
                Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(6.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                listOf(
                    // 顺序与桌面「快速开始 ▾」一致：Google、Facebook、X、GitHub，自定义收尾
                    "google" to "Google",
                    "facebook" to "Facebook",
                    "x" to "X",
                    "github" to "GitHub",
                    "custom" to "自定义",
                ).forEach { (id, label) ->
                    val sel = targetSite == id
                    Text(
                        label,
                        fontSize = 12.sp,
                        fontWeight = if (sel) FontWeight.Bold else FontWeight.Normal,
                        color = if (sel) Seed else OnSurfaceDim,
                        modifier = Modifier
                            .clip(RoundedCornerShape(8.dp))
                            .background(if (sel) Seed.copy(alpha = 0.12f) else Color.Transparent)
                            .border(
                                width = if (sel) 1.dp else 0.5.dp,
                                color = if (sel) Seed else Outline.copy(alpha = 0.4f),
                                shape = RoundedCornerShape(8.dp),
                            )
                            .clickable { vm.setTargetSite(id) }
                            .padding(horizontal = 12.dp, vertical = 6.dp),
                    )
                }
            }
            TNav(
                "检测网址",
                if (shownUrl.length > 26) shownUrl.take(26) + "…" else shownUrl,
                onClick = { showUrlEdit = true },
            )
            Text(
                "验证待测、全部重测、找可用、测速都用这一个网址；它同时决定「能不能用」的判定口径",
                fontSize = 11.sp,
                color = OnSurfaceMute,
                modifier = Modifier.padding(start = 4.dp, top = 2.dp, bottom = 2.dp),
            )
            TStepper(
                label = "延迟上限",
                value = readyMaxLatency,
                unit = "ms",
                range = PrefRange.READY_LATENCY,
                step = 200,
                color = Good,
                onChange = vm::setReadyMaxLatencyMs,
            )
            TStepper(
                label = "速度下限",
                value = readyMinKbps,
                unit = " KB/s",
                range = PrefRange.READY_MIN_KBPS,
                step = 100,
                color = Good,
                onChange = vm::setReadyMinKbps,
            )
            Text(
                "延迟上限、速度下限、失败次数只决定「达标」，节点页的「可用」只要求隧道通且证书可信；" +
                    "达标节点才会被选作出口。未测速不淘汰（网页小样测速波动大，速度同时参与排序）",
                fontSize = 11.sp,
                color = OnSurfaceMute,
                modifier = Modifier.padding(start = 4.dp, top = 2.dp, bottom = 2.dp),
            )
            TStepper(
                label = "需要几个",
                value = readyNeed,
                unit = "个",
                range = PrefRange.READY_NEED,
                step = 1,
                color = Seed,
                onChange = vm::setReadyNeedCount,
            )
            TSwitch(
                label = "连接后维持",
                sub = "周期复测当前节点，不可用自动换下一个",
                checked = keepReady,
                color = Good,
                onChange = vm::setKeepReady,
            )
            if (keepReady) {
                TStepper(
                    label = "复测间隔",
                    value = keepInterval,
                    unit = "s",
                    range = PrefRange.KEEP_INTERVAL,
                    step = 30,
                    color = Warn,
                    onChange = vm::setKeepReadyIntervalSec,
                )
            }

            // ==================== 高级 ====================
            GroupHeader("高级")
            TSwitch(
                label = "连接前自动挑最快",
                sub = "连接前并发探测候选节点，选延迟最低的可用节点；出口会随结果变化。开启会自动解锁",
                checked = autoPick,
                color = Seed,
                onChange = onAutoPickToggle,
            )
            if (autoPick) {
                // 候选数与它的开关放一起：原先它落在「检测与并发」组，离开关三组远，
                // 看起来像两个互不相干的数字，而它只在这个开关打开时才有意义
                TStepper(
                    label = "候选节点数",
                    value = topN,
                    unit = " 个",
                    range = PrefRange.AUTO_PICK_N,
                    step = 1,
                    color = Seed,
                    onChange = vm::setAutoPickTopN,
                )
            }
            TSwitch(
                label = "本地代理",
                sub = if (localProxyRunning) "127.0.0.1:${localProxyPort ?: 8080} · 给其它 App 手动填的代理地址"
                else "给其它 App 手动填的代理地址，不连 VPN 也能转发",
                checked = localProxyRunning,
                color = Good,
                onChange = { if (it) onStartLocalProxy() else onStopLocalProxy() },
            )

            // ==================== help ====================
            GroupHeader("使用引导")
            val helpLines = listOf(
                "1. 「节点」页点「抓取公开节点」拿节点，再点「验证待测」或「全部重测」，也可以直接点顶栏「找可用」按达标标准自动挑",
                "2. 有可达标的节点后，回「首页」点「连接」建隧道",
                "3. 连上却打不开：先看首页「出口自检」，再在「节点」页菜单点「链路自检」",
                "4. 公开节点存活率低，导入自备订阅后「找可用」会优先用它",
            )
            Column(Modifier.padding(start = 4.dp, top = 2.dp, bottom = 12.dp)) {
                helpLines.forEach { ln ->
                    Text(
                        ln,
                        fontFamily = FontFamily.Monospace,
                        fontSize = 11.sp,
                        color = if (ln.startsWith("■")) OnSurfaceDim else OnSurfaceDim,
                        modifier = Modifier.padding(vertical = 1.dp),
                    )
                }
            }

            // ==================== 关于 ====================
            GroupHeader("关于")
            TNav("内核自检", "初始化 sing-box 内核 · 输出环境状态", { showKernelCheck = true })
            TNav("日志与诊断", "崩溃堆栈 · 内核日志 · 一键导出", { showCrashLog = true })
            // 定位语与桌面顶栏、Web 品牌区同一句；副标只在关于页出现
            Text(
                "山高水长，总有去处",
                fontSize = 13.sp,
                color = OnSurface,
                modifier = Modifier.padding(start = 4.dp, top = 6.dp),
            )
            Text(
                "一切能打开的地方，都叫远方",
                fontSize = 11.sp,
                color = OnSurfaceDim,
                modifier = Modifier.padding(start = 4.dp, top = 1.dp),
            )
            Text(
                "Relay v${com.freeproxy.app.BuildConfig.VERSION_NAME} · 节点加速 · 手机端",
                fontFamily = FontFamily.Monospace,
                fontSize = 11.sp,
                color = OnSurfaceDim,
                modifier = Modifier.padding(start = 4.dp, top = 2.dp),
            )
            // 出品方署名：与桌面标题栏、Web 页脚同一处身份，点开就是官网
            Text(
                "© 2026 知行工作室（w3b.pub）",
                fontFamily = FontFamily.Monospace,
                fontSize = 11.sp,
                color = SeedText,
                modifier = Modifier
                    .padding(start = 4.dp, top = 4.dp, bottom = 40.dp)
                    .clickable {
                        runCatching {
                            ctx.startActivity(
                                android.content.Intent(
                                    android.content.Intent.ACTION_VIEW,
                                    android.net.Uri.parse("https://w3b.pub/"),
                                ),
                            )
                        }
                    },
            )
        }
    }

    if (showCrashLog) {
        CrashLogDialog(onDismiss = { showCrashLog = false })
    }

    if (showKernelCheck) {
        KernelSelfCheckDialog(onDismiss = { showKernelCheck = false })
    }

    // ==================== 检测网址 / 目标站点编辑 ====================
    if (showUrlEdit) {
        var draft by remember { mutableStateOf(shownUrl) }
        val valid = draft.trim().let {
            (it.startsWith("http://") || it.startsWith("https://")) &&
                runCatching { java.net.URI(it).host }.getOrNull().isNullOrBlank().not()
        }
        AlertDialog(
            containerColor = Surface2,
            shape = RoundedCornerShape(14.dp),
            onDismissRequest = { showUrlEdit = false },
            title = {
                Text("检测网址", color = OnSurface, fontFamily = FontFamily.Monospace)
            },
            text = {
                Column {
                    Text(
                        "可填任意 http/https 网址；保存后即为「够用标准」的目标，探测与测速统一使用它",
                        color = OnSurfaceDim, fontSize = 11.sp,
                    )
                    Spacer(Modifier.height(8.dp))
                    OutlinedTextField(
                        value = draft,
                        onValueChange = { draft = it },
                        Modifier.fillMaxWidth(),
                        placeholder = { Text("https://example.com", color = OnSurfaceDim) },
                        singleLine = true,
                        shape = RoundedCornerShape(10.dp),
                        colors = OutlinedTextFieldDefaults.colors(
                            focusedBorderColor = Seed, unfocusedBorderColor = Outline,
                        ),
                    )
                    if (draft.isNotBlank() && !valid) {
                        Text(
                            "请输入完整的 http:// 或 https:// 网址",
                            color = Bad, fontSize = 11.sp,
                            modifier = Modifier.padding(top = 4.dp),
                        )
                    }
                }
            },
            confirmButton = {
                TextButton(onClick = {
                    val u = draft.trim().trimEnd('/')
                    if (!valid) return@TextButton
                    vm.setCustomTargetUrl(u)
                    val preset = when (u) {
                        "https://www.google.com" -> "google"
                        "https://github.com" -> "github"
                        "https://www.facebook.com" -> "facebook"
                        else -> "custom"
                    }
                    vm.setTargetSite(preset)
                    showUrlEdit = false
                }, enabled = valid) {
                    Text("保存", color = Seed, fontWeight = FontWeight.Bold)
                }
            },
            dismissButton = {
                TextButton(onClick = { showUrlEdit = false }) {
                    Text("取消", color = OnSurfaceDim)
                }
            },
        )
    }

    // ==================== app exclude 选择器（保留原功能，换 terminal 壳） ====================
    if (showAppPicker) {
        val ctx = LocalContext.current
        LaunchedEffect(Unit) { vm.loadApps() }
        val allApps by vm.appList.collectAsStateWithLifecycle()
        val appListLoading by vm.appListLoading.collectAsStateWithLifecycle()
        var showSystem by remember { mutableStateOf(false) }
        var query by remember { mutableStateOf("") }
        val appErr = appListError
        val draft = remember(excluded) { mutableSetOf<String>().apply { addAll(excluded) } }
        val filtered = allApps.filter { a ->
            (showSystem || !a.isSystem) &&
                (query.isBlank() ||
                    a.label.contains(query, ignoreCase = true) ||
                    a.pkg.contains(query, ignoreCase = true))
        }
        val needPermission = !appListLoading && allApps.isEmpty()
        AlertDialog(
            containerColor = Surface2,
            shape = RoundedCornerShape(14.dp),
            onDismissRequest = { showAppPicker = false },
            title = {
                Text("应用直连", color = OnSurface, fontFamily = FontFamily.Monospace)
            },
            text = {
                Column {
                    if (appListLoading) {
                        Box(
                            Modifier.fillMaxWidth().padding(28.dp),
                            contentAlignment = Alignment.Center,
                        ) {
                            CircularProgressIndicator(color = Seed, strokeWidth = 2.dp, modifier = Modifier.width(28.dp).height(28.dp))
                        }
                    } else if (needPermission) {
                        Box(
                            Modifier
                                .fillMaxWidth()
                                .clip(RoundedCornerShape(12.dp))
                                .background(Warn.copy(alpha = 0.08f))
                                .padding(14.dp)
                        ) {
                            Column {
                                Text("没读到应用列表",
                                    color = Warn, fontWeight = FontWeight.Bold, fontSize = 12.sp,
                                    fontFamily = FontFamily.Monospace)
                                Spacer(Modifier.height(6.dp))
                                Text(
                                    "这不是运行时权限：Relay 已在清单里声明读取应用，系统/定制 ROM " +
                                        "仍可能拦下来。代理本身不受影响，只是这里挑不了应用。\n" +
                                        (if (appErr.isNotBlank()) "原因：$appErr" else ""),
                                    color = OnSurfaceDim, fontSize = 12.sp, lineHeight = 16.sp,
                                )
                                Spacer(Modifier.height(10.dp))
                                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                    Box(
                                        Modifier
                                            .weight(1f)
                                            .clip(RoundedCornerShape(10.dp))
                                            .background(Warn)
                                            .clickable { vm.loadApps() }
                                            .padding(vertical = 10.dp),
                                        contentAlignment = Alignment.Center,
                                    ) {
                                        Text("重试", color = Color.White, fontWeight = FontWeight.Bold,
                                            fontSize = 13.sp, fontFamily = FontFamily.Monospace)
                                    }
                                    Box(
                                        Modifier
                                            .weight(1f)
                                            .clip(RoundedCornerShape(10.dp))
                                            .border(0.8.dp, Outline, RoundedCornerShape(10.dp))
                                            .clickable {
                                                runCatching {
                                                    val intent = android.content.Intent(
                                                        android.provider.Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                                                        android.net.Uri.fromParts("package", ctx.packageName, null)
                                                    ).addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK)
                                                    ctx.startActivity(intent)
                                                }
                                            }
                                            .padding(vertical = 10.dp),
                                        contentAlignment = Alignment.Center,
                                    ) {
                                        Text("应用信息", color = OnSurface, fontWeight = FontWeight.Bold,
                                            fontSize = 13.sp, fontFamily = FontFamily.Monospace)
                                    }
                                }
                            }
                        }
                    } else {
                        OutlinedTextField(
                            value = query,
                            onValueChange = { query = it },
                            placeholder = { Text("搜索应用…", color = OnSurfaceDim) },
                            modifier = Modifier.fillMaxWidth(),
                            singleLine = true,
                            shape = RoundedCornerShape(10.dp),
                            colors = OutlinedTextFieldDefaults.colors(
                                focusedBorderColor = Seed, unfocusedBorderColor = Outline,
                            )
                        )
                        Spacer(Modifier.height(8.dp))
                        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                            Box(
                                Modifier
                                    .clip(RoundedCornerShape(6.dp))
                                    .clickable { showSystem = !showSystem }
                                    .padding(horizontal = 2.dp),
                            ) {
                                RelayRadio(
                                    selected = showSystem,
                                    activeColor = Seed,
                                    inactiveColor = OnSurfaceMute,
                                )
                            }
                            Spacer(Modifier.width(8.dp))
                            Text("系统应用", color = OnSurface, fontSize = 11.sp)
                            Spacer(Modifier.weight(1f))
                            Text("${draft.size}/${filtered.size}", color = OnSurfaceDim, fontSize = 11.sp,
                                fontFamily = FontFamily.Monospace)
                        }
                        Spacer(Modifier.height(8.dp))
                        Box(Modifier.height(320.dp).clip(RoundedCornerShape(10.dp))
                            .background(Surface3)) {
                            Column(Modifier.verticalScroll(rememberScrollState())) {
                                if (filtered.isEmpty()) {
                                    Text("无匹配应用", Modifier.padding(16.dp), color = OnSurfaceDim,
                                        fontFamily = FontFamily.Monospace, fontSize = 12.sp)
                                } else {
                                    filtered.forEach { app: AppEntry ->
                                        val checked = draft.contains(app.pkg)
                                        Row(
                                            Modifier
                                                .fillMaxWidth()
                                                .clickable {
                                                    if (checked) draft.remove(app.pkg)
                                                    else draft.add(app.pkg)
                                                }
                                                .padding(horizontal = 6.dp, vertical = 4.dp),
                                            verticalAlignment = Alignment.CenterVertically,
                                        ) {
                                            Box(
                                                Modifier.width(36.dp),
                                                contentAlignment = Alignment.Center,
                                            ) {
                                                RelayRadio(
                                                    selected = checked,
                                                    activeColor = Seed,
                                                    inactiveColor = OnSurfaceMute,
                                                )
                                            }
                                            Column(Modifier.weight(1f)) {
                                                Text(app.label, color = OnSurface, fontSize = 13.sp)
                                                Text(app.pkg, color = OnSurfaceDim, fontSize = 10.5.sp,
                                                    fontFamily = FontFamily.Monospace)
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            },
            confirmButton = {
                if (!needPermission) {
                    TextButton(onClick = {
                        vm.setExcludedApps(draft.toSet())
                        showAppPicker = false
                    }) { Text("保存", color = Seed, fontWeight = FontWeight.Bold) }
                }
            },
            dismissButton = {
                TextButton(onClick = { showAppPicker = false }) {
                    Text("取消", color = OnSurfaceDim)
                }
            }
        )
    }
}

// ==================== terminal 组件 ====================

/** 分组标题：-- io -- + 分隔线 */
@Composable
private fun GroupHeader(title: String) {
    Column(Modifier.fillMaxWidth()) {
        Text(
            "-- $title --",
            fontFamily = FontFamily.Monospace,
            fontSize = 10.sp,
            fontWeight = FontWeight.Bold,
            color = OnSurfaceMute,
            modifier = Modifier.padding(start = 4.dp, top = 18.dp, bottom = 4.dp),
        )
        Box(
            Modifier.fillMaxWidth().height(0.5.dp).background(Outline.copy(alpha = 0.3f))
        )
    }
}

/** 导航行：`> label` + 右侧 value，整行可点 */
@Composable
private fun TNav(label: String, value: String, onClick: () -> Unit) {
    Row(
        Modifier
            .fillMaxWidth()
            .clickable(onClick = onClick)
            .padding(horizontal = 4.dp, vertical = 11.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(
            "$label",
            fontFamily = FontFamily.Monospace,
            fontSize = 13.sp,
            fontWeight = FontWeight.Medium,
            color = OnSurface,
        )
        Spacer(Modifier.weight(1f))
        Text(
            value,
            fontFamily = FontFamily.Monospace,
            fontSize = 10.5.sp,
            color = OnSurfaceDim,
            maxLines = 1,
        )
    }
}

/** 开关行：矢量指示器 + 标题 + 副标题 */
@Composable
private fun TSwitch(
    label: String,
    sub: String,
    checked: Boolean,
    color: Color,
    onChange: (Boolean) -> Unit,
) {
    Row(
        Modifier
            .fillMaxWidth()
            .clickable { onChange(!checked) }
            .padding(horizontal = 4.dp, vertical = 11.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Box(Modifier.width(32.dp), contentAlignment = Alignment.Center) {
            RelayRadio(selected = checked, activeColor = color, inactiveColor = OnSurfaceMute)
        }
        Column(Modifier.weight(1f)) {
            Text(
                label,
                fontFamily = FontFamily.Monospace,
                fontSize = 13.sp,
                fontWeight = FontWeight.Medium,
                color = OnSurface,
            )
            Text(
                sub,
                fontFamily = FontFamily.Monospace,
                fontSize = 10.sp,
                color = OnSurfaceDim,
            )
        }
    }
}

/**
 * 步进按钮：轻点一步，按住每 90ms 一步。
 *
 * 上限从 24 放开到 64 之后，一格一格点要点几十下（24 调到 39 要十五下）。
 * 这里给两个按钮加上「按住连加」：前 360ms 是单击窗口，这段时间内松手就只走一步。
 * 数值一律从 rememberUpdatedState 读最新值 —— 若闭包里捕获旧值，
 * 按住连发时每一步都会基于同一个旧数算，界面看着按了、数字不动。
 */
@Composable
private fun StepButton(
    symbol: String,
    canStep: Boolean,
    value: Int,
    step: Int,
    range: IntRange,
    onChange: (Int) -> Unit,
) {
    val latest by rememberUpdatedState(value)
    Text(
        symbol,
        fontSize = 16.sp,
        fontWeight = FontWeight.Bold,
        color = if (canStep) OnSurface else OnSurfaceMute,
        modifier = Modifier
            .clip(RoundedCornerShape(8.dp))
            .border(0.5.dp, Outline.copy(alpha = 0.5f), RoundedCornerShape(8.dp))
            .pointerInput(canStep) {
                if (!canStep) return@pointerInput
                detectTapGestures(onPress = {
                    val shortPress = withTimeoutOrNull(360L) { tryAwaitRelease() } != null
                    onChange((latest + step).coerceIn(range.first, range.last))
                    if (!shortPress) {
                        while (true) {
                            val released = withTimeoutOrNull(90L) { tryAwaitRelease() }
                            if (released != null) break
                            onChange((latest + step).coerceIn(range.first, range.last))
                        }
                    }
                })
            }
            .padding(horizontal = 10.dp, vertical = 2.dp),
    )
}

/** 步进行：`[-] label: valueunit [+]` */
@Composable
private fun TStepper(
    label: String,
    value: Int,
    unit: String,
    range: IntRange,
    step: Int,
    color: Color,
    onChange: (Int) -> Unit,
) {
    Row(
        Modifier
            .fillMaxWidth()
            .padding(horizontal = 4.dp, vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        StepButton(
            symbol = "−",
            canStep = value - step >= range.first,
            value = value,
            step = -step,
            range = range,
            onChange = onChange,
        )
        Spacer(Modifier.width(4.dp))
        Text(
            label,
            fontFamily = FontFamily.Monospace,
            fontSize = 13.sp,
            fontWeight = FontWeight.Medium,
            color = OnSurface,
            modifier = Modifier.weight(1f),
        )
        Text(
            "$value$unit",
            fontFamily = FontFamily.Monospace,
            fontSize = 12.sp,
            fontWeight = FontWeight.Bold,
            color = color,
        )
        Spacer(Modifier.width(4.dp))
        StepButton(
            symbol = "+",
            canStep = value < range.last,
            value = value,
            step = step,
            range = range,
            onChange = onChange,
        )
    }
}
