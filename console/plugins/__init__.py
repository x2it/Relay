# -*- coding: utf-8 -*-
"""内置插件清单。

每个插件都是独立的 dict（id/name/inject/apply），装载进 core.kernel 后
注册自己的 HTTP 路由；卸载时 effect 会把路由一并移除。
"""
from console.plugins import (insight, probe, importer, subscription, qr, web, agent,
                             capabilities, engine, feeds, settings, egress, quickscan,
                             sources)

BUILTIN_PLUGINS = [
    insight.PLUGIN,
    probe.PLUGIN,
    importer.PLUGIN,
    subscription.PLUGIN,
    qr.PLUGIN,
    web.PLUGIN,
    agent.PLUGIN,
    capabilities.PLUGIN,
    engine.PLUGIN,
    feeds.PLUGIN,
    settings.PLUGIN,
    egress.PLUGIN,
    quickscan.PLUGIN,
    sources.PLUGIN,
]

__all__ = ["BUILTIN_PLUGINS"]
