package com.freeproxy.app.ui.screens

import androidx.annotation.DrawableRes
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.expandVertically
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.shrinkVertically
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.BottomSheetDefaults
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.ExtendedFloatingActionButton
import androidx.compose.material3.FloatingActionButtonDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Snackbar
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.input.nestedscroll.NestedScrollConnection
import androidx.compose.ui.input.nestedscroll.NestedScrollSource
import androidx.compose.ui.input.nestedscroll.nestedScroll
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.Velocity
import androidx.compose.ui.unit.sp
import com.freeproxy.app.R
import com.freeproxy.app.data.model.AnonymityLevel
import com.freeproxy.app.data.model.FailText
import com.freeproxy.app.data.model.ProxyInfo
import com.freeproxy.app.data.model.ProxyType
import com.freeproxy.app.data.model.SpeedLevel
import com.freeproxy.app.ui.components.RelayScrollHint
import com.freeproxy.app.ui.ProxyListState
import com.freeproxy.app.ui.QuickChip
import com.freeproxy.app.ui.RelayRadio
import com.freeproxy.app.ui.SortKey
import com.freeproxy.app.ui.components.RelaySnackbarHost
import com.freeproxy.app.ui.theme.Bad
import com.freeproxy.app.ui.theme.Good
import com.freeproxy.app.ui.theme.OnSurface
import com.freeproxy.app.ui.theme.OnSurfaceDim
import com.freeproxy.app.ui.theme.OnSurfaceMute
import com.freeproxy.app.ui.theme.Outline
import com.freeproxy.app.ui.theme.Seed
import com.freeproxy.app.ui.theme.Surface2
import com.freeproxy.app.ui.theme.Surface3
import com.freeproxy.app.ui.theme.Warn
import kotlinx.coroutines.launch

private val COMMON_COUNTRIES = listOf("CN", "US", "DE", "JP", "FR", "GB", "IN", "BR")

private val CHIP_LABELS = mapOf(
    QuickChip.ALL to "全部",
    QuickChip.USABLE_L2 to "可用",
    QuickChip.HTTP_ONLY to "仅 HTTP",
    QuickChip.UNTESTED to "未检测",
    QuickChip.GOOGLE to "Google",
    QuickChip.GITHUB to "GitHub",
    QuickChip.FACEBOOK to "Facebook",
)

private val SORT_LABELS = mapOf(
    SortKey.COMPOSITE to "综合",
    SortKey.LATENCY to "延迟最低",
    SortKey.SPEED to "速度最快",
    SortKey.NEWEST to "最近导入",
    SortKey.NAME to "按名称",
)

/** 快捷筛选分组：状态一组、站点一组，语义互不交叉 */
private val STATUS_CHIPS = listOf(
    QuickChip.ALL, QuickChip.USABLE_L2, QuickChip.HTTP_ONLY, QuickChip.UNTESTED,
)
private val SITE_CHIPS = listOf(
    QuickChip.GOOGLE, QuickChip.GITHUB, QuickChip.FACEBOOK,
)

/**
 * 重设计原则：
 *  - 顶栏极简：只有标题 + 单一溢出菜单
 *  - 单行搜索 + 筛选入口（带计数）
 *  - 筛选面板默认收起，展开后分两区：常用 chip / 二级筛选项
 *  - 行极简：国家色块 + 主信息单行 + 副信息单行 + 测速按钮
 *  - 去左滑删除：长按行打开操作菜单（删除/测速/选中）
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ProxyListScreen(
    state: ProxyListState,
    onDiscover: () -> Unit,
    onTestAll: () -> Unit,
    onTestOne: (ProxyInfo) -> Unit,
    onSelect: (ProxyInfo) -> Unit,
    onDelete: (ProxyInfo) -> Unit,
    onClearAll: () -> Unit,
    onImport: () -> Unit,
    onImportSubscription: () -> Unit,
    onExportJson: () -> Unit,
    onExportTxt: () -> Unit,
    onQueryChange: (String) -> Unit,
    onType: (ProxyType?) -> Unit,
    onAnon: (AnonymityLevel?) -> Unit,
    onSpeed: (SpeedLevel?) -> Unit,
    onChip: (QuickChip, Boolean) -> Unit,
    onSort: (SortKey) -> Unit,
    onToggleCountry: (String) -> Unit,
    onSetCountries: (List<String>) -> Unit,
    onResetFilters: () -> Unit,
    onSmartScan: () -> Unit,
    onFindReady: () -> Unit,
    onCancelScan: () -> Unit,
    onLoadMore: () -> Unit,
    onSelfTest: () -> Unit,
    onTestPending: () -> Unit,
    onTestFiltered: () -> Unit,
    onTestCurrent: () -> Unit,
    onRefresh: () -> Unit,
    onTestFailed: () -> Unit,
    onClearBad: () -> Unit,
    onDeleteDupes: () -> Unit,
    onAddProxy: (ProxyInfo) -> Unit,
    onAddBack: (ProxyInfo) -> Unit,
    onLock: (ProxyInfo) -> Unit = {},
    onUnlock: () -> Unit = {},
) {
    val snackbarHostState = remember { SnackbarHostState() }
    val scope = rememberCoroutineScope()
    val listState = rememberLazyListState()
    val busy = state.busy
    // 下拉手势自己记：material3 1.2 的 PullToRefreshState 没有跟手比例，
    // 只靠它就只能画一个「正在刷新」的圆块，拉的过程毫无反馈。
    var pullPx by remember { mutableFloatStateOf(0f) }
    val pullThreshold = with(LocalDensity.current) { 72.dp.toPx() }
    val pullConnection = remember(busy, pullThreshold) {
        object : NestedScrollConnection {
            // 往回滑先把已经拉出来的距离收回去，否则细线会一直停在满格
            override fun onPreScroll(available: Offset, source: NestedScrollSource): Offset {
                val dy = available.y
                if (dy < 0f && pullPx > 0f) {
                    val take = minOf(pullPx, -dy)
                    pullPx -= take
                    return Offset(0f, -take)
                }
                return Offset.Zero
            }

            // 列表已经在顶部还继续下拉时，把这段位移记成进度
            override fun onPostScroll(
                consumed: Offset,
                available: Offset,
                source: NestedScrollSource,
            ): Offset {
                val dy = available.y
                if (dy > 0f && !busy) {
                    pullPx = (pullPx + dy * 0.5f).coerceAtMost(pullThreshold * 1.5f)
                    return Offset(0f, dy)
                }
                return Offset.Zero
            }

            // 松手：够长就触发重测，不够就弹回
            override suspend fun onPostFling(consumed: Velocity, available: Velocity): Velocity {
                if (!busy && pullPx >= pullThreshold) onRefresh()
                pullPx = 0f
                return Velocity.Zero
            }
        }
    }
    LaunchedEffect(busy) { if (busy) pullPx = 0f }
    var showCountryDialog by remember { mutableStateOf(false) }
    var showAddDialog by remember { mutableStateOf(false) }
    var showFilters by remember { mutableStateOf(false) }
    var menuOpen by remember { mutableStateOf(false) }
    var actionTarget by remember { mutableStateOf<ProxyInfo?>(null) }
    var showScanner by remember { mutableStateOf(false) }
    var scannedText by remember { mutableStateOf<String?>(null) }
    var showClearConfirm by remember { mutableStateOf(false) }

    val activeFilterCount = remember(
        state.activeChips, state.type, state.anon, state.speed, state.countries
    ) {
        var n = state.activeChips.size
        if (state.type != null) n++
        if (state.anon != null) n++
        if (state.speed != null) n++
        if (state.countries.isNotEmpty()) n++
        n
    }

    Scaffold(
        modifier = Modifier.fillMaxSize(),
        containerColor = Surface2,
        snackbarHost = {
            RelaySnackbarHost(hostState = snackbarHostState)
        },
        floatingActionButton = {
            ExtendedFloatingActionButton(
                onClick = { showAddDialog = true },
                containerColor = Seed,
                contentColor = Color.White,
                elevation = FloatingActionButtonDefaults.elevation(4.dp),
                icon = {
                    Icon(
                        painter = painterResource(id = R.drawable.ic_plus),
                        contentDescription = null,
                        modifier = Modifier.size(20.dp),
                    )
                },
                text = { Text("添加", fontWeight = FontWeight.SemiBold) },
            )
        },
        topBar = {
            TopAppBar(
                title = {
                    Column {
                        Text(
                            "节点",
                            style = MaterialTheme.typography.titleLarge,
                            color = OnSurface,
                        )
                        Text(
                            // 标题栏只放全库两个数（SQL 聚合，不受展示上限影响）。
                            // 只 HTTP / 达标 / 列表上限这些属于屏幕内口径，放到底部统计行，
                            // 否则窄屏会把这一行折成两行再被 AppBar 裁掉，只剩「库内 2548 条 · 可」。
                            "库内 ${state.dbCount} 条 · 可用 ${state.usableAll}",
                            style = MaterialTheme.typography.bodySmall,
                            color = OnSurfaceDim,
                            fontSize = 11.sp,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                },
                colors = TopAppBarDefaults.topAppBarColors(containerColor = Color.Transparent),
                actions = {
                    // 主操作：一键按「够用标准」找到可用节点，达标即停
                    Text(
                        "找可用",
                        fontSize = 13.sp,
                        fontWeight = FontWeight.SemiBold,
                        color = Color.White,
                        modifier = Modifier
                            .clip(RoundedCornerShape(8.dp))
                            .background(Seed)
                            .clickable(enabled = !state.busy) { onFindReady() }
                            .padding(horizontal = 10.dp, vertical = 6.dp),
                    )
                    // 扫码入口：扫到分享链接后自动填入添加框
                    Text(
                        "扫码",
                        fontSize = 13.sp,
                        fontWeight = FontWeight.SemiBold,
                        color = Seed,
                        modifier = Modifier
                            .clip(RoundedCornerShape(8.dp))
                            .clickable { showScanner = true }
                            .padding(horizontal = 8.dp, vertical = 6.dp),
                    )
                    IconButton(onClick = { menuOpen = true }) {
                        Icon(
                            painter = painterResource(id = R.drawable.ic_more_vert),
                            contentDescription = null,
                            tint = OnSurfaceDim,
                            modifier = Modifier.size(22.dp),
                        )
                    }
                    TerminalMenu(
                        expanded = menuOpen,
                        onDismiss = { menuOpen = false },
                        groups = listOf(
                            // 按「拿到节点 → 判断能不能用 → 量它有多快 → 收拾 → 进出」分五组。
                            // 以前七个动作挤在一个「抓取与验证」里，找「重测当前列表」要逐行读，
                            // 分组标题就是给眼睛的落脚点。
                            TerminalGroup("抓取", listOf(
                                TAction("一键找可用", "按够用标准逐个试，够数即停") { menuOpen = false; onFindReady() },
                                TAction("抓取公开节点", "按设置的源数 / 单源上限 / 总量抓") { menuOpen = false; onDiscover() },
                                TAction("分批探测", "低延迟优先，边测边出结果") { menuOpen = false; onSmartScan() },
                            )),
                            TerminalGroup("验证", listOf(
                                TAction("验证待测", "只测没测过、超期或已不达标的") { menuOpen = false; onTestPending() },
                                TAction("重测当前列表", "筛选命中的全部重测，无视间隔") { menuOpen = false; onTestFiltered() },
                                TAction("重验失败", "只重验验过但不可用的") { menuOpen = false; onTestFailed() },
                                TAction("全部重测", "库内全部，无视筛选与间隔") { menuOpen = false; onTestCurrent() },
                            )),
                            TerminalGroup("测量", listOf(
                                TAction("批量测速", "只补速度，不改可用判定") { menuOpen = false; onTestAll() },
                                TAction("链路自检", "体检本机到内核这一段") { menuOpen = false; onSelfTest() },
                            )),
                            TerminalGroup("清理", listOf(
                                TAction("清理失效", "删失败达 ${state.failLimit} 次的，未达上限的留着") { menuOpen = false; onClearBad() },
                                TAction("合并重复", "同协议同主机同端口留一条") { menuOpen = false; onDeleteDupes() },
                            )),
                            TerminalGroup("导入导出", listOf(
                                // 订阅导入放在最前：这是自备节点最常用的入口
                                TAction("订阅导入", "粘贴地址或内容，导一次") { menuOpen = false; onImportSubscription() },
                                TAction("从文件导入", "Clash / sing-box / 链接") { menuOpen = false; onImport() },
                                TAction("导出 JSON", "含节点配置，可再导入") { menuOpen = false; onExportJson() },
                                TAction("导出 TXT", "只导分享链接") { menuOpen = false; onExportTxt() },
                            )),
                            TerminalGroup("危险操作", listOf(
                                TAction("清空全部", "连库一起清，不可恢复") { menuOpen = false; showClearConfirm = true },
                            )),
                        ),
                    )
                },

            )
        },
    ) { innerPadding ->
        Column(
            Modifier
                .fillMaxSize()
                .padding(innerPadding)
        ) {
            // 下拉指示：一条贴着顶边、跟手下拉长出来的细线。
            //
            // 这里刻意不用 material3 自带的那个下拉容器：它画的是带阴影的圆角块，
            // 底色取 surfaceContainerHigh，深色主题下就是一个黑块压在搜索框上，
            // 拉一下还会整块盖住列表头。细线不占位、不遮内容，和顶部 2dp 进度条同一套语言。
            // 高度固定 2dp：没有下拉时也占着这一行，出现与消失都不跳动。
            Box(Modifier.fillMaxWidth().height(2.dp)) {
                // 刷新在跑就满格（进度在上面的进度行里如实写），拉的过程按比例长出来
                val pullFrac = if (busy) 1f else (pullPx / pullThreshold).coerceIn(0f, 1f)
                if (pullFrac > 0.02f) {
                    Box(
                        Modifier
                            .fillMaxHeight()
                            .fillMaxWidth(pullFrac)
                            .background(Seed),
                    )
                }
            }

            // 顶部进度条
            AnimatedVisibility(visible = state.busy) {
                Column(Modifier.fillMaxWidth()) {
                    LinearProgressIndicator(
                        progress = { state.progressPct / 100f },
                        modifier = Modifier.fillMaxWidth().height(2.dp),
                        color = Seed, trackColor = Seed.copy(alpha = 0.15f),
                    )
                    Row(
                        Modifier
                            .fillMaxWidth()
                            .padding(horizontal = 20.dp, vertical = 6.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        state.progressText?.let {
                            Text(
                                it,
                                Modifier.weight(1f),
                                color = OnSurfaceDim,
                                fontSize = 12.sp,
                                lineHeight = 16.sp,
                                maxLines = 2,
                                overflow = TextOverflow.Ellipsis,
                            )
                        }
                        if (state.canCancel) {
                            TextButton(onClick = onCancelScan) {
                                Text("停止", fontSize = 12.sp, color = Seed)
                            }
                        }
                    }
                }
            }
            state.notice?.let {
                Text(
                    it,
                    Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 6.dp),
                    color = Good,
                    fontSize = 12.sp,
                    fontWeight = FontWeight.Medium,
                )
            }

            if (state.total == 0 && state.query.isBlank() && state.activeChips.isEmpty()) {
                EmptyHint(onDiscover)
            } else {
                // 外框只负责挂常显滚动指示条：几千条代理时用户必须看得见进度
                // 下拉刷新：手一拉就重测当前筛选命中的节点，等价于菜单里的「重测当前列表」，
                // 但不用先找到菜单。跑着任务时 state.busy 为真，圆环保持转、下拉不叠加任务。
                // material3 1.2 只提供 Container + nestedScrollConnection（Modifier.pullToRefresh 是 1.3 才有的）
                Box(Modifier.fillMaxSize().nestedScroll(pullConnection)) {
                LazyColumn(
                    state = listState,
                    modifier = Modifier
                        .fillMaxSize()
                        .padding(start = 20.dp, end = 26.dp),
                    verticalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    // 搜索 + 筛选切换
                    item {
                        Spacer(Modifier.height(4.dp))
                        SearchAndFilterBar(
                            query = state.query,
                            onQueryChange = onQueryChange,
                            showFilters = showFilters,
                            activeFilterCount = activeFilterCount,
                            onToggleFilters = { showFilters = !showFilters },
                            sortKey = state.sortKey,
                            sortHint = state.sortHint,
                            onSort = onSort,
                        )
                    }

                    // 展开式筛选面板
                    item {
                        Column {
                            AnimatedVisibility(
                                visible = showFilters,
                                enter = fadeIn() + expandVertically(),
                                exit = fadeOut() + shrinkVertically(),
                            ) {
                                FilterPanel(
                                    state = state,
                                    onChip = onChip,
                                    onOpenCountries = { showCountryDialog = true },
                                    onType = onType,
                                    onAnon = onAnon,
                                    onSpeed = onSpeed,
                                    onReset = {
                                        onResetFilters()
                                        showFilters = false
                                    },
                                )
                            }
                        }
                    }

                    item { Spacer(Modifier.height(2.dp)) }

                    // 列表
                    items(state.items, key = { it.id }) { p ->
                        ProxyRow(
                            p = p,
                            testing = state.testing.contains(p.id),
                            locked = state.lockedId != 0L && state.lockedId == p.id,
                            failLimit = state.failLimit,
                            onTest = { onTestOne(p) },
                            onSelect = { onSelect(p) },
                            onLongPress = { actionTarget = p },
                        )
                    }

                    // 底部统计 + 分页加载 + FAB 间距
                    item {
                        Column(
                            Modifier.fillMaxWidth().padding(horizontal = 4.dp),
                            horizontalAlignment = Alignment.CenterHorizontally,
                        ) {
                            Spacer(Modifier.height(8.dp))
                            if (state.hasMoreItems) {
                                TextButton(onClick = onLoadMore) {
                                    Text(
                                        "加载更多 · 已显示 ${state.shown} / ${state.total}",
                                        color = Seed,
                                        fontSize = 13.sp,
                                    )
                                }
                            } else {
                                Text(
                                    buildString {
                                        // 列表底部只说当前筛选结果，并把「筛选后 / 库内」两个分母同时写清，
                                        // 否则标题的 1500 条和这里的 0 个代理会像两个互不相干的系统。
                                        // 三个分母各标各的口径：当前筛选、本次载入、全库。
                                        if (state.total == state.dbCount) {
                                            append("共 ${state.total} 个代理")
                                        } else if (state.loadedCount < state.dbCount) {
                                            append("筛选后 ${state.total} 条 · 已载入 ${state.loadedCount} 条 · 库内 ${state.dbCount} 条")
                                        } else {
                                            append("筛选后 ${state.total} 条（库内 ${state.dbCount} 条）")
                                        }
                                        append(" · 其中可用 ${state.usable}")
                                        if (state.httpOnly > 0) append(" · 仅 HTTP 明文 ${state.httpOnly}")
                                        // 达标依赖当前够用标准，属于屏幕内口径，放在筛选结果旁边才不会被误读成全库
                                        if (state.qualified > 0) append(" · 达标 ${state.qualified}")
                                        // 证书异常单列：这些节点隧道是通的，但浏览器会拦，既不算可用也不算仅 HTTP
                                        if (state.certBadAll > 0) append(" · 证书异常 ${state.certBadAll}")
                                        // 名单上限也如实写出来：库内 3000 条时列表只载入前 1500 条
                                        if (state.dbCount > com.freeproxy.app.data.ProxyRepository.UI_LIST_LIMIT) {
                                            append(" · 列表载入前 ${com.freeproxy.app.data.ProxyRepository.UI_LIST_LIMIT} 条" +
                                                "（已选中 / 已验证 / 低延迟优先）")
                                        }
                                    },
                                    style = MaterialTheme.typography.bodySmall,
                                    color = OnSurfaceDim,
                                    modifier = Modifier.padding(vertical = 4.dp),
                                )
                            }
                            Spacer(Modifier.height(96.dp))
                        }
                    }
                }
                RelayScrollHint(state = listState, modifier = Modifier.align(Alignment.CenterEnd))
                }
            }
        }
    }

    // 长按操作单：底部弹出、动作竖排。
    //
    // 旧实现是 AlertDialog 里横排 5 个 TextButton（取消/测速/锁定/选中/删除）：
    // 窄屏上挤成一排、都能被拇指误触，而「删除」还和「锁定」同色同区。
    // 现在把动作分层：常态动作在上、删除单独一条分隔线下的危险区、取消单独一行，
    // 每个动作右侧带一句说明，长按之后不用猜它会做什么。
    actionTarget?.let { target ->
        ModalBottomSheet(
            onDismissRequest = { actionTarget = null },
            containerColor = Surface3,
            contentColor = OnSurface,
            dragHandle = { BottomSheetDefaults.DragHandle(color = Outline) },
        ) {
            Column(Modifier.fillMaxWidth().padding(bottom = 10.dp)) {
                Column(Modifier.padding(horizontal = 20.dp, vertical = 2.dp)) {
                    Text(
                        target.displayTitle(),
                        color = OnSurface,
                        fontSize = 16.sp,
                        fontWeight = FontWeight.SemiBold,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                    // 地址仍要给人看：标题被规范化之后，host:port 不能丢
                    if (!target.nodeName.isNullOrBlank()) {
                        Text(
                            target.display(),
                            color = OnSurfaceDim,
                            fontSize = 11.sp,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                            modifier = Modifier.padding(top = 2.dp),
                        )
                    }
                    val facts = buildList {
                        target.latencyMs?.let { add("延迟 ${it}ms") }
                        target.speedText()?.let { add("速度 $it") }
                        if (target.workCount + target.failCount > 0) {
                            add(
                                if (target.failCount > 0)
                                    "成功 ${target.workCount} · 失败 ${target.failCount}" +
                                        "（达 ${state.failLimit} 次自动清理）"
                                else "成功 ${target.workCount}"
                            )
                        }
                        if (state.lockedId == target.id) add("出口已锁定")
                    }
                    if (facts.isNotEmpty()) {
                        Text(
                            facts.joinToString(" · "),
                            color = OnSurfaceDim,
                            fontSize = 12.sp,
                            modifier = Modifier.padding(top = 3.dp),
                        )
                    }
                }
                Spacer(Modifier.height(6.dp))

                if (state.lockedId == target.id) {
                    SheetAction("解锁", "回到自动选路，切到最快的出口") {
                        onUnlock(); actionTarget = null
                        scope.launch {
                            snackbarHostState.showSnackbar(
                                message = "已解锁 · 自动选路", withDismissAction = true)
                        }
                    }
                } else {
                    SheetAction("锁定", "出口固定为这一座，不再自动切换") {
                        onLock(target); actionTarget = null
                        scope.launch {
                            snackbarHostState.showSnackbar(
                                message = "已锁定 ${target.display()} · 出口固定",
                                withDismissAction = true)
                        }
                    }
                }
                SheetAction("选中", "本次连接用它，不改变锁定状态") {
                    onSelect(target); actionTarget = null
                    scope.launch {
                        snackbarHostState.showSnackbar(
                            message = "已选中 ${target.display()}", withDismissAction = true)
                    }
                }
                SheetAction("测速", "只测这一座，结果直接写回列表") {
                    onTestOne(target); actionTarget = null
                }

                HorizontalDivider(
                    color = Outline.copy(alpha = 0.7f),
                    modifier = Modifier.padding(horizontal = 20.dp, vertical = 6.dp),
                )
                SheetAction("删除", "从列表移除，可在提示条上撤销", color = Bad) {
                    actionTarget = null
                    onDelete(target)
                    scope.launch {
                        val r = snackbarHostState.showSnackbar(
                            message = "已删除 1 条", actionLabel = "撤销", withDismissAction = true)
                        if (r == androidx.compose.material3.SnackbarResult.ActionPerformed) {
                            onAddBack(target)
                        }
                    }
                }

                TextButton(
                    onClick = { actionTarget = null },
                    modifier = Modifier.fillMaxWidth().padding(horizontal = 12.dp),
                ) {
                    Text("取消", color = OnSurfaceDim)
                }
            }
        }
    }

    if (showClearConfirm) {
        AlertDialog(
            onDismissRequest = { showClearConfirm = false },
            title = { Text("清空全部节点？", color = OnSurface, fontWeight = FontWeight.SemiBold) },
            text = {
                Text(
                    "将删除全库 ${state.dbCount} 条记录，不可撤销。列表只载入前 ${com.freeproxy.app.data.ProxyRepository.UI_LIST_LIMIT} 条用于浏览。删除后可重新抓取。",
                    color = OnSurfaceDim,
                    fontSize = 13.sp,
                )
            },
            confirmButton = {
                TextButton(onClick = {
                    showClearConfirm = false
                    onClearAll()
                }) { Text("确认清空", color = Bad) }
            },
            dismissButton = {
                TextButton(onClick = { showClearConfirm = false }) {
                    Text("取消", color = OnSurfaceDim)
                }
            },
        )
    }

    if (showCountryDialog) {
        CountryPickerDialog(
            available = state.availableCountries,
            selected = state.countries,
            onDismiss = { showCountryDialog = false },
            onConfirm = { codes -> onSetCountries(codes); showCountryDialog = false },
            onToggle = onToggleCountry,
        )
    }

    if (showScanner) {
        ScannerScreen(
            onDismiss = { showScanner = false; scannedText = null },
            onResult = { text ->
                showScanner = false
                scannedText = text
                showAddDialog = true
            },
        )
    }

    if (showAddDialog) {
        AddProxyDialog(
            onDismiss = { showAddDialog = false; scannedText = null },
            initialPaste = scannedText,
            onScan = { showAddDialog = false; showScanner = true },
            onAdd = { info ->
                onAddProxy(info)
                showAddDialog = false
                scope.launch {
                    snackbarHostState.showSnackbar(
                        message = "已添加，正在后台测 L1 TCP",
                        withDismissAction = true,
                    )
                }
            },
        )
    }
}

// ========================================================================
// 搜索 + 筛选切换 + 排序：单行
// ========================================================================
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun SearchAndFilterBar(
    query: String,
    onQueryChange: (String) -> Unit,
    showFilters: Boolean,
    activeFilterCount: Int,
    onToggleFilters: () -> Unit,
    sortKey: SortKey,
    sortHint: String? = null,
    onSort: (SortKey) -> Unit,
) {
    var sortExpanded by remember { mutableStateOf(false) }
    Column(
        Modifier
            .fillMaxWidth()
            .background(Surface2),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        // 搜索框 + 筛选切换按钮
        Row(
            Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            OutlinedTextField(
                value = query,
                onValueChange = onQueryChange,
                modifier = Modifier.weight(1f),
                placeholder = { Text("搜索代理…", color = OnSurfaceDim) },
                singleLine = true,
                leadingIcon = {
                    IconRes(id = R.drawable.ic_search, tint = OnSurfaceDim, size = 18.dp)
                },
                colors = OutlinedTextFieldDefaults.colors(
                    focusedBorderColor = Seed, unfocusedBorderColor = Outline,
                    focusedLeadingIconColor = Seed, unfocusedLeadingIconColor = OnSurfaceDim,
                ),
                shape = RoundedCornerShape(14.dp),
            )
            // 筛选按钮：用 ic_filter 而非 ic_more_vert
            FilterToggleChip(
                active = showFilters,
                count = activeFilterCount,
                onClick = onToggleFilters,
            )
        }
        // 排序入口
        Row(
            Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Box {
                Row(
                    Modifier
                        .clip(RoundedCornerShape(999.dp))
                        .clickable { sortExpanded = true }
                        .padding(horizontal = 10.dp, vertical = 5.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(
                        "排序：${SORT_LABELS[sortKey] ?: sortKey.name}",
                        color = Seed, fontSize = 12.sp, fontWeight = FontWeight.Medium,
                    )
                    Spacer(Modifier.width(4.dp))
                    IconRes(id = R.drawable.ic_chevron_right, tint = Seed, size = 12.dp)
                }
                DropdownMenu(expanded = sortExpanded, onDismissRequest = { sortExpanded = false }) {
                    SortKey.values().forEach { sk ->
                        DropdownMenuItem(
                            text = {
                                Row(verticalAlignment = Alignment.CenterVertically) {
                                    Text(SORT_LABELS[sk] ?: sk.name)
                                    if (sortKey == sk) {
                                        Spacer(Modifier.width(8.dp))
                                        IconRes(id = R.drawable.ic_check, tint = Seed, size = 14.dp)
                                    }
                                }
                            },
                            onClick = { onSort(sk); sortExpanded = false },
                        )
                    }
                }
            }
        }
        // 排序能否真的改变顺序，取决于测过多少条。数据不够就直说，
        // 不能让用户点了之后对着没动的列表猜「是不是按钮坏了」。
        sortHint?.let { h ->
            Text(
                h,
                color = OnSurfaceDim,
                fontSize = 11.sp,
                lineHeight = 15.sp,
                modifier = Modifier.padding(top = 2.dp),
            )
        }
    }
}

@Composable
private fun FilterToggleChip(active: Boolean, count: Int, onClick: () -> Unit) {
    val bg = if (active || count > 0) Seed.copy(alpha = 0.12f) else Surface3
    val fg = if (active || count > 0) Seed else OnSurfaceDim
    Row(
        Modifier
            .height(52.dp)
            .clip(RoundedCornerShape(14.dp))
            .background(bg)
            .clickable(onClick = onClick)
            .padding(horizontal = 14.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.Center,
    ) {
        IconRes(id = R.drawable.ic_filter, tint = fg, size = 18.dp)
        if (count > 0) {
            Spacer(Modifier.width(6.dp))
            Box(
                Modifier.size(18.dp).clip(CircleShape).background(Seed),
                contentAlignment = Alignment.Center,
            ) {
                Text(
                    "$count",
                    color = Color.White, fontSize = 10.sp, fontWeight = FontWeight.Bold,
                )
            }
        }
    }
}

// ========================================================================
// 展开式筛选面板：常用 chip 一行 + 二级筛选一行
// ========================================================================
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun FilterPanel(
    state: ProxyListState,
    onChip: (QuickChip, Boolean) -> Unit,
    onOpenCountries: () -> Unit,
    onType: (ProxyType?) -> Unit,
    onAnon: (AnonymityLevel?) -> Unit,
    onSpeed: (SpeedLevel?) -> Unit,
    onReset: () -> Unit,
) {
    Column(
        Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(14.dp))
            .background(Surface3)
            .padding(horizontal = 12.dp, vertical = 10.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        // 状态筛选：全部 / 可用 / 仅 HTTP / 未检测
        Row(
            horizontalArrangement = Arrangement.spacedBy(6.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            STATUS_CHIPS.forEach { chip ->
                val selected = chip in state.activeChips ||
                    (chip == QuickChip.ALL && state.activeChips.isEmpty())
                MiniChip(
                    text = CHIP_LABELS[chip] ?: chip.name,
                    selected = selected,
                    onClick = { onChip(chip, !selected) },
                )
            }
        }
        // 站点能力筛选：按实测可达站点
        Row(
            horizontalArrangement = Arrangement.spacedBy(6.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            SITE_CHIPS.forEach { chip ->
                val selected = chip in state.activeChips
                MiniChip(
                    text = CHIP_LABELS[chip] ?: chip.name,
                    selected = selected,
                    onClick = { onChip(chip, !selected) },
                )
            }
        }

        // 二级筛选行
        Row(
            Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.spacedBy(6.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            TypeChip(state.type, onType)
            // 「匿名度」筛选已移除：自有订阅与分享链接里没有这个字段，
            // 绝大多数节点是 UNKNOWN，留着只会让人以为筛了却什么都没变。
            // （桌面端 3.3.30 同步删掉了同名列表列。）
            SpeedChip(state.speed, onSpeed)
            val cText = if (state.countries.isEmpty()) "国家"
            else "国家(${state.countries.size})"
            MiniChip(
                text = cText,
                selected = state.countries.isNotEmpty(),
                onClick = onOpenCountries,
            )
            Spacer(Modifier.weight(1f))
            Text(
                "重置",
                color = OnSurfaceDim,
                style = MaterialTheme.typography.labelMedium,
                modifier = Modifier
                    .clip(RoundedCornerShape(6.dp))
                    .clickable(onClick = onReset)
                    .padding(horizontal = 6.dp, vertical = 2.dp),
            )
        }
        Text(
            "可用 = 隧道内已读到目标站 TLS，且证书可信",
            color = OnSurfaceDim,
            style = MaterialTheme.typography.labelSmall,
        )
    }
}

@Composable
private fun MiniChip(text: String, selected: Boolean, onClick: () -> Unit) {
    val bg = if (selected) Seed.copy(alpha = 0.12f) else Surface2
    val fg = if (selected) Seed else OnSurfaceDim
    val borderColor = if (selected) Seed.copy(alpha = 0.35f) else Outline.copy(alpha = 0.45f)
    Box(
        Modifier
            .clip(RoundedCornerShape(999.dp))
            .background(bg)
            .border(0.7.dp, borderColor, RoundedCornerShape(999.dp))
            .clickable(onClick = onClick)
            .padding(horizontal = 10.dp, vertical = 5.dp),
    ) {
        Text(text, color = fg, fontSize = 12.sp, fontWeight = FontWeight.Medium)
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun TypeChip(type: ProxyType?, onType: (ProxyType?) -> Unit) {
    var expanded by remember { mutableStateOf(false) }
    Box {
        MiniChip(
            text = type?.value ?: "协议",
            selected = type != null,
            onClick = { expanded = !expanded },
        )
        DropdownMenu(expanded = expanded, onDismissRequest = { expanded = false }) {
            DropdownMenuItem(text = { Text("全部") }, onClick = { expanded = false; onType(null) })
            ProxyType.values().filter { it != ProxyType.UNKNOWN }.forEach { t ->
                DropdownMenuItem(text = { Text(t.value) }, onClick = { expanded = false; onType(t) })
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun AnonChip(anon: AnonymityLevel?, onAnon: (AnonymityLevel?) -> Unit) {
    var expanded by remember { mutableStateOf(false) }
    Box {
        MiniChip(
            text = anon?.value ?: "匿名度",
            selected = anon != null,
            onClick = { expanded = !expanded },
        )
        DropdownMenu(expanded = expanded, onDismissRequest = { expanded = false }) {
            DropdownMenuItem(text = { Text("全部") }, onClick = { expanded = false; onAnon(null) })
            AnonymityLevel.values().forEach { a ->
                DropdownMenuItem(text = { Text(a.value) }, onClick = { expanded = false; onAnon(a) })
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun SpeedChip(speed: SpeedLevel?, onSpeed: (SpeedLevel?) -> Unit) {
    var expanded by remember { mutableStateOf(false) }
    Box {
        MiniChip(
            text = if (speed == null) "速度" else speed.label,
            selected = speed != null,
            onClick = { expanded = !expanded },
        )
        DropdownMenu(expanded = expanded, onDismissRequest = { expanded = false }) {
            DropdownMenuItem(text = { Text("全部") }, onClick = { expanded = false; onSpeed(null) })
            // 档位后面写清区间：速度只认实测下载，用户点「快」时应该知道门槛是 1.5 MB/s
            listOf(
                SpeedLevel.FAST to "快 · ≥1.5 MB/s",
                SpeedLevel.MEDIUM to "中 · 300 KB/s 至 1.5 MB/s",
                SpeedLevel.SLOW to "慢 · <300 KB/s",
            ).forEach { (s, text) ->
                DropdownMenuItem(text = { Text(text) }, onClick = { expanded = false; onSpeed(s) })
            }
        }
    }
}

// ========================================================================
// 国家多选 Dialog
// ========================================================================
@Composable
private fun CountryPickerDialog(
    available: List<String> = emptyList(),
    selected: Set<String>,
    onDismiss: () -> Unit,
    onConfirm: (List<String>) -> Unit,
    onToggle: (String) -> Unit,
) {
    val tempSel = remember(selected) { mutableStateOf(selected.toMutableSet()) }
    AlertDialog(
        onDismissRequest = onDismiss,
        confirmButton = {
            TextButton(onClick = { onConfirm(tempSel.value.toList()) }) {
                Text("确定", color = Seed)
            }
        },
        dismissButton = {
            TextButton(onClick = { onConfirm(emptyList()) }) {
                Text("清空", color = Bad)
            }
        },
        title = { Text("选择国家") },
        text = {
            // 只列库内真实存在的地区（含名称推断）：以前固定列 8 个常见国家，
            // 库里的香港、台湾点不到，而这些国家的按钮点下去又必然是 0 条。
            val codes = if (available.isEmpty()) COMMON_COUNTRIES else available
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                codes.chunked(3).forEach { row ->
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        row.forEach { code ->
                            val sel = code in tempSel.value
                            MiniChip(
                                text = code,
                                selected = sel,
                                onClick = {
                                    val n = tempSel.value
                                    if (sel) n.remove(code) else n.add(code)
                                    tempSel.value = n
                                    onToggle(code)
                                },
                            )
                        }
                    }
                }
            }
        },
    )
}

// ========================================================================
// 代理行：地址一行、地区/延迟/速度一行、异常与证据按需一行 + 长按菜单（去除左滑删除）
// ========================================================================
@OptIn(ExperimentalFoundationApi::class, ExperimentalLayoutApi::class)
@Composable
private fun ProxyRow(
    p: ProxyInfo,
    testing: Boolean,
    locked: Boolean = false,
    failLimit: Int = ProxyInfo.DEFAULT_FAIL_LIMIT,
    onTest: () -> Unit,
    onSelect: () -> Unit,
    onLongPress: () -> Unit,
) {
    val selected = p.selected
    val bg = if (selected) Seed.copy(alpha = 0.05f) else Surface2
    val borderColor = if (selected) Seed else Outline.copy(alpha = 0.4f)
    val borderWidth = if (selected) 1.2.dp else 0.5.dp

    val latColor = when {
        p.latencyMs == null -> OnSurfaceMute
        !p.isUsable(failLimit) -> OnSurfaceMute   // 历史延迟不代表现在能通，别用绿色骗人
        p.latencyMs < 200 -> Good
        p.latencyMs < 800 -> Warn
        else -> Bad
    }

    Box(
        Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(14.dp))
            .background(bg)
            .border(borderWidth, borderColor, RoundedCornerShape(14.dp))
            .combinedClickable(
                onClick = onSelect,
                onLongClick = onLongPress,
            )
            .padding(horizontal = 14.dp, vertical = 10.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            // 左：矢量单选指示器（docs/03 字形政策）
            Box(Modifier.width(36.dp), contentAlignment = Alignment.Center) {
                RelayRadio(selected = selected, activeColor = Seed, inactiveColor = OnSurfaceMute)
            }
            Spacer(Modifier.width(8.dp))

            // 中：主信息（三行：地址 / 地区·延迟·速度 / 按需的异常与证据）
            Column(Modifier.weight(1f)) {
                // 行 1：节点名 + 锁定标记 + 属性标签 + 协议徽章
                Row(verticalAlignment = Alignment.CenterVertically) {
                    val plain = p.nodeName.isNullOrBlank()
                    Text(
                        p.displayTitle(),
                        style = MaterialTheme.typography.titleSmall,
                        color = OnSurface,
                        fontWeight = FontWeight.SemiBold,
                        // 地址（host:port）等宽利于比对；中文节点名用正文字体，等宽会把字距撑开
                        fontFamily = if (plain) FontFamily.Monospace else FontFamily.Default,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.weight(1f, fill = false),
                    )
                    if (locked) {
                        Spacer(Modifier.width(6.dp))
                        Icon(
                            painterResource(R.drawable.ic_lock),
                            contentDescription = "已锁定",
                            tint = Seed,
                            modifier = Modifier.size(12.dp),
                        )
                    }
                    // 属性与协议收成一句灰字，不再各占一枚底色块：
                    // 「标题 + BGP 块 + Shadowsocks 块」三截颜色挤在同一行，
                    // 小屏上像三个互不相干的标签，读不出哪个是名字。
                    run {
                        val meta = buildList {
                            add(p.type.value)
                            addAll(p.displayTags())
                        }.joinToString(" · ")
                        if (meta.isNotBlank()) {
                            Spacer(Modifier.width(6.dp))
                            Text(
                                meta,
                                color = OnSurfaceDim,
                                fontSize = 10.sp,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis,
                            )
                        }
                    }
                }
                Spacer(Modifier.height(4.dp))
                // 行 2：延迟 · 实测速度。地区只在标题是地址时补一下 —— 节点名本身写着香港/日本，
                // 再跟一个 HK 就是同一件事说两遍，白占一列宽度。
                Row(verticalAlignment = Alignment.CenterVertically) {
                    if (p.nodeName.isNullOrBlank()) {
                        // 与筛选同源：都走 regionCode()，否则列表显示「未知」而筛选里却有这个国家
                        Text(
                            p.regionCode() ?: "地区未知",
                            color = OnSurfaceDim,
                            fontSize = 11.sp,
                            fontWeight = FontWeight.SemiBold,
                        )
                        Spacer(Modifier.width(10.dp))
                    }
                    Text(
                        p.latencyMs?.let { "${it}ms" } ?: "未测",
                        color = latColor,
                        style = TextStyle(
                            fontSize = 12.sp,
                            fontWeight = FontWeight.Medium,
                            fontFeatureSettings = "tnum",
                        ),
                    )
                    // 速度只写实测值；没测过就不写，绝不由延迟推导「快 / 中 / 慢」。
                    // 数字后面给一条 3dp 比例条：同为 100ms 的两个节点，靠这条一眼看出
                    // 一个 300 KB/s、一个 2 MB/s，不用去比字。
                    p.speedText()?.let { s ->
                        val kbps = p.downloadKbps ?: 0L
                        Spacer(Modifier.width(10.dp))
                        Box(
                            Modifier
                                .size(width = 30.dp, height = 3.dp)
                                .clip(RoundedCornerShape(2.dp))
                                .background(Outline.copy(alpha = 0.28f)),
                        ) {
                            Box(
                                Modifier
                                    .fillMaxWidth(speedRatio(kbps))
                                    .fillMaxHeight()
                                    .clip(RoundedCornerShape(2.dp))
                                    .background(
                                        when (SpeedLevel.fromKbps(kbps)) {
                                            SpeedLevel.FAST -> Good
                                            SpeedLevel.MEDIUM -> Warn
                                            else -> Bad
                                        }
                                    ),
                            )
                        }
                        Spacer(Modifier.width(6.dp))
                        Text(
                            s,
                            color = OnSurfaceDim,
                            style = TextStyle(
                                fontSize = 11.sp,
                                fontWeight = FontWeight.Medium,
                                fontFeatureSettings = "tnum",
                            ),
                        )
                    }
                    // 失败次数不再挂在卡面上：一个能连上的节点旁边写「失败 1」，
                    // 读者第一反应是「这条到底能不能用」，答案却在别处。
                    // 失败次数与上限移到长按操作单（「清理失效」的判据）和筛选里。
                }

                // 行 3：只有存在异常或证据时才出现，自动换行，不再把一行挤到超出卡片。
                // 站点可达写全名而不是 G/Y/F 缩写：缩写只有开发者看得懂，且三枚字母挤在一起
                // 和「证书异常」这类真正要处理的信息抢注意力。
                val marks = buildList {
                    if (p.httpOnly()) add("仅 HTTP 明文" to Warn)
                    if (p.failReason == "cert") add("证书异常" to Bad)
                    // 站点可达的前提是 HTTPS 隧道成立：仅 HTTP 节点上残留的旧站点标记不可当证据
                    if (p.httpsTunnel) {
                        val sites = buildList {
                            if (p.validGoogle) add("Google")
                            if (p.validGithub) add("YouTube")
                            if (p.validFacebook) add("Facebook")
                        }
                        if (sites.isNotEmpty()) add("可达 ${sites.joinToString(" · ")}" to Good)
                    }
                    FailText.of(p.failReason)?.takeIf { it != "证书异常" }?.let {
                        add(it.take(20) to Warn)
                    }
                }
                if (marks.isNotEmpty()) {
                    Spacer(Modifier.height(4.dp))
                    FlowRow(
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                        verticalArrangement = Arrangement.spacedBy(3.dp),
                    ) {
                        marks.forEach { (text, tint) ->
                            Text(
                                text,
                                color = tint,
                                fontSize = 10.sp,
                                fontWeight = FontWeight.Medium,
                                maxLines = 1,
                            )
                        }
                    }
                }
            }

            Spacer(Modifier.width(8.dp))
            // 右：测速按钮
            Box(
                Modifier
                    .size(34.dp)
                    .clip(CircleShape)
                    .background(if (testing) Surface3 else Seed.copy(alpha = 0.10f))
                    .clickable(enabled = !testing, onClick = onTest),
                contentAlignment = Alignment.Center,
            ) {
                if (testing) {
                    androidx.compose.material3.CircularProgressIndicator(
                        modifier = Modifier.size(14.dp),
                        strokeWidth = 1.6.dp,
                        color = Seed,
                    )
                } else {
                    IconRes(id = R.drawable.ic_speed, tint = Seed, size = 16.dp)
                }
            }
        }
    }
}

@Composable
private fun MenuDivider() {
    Box(
        Modifier
            .fillMaxWidth()
            .height(0.5.dp)
            .padding(horizontal = 12.dp)
            .background(Outline.copy(alpha = 0.3f))
    )
}

// ========================================================================
// 空态：与首页呼吸感一致
// ========================================================================
@Composable
private fun EmptyHint(onDiscover: () -> Unit) {
    Column(
        Modifier.fillMaxSize().padding(32.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.Center,
    ) {
        Box(
            Modifier.size(72.dp).clip(RoundedCornerShape(20.dp))
                .background(Seed.copy(alpha = 0.10f)),
            contentAlignment = Alignment.Center,
        ) {
            IconRes(id = R.drawable.ic_discover, tint = Seed, size = 32.dp)
        }
        Spacer(Modifier.height(20.dp))
        Text(
            "还没有节点",
            style = MaterialTheme.typography.titleLarge,
            color = OnSurface,
            fontWeight = FontWeight.SemiBold,
        )
        Spacer(Modifier.height(6.dp))
        Text(
            "先抓取公开节点；抓完会自动按「够用标准」探测，够数即停",
            style = MaterialTheme.typography.bodyMedium,
            color = OnSurfaceDim,
        )
        Spacer(Modifier.height(24.dp))
        Box(
            Modifier
                .clip(RoundedCornerShape(999.dp))
                .background(Seed)
                .clickable(onClick = onDiscover)
                .padding(horizontal = 24.dp, vertical = 12.dp),
        ) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                IconRes(id = R.drawable.ic_discover, tint = Color.White, size = 16.dp)
                Spacer(Modifier.width(6.dp))
                Text("抓取节点", color = Color.White, fontWeight = FontWeight.SemiBold)
            }
        }
    }
}

// ========================================================================
// 小工具
// ========================================================================
@Composable
private fun IconRes(
    @DrawableRes id: Int,
    tint: Color,
    size: androidx.compose.ui.unit.Dp = 24.dp,
) {
    Icon(
        painter = painterResource(id = id),
        contentDescription = null, tint = tint,
        modifier = Modifier.size(size),
    )
}


// ========================================================================
// terminal 呼出菜单：分组 + 等宽 > cmd + 线条
// ========================================================================
private class TAction(val cmd: String, val desc: String, val run: () -> Unit)
private class TerminalGroup(val title: String, val actions: List<TAction>)

/**
 * 节点页的「⋯」菜单。
 *
 * 以前是「动作名在左、说明在右」的一行式，整块只有 250dp 宽：说明用 10sp 挤在右半边，
 * 中文一长就折成两三行，跟左边的动作名错位，扫读时对不上谁是谁；十六个动作塞在一张
 * 下拉里，还要在弹层里滚动。现在换成底部弹层：宽度跟着屏幕走，动作名一行、说明一行
 * 都从左边对齐，分组各有标题，高度超出就整页滚动，拇指也够得着。
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun TerminalMenu(
    expanded: Boolean,
    onDismiss: () -> Unit,
    groups: List<TerminalGroup>,
) {
    if (!expanded) return
    ModalBottomSheet(
        onDismissRequest = onDismiss,
        containerColor = Surface2,
    ) {
        Column(
            Modifier
                .fillMaxWidth()
                .verticalScroll(rememberScrollState())
                .padding(bottom = 20.dp)
        ) {
            groups.forEachIndexed { gi, g ->
                if (gi > 0) TDivider()
                Text(
                    g.title,
                    fontSize = 12.sp,
                    fontWeight = FontWeight.SemiBold,
                    color = OnSurfaceDim,
                    letterSpacing = 0.4.sp,
                    modifier = Modifier.padding(start = 20.dp, end = 20.dp, top = 12.dp, bottom = 4.dp),
                )
                g.actions.forEach { a ->
                    Column(
                        Modifier
                            .fillMaxWidth()
                            .clickable(onClick = a.run)
                            .padding(horizontal = 20.dp, vertical = 10.dp)
                    ) {
                        Text(
                            a.cmd,
                            fontSize = 15.sp,
                            fontWeight = FontWeight.Medium,
                            color = OnSurface,
                            lineHeight = 21.sp,
                        )
                        if (a.desc.isNotBlank()) {
                            Spacer(Modifier.height(2.dp))
                            Text(
                                a.desc,
                                fontSize = 12.sp,
                                color = OnSurfaceDim,
                                lineHeight = 17.sp,
                                maxLines = 2,
                                overflow = TextOverflow.Ellipsis,
                            )
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun TDivider() {
    Box(
        Modifier
            .fillMaxWidth()
            .padding(horizontal = 12.dp)
            .height(0.5.dp)
            .background(Outline.copy(alpha = 0.3f))
    )
}

/**
 * 长按操作单里的一条：动作名在上、说明在下，都从左边起。
 *
 * 与「⋯」菜单同一套版式。以前说明贴在名字右边、只给一行，中文长一点就被省略号
 * 砍掉，而「出口固定为这一座，不再自动切换」恰恰是最需要读全的一句。
 * 危险动作用 Bad 色单独传色，不靠位置让用户猜。
 */
@Composable
private fun SheetAction(
    label: String,
    hint: String? = null,
    color: Color = OnSurface,
    onClick: () -> Unit,
) {
    Column(
        Modifier
            .fillMaxWidth()
            .clickable(onClick = onClick)
            .padding(horizontal = 20.dp, vertical = 12.dp)
    ) {
        Text(label, color = color, fontSize = 15.sp, lineHeight = 21.sp)
        if (!hint.isNullOrBlank()) {
            Spacer(Modifier.height(2.dp))
            Text(
                hint,
                color = OnSurfaceDim,
                fontSize = 12.sp,
                lineHeight = 17.sp,
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
            )
        }
    }
}

/**
 * 速度比例条长度：以 2 MB/s 为满格，取对数。
 *
 * 线性刻度下 200 KB/s 只有满格的十分之一，看不见；对数刻度让 100 KB/s 与 2 MB/s
 * 落在一眼能分辨的两段，且任何实测值都给至少一小段，避免「测到了却像没测」。
 */
private fun speedRatio(kbps: Long): Float {
    if (kbps <= 0) return 0f
    val full = kotlin.math.ln(2048.0)
    val r = (kotlin.math.ln(kbps.coerceAtMost(8192).toDouble()) / full).toFloat()
    return r.coerceIn(0.14f, 1f)
}
