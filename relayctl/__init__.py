# -*- coding: utf-8 -*-
"""relayctl：给人和 Agent 共用的命令行入口。

    python -m relayctl status
    python -m relayctl nodes --limit 10
    python -m relayctl fetch https://example.com --format text
    python -m relayctl sub --target clash --top 5
    python -m relayctl mcp                # MCP stdio 服务，供 Claude/Cursor 等接入
    python -m relayctl serve --port 8888  # 无界面常驻（服务器部署）
    python -m relayctl bundle             # 导出带签名的节点包
"""
from __future__ import annotations
