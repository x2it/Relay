# -*- coding: utf-8 -*-
"""按钮语义与状态：由 tools/gen_tokens.py 生成，请勿手改。

源：assets/design/ui-states.json。桌面 ui/style.py、Web 控制台、
Android UiState 读同一份定义，三端对「什么按钮、能不能点」的判断一致。
"""

STATES = ["normal", "hover", "press", "disabled"]
PRESS_MIX = 0.12

KINDS = {
    "primary": {
        "label": "主线",
        "note": "一屏只有一个，点了就开始做那件事",
        "fill": "primary",
        "hover": "primary_hover",
        "fg": "on_primary"
    },
    "soft": {
        "label": "次级",
        "note": "可执行但不抢主线，如抓取、测试",
        "fill": "primary_soft",
        "hover": "primary_soft_hover",
        "fg": "primary"
    },
    "ghost": {
        "label": "工具",
        "note": "诊断、控制台、导入导出这类辅助入口",
        "fill": "surface",
        "hover": "surface_2",
        "fg": "text"
    },
    "danger": {
        "label": "破坏",
        "note": "会删东西或断开连接，红只留给这一类",
        "fill": "danger",
        "hover": "danger_hover",
        "fg": "on_primary"
    },
    "recover": {
        "label": "还原",
        "note": "把状态带回安全默认，不是破坏，用琥珀色",
        "fill": "warn",
        "hover": "warn",
        "fg": "on_primary"
    }
}

DISABLED = {"border": "border_strong", "fg": "text_faint", "note": "点不动：透明底 + 1px 描边 + 弱化文字，悬停给出原因"}
