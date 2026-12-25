# Relay · 免费代理工具箱

[![CI](https://github.com/x2it/Relay/actions/workflows/ci.yml/badge.svg)](https://github.com/x2it/Relay/actions/workflows/ci.yml)
![Version](https://img.shields.io/github/v/release/x2it/Relay)
![License](https://img.shields.io/badge/License-GPL--3.0-blue.svg)

抓取公开节点、分层验证、经本地 HTTP 代理或 VPN 隧道转发。Windows 桌面（Python + tkinter）、Web 控制台、Android（Kotlin + Compose）三端同源，知行工作室出品。

**Relay** is a free proxy toolbox: fetch from open sources, validate in layers, forward through a local HTTP proxy or a VPN tunnel. Windows desktop, Web console and Android, one engine.


## 安全与合规

- 控制台默认只监听 `127.0.0.1`；绑定外部地址必须设置访问口令，否则启动即失败。
- 订阅 URL、节点 UUID/口令在界面与日志中一律脱敏（只留末 4 位），仓库内不落任何真实凭据。
- 请求记录只保留 host 与耗时，不留 path/query；无磁盘访问日志、无遥测。
- 隐私模式默认 `encrypt-all`：目标域名在节点侧解析，本地看不到你访问了什么。

完整威胁模型、日志规范与免责声明见 [`docs/06-安全与持久化.md`](docs/06-安全与持久化.md)。

> 免责声明（摘要）：本项目是网络调试与可观测性工具，请在遵守所在地法律法规与你所接入网络条款的前提下使用；
> 不提供节点售卖或账号共享，不对第三方节点作任何担保，请勿通过不可信节点传输敏感信息。

## 版本

| 版本 | 平台 | 路径 | 当前版本 |
|------|------|------|------|
| Relay Desktop | Windows 桌面 | 根目录 | v3.8.1 | TUN 参数以内核 `openTun(TunOptions)` 为唯一来源（对齐 Hiddify / 官方 SFA）；`with_clash_api` 编进内核，换出口只切 selector |
| v3.7.2 |
| Relay Android | Android | `android/` | v3.8.1（源码版本） |

### 三端能力对照

同一个引擎、同一份配置模型，能力按「这件事在哪个端成立」分配，而不是每端各写一套。
**不成立的能力不做开关**，宁可在界面上不出现，也不放一个点了没反应的假按钮。

| 能力 | 桌面 | Web 控制台 | Android |
|---|---|---|---|
| 抓取公开源 / 导入自己的订阅 | 有 | 有（导入页两张清单） | 有 |
| 订阅导出（8 种格式） | 有（`/sub`） | 有（分发页） | — |
| 对外供应（把本机节点池当订阅给出去） | 有（配置 · 对外供应） | 有（分发页卡片） | — |
| 出口自检（Google / YouTube / Facebook / GitHub） | 有 | 有 | 有（`LinkSelfTest`） |
| 节点列表的筛选 / 排序 / 分页 / 批量验证 | 有 | 有 | 有 |
| 选路策略（自动 / 最快 / 锁定） | 有 | 有 | 有 |
| 系统代理 | 有（两阶段提交 + 必达恢复） | — | 系统 VPN 服务 |

「对外供应」与订阅导出只在桌面与 Web 出现：这两件事的前提是「一台固定地址的机器长期在跑」。
手机靠移动网络、地址随网络变化、进程随时可能被系统回收，把手机当订阅源是看着能用、实际连不上——
所以 Android 端只做订阅的**取用方**，不做供给方。


---

## Relay Desktop（Windows 桌面版）

Python + tkinter。抓取、验证、转发、订阅导出、Web 控制台都在这一份源码里。

### 下载（Windows）

到 [Releases](../../releases/latest) 取 `Relay-<版本>-win64.zip`：解压后直接运行 `Relay.exe`，
压缩包内已带 `bin\sing-box.exe` 内核，无需另装 Python 或依赖。

> 首次启动会自己监听 `127.0.0.1:8888`；点「一键流程」抓取并验证节点后，
> 浏览器代理指向该地址即可使用，或点顶栏「系统代理」让整机生效。

### 功能

- **代理抓取**：内置 44 个开源数据源（A/B/C/D/E 五类），GitHub 镜像自动回退，抓取状态实时回显
- **全协议转发**：HTTP / HTTPS / SOCKS4 / SOCKS4a / SOCKS5 + 加密节点 SS / VMess / VLESS / Trojan（内置协议实现）
- **订阅解析**：Base64 整体解码 + 分享链接逐行识别（`ss://` `vmess://` `vless://` `trojan://`）
- **代理验证**：连通性 + CONNECT 隧道 + 测速，加密节点走真实隧道检测
- **本地转发**：内置 HTTP 代理服务器（默认 `127.0.0.1:8888`），失效自动切换，可锁定上游
- **智能分流**：global / smart / direct 三模式，国内直连、海外走代理
- **系统代理**：一键开启 Windows 系统代理（两阶段提交 + 必达恢复 + 紧急恢复按钮）
- **导入导出**：JSON / CSV / TXT（加密节点导出为分享链接）
- **订阅导出**：内置 `/sub?target=` 接口，一键生成 Clash(mihomo) / Surge / Surfboard / Quantumult X / Shadowrocket / v2rayN / Hiddify(sing-box) 格式，只导出已验证节点并按评分排序
- **出口自检**：首页「诊断」一键经本软件真实打开 Google / YouTube / Facebook / GitHub，逐站给状态码、字节、耗时、页面标题，结论只讲证据（200 + 有标题才算打开），可「保存报告」导出 JSON；CLI `Relay.exe --selftest`、Web `POST /api/v1/egress`、Android 自检同一套判据（`core/egress.py`）
- **状态看板**：`127.0.0.1:8888` 直接打开，含代理池健康度、Top5 候选、最近请求与订阅地址
- **本地控制台**：`127.0.0.1:8888/` 的现代 Web 控制台（`/ui` 是同一页面的别名）（总览 / 节点 / 分发 / 导入 / 插件五个视图），深色浅色主题、搜索筛选排序分页、批量验证导出、拖拽一键导入、订阅预览+二维码，热插拔插件（关掉订阅导出，`/api/sub/*` 立即 404）
- **对外供应**：把本机节点池反过来当订阅给出去——独立的一把钥匙（`sub_key`）、开关、用量与就地轮换，与控制台口令互不复用；关掉即任何人取不到，换钥匙后旧链接立刻失效（`/sub` + `console/plugins/subscription.py`）
- **自备订阅**：`relayctl feeds add <url>` 或控制台接入自己已有的订阅（Clash / V2Ray / sing-box / Surge / Quantumult X），URL 脱敏保存，自备节点优先选路，用量与到期取自订阅响应头
- **隐私模式**：`encrypt-all`（默认，全部经加密节点且不做明文兜底）/ `smart`（国内直连）/ `direct`；隧道内 DNS 远端解析，本地链路看不到访问域名
- **持久化**：测量结果按类型计时（可用 10 分钟 / 延迟 30 分钟 / 测速 24 小时），选路策略 `auto` / `fastest` / `locked` 重启沿用，不因重启重测
- **后台保活**：看门狗 20 秒体检（服务存活 / 系统代理指向 / 外部改动 / 上游连续失败），关窗退后台、`Ctrl+Q` 真退出，崩溃前先恢复系统代理
- **微内核插件化**：`core/kernel.py` 的 effect 可回滚 + service/inject 依赖，插件可装可卸可重载，卸载自动清理它注册的全部路由与副作用

### 面向 Agent / 脚本

```bash
python -m relayctl doctor                 # 自检：为什么不能用了
Relay.exe --selftest --json out.json      # 出口自检：经本软件真实打开四个站，结果留档
python -m relayctl fetch https://x.com --raw
python -m relayctl sub --target clash --top 5
python -m relayctl mcp                    # MCP stdio，Claude/Cursor 直接接
python -m relayctl serve --port 8888      # 无界面常驻
python cloud_serve.py                     # 服务端入口：监听 $PORT，读 .cloud-data/
```

- **MCP**：4 个只读工具 + 3 个 resource，带 `annotations` 与 `outputSchema`，配置从控制台 Agent 页一键复制
- **HTTP**：`/api/v1/health`（探针）、`/api/v1/openapi.json`（自描述）、`/api/v1/meta`、`/api/agent/fetch?url=`
- **Web 端**：`/go?url=` 经节点访问受限页面，`/pac` 给浏览器自动代理，`/api/feeds` 管理自备订阅
- **可验证节点包**：Ed25519 签名的 `relay.bundle.v1`，`/api/v1/federation/bundle` 导出、`/exchange` 验签合并

### 控制台

```bash
python -m console --demo            # 演示数据（48 个假节点），只看界面
python -m console --port 8765       # 读本地 relay 数据目录，独立起控制台
```

桌面版启动本地代理后，主界面「控制台」按钮直接打开 `http://127.0.0.1:<端口>/`，与代理共用同一端口，不额外占端口；控制台接口在 `/api/*`，静态页挂在根路径（`/ui` 保留为兼容别名，老书签仍可用）。同一个端口既要服务控制台又要转出流量，所以按 Host 区分：发给本机的请求进控制台，经代理转出去的站点请求照常转发。

### 数据源分类

| 类别 | 说明 | 数量 |
|------|------|------|
| A | JSON/API 源 | 4 |
| B | GitHub RAW（含镜像） | 27 |
| C | HTML 表格 | 2 |
| D | TXT/CSV 镜像池 | 5 |
| E | 加密节点订阅源 | 6 |

### 运行

```bash
pip install -r requirements.txt
python main.py
```

> 当前桌面版 **v3.8.1**。逐版细节见 [`CHANGELOG.md`](CHANGELOG.md)，这里只放最近三版的一句话。

| 版本 | 一句话 |
|---|---|
| v3.7.7 | 对齐 Hiddify / 官方 SFA 的成熟路径：`tun.auto_route=true`，地址/MTU/DNS/路由全部由内核算好后经 `openTun(TunOptions)` 交给宿主，宿主照单建 VpnService（不再自带第二份参数）；内核编入 `with_clash_api`，换出口改走本地控制口只切 selector、零重建 |
| v3.7.6 | 出口由 selector 承担（换节点只改指向，不重建 TUN）；指纹按集合计算不看顺序、重复启动幂等、「维持」要连续两次不达标才换 —— 修「连上就一直脱机」 |
| v3.7.5 | 智能模式真正分流：CN 域名/IP（`geosite-cn` / `geoip-cn` 规则集，随包发布）在内核里直连、CN 域名交国内解析器回答，海外才走节点；修「连上之后连 www.baidu.com 都打不开」 |
| v3.7.4 | 连接中禁止重载内核（真机日志显示 4 分钟重载 62 次，每次重建 TUN，于是「一连上就断网」）；连接时一次性把候选池部署进内核，连接后探测不再动内核 |
| v3.7.3 | 连接与探测彻底分家：连接不再把内核缩成单节点、测速验证不再借 2080（当前出口）代测、tun fd 每次重建（不再复用失效 fd）、IPv6 与 QUIC 显式拒绝不再黑洞 |
| v3.7.2 | 锁定的死节点两次失败即让位（不再让浏览器一直 ERR_TUNNEL_CONNECTION_FAILED）；开站自检移出 UI 线程（不再「未响应」）；Android 双栈 TUN 收编 IPv6 |
| v3.7.2 | ① 覆盖安装后自动接管旧进程（旧程序占着单实例锁时结束它），界面版本号立刻是新的；② 安卓 libbox 默认编入 `with_gvisor`，TUN 入站才建得起来；③ tun 入站只在 VPN 服务运行时注入，探测不再被 `ProxyVpnService 未运行` 废掉 |
| v3.6.3 | 写盘改原子写、系统代理强杀后可自愈、失败留痕（诊断第 7 节）；智能模式改「默认直连、境外才走节点」并双向兜底；检测/抓取可随时停止；不再弹黑色命令行窗口；exe 版本资源与界面同源 |
| v3.6.2 | 节点表头与单元格统一对齐；「达标」改「可用」并就地解释；国家/来源可筛选；新增「补全国家」；明文代理测速不再恒为「未测得」 |
| v3.6.1 | Android 出站改 IPv4 优先（修「隧道已连接却打不开网页」）；DNS 加备用上游 |
| v3.6.0 | 四端共用一套设计令牌与图标源（`assets/` + 生成器），Web/桌面/Android 不再各写一遍色值；新增无界面服务端入口 `cloud_serve.py`；修 Android TUN 组包与接口上报 |
| v3.5.0 | 桌面端补齐「对外供应」；三端能力对照入 README；文档 15 篇收成 6 篇 |
| v3.4.0 | 新增「对外供应」（把本机节点池当订阅给出去）；出口自检与快筛改 POST；修控制台查询串解析 |
| v3.3.36 | 修 `error_res` 参数位错用（409/404 一律变 400）；抓取源改部分更新；来源编辑不再用浏览器弹窗 |

更早的版本（v3.3.24 起）在 [`CHANGELOG.md`](CHANGELOG.md) 与 [Releases](https://github.com/x2it/Relay/releases) 里。

### 测试

```bash
pip install -r requirements-dev.txt
pytest -q      # 单元测试（协议解析 / 转发握手 / 验证 / 存储 / 锁定）
ruff check .   # 静态检查
```

CI 已接入 GitHub Actions（编译检查 + ruff + pytest，见 `.github/workflows/ci.yml`）。

### 打包

```powershell
powershell -ExecutionPolicy Bypass -File build.ps1 portable   # onedir 绿色版
powershell -ExecutionPolicy Bypass -File build.ps1 installer  # 单文件 exe
```

发版用的包不靠本机打：`Actions → Windows portable build → Run workflow`（填 tag）在 `windows-latest` 上跑 PyInstaller 并自动带上 `bin/sing-box.exe`，产物是一个 zip artifact。同一份 tag 谁都能重跑出同一个包，不再受某台机器的 Python 环境与磁盘余量影响。

### 技术栈

Python 3.10+ / tkinter / requests / beautifulsoup4 / cryptography / PyInstaller

---

## Relay Android

Kotlin + Compose。同一份能力的手机形态：抓取、验证、一键连 VPN，加密节点经 libbox 转发。

### 功能

- **代理抓取**：内置 44 个公开源（与桌面版同源配置），自动去重
- **多级验证**：TCP 连通 → HTTP → HTTPS 站点标记，跳过 30 分钟内已验证节点，并发数可调
- **一键连接**：明文节点走内建 VPN 隧道；SS / VMess / VLESS / Trojan 加密节点经 **sing-box v1.14.3（libbox）内核** 转发
- **流量统计**：实时速率（KB/s）+ 累计流量
- **智能分流**：国内直连、海外走代理，可排除指定 App
- **节点导入**：订阅解析、二维码扫描、分享链接
- **正式签名**：release APK 使用独立 keystore 签名（keystore 不入库）

### 下载

前往 [Releases](../../releases) 下载最新 APK。

### 技术栈

- Kotlin + Jetpack Compose（Material 3）
- Room + DataStore（持久化）
- VpnService + sing-box libbox（VPN 隧道与加密节点内核）
- OkHttp（代理验证）

### 构建

```bash
# 1) 构建 libbox 内核 AAR（需 Go 1.23+ 与 Android NDK 26；产物不入库）
bash android/scripts/build-libbox.sh

# 2) 构建 APK（需 JDK 17 + Android SDK）
cd android
./gradlew assembleRelease
# 输出：app/build/outputs/apk/release/app-release.apk
```

CI 中由 GitHub Actions 自动执行上述两步。

---

## 项目结构

```
.
├── android/              # Relay Android 版
│   ├── app/src/main/     # Kotlin 源码
│   ├── scripts/          # libbox 内核构建脚本
│   └── build.gradle.kts
├── core/                 # 桌面版核心（抓取/验证/转发/协议/存储）
│   ├── protocols/        # SS/VMess/VLESS/Trojan 协议实现
│   ├── fetcher.py        # 多源并发抓取 + 镜像回退 + 状态回显
│   ├── checker.py        # 验证与测速
│   ├── local_proxy.py    # 本地代理服务器 + 系统代理管理
│   └── store.py          # 代理池持久化存储
├── data/                 # 内置数据源
├── tests/                # 桌面版单元测试（pytest）
├── ui/                   # 桌面版界面（tkinter，token 化的样式层）
├── console/              # Web 控制台（api/ 服务层 · plugins/ 能力插件 · web/ 前端）
├── relayctl/             # 命令行 + MCP stdio 服务（cap/events/engine/doctor/serve…）
├── assets/design/        # 设计令牌唯一源头（tokens.json）
├── assets/icons/         # 图标唯一源头（svg，四端复用）
├── tools/gen_tokens.py   # 生成 Web/桌面/Android 的令牌与图标产物
├── bin/sing-box          # 外接内核（可选，下载后即启用）
├── skills/relay-proxy/   # Agent Skill（给 Claw / Codex 这类智能体用）
├── docs/                 # 六篇：架构 / 接口 / 视觉 / 多端 / 验证 / 安全（见 docs/README.md）
├── .github/workflows/    # CI（Python 检查 + Android 构建）
├── config.py             # 全局配置与常量
├── main.py               # 桌面版入口
├── cloud_serve.py        # 服务端入口（无 GUI，容器/服务器用）
└── README.md
```

## 外接内核（协议栈交给专业实现）

自研 Python 协议栈与真实服务端**不互通**（多协议手写实现无法覆盖各家服务端的细节差异），所以加密协议交给内核：

```bash
# bin/sing-box 存在即自动可用（也可用 RELAY_SINGBOX 指定路径）
python -m relayctl engine                      # 看内核状态
python -m relayctl engine start <节点id>        # 用某节点启动，之后所有出站走内核
python -m relayctl engine stop
```

覆盖 ss / vmess / vless（含 REALITY、uTLS、ws、grpc）/ trojan / hysteria2 / tuic。
配置先用内核自己的 `check` 校验再启动，失败会带原始报错，不会假装成功。

## 扩展一个功能（只改一处）

功能定义在 `core/capabilities.py` 的注册表里，注册一次，HTTP / CLI / MCP / Web 控制台四面同时生效：

```python
app.registry.add(Capability(
    id="relay.dns", title="DNS 诊断", desc="测各 DoH 服务器解析延迟",
    kind="query", handler=fn,
    schema={"type": "object", "properties": {"domain": {"type": "string"}}},
    surfaces=("http", "cli", "mcp", "ui"),
    ui=[{"type": "table", "columns": [{"key": "server", "label": "服务器"}]}],
))
```

```bash
curl -X POST localhost:8888/api/v1/call/relay.dns -d '{"domain":"example.com"}'
python -m relayctl cap call relay.dns -d '{"domain":"example.com"}'
python -m relayctl cap list          # 全部能力
python -m relayctl events            # SSE 实时心跳
```

控制台「扩展」页没有为任何功能写专属代码：面板由 `/api/v1/ui/manifest` 描述，前端用通用渲染器画 `stats / bars / table / list / code` 五种块。详见 `Relay-架构重构说明.md`。

## 许可证

[GPL-3.0](LICENSE) © 2026 知行工作室 · [https://w3b.pub/](https://w3b.pub/) · support@w3b.pub
