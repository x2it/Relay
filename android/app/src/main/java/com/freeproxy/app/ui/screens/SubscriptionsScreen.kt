package com.freeproxy.app.ui.screens

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarDuration
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.rotate
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.freeproxy.app.R
import com.freeproxy.app.data.model.SubscriptionEntity
import com.freeproxy.app.ui.RelayRadio
import com.freeproxy.app.ui.SubscriptionViewModel
import com.freeproxy.app.ui.components.RelaySnackbarHost
import com.freeproxy.app.ui.theme.Bad
import com.freeproxy.app.ui.theme.Good
import com.freeproxy.app.ui.theme.OnSurface
import com.freeproxy.app.ui.theme.OnSurfaceDim
import com.freeproxy.app.ui.theme.OnSurfaceMute
import com.freeproxy.app.ui.theme.Outline
import com.freeproxy.app.ui.theme.Seed
import com.freeproxy.app.ui.theme.Surface2

/**
 * 配置 · 订阅源。
 *
 * 「订阅导入」是动作（首页/节点页的按钮），这里是配置域：已经登记过的地址，
 * 再次刷新、临时停用、移除。桌面端同名页面字段与动作完全一致，日志与错误文案同一句话术。
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SubscriptionsScreen(
    vm: SubscriptionViewModel,
    onBack: () -> Unit,
) {
    val subs by vm.subs.collectAsStateWithLifecycle()
    val refreshing by vm.refreshing.collectAsStateWithLifecycle()
    val progress by vm.progress.collectAsStateWithLifecycle()
    val toast by vm.toast.collectAsStateWithLifecycle()
    val snack = remember { SnackbarHostState() }

    var removing by remember { mutableStateOf<SubscriptionEntity?>(null) }
    var editing by remember { mutableStateOf<SubscriptionEntity?>(null) }

    LaunchedEffect(toast) {
        val m = toast ?: return@LaunchedEffect
        snack.showSnackbar(m, duration = SnackbarDuration.Short)
        vm.consumeToast()
    }

    // 正常 + 失败 + 未刷新 恒等于总数：只报前两项时，三个数之和会比总数少，
    // 用户在页面上核对能直接看出来。
    val enabled = subs.count { it.enabled }
    val ok = subs.count { it.lastStatus == "OK" }
    val err = subs.count { it.lastStatus == "ERR" }
    val untested = subs.size - ok - err

    Scaffold(
        containerColor = Color.Transparent,
        snackbarHost = { RelaySnackbarHost(hostState = snack) },
        topBar = {
            TopAppBar(
                title = {
                    Text(
                        "订阅源",
                        style = MaterialTheme.typography.titleLarge,
                        color = OnSurface,
                        fontFamily = FontFamily.Monospace,
                    )
                },
                navigationIcon = {
                    Icon(
                        painter = painterResource(id = R.drawable.ic_chevron_right),
                        contentDescription = null,
                        tint = OnSurfaceDim,
                        modifier = Modifier
                            .rotate(180f)
                            .clip(RoundedCornerShape(8.dp))
                            .clickable(onClick = onBack)
                            .padding(10.dp),
                    )
                },
                actions = {
                    BulkAction(
                        label = if (refreshing) "刷新中…" else "刷新全部",
                        color = if (refreshing) OnSurfaceMute else Seed,
                        enabled = !refreshing && enabled > 0,
                        onClick = { vm.refreshAll() },
                    )
                },
                colors = TopAppBarDefaults.topAppBarColors(containerColor = Color.Transparent),
            )
        },
    ) { inner ->
        Column(Modifier.fillMaxSize().padding(inner)) {
            Text(
                "订阅 ${subs.size} · 启用 $enabled · 正常 $ok · 失败 $err · 未刷新 $untested",
                fontFamily = FontFamily.Monospace,
                fontSize = 11.sp,
                color = OnSurfaceDim,
                modifier = Modifier.padding(horizontal = 20.dp, vertical = 10.dp),
            )
            if (progress.isNotBlank()) {
                Text(
                    "$progress",
                    fontFamily = FontFamily.Monospace,
                    fontSize = 11.sp,
                    color = Seed,
                    modifier = Modifier.padding(horizontal = 20.dp, vertical = 6.dp),
                )
            }
            Spacer(Modifier.height(4.dp))
            if (subs.isEmpty()) {
                Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                    Column(horizontalAlignment = Alignment.CenterHorizontally) {
                        Text(
                            "还没有登记订阅",
                            color = OnSurfaceDim,
                            fontFamily = FontFamily.Monospace,
                            fontSize = 13.sp,
                        )
                        Spacer(Modifier.height(6.dp))
                        Text(
                            "去节点页点「订阅导入」，地址会自动登记到这里",
                            color = OnSurfaceMute,
                            fontFamily = FontFamily.Monospace,
                            fontSize = 11.sp,
                        )
                    }
                }
            } else {
                LazyColumn(
                    Modifier.fillMaxSize(),
                    contentPadding = PaddingValues(
                        start = 16.dp, end = 16.dp, top = 2.dp, bottom = 32.dp
                    ),
                ) {
                    items(subs, key = { it.id }) { sub ->
                        SubscriptionRow(
                            sub = sub,
                            busy = refreshing,
                            onToggle = { on -> vm.toggle(sub, on) },
                            onRefresh = { vm.refreshOne(sub) },
                            onEdit = { editing = sub },
                            onRemove = { removing = sub },
                        )
                    }
                }
            }
        }
    }

    editing?.let { sub ->
        EditSubscriptionDialog(
            sub = sub,
            onDismiss = { editing = null },
            onSave = { name, url ->
                vm.edit(sub, name, url)
                editing = null
            },
        )
    }

    removing?.let { sub ->
        AlertDialog(
            containerColor = Surface2,
            shape = RoundedCornerShape(14.dp),
            onDismissRequest = { removing = null },
            title = {
                Text(
                    "移除订阅",
                    color = OnSurface,
                    fontFamily = FontFamily.Monospace,
                )
            },
            text = {
                Text(
                    "只移除登记记录，已经从它导入的节点仍留在节点池里。\n" +
                        "${sub.name}\n${SubscriptionEntity.maskUrl(sub.url)}",
                    color = OnSurfaceDim,
                    fontSize = 12.sp,
                    fontFamily = FontFamily.Monospace,
                    lineHeight = 17.sp,
                )
            },
            confirmButton = {
                TextButton(onClick = {
                    vm.remove(sub)
                    removing = null
                }) {
                    Text(
                        "移除",
                        color = Bad,
                        fontFamily = FontFamily.Monospace,
                        fontWeight = FontWeight.Bold,
                    )
                }
            },
            dismissButton = {
                TextButton(onClick = { removing = null }) {
                    Text("取消", color = OnSurfaceDim, fontFamily = FontFamily.Monospace)
                }
            },
        )
    }
}

/**
 * 改一条已登记订阅：名称 + 地址。
 * 换地址不会丢停用状态与命名，那正是「删了重加」最烦的地方。
 */
@Composable
private fun EditSubscriptionDialog(
    sub: SubscriptionEntity,
    onDismiss: () -> Unit,
    onSave: (String, String) -> Unit,
) {
    var name by remember { mutableStateOf(sub.name) }
    var url by remember { mutableStateOf(sub.url) }
    AlertDialog(
        containerColor = Surface2,
        shape = RoundedCornerShape(14.dp),
        onDismissRequest = onDismiss,
        title = { Text("编辑订阅", color = OnSurface, fontFamily = FontFamily.Monospace) },
        text = {
            Column(
                Modifier
                    .fillMaxWidth()
                    .heightIn(max = 320.dp)
                    .verticalScroll(rememberScrollState())
            ) {
                OutlinedTextField(
                    value = name,
                    onValueChange = { name = it },
                    modifier = Modifier.fillMaxWidth(),
                    label = { Text("名称", color = OnSurfaceDim, fontSize = 12.sp) },
                    textStyle = MaterialTheme.typography.bodyMedium.copy(
                        fontFamily = FontFamily.Monospace, fontSize = 12.sp,
                    ),
                    colors = OutlinedTextFieldDefaults.colors(
                        focusedBorderColor = Seed, unfocusedBorderColor = Outline,
                        focusedTextColor = OnSurface, unfocusedTextColor = OnSurface,
                    ),
                )
                Spacer(Modifier.height(10.dp))
                OutlinedTextField(
                    value = url,
                    onValueChange = { url = it },
                    modifier = Modifier.fillMaxWidth(),
                    label = { Text("订阅地址", color = OnSurfaceDim, fontSize = 12.sp) },
                    textStyle = MaterialTheme.typography.bodyMedium.copy(
                        fontFamily = FontFamily.Monospace, fontSize = 12.sp,
                    ),
                    colors = OutlinedTextFieldDefaults.colors(
                        focusedBorderColor = Seed, unfocusedBorderColor = Outline,
                        focusedTextColor = OnSurface, unfocusedTextColor = OnSurface,
                    ),
                )
                Spacer(Modifier.height(8.dp))
                Text(
                    "改地址会重新解析：节点按新来源记账，点「刷新」才会拉到新内容。",
                    color = OnSurfaceMute,
                    fontSize = 11.sp,
                    fontFamily = FontFamily.Monospace,
                    lineHeight = 15.sp,
                )
            }
        },
        confirmButton = {
            TextButton(onClick = { onSave(name, url) }) {
                Text("保存", color = Seed, fontFamily = FontFamily.Monospace, fontWeight = FontWeight.Bold)
            }
        },
        dismissButton = {
            TextButton(onClick = onDismiss) {
                Text("取消", color = OnSurfaceDim, fontFamily = FontFamily.Monospace)
            }
        },
    )
}

@Composable
private fun BulkAction(
    label: String,
    color: Color,
    enabled: Boolean,
    onClick: () -> Unit,
) {
    Text(
        label,
        fontFamily = FontFamily.Monospace,
        fontSize = 13.sp,
        fontWeight = FontWeight.Bold,
        color = color,
        modifier = Modifier
            .clip(RoundedCornerShape(8.dp))
            .clickable(enabled = enabled, onClick = onClick)
            .padding(horizontal = 12.dp, vertical = 6.dp),
    )
}

@Composable
private fun SubscriptionRow(
    sub: SubscriptionEntity,
    busy: Boolean,
    onToggle: (Boolean) -> Unit,
    onRefresh: () -> Unit,
    onEdit: () -> Unit,
    onRemove: () -> Unit,
) {
    val statusText: String
    val statusColor: Color
    when (sub.lastStatus) {
        "OK" -> {
            statusText = "正常 · ${sub.nodeCount} 个节点"
            statusColor = Good
        }
        "ERR" -> {
            statusText = "失败 · ${sub.lastError.ifBlank { "原因未知" }}"
            statusColor = Bad
        }
        else -> {
            statusText = "未刷新"
            statusColor = OnSurfaceMute
        }
    }
    // 服务端没报用量时是空串，这一行整行不渲染，不占位也不写 0 / 0
    // 用量与到期拆两行：合成一句在窄屏必被省略号砍断，而砍掉的正是日期
    val usageText = SubscriptionEntity.usagePart(sub.usedBytes, sub.totalBytes)
    val expiryText = SubscriptionEntity.expiryPart(sub.expireAt)
    val whenText = if (sub.lastRefreshAt > 0) {
        java.text.SimpleDateFormat("MM-dd HH:mm", java.util.Locale.getDefault())
            .format(java.util.Date(sub.lastRefreshAt))
    } else {
        "—"
    }

    Column(Modifier.fillMaxWidth()) {
        Row(
            Modifier.fillMaxWidth().padding(horizontal = 4.dp, vertical = 11.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Box(
                Modifier
                    .clip(RoundedCornerShape(6.dp))
                    .clickable(enabled = !busy) { onToggle(!sub.enabled) }
                    .padding(horizontal = 2.dp, vertical = 4.dp),
            ) {
                RelayRadio(
                    selected = sub.enabled,
                    activeColor = Seed,
                    inactiveColor = OnSurfaceMute,
                )
            }
            Spacer(Modifier.width(12.dp))
            Column(Modifier.weight(1f)) {
                Text(
                    sub.name,
                    color = if (sub.enabled) OnSurface else OnSurfaceDim,
                    fontSize = 14.sp,
                    fontWeight = FontWeight.Bold,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
                Text(
                    SubscriptionEntity.maskUrl(sub.url),
                    color = OnSurfaceMute,
                    fontSize = 10.sp,
                    fontFamily = FontFamily.Monospace,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
                if (usageText.isNotBlank()) {
                    Text(
                        usageText,
                        color = OnSurfaceDim,
                        fontSize = 10.sp,
                        fontFamily = FontFamily.Monospace,
                        modifier = Modifier.padding(top = 3.dp),
                    )
                }
                if (expiryText.isNotBlank()) {
                    Text(
                        expiryText,
                        color = if (sub.expireAt * 1000L < System.currentTimeMillis()) Bad else OnSurfaceDim,
                        fontSize = 10.sp,
                        fontFamily = FontFamily.Monospace,
                        modifier = Modifier.padding(top = 2.dp),
                    )
                }
                if (sub.resetText.isNotBlank()) {
                    // 重置与到期是两件事：到期决定还能不能用，重置决定这一周期用量何时清零
                    Text(
                        "流量 ${sub.resetText} 重置",
                        color = OnSurfaceDim,
                        fontSize = 10.sp,
                        fontFamily = FontFamily.Monospace,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.padding(top = 2.dp),
                    )
                }
                Row(
                    Modifier.padding(top = 3.dp),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Text(
                        statusText,
                        color = statusColor,
                        fontSize = 11.sp,
                        fontFamily = FontFamily.Monospace,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.weight(1f, fill = false),
                    )
                    Text(
                        (if (sub.format.isBlank()) "—" else sub.format) + " · $whenText",
                        color = OnSurfaceDim,
                        fontSize = 10.sp,
                        fontFamily = FontFamily.Monospace,
                    )
                }
            }
            Spacer(Modifier.width(4.dp))
            // 三个动作收进行尾「更多」：常驻三个文字按钮会吃掉约 150dp，
            // 把信息列压到只剩一半，地址与用量全被省略号砍断。
            Box {
                var menuOpen by remember { mutableStateOf(false) }
                Text(
                    "⋯",
                    color = if (busy) OnSurfaceMute else OnSurfaceDim,
                    fontSize = 18.sp,
                    fontFamily = FontFamily.Monospace,
                    modifier = Modifier
                        .clip(RoundedCornerShape(8.dp))
                        .clickable(enabled = !busy) { menuOpen = true }
                        .padding(horizontal = 12.dp, vertical = 4.dp),
                )
                DropdownMenu(expanded = menuOpen, onDismissRequest = { menuOpen = false }) {
                    DropdownMenuItem(
                        text = { Text("刷新", color = Seed, fontSize = 13.sp,
                            fontFamily = FontFamily.Monospace) },
                        onClick = { menuOpen = false; onRefresh() },
                    )
                    DropdownMenuItem(
                        text = { Text("编辑", color = OnSurface, fontSize = 13.sp,
                            fontFamily = FontFamily.Monospace) },
                        onClick = { menuOpen = false; onEdit() },
                    )
                    DropdownMenuItem(
                        text = { Text("移除", color = Bad, fontSize = 13.sp,
                            fontFamily = FontFamily.Monospace) },
                        onClick = { menuOpen = false; onRemove() },
                    )
                }
            }
        }
        Box(
            Modifier
                .fillMaxWidth()
                .height(0.5.dp)
                .background(Outline.copy(alpha = 0.25f))
        )
    }
}
