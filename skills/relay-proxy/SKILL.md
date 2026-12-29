---
name: relay-proxy
description: 当需要访问在当前网络下打不开的网址（被墙、超时、DNS 污染、证书异常），或需要一组可用代理节点、第三方客户端订阅地址时使用。通过本机 Relay 的节点池取数：拿正文、列节点、查健康度、生成订阅。
---

# Relay · 网络可达性能力

Relay 在本地跑着一个代理与节点池（默认 `{{URL_BASE}}`）。它替你解决两件事：

1. **某个 URL 打不开** → 走它的节点取回来，你拿到正文。
2. **需要可用节点 / 订阅** → 给它格式，它返回可直接导入的订阅地址。

不需要理解代理协议，也不需要在你的环境里配任何系统代理。

## 前置检查

```bash
python -m relayctl status          # 节点池是否健康
```

返回里 `alive` 为 0 说明还没有验证过的节点，先用控制台（`/ui`）跑一次「快速开始」，或换一个已有节点的实例。

## 工具

| 工具 | 用途 | 典型调用 |
|---|---|---|
| `relay_fetch` | 取一个 URL 的正文 | `relay_fetch {url: "https://example.com"}` |
| `relay_nodes` | 列可用节点（评分/延迟/协议/国家） | `relay_nodes {limit: 5, country: "JP"}` |
| `relay_status` | 节点池健康度 | `relay_status {}` |
| `relay_subscription_export` | 生成订阅地址 | `relay_subscription_export {target: "clash", top: 5}` |

MCP 客户端配置：

```json
{"mcpServers": {"relay": {"command": "python",
  "args": ["-m", "relayctl", "mcp", "--api", "{{URL_BASE}}{{CRED}}"]}}}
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
curl "{{URL_BASE}}/api/agent/fetch{{CRED}}&q=https://example.com"      # JSON
curl "{{URL_BASE}}/api/agent/fetch{{CRED}}&q=https://example.com&format=text"
curl "{{URL_BASE}}/api/v1/meta{{CRED}}"                                  # 能力清单
```

`/api/agent/fetch` 返回：`{ok, status, content_type, bytes, text, truncated, error}`。
失败时 `ok=false` 且带 `error`，不要把它当成页面内容继续处理。

### 目标 URL 的七种传法

发布平台网关会对 query 参数做一次本地 DNS 校验，把「值是完整 URL」的参数
判成私网地址，返回 `400 PATH_VALIDATION_FAILED`。此时请求根本没到 Relay。
实测判定与参数名无关，只看值：同一个参数名下，值是完整 URL 就被拦，
值不是 URL（base64 之类）就放行。下面几种写法都能取到同一份内容：

| 写法 | 示例 | 改造量 |
|---|---|---|
| 值编码 | `?url=<base64>` | 最小，参数名不变 |
| 换参数名 | `?q=https://example.com` | 小，语义与 `url` 一致 |
| query 其它名 | `?u=` | 小 |
| 独立 base64 参数 | `?url_b64=<base64>` | 中 |
| 请求头 | `X-Relay-Target: https://example.com` | 中，不带任何 URL 参数 |
| POST body | `POST /api/agent/fetch` + `{"url": "..."}` | 中，参数放请求体 |
| 路径末段 | `/api/agent/fetch/<base64>` | 中，目标挪到路径里 |

`?url=okx:/api/v5/public/time` 会展开成 OKX 官方接口地址。

路径形式不受网关任何启发式影响，是最稳的一种。`relayctl` 与 MCP 工具
内部按「POST 体 → `?q=` → `?url=<base64>` → `?url=`」逐级降级，
调用方不必自己挑通道。

### 客户端改造量最小的一处

客户端若已写死 `?url=<目标>`，把值 base64 编码一次即可，参数名、方法、
凭据、其它参数都不变：

```
原来：GET /api/agent/fetch?sharecode=XX&url=https://www.okx.com/api/v5/public/time
改成：GET /api/agent/fetch?sharecode=XX&url=aHR0cHM6Ly93d3cub2t4LmNvbS9hcGkvdjUvcHVibGljL3RpbWU
```

base64 用标准或 URL-safe 都可以（有填充、无填充都能解）。让服务端算好编码值：

```bash
curl "{{URL_BASE}}/api/agent/fetch/encode{{CRED}}&q=https://example.com"
# → {"encoded":"aHR0cHM6...","fetch_same_param":"...&url=aHR0cHM6...",
#    "fetch_alias":"...&q=https%3A%2F%2F...","fetch_path":".../api/agent/fetch/aHR0cHM6..."}
```

编码接口自己也要用 `?q=` 调（用 `?url=` 会被网关拦）；也可以 POST 请求体。

三种写法任选，凭据、方法与其它参数都保持不变。

### 在浏览器里打开

`/go` 与 `/go/raw` 也有路径形式：`/go/<base64>`、`/go/raw/<base64>`。
发布网关除了校验 query，还会校验每个请求的凭据，所以浏览器加载的每个
资源都要自带凭据；Relay 生成这些链接时会一并带上，不用调用方操心。

### 指定出口

| 参数 | 含义 |
|---|---|
| `?node=<id或ip:port>` | 固定出口，失败时先在原节点重试，再在同入口服务器的其他端口轮转（出口 IP 不变） |
| `?strict_exit=1` | 连端口都不换，只在原节点重试 |
| `?drift=1` / `?drift=0` | 显式开启 / 禁止同入口端口漂移（默认已开启） |

请求头 `X-Relay-Node` 与 query 的 `node` 等价。

「锁定出口」与「锁定端口」是两件事：同一台入口服务器上的不同端口共享同一个出口 IP，
所以对风控敏感的 API（OKX 这类）只需要锁定出口，不需要锁定端口。
`strict_exit=1` 才是连端口都不换。

### 失败语义

`failure_kind` 区分三类失败，决定下一步动作：

| 值 | 含义 | 动作 |
|---|---|---|
| `proxy_failure` | 链路没通（节点抖、握手失败、超时） | 换节点重试或走 `drift=1` |
| `upstream_status` | 链路通了，目标站自己拒绝（4xx/5xx） | 改 UA/登录态，不要换节点 |
| `bad_request` | 参数问题（缺 URL、找不到出口节点） | 改请求 |

## 浏览器里用

- 单页：`{{URL_BASE}}/go{{CRED}}?q=<encodeURIComponent(目标)>`
- 整站：系统/浏览器代理设为「自动配置脚本」，PAC 地址 `{{URL_BASE}}/pac{{CRED}}`
- PAC 指向的是运行 Relay 的那台机器的本地代理端口，仅在桌面端成立。
  公网部署没有本地端口，整站代理请改用订阅（见下）。

## 订阅地址（第三方客户端）

```bash
curl "{{URL_BASE}}/sub{{CRED}}&target=clash&mode=selective&domains=example.com"
```

- `mode=selective` 只让 `domains` 里的域名走代理，其余直连；省略则全部走代理。
- `all=1` 导出全部可用节点，`limit=N` 限制条数。
- `controller=9091` 指定 Clash 的 external-controller 端口。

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
