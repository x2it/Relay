# -*- coding: utf-8 -*-
"""桌面端设计令牌：由 tools/gen_tokens.py 生成，请勿手改。

源：assets/design/tokens.json。与 Web 端 console/web/tokens.css、
Android colors.xml 出自同一份定义，四端因此不会漂移。
"""

DARK_COLOR_BG = "#0C0E12"
DARK_COLOR_SURFACE = "#13161B"
DARK_COLOR_SURFACE_2 = "#1A1E24"
DARK_COLOR_SURFACE_3 = "#222730"
DARK_COLOR_BORDER = "#262C35"
DARK_COLOR_BORDER_STRONG = "#3A424E"
DARK_COLOR_DIVIDER = "#1A1E24"
DARK_COLOR_TEXT = "#EDEFF2"
DARK_COLOR_TEXT_MUTED = "#A0A8B3"
DARK_COLOR_TEXT_FAINT = "#6E7783"
DARK_COLOR_PRIMARY = "#7C8BFF"
DARK_COLOR_PRIMARY_HOVER = "#8C99FF"
DARK_COLOR_PRIMARY_PRESS = "#6472E8"
DARK_COLOR_PRIMARY_SOFT = "#1E2340"
DARK_COLOR_PRIMARY_SOFT_HOVER = "#262C50"
DARK_COLOR_ON_PRIMARY = "#0B0D10"
DARK_COLOR_SUCCESS = "#3DBE8B"
DARK_COLOR_SUCCESS_SOFT = "#14291F"
DARK_COLOR_WARN = "#E0A03E"
DARK_COLOR_WARN_SOFT = "#2E2415"
DARK_COLOR_DANGER = "#E15B60"
DARK_COLOR_DANGER_HOVER = "#C94A4F"
DARK_COLOR_DANGER_SOFT = "#2E1719"
DARK_COLOR_INFO = "#58A6D6"
DARK_COLOR_INFO_SOFT = "#14252E"
DARK_COLOR_SHADOW = "#000000"
DARK_COLOR_OVERLAY = "#05070A"

LIGHT_COLOR_BG = "#F5F6F8"
LIGHT_COLOR_SURFACE = "#FFFFFF"
LIGHT_COLOR_SURFACE_2 = "#F0F2F5"
LIGHT_COLOR_SURFACE_3 = "#E6E9EE"
LIGHT_COLOR_BORDER = "#E2E5EA"
LIGHT_COLOR_BORDER_STRONG = "#C4CBD5"
LIGHT_COLOR_DIVIDER = "#EEF0F3"
LIGHT_COLOR_TEXT = "#14171C"
LIGHT_COLOR_TEXT_MUTED = "#565E6B"
LIGHT_COLOR_TEXT_FAINT = "#8E96A3"
LIGHT_COLOR_PRIMARY = "#3B5BDB"
LIGHT_COLOR_PRIMARY_HOVER = "#2F4BC7"
LIGHT_COLOR_PRIMARY_PRESS = "#2942B2"
LIGHT_COLOR_PRIMARY_SOFT = "#E6EBFB"
LIGHT_COLOR_PRIMARY_SOFT_HOVER = "#D8E0F7"
LIGHT_COLOR_ON_PRIMARY = "#FFFFFF"
LIGHT_COLOR_SUCCESS = "#14926B"
LIGHT_COLOR_SUCCESS_SOFT = "#DCF2E9"
LIGHT_COLOR_WARN = "#A9600C"
LIGHT_COLOR_WARN_SOFT = "#FAEEDC"
LIGHT_COLOR_DANGER = "#C4373C"
LIGHT_COLOR_DANGER_HOVER = "#AD2F34"
LIGHT_COLOR_DANGER_SOFT = "#FAE3E4"
LIGHT_COLOR_INFO = "#2C6FD1"
LIGHT_COLOR_INFO_SOFT = "#E1ECFB"
LIGHT_COLOR_SHADOW = "#101319"
LIGHT_COLOR_OVERLAY = "#101319"

RADIUS = {"xs": "6px", "sm": "8px", "md": "12px", "lg": "16px", "xl": "20px", "pill": "999px"}
SPACE = {"3xs": "2px", "2xs": "4px", "xs": "6px", "sm": "8px", "md": "12px", "lg": "16px", "xl": "24px", "2xl": "32px", "3xl": "48px"}
SIZE = {"control": "34px", "control_compact": "28px", "control_touch": "44px", "row": "32px", "icon": "20px", "icon_sm": "16px"}
TYPE = {"display": {"size": "28px", "weight": 700, "tracking": "-0.6px", "line": "34px"}, "title_l": {"size": "22px", "weight": 600, "tracking": "-0.3px", "line": "28px"}, "title_m": {"size": "17px", "weight": 600, "tracking": "-0.15px", "line": "24px"}, "title_s": {"size": "15px", "weight": 600, "tracking": "-0.1px", "line": "20px"}, "body": {"size": "15px", "weight": 400, "tracking": "0px", "line": "22px"}, "body_s": {"size": "13px", "weight": 400, "tracking": "0px", "line": "19px"}, "label": {"size": "13px", "weight": 500, "tracking": "0px", "line": "18px"}, "caption": {"size": "11px", "weight": 500, "tracking": "0.2px", "line": "16px"}}
MOTION = {"fast": "120ms", "base": "160ms", "slow": "200ms", "ease": "cubic-bezier(0.22, 0.61, 0.36, 1)"}

THEME_TOKENS = {
    "dark": {
        "COLOR_BG": "#0C0E12",
        "COLOR_SURFACE": "#13161B",
        "COLOR_SURFACE_2": "#1A1E24",
        "COLOR_SURFACE_3": "#222730",
        "COLOR_BORDER": "#262C35",
        "COLOR_BORDER_STRONG": "#3A424E",
        "COLOR_DIVIDER": "#1A1E24",
        "COLOR_TEXT": "#EDEFF2",
        "COLOR_TEXT_MUTED": "#A0A8B3",
        "COLOR_TEXT_FAINT": "#6E7783",
        "COLOR_PRIMARY": "#7C8BFF",
        "COLOR_PRIMARY_HOVER": "#8C99FF",
        "COLOR_PRIMARY_PRESS": "#6472E8",
        "COLOR_PRIMARY_SOFT": "#1E2340",
        "COLOR_PRIMARY_SOFT_HOVER": "#262C50",
        "COLOR_ON_PRIMARY": "#0B0D10",
        "COLOR_SUCCESS": "#3DBE8B",
        "COLOR_SUCCESS_SOFT": "#14291F",
        "COLOR_WARN": "#E0A03E",
        "COLOR_WARN_SOFT": "#2E2415",
        "COLOR_DANGER": "#E15B60",
        "COLOR_DANGER_HOVER": "#C94A4F",
        "COLOR_DANGER_SOFT": "#2E1719",
        "COLOR_INFO": "#58A6D6",
        "COLOR_INFO_SOFT": "#14252E",
        "COLOR_SHADOW": "#000000",
        "COLOR_OVERLAY": "#05070A",
    },
    "light": {
        "COLOR_BG": "#F5F6F8",
        "COLOR_SURFACE": "#FFFFFF",
        "COLOR_SURFACE_2": "#F0F2F5",
        "COLOR_SURFACE_3": "#E6E9EE",
        "COLOR_BORDER": "#E2E5EA",
        "COLOR_BORDER_STRONG": "#C4CBD5",
        "COLOR_DIVIDER": "#EEF0F3",
        "COLOR_TEXT": "#14171C",
        "COLOR_TEXT_MUTED": "#565E6B",
        "COLOR_TEXT_FAINT": "#8E96A3",
        "COLOR_PRIMARY": "#3B5BDB",
        "COLOR_PRIMARY_HOVER": "#2F4BC7",
        "COLOR_PRIMARY_PRESS": "#2942B2",
        "COLOR_PRIMARY_SOFT": "#E6EBFB",
        "COLOR_PRIMARY_SOFT_HOVER": "#D8E0F7",
        "COLOR_ON_PRIMARY": "#FFFFFF",
        "COLOR_SUCCESS": "#14926B",
        "COLOR_SUCCESS_SOFT": "#DCF2E9",
        "COLOR_WARN": "#A9600C",
        "COLOR_WARN_SOFT": "#FAEEDC",
        "COLOR_DANGER": "#C4373C",
        "COLOR_DANGER_HOVER": "#AD2F34",
        "COLOR_DANGER_SOFT": "#FAE3E4",
        "COLOR_INFO": "#2C6FD1",
        "COLOR_INFO_SOFT": "#E1ECFB",
        "COLOR_SHADOW": "#101319",
        "COLOR_OVERLAY": "#101319",
    },
}
