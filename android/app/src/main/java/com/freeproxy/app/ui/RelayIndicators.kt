package com.freeproxy.app.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp

/**
 * 单选/开关指示器：用矢量圆环替代 ASCII 伪图标（docs/03 字形政策）。
 * 语义与叫法见 docs/03 第 5 节「字形政策」，跨端组件映射见 docs/04 第 3.3 节。
 */
@Composable
fun RelayRadio(
    selected: Boolean,
    activeColor: Color,
    inactiveColor: Color,
    modifier: Modifier = Modifier,
) {
    Box(
        modifier
            .size(20.dp)
            .clip(CircleShape)
            .border(2.dp, if (selected) activeColor else inactiveColor, CircleShape),
        contentAlignment = Alignment.Center,
    ) {
        if (selected) {
            Box(Modifier.size(10.dp).clip(CircleShape).background(activeColor))
        }
    }
}
