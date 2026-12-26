# Relay · 免费代理工具箱

[![CI](https://github.com/x2it/Relay/actions/workflows/ci.yml/badge.svg)](https://github.com/x2it/Relay/actions/workflows/ci.yml)
![Version](https://img.shields.io/github/v/release/x2it/Relay)
![License](https://img.shields.io/badge/License-GPL--3.0-blue.svg)

**山高水长，总有去处。** 一切能打开的地方，都叫远方：抓取公开节点、分层验证、经本地代理或全机代理转发。Windows 桌面（Python + tkinter）、Web 控制台、Android（Kotlin + Compose）三端同源，知行工作室出品。

**Relay** is a free proxy toolbox: fetch from open sources, validate in layers, forward through a local HTTP proxy or a VPN tunnel. Windows desktop, Web console and Android, one engine.


## 下载

装包在 [Releases](https://github.com/x2it/Relay/releases/latest) 里，下面两条是**固定直链**，永远指向最新一版（文件名不带版本号，所以链接不会过期）：

| 平台 | 直接下载 | 大小 | 跑起来需要 |
|---|---|---|---|
| Windows 10/11 x64 | [`Relay-win64.zip`](https://github.com/x2it/Relay/releases/latest/download/Relay-win64.zip) | ~50MB | 解压即用，包内自带 `sing-box.exe`，不需要装 Python |
| Android 8.0+ | [`Relay-android.apk`](https://github.com/x2it/Relay/releases/latest/download/Relay-android.apk) | ~40MB | 直接安装；签名固定，可直接覆盖升级 |

同一页面另有带版本号的 `Relay-<版本>-*.zip/apk` 与对应 `.sha256`，需要留档或核对时用那一份。
校验：`certutil -hashfile Relay-win64.zip SHA256`（Windows）/ `sha256sum`（Linux/macOS）。

源码就在这个仓库里：桌面端在根目录（`main.py`），Android 在 `android/`，Web 控制台在 `console/`。

## 安全与合规

- 控制台默认只监听 `127.0.0.1`；绑定外部地址必须设置访问口令，否则启动即失败。
- 订阅 URL、节点 UUID/口令在界面与日志中一律脱敏（只留末 4 位），仓库内不落任何真实凭据。
- 请求记录只保留 host 与耗时，不留 path/query；无磁盘访问日志、无遥测。
- 隐私模式默认 `encrypt-all`：目标域名在节点侧解析，本地看不到你访问了什么。

完整威胁模型、日志规范与免责声明见 [`docs/06-安全与持久化.md`](docs/06-安全与持久化.md)。

> 免责声明（摘要）：本项目是网络调试与可观测性工具，请在遵守所在地法律法规与你所接入网络条款的前提下使用；
> 不提供节点售卖或账号共享，不对第三方节点作任何担保，请勿通过不可信节点传输敏感信息。

## 版本

| 目标 | 平台 | 源码位置 | 版本 |
|------|------|----------|------|
| Relay Desktop | Windows 桌面 | 根目录（`main.py`） | v3.8.1 |
| Relay Android | Android | `android/` | v3.8.1 |
| Relay Console | Web 控制台 / HTTP API / CLI·MCP | `console/`、`relayctl/` | 随桌面端一致 |

安装包见上「下载」；逐版改了什么见 [`CHANGELOG.md`](CHANGELOG.md)。

### 三端能力对照

同一个引擎、同一份配置模型，能力按「这件事在哪个端成立」分配，而不是每端各写一套。
**不成立的能力不做开关**，宁可在界面上不出现，也不放一个点了没反应的假按钮。

| 能力 | 桌面 | Web 控制台 | Android |
|---|---|---|---|
| 抓取公开源 / 导入自己的订阅 | 有 | 有（导入页两张清单） | 有 |
| 订阅导出（8 种格式） | 有（`/sub`） | 有（分发页） | — |
| 对外供应（把本机节点池当订阅给出去） | 有（配置 · 对外供应） | 有（分发页卡片） | — |
| 订阅用量 / 到期 | 有（订阅源「流量 / 到期」列） | 有（订阅卡片一行） | 有（订阅行内） |
| 出口自检（Google / YouTube / Facebook / GitHub） | 有 | 有 | 有（`LinkSelfTest`） |
| 节点列表的筛选 / 排序 / 分页 / 批量验证 | 有 | 有 | 有 |
| 选路策略（自动 / 最快 / 锁定） | 有 | 有 | 有 |
| 分流（智能 / 全局 / 直连） | 有（顶栏「分流」） | 有（`relay.route`） | 有（设置 · 分流） |
| 全机代理 | 有（Windows 系统代理，两阶段提交 + 必达恢复） | — | 等价物是系统 VPN 服务 |

「对外供应」与订阅导出只在桌面与 Web 出现：这两件事的前提是「一台固定地址的机器长期在跑」。
手机靠移动网络、地址随网络变化、进程随时可能被系统回收，把手机当订阅源是看着能用、实际连不上——
所以 Android 端只做订阅的**取用方**，不做供给方。


---

### 术语（一句话版）

同一个东西，四个端只有一个叫法——口径由 [`docs/03-视觉与文案.md`](docs/03-视觉与文案.md) §4 定义，
`tests/test_glossary.py` 自动守着，写错就跑红。

| 叫法 | 指什么 | 不要叫 |
| --- | --- | --- |
| 本地代理 | 本机给其它程序用的入口 `127.0.0.1:8888` | 本机代理、监听端口 |
| 全机代理 | 接管 Windows 系统代理，全机流量都走它 | 系统代理（作功能名） |
| 出口 | 真正转发流量的那台节点 | 上游 |
| 节点池 | 所有节点的集合 | 代理池 |
| 选路方式 | 自动 / 最快 / 锁定 | 策略、调度 |
| 分流 | 智能 / 全局 / 直连 | 模式（单说"模式"分不清是哪层） |
| 隐私 | 全部加密 / 智能 / 直连 | 加密模式 |
| 锁定 / 解锁 | 把出口固定在某个节点 / 放开 | 锁定出口、解除锁定（作按钮名太长） |
| 公开源 / 订阅源 | 公开抓取站点 / 用户自带的订阅链接 | 抓取源、节点源、机场 |
| 可用 | 隧道内已读到目标站 TLS 响应 | 成功、在线 |


## Relay Desktop（Windows 桌面版）

Python + tkinter。抓取、验证、转发、订阅导出、Web 控制台都在这一份源码里。

### 下载（Windows）

见文首[下载](#下载)：`Relay-win64.zip` 解压后直接运行 `Relay.exe`，包内已带 `bin\sing-box.exe` 内核，无需另装 Python 或依赖。

> 首次启动会自己监听 `127.0.0.1:8888`；点「快速开始」抓取并验证节点后，
> 浏览器代理指向该地址即可使用，或点顶栏「系统代理」让整机生效。

### 功能

- **代理抓取**：内置 44 个开源数据源（A/B/C/D/E 五类），GitHub 镜像自动回退，抓取状态实时回显
- **全协议转发**：HTTP / HTTPS / SOCKS4 / SOCKS4a / SOCKS5 + 加密节点 SS / VMess / VLESS / Trojan（内置协议实现）
- **订阅解析**：Base64 整体解码 + 分享链接逐行识别（`ss://` `vmess://` `vless://` `trojan://`）
- **代理验证**：连通性 + CONNECT 隧道 + 测速，加密节点走真实隧道检测
- **本地转发**：内置 HTTP 代理服务器（默认 `127.0.0.1:8888`），失效自动切换，可锁定出口
- **智能分流**：global / smart / direct 三模式，国内直连、海外走代理
- **系统代理**：一键开启 Windows 系统代理（两阶段提交 + 必达恢复 + 紧急恢复按钮）
- **导入导出**：JSON / CSV / TXT（加密节点导出为分享链接）
- **订阅导出**：内置 `/sub?target=` 接口，一键生成 Clash(mihomo) / Surge / Surfboard / Quantumult X / Shadowrocket / v2rayN / Hiddify(sing-box) 格式，只导出已验证节点并按评分排序
- **出口自检**：首页「诊断」一键经本软件真实打开 Google / YouTube / Facebook / GitHub，逐站给状态码、字节、耗时、页面标题，结论只讲证据（200 + 有标题才算打开），可「保存报告」导出 JSON；CLI `Relay.exe --selftest`、Web `POST /api/v1/egress`、Android 自检同一套判据（`core/egress.py`）
- **状态看板**：`127.0.0.1:8888` 直接打开，含节点池健康度、Top5 候选、最近请求与订阅地址
- **本地控制台**：`127.0.0.1:8888/` 的现代 Web 控制台（`/ui` 是同一页面的别名）（总览 / 节点 / 分发 / 导入 / 插件五个视图），深色浅色主题、搜索筛选排序分页、批量验证导出、拖拽一键导入、订阅预览+二维码，热插拔插件（关掉订阅导出，`/api/sub/*` 立即 404）
- **对外供应**：把本机节点池反过来当订阅给出去——独立的一把钥匙（`sub_key`）、开关、用量与就地轮换，与控制台口令互不复用；关掉即任何人取不到，换钥匙后旧链接立刻失效（`/sub` + `console/plugins/subscription.py`）
- **自备订阅**：`relayctl feeds add <url>` 或控制台接入自己已有的订阅（Clash / V2Ray / sing-box / Surge / Quantumult X），URL 脱敏保存，自备节点优先选路，用量与到期取自订阅响应头
- **隐私模式**：`encrypt-all`（默认，全部经加密节点且不做明文兜底）/ `smart`（国内直连）/ `direct`；隧道内 DNS 远端解析，本地链路看不到访问域名
- **持久化**：测量结果按类型计时（可用 10 分钟 / 延迟 30 分钟 / 测速 24 小时），选路策略 `auto` / `fastest` / `locked` 重启沿用，不因重启重测
- **后台保活**：看门狗 20 秒体检（服务存活 / 系统代理指向 / 外部改动 / 出口连续失败），关窗退后台（托盘确认可用才收起，否则回任务栏）、顶栏「退出」/`Ctrl+Q` 真退出、`Ctrl+Alt+R` 全局唤回，崩溃前先恢复系统代理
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

> 当前桌面版 **v3.9.1**。逐版细节见 [`CHANGELOG.md`](CHANGELOG.md)，这里只留最近三版。

| 版本 | 一句话 |
|---|---|
| v3.9.1 | 退出真的退干净：退出步骤表补上「停内核」（此前 sing-box 一直活着锁住安装目录）、每步独立兜底且 destroy 无条件执行、主循环后 `os._exit` 硬收尾；退出结果落进数据目录的 last_exit.json，诊断新增第 8 节；新增 `--cleanup` 清孤儿内核 |
| v3.9.0 | 网页端修真 bug：PATCH 501、`/ui` 破图、点「最近打开」跳回控制台；帮助收成「?」并集中口径；安卓长按改底部操作单；定位语定稿「山高水长，总有去处」 |
| v3.8.9 | 术语收口：出口 / 节点池 / 本地代理 / 全机代理 / 公开源各归一个词，顶栏「模式」改「分流」，动作名统一为「锁定 / 解锁」；`relay.route` 补齐四端；CLI 新增 `lock` / `unlock` / `route`；安卓提示条不再白底白字 |
| v3.8.8 | 安卓补齐「锁定出口」：锁定后任何路径都不换节点，失效只复测这一条、不过就停在断开；锁定与自动挑互斥；断线重连优先锁定节点 |
| v3.8.7 | 速度列出数的真根因是 SOCKS5 握手把「最多 n 字节」当「一定收满」；右键菜单与快速开始统一按主题上色；「用此节点上网」失败不再弹白框，改为写回该节点「否」并在状态行说明保持原出口 |
| v3.8.6 | 速度列不再恒为「未测得」：内核验证完就地经 SOCKS5 实测下行；右键菜单按索引启停（文案改名曾让整个菜单弹不出来）；双击不再被重复绑定覆盖；页面滚动条装得下就隐藏、滚轮只在本页生效 |
| v3.8.5 | 重启不再断网：接管系统代理时写入开机自愈项（`--heal-proxy`），正常退出即清除；能识别「代理指向死端口」的老版本残留并自动恢复；启动失败写 `crash.log` 并先修网络；关窗只最小化到任务栏（绝不隐藏）、结束进程前先验明镜像名（避免复用 pid 误杀） |
| v3.8.4 | 覆盖升级后旧进程不再霸占窗口（标题改名后找窗口失效 + 同路径版本握手接管）、顶栏显示版本号；新增统一下拉控件替换 9 处 `ttk.Combobox`；默认窗口 1240x820 并按屏幕封顶，「关于」不再被切掉 |
| v3.8.3 | 订阅用量与到期四端同源：读服务端 `subscription-userinfo`，桌面「流量 / 到期」列、Web 卡片、`relayctl feeds`、安卓订阅行；服务端没报就不显示。安卓顺带把全局 `trustAll` 改成默认校验证书 |
| v3.8.2 | 全是堵口：绑非回环地址没口令直接拒启（此前等于局域网开放代理）、抓取默认校验证书、静态资源防越界、切内核移出 UI 线程（此前窗口会「未响应」）、云端口令不再整串进日志 |
| v3.8.1 | 品牌与图标收成一份源：渐变方圆形 + 几何 R 的母版生成 ico / favicon / Android 三层自适应图标；52 个字形四端同源 |
| v3.8.0 | 把「看着能用其实没用」的地方改成真的：控制台排序真正实现、桌面延迟/速度列尊重方向、安卓排序补并列兜底；删掉只存不读的 `keepTopN` |

更早的版本（3.7.6 及以前）在 [`CHANGELOG.md`](CHANGELOG.md) 里，不在这里复述——同一段历史写两遍必然对不上。

## 测试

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
- **流量统计**：实时速度（KB/s）+ 累计流量
- **智能分流**：国内直连、海外走代理，可排除指定 App
- **节点导入**：订阅解析、二维码扫描、分享链接
- **正式签名**：release APK 使用独立 keystore 签名（keystore 不入库）

### 下载（Android）

见文首[下载](#下载)：`Relay-android.apk` 直接安装，签名固定，可覆盖升级旧版本。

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
│   └── store.py          # 节点池持久化存储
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
