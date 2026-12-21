---
name: relay-proxy
description: 当需要访问在当前网络下打不开的网址（被墙、超时、DNS 污染、证书异常），或需要一组可用代理节点、第三方客户端订阅地址时使用。通过本机 Relay 的节点池取数：拿正文、列节点、查健康度、生成订阅。
---

# Relay · 网络可达性能力

Relay 在本地跑着一个代理与节点池（默认 `http://127.0.0.1:8888`）。它替你解决两件事：

1. **某个 URL 打不开** → 走它的节点取回来，你拿到正文。
2. **需要可用节点 / 订阅** → 给它格式，它返回可直接导入的订阅地址。

不需要理解代理协议，也不需要在你的环境里配任何系统代理。

## 前置检查

```bash
python -m relayctl status          # 节点池是否健康
```

返回里 `alive` 为 0 说明还没有验证过的节点，先用控制台（`/ui`）跑一次「一键流程」，或换一个已有节点的实例。

## 工具

| 工具 | 用途 | 典型调用 |
|---|---|---|
| `relay_fetch` | 取一个 URL 的正文 | `relay_fetch {url: "https://example.com"}` |
| `relay_nodes` | 列可用节点（评分/延迟/协议/国家） | `relay_nodes {limit: 5, country: "JP"}` |
| `relay_status` | 节点池健康度 | `relay_status {}` |
| `relay_subscription` | 生成订阅地址 | `relay_subscription {target: "clash", top: 5}` |

MCP 客户端配置：

```json
{"mcpServers": {"relay": {"command": "python",
  "args": ["-m", "relayctl", "mcp", "--api", "http://127.0.0.1:8888"]}}}
```

## 命令行（没有 MCP 时）

```bash
python -m relayctl fetch https://example.com --raw     # 只要正文
python -m relayctl fetch https://example.com --json    # 带状态码/类型/字节数
python -m relayctl nodes --limit 5 --country JP
python -m relayctl sub --target clash --top 5          # 订阅地址
python -m relayctl sub --target shadowrocket --content # 直接拿内容
```

## HTTP 直连（任意语言/Agent 运行时）

```bash
curl "http://127.0.0.1:8888/api/agent/fetch?url=https://example.com"      # JSON
curl "http://127.0.0.1:8888/api/agent/fetch?url=https://example.com&format=text"
curl "http://127.0.0.1:8888/api/v1/meta"                                  # 能力清单
```

`/api/agent/fetch` 返回：`{ok, status, content_type, bytes, text, truncated, error}`。
失败时 `ok=false` 且带 `error`，不要把它当成页面内容继续处理。

## 浏览器里用

- 单页：`http://127.0.0.1:8888/go?url=<encodeURIComponent(目标)>`
- 整站：系统/浏览器代理设为「自动配置脚本」，PAC 地址 `http://127.0.0.1:8888/pac`

## 资源（MCP resources）

| URI | 内容 |
|---|---|
| `relay://status` | 节点池统计 |
| `relay://nodes` | 按评分排序的可用节点（前 20） |
| `relay://subscription/clash` | 当前 Clash 订阅内容 |

## 判断与边界

- **先信 `ok` 再看 `text`**：取数失败是常态（节点被墙、站点要登录），失败要重试换节点或明确告知用户。
- **只取公开内容**：登录态、Cookie、付费墙内容不在能力范围内，别把私有凭据塞进 URL。
- **内网地址被拒**：`127.*`、`10.*`、`192.168.*` 等会被 SSRF 防护挡掉，这是预期行为。
- **JS 重的站点**：服务端取回的是首屏 HTML，前端异步渲染的内容可能缺失；需要完整渲染时用浏览器 + PAC。
- **不要高频重试**：同一 URL 连续失败 2 次就停，说明是目标侧问题而不是你调错。
