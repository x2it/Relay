package com.freeproxy.app.ui.components

import androidx.compose.foundation.border
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Snackbar
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.freeproxy.app.ui.theme.OnSurface
import com.freeproxy.app.ui.theme.OnSurfaceDim
import com.freeproxy.app.ui.theme.Outline
import com.freeproxy.app.ui.theme.Seed
import com.freeproxy.app.ui.theme.Surface3

/**
 * 全局提示条（Snackbar）。
 *
 * 曾经到处直接 `Snackbar(containerColor = OnSurface)`：OnSurface 是**文字色**，
 * 拿它当底色就成了浅灰底 + 白字，暗色主题上像一张贴错的白条（Android 端锁定
 * 出口的提示就是这么糊掉的）。底色只该取「抬升层」Surface3，文字取 OnSurface，
 * 再补一条 1dp 描边分界；四处页面共用这一个组件，不再各写各的。
 */
@Composable
fun RelaySnackbarHost(hostState: SnackbarHostState, modifier: Modifier = Modifier) {
    SnackbarHost(hostState = hostState, modifier = modifier) { data ->
        Snackbar(
            snackbarData = data,
            containerColor = Surface3,
            contentColor = OnSurface,
            actionColor = Seed,
            actionContentColor = Seed,
            dismissActionContentColor = OnSurfaceDim,
            shape = RoundedCornerShape(12.dp),
            modifier = Modifier
                .padding(horizontal = 12.dp, vertical = 8.dp)
                .border(1.dp, Outline.copy(alpha = 0.9f), RoundedCornerShape(12.dp)),
        )
    }
}
