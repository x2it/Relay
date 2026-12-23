package com.freeproxy.app.ui.components

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Alignment
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp

/**
 * 长列表的常显滚动指示条。
 *
 * Android 的 LazyColumn 默认不画滚动条，几千条节点时用户看不出「还有多少、能不能滚」。
 * 这里按可见区间与总条数估算拇指长度与位置，始终显示，滚动时加深。
 * 与桌面 12px、Web 10px 的规格对齐（拇指 ≥36dp，保证可点可看）。
 */
@Composable
fun RelayScrollHint(
    state: LazyListState,
    modifier: Modifier = Modifier,
    color: Color = Color.White.copy(alpha = 0.28f),
    activeColor: Color = Color.White.copy(alpha = 0.55f),
) {
    val info = state.layoutInfo
    val total = info.totalItemsCount
    val visible = info.visibleItemsInfo
    if (total <= 0 || visible.isEmpty() || visible.size >= total) return

    val first = visible.first().index
    val fraction = (visible.size.toFloat() / total.toFloat()).coerceIn(0.02f, 1f)
    val progress = first.toFloat() / (total - visible.size).coerceAtLeast(1)

    BoxWithConstraints(modifier.fillMaxHeight().width(6.dp)) {
        val thumbHeight = (maxHeight * fraction).coerceAtLeast(36.dp)
        val maxOffset = (maxHeight - thumbHeight).coerceAtLeast(0.dp)
        val y = maxOffset * progress.coerceIn(0f, 1f)
        Box(
            Modifier
                .offset(y = y)
                .align(Alignment.TopEnd)
                .width(4.dp)
                .height(thumbHeight)
                .background(
                    if (state.isScrollInProgress) activeColor else color,
                    RoundedCornerShape(2.dp),
                )
                .align(Alignment.TopEnd)
        )
    }
}
