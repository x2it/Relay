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

//，颜色全部来自生成的设计令牌（Tokens.kt），源：assets/design/tokens.json，
// 桌面端 ui/tokens.py、Web 端 console/web/tokens.css 出自同一份定义，
// 三端改色只改源，不会出现「一端改了另一端没改」的割裂。
val Seed       = RelayPrimaryDark
val SeedPress  = RelayPrimaryPressDark
val SeedDim    = RelayPrimarySoftDark
val SeedText   = RelayPrimaryDark
val Surface    = RelayBgDark
val Surface2   = RelaySurfaceDark
val Surface3   = RelaySurface2Dark
val Surface4   = RelaySurface3Dark
val OnSurface  = RelayTextDark
val OnSurfaceDim  = RelayTextMutedDark
val OnSurfaceMute = RelayTextFaintDark
val Outline    = RelayBorderStrongDark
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
    outline = RelayBorderStrongLight,
    outlineVariant = RelayBorderLight,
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
    outline = RelayBorderStrongDark,
    outlineVariant = RelayBorderDark,
    error = RelayDangerDark,
)

/** 令牌里存的是数字字重（700/600/500/400），Compose 侧映射成枚举常量。 */
private fun fw(weight: Int): FontWeight = when {
    weight >= 700 -> FontWeight.Bold
    weight >= 600 -> FontWeight.SemiBold
    weight >= 500 -> FontWeight.Medium
    else -> FontWeight.Normal
}

val AppTypography = Typography(
    // 全部来自 assets/design/tokens.json 的 type 段（tools/gen_tokens.py 生成），
    // 与 Web 的 --fs-*/--lh-*、桌面的 ui/tokens.TYPE 同源，不再三端各写一套。
    displayLarge  = TextStyle(fontSize = TypeDisplaySize, lineHeight = TypeDisplayLine,
        fontWeight = fw(TypeDisplayWeight), letterSpacing = TypeDisplayTracking),
    headlineMedium = TextStyle(fontSize = TypeTitleLSize, lineHeight = TypeTitleLLine,
        fontWeight = fw(TypeTitleLWeight), letterSpacing = TypeTitleLTracking),
    titleLarge    = TextStyle(fontSize = TypeTitleLSize, lineHeight = TypeTitleLLine,
        fontWeight = fw(TypeTitleLWeight), letterSpacing = TypeTitleLTracking),
    titleMedium   = TextStyle(fontSize = TypeTitleMSize, lineHeight = TypeTitleMLine,
        fontWeight = fw(TypeTitleMWeight), letterSpacing = TypeTitleMTracking),
    titleSmall    = TextStyle(fontSize = TypeTitleSSize, lineHeight = TypeTitleSLine,
        fontWeight = fw(TypeTitleSWeight), letterSpacing = TypeTitleSTracking),
    bodyLarge     = TextStyle(fontSize = TypeBodySize, lineHeight = TypeBodyLine,
        fontWeight = fw(TypeBodyWeight), letterSpacing = TypeBodyTracking),
    bodyMedium    = TextStyle(fontSize = TypeBodySSize, lineHeight = TypeBodySLine,
        fontWeight = fw(TypeBodySWeight), letterSpacing = TypeBodySTracking),
    labelLarge    = TextStyle(fontSize = TypeLabelSize, lineHeight = TypeLabelLine,
        fontWeight = fw(TypeLabelWeight), letterSpacing = TypeLabelTracking),
    labelMedium   = TextStyle(fontSize = TypeBodySSize, lineHeight = TypeBodySLine,
        fontWeight = fw(TypeBodySWeight)),
    labelSmall    = TextStyle(fontSize = TypeCaptionSize, lineHeight = TypeCaptionLine,
        fontWeight = fw(TypeCaptionWeight), letterSpacing = TypeCaptionTracking),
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
