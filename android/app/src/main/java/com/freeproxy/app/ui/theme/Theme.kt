package com.freeproxy.app.ui.theme

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.sp

// —— 颜色全部来自生成的设计令牌（Tokens.kt），源：assets/design/tokens.json ——
// 桌面端 ui/tokens.py、Web 端 console/web/tokens.css 出自同一份定义，
// 三端改色只改源，不会出现「一端改了另一端没改」的割裂。
val Seed       = RelayPrimaryDark
val SeedPress  = RelayPrimaryPressDark
val SeedDim    = RelayPrimarySoftDark
val SeedText   = RelayPrimaryDark
val Surface    = RelayBgDark
val Surface2   = RelaySurfaceDark
val Surface3   = RelaySurface2Dark
val OnSurface  = RelayTextDark
val OnSurfaceDim  = RelayTextMutedDark
val OnSurfaceMute = RelayTextFaintDark
val Outline    = RelayBorderDark
val Divider    = RelayDividerDark

// 语义色：同样低饱和、克制
val Good = RelaySuccessDark
val Warn = RelayWarnDark
val Bad  = RelayDangerDark

private val LightScheme = lightColorScheme(
    primary = RelayPrimaryLight,
    onPrimary = RelayOnPrimaryLight,
    primaryContainer = RelayPrimarySoftLight,
    onPrimaryContainer = RelayPrimaryHoverLight,
    secondary = RelayTextMutedLight,
    onSecondary = Color.White,
    background = RelayBgLight,
    onBackground = RelayTextLight,
    surface = RelaySurfaceLight,
    onSurface = RelayTextLight,
    surfaceVariant = RelaySurface2Light,
    onSurfaceVariant = RelayTextMutedLight,
    outline = RelayBorderLight,
    outlineVariant = RelayDividerLight,
    error = RelayDangerLight,
    onError = Color.White,
)

private val DarkScheme = darkColorScheme(
    primary = RelayPrimaryDark,
    onPrimary = RelayOnPrimaryDark,
    primaryContainer = RelayPrimarySoftDark,
    background = RelayBgDark,
    onBackground = RelayTextDark,
    surface = RelaySurfaceDark,
    onSurface = RelayTextDark,
    surfaceVariant = RelaySurface2Dark,
    onSurfaceVariant = RelayTextMutedDark,
    outline = RelayBorderDark,
    error = RelayDangerDark,
)

val AppTypography = Typography(
    titleLarge   = TextStyle(fontSize = 20.sp, fontWeight = FontWeight.SemiBold, letterSpacing = (-0.2).sp),
    titleMedium  = TextStyle(fontSize = 16.sp, fontWeight = FontWeight.SemiBold, letterSpacing = (-0.1).sp),
    titleSmall   = TextStyle(fontSize = 14.sp, fontWeight = FontWeight.SemiBold),
    bodyLarge    = TextStyle(fontSize = 15.sp, fontWeight = FontWeight.Normal, lineHeight = 22.sp),
    bodyMedium   = TextStyle(fontSize = 13.sp, fontWeight = FontWeight.Normal, lineHeight = 18.sp),
    labelLarge   = TextStyle(fontSize = 14.sp, fontWeight = FontWeight.Medium),
    labelMedium  = TextStyle(fontSize = 12.sp, fontWeight = FontWeight.Medium),
    labelSmall   = TextStyle(fontSize = 11.sp, fontWeight = FontWeight.Medium),
)

@Composable
fun FreeProxyTheme(
    dark: Boolean = true,
    content: @Composable () -> Unit,
) {
    MaterialTheme(
        colorScheme = if (dark) DarkScheme else LightScheme,
        typography = AppTypography,
        content = content,
    )
}
