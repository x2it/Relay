# Relay · 免费代理工具箱

[![CI](https://github.com/x2it/Relay/actions/workflows/ci.yml/badge.svg)](https://github.com/x2it/Relay/actions/workflows/ci.yml)
![Version](https://img.shields.io/github/v/release/x2it/Relay)
![License](https://img.shields.io/badge/License-GPL--3.0-blue.svg)

**山高水长，总有去处。** 抓取公开节点、分层验证、经本地代理或系统代理转发。Windows 桌面（Python + tkinter）、Web 控制台、Android（Kotlin + Compose）三端共用一份引擎与配置模型。知行工作室出品。

**Relay** is a free proxy toolbox: fetch from open sources, validate in layers, forward through a local HTTP proxy or a VPN tunnel. Windows desktop, Web console and Android share one engine.

## 下载

安装包在 [Releases](https://github.com/x2it/Relay/releases/latest)。下面两条是固定直链，始终指向最新一版（文件名不带版本号，发版后链接不失效）：

| 平台 | 直接下载 | 大小 | 运行条件 |
|---|---|---|---|
| Windows 10/11 x64 | [`Relay-win64.zip`](https://github.com/x2it/Relay/releases/latest/download/Relay-win64.zip) | 约 55 MB | 解压即用，包内自带 `sing-box.exe`，不需要装 Python |
| Android 8.0+ | [`Relay-android.apk`](https://github.com/x2it/Relay/releases/latest/download/Relay-android.apk) | 约 40 MB | 直接安装；签名固定，可覆盖升级 |

同一页面另有带版本号的 `Relay-<版本>-win64.zip` / `Relay-<版本>-android.apk` 与对应 `.sha256` 文件，用于留档与核对。
校验：Windows 用 `certutil -hashfile <文件> SHA256`，Linux / macOS 用 `sha256sum`，与同页 `.sha256` 比对。

源码在本仓库：桌面端在根目录（`main.py`），Android 在 `android/`，Web 控制台在 `console/`。

## 安全与合规

- 控制台默认只监听 `127.0.0.1`；绑定外部地址必须设置访问口令，否则启动失败。
- 订阅 URL、节点 UUID 与口令在界面和日志中一律脱敏（保留末 4 位），仓库内不含真实凭据。
- 请求记录只保留 host 与耗时，不记 path / query；不写磁盘访问日志，无遥测。
- 隐私模式默认 `encrypt-all`：目标域名在节点侧解析，本地链路看不到访问目标。

威胁模型、日志规范与免责声明见 [`docs/06-安全与持久化.md`](docs/06-安全与持久化.md)。

> 免责声明（摘要）：本项目是网络调试与可观测性工具，请在遵守所在地法律法规与所接入网络条款的前提下使用。
> 不提供节点售卖或账号共享，不对第三方节点的可用性、安全性作任何担保，请勿通过不可信节点传输敏感信息。

## 版本

| 目标 | 平台 | 源码位置 | 版本 |
|------|------|----------|------|
| Relay Desktop | Windows 桌面 | 根目录（`main.py`） | v3.17.15 |
| Relay Android | Android | `android/` | v3.17.15（versionCode 108） |
| Relay Console | Web 控制台 / HTTP API / CLI / MCP | `console/`、`relayctl/` | 与桌面端同一版本号 |

安装包见上节「下载」；逐版改动见 [`CHANGELOG.md`](CHANGELOG.md)。

### 三端能力对照

同一份引擎、同一份配置模型。能力按「这件事在该端能否成立」分配，做不到的不放开关。

| 能力 | 桌面 | Web 控制台 | Android |
|---|---|---|---|
| 抓取公开源 / 导入订阅 | 有 | 有 | 有 |
| 订阅导出（8 种格式） | 有 | 有 | — |
| 分发（把本机节点池当订阅给同一网络的设备） | 有（含二维码） | 有（含二维码） | — |
| 订阅用量 / 到期 | 有 | 有 | 有 |
| 出口自检（Google / YouTube / Facebook / GitHub） | 有 | 有 | 有 |
| 节点列表筛选 / 排序 / 分页 / 批量验证 | 有 | 有 | 有 |
| 选路方式（自动 / 延迟最低 / 锁定） | 有 | 有 | 有 |
| 分流（智能 / 全局 / 直连） | 有 | 有 | 有 |
| 系统代理 | 有（接管 Windows 系统代理） | — | 等价物是系统 VPN 服务 |

「分发」与订阅导出只在桌面与 Web 出现。这两件事的前提是一台地址固定、长期在线的机器；
手机走移动网络、地址随网络变化、进程随时可能被系统回收，把手机当订阅源会得到一个能生成、但连不上的地址。
Android 端因此只做订阅的取用方。

## 术语

同一概念在各端只有一个叫法，口径由 [`docs/03-视觉与文案.md`](docs/03-视觉与文案.md) 定义，`tests/test_glossary.py` 自动校验。

| 叫法 | 指什么 | 不要叫 |
| --- | --- | --- |
| 本地代理 | 本机供其它程序使用的入口 `127.0.0.1:8888` | 本机代理、监听端口 |
| 系统代理 | 本机所有程序都经 Relay 转发（改 Windows 的系统代理设置） | 全机代理、整机代理、全局代理 |
| 出口 | 实际转发流量的那台节点 | 上游 |
| 节点池 | 所有节点的集合 | 代理池 |
| 选路方式 | 自动 / 延迟最低 / 锁定 | 策略、调度、最快（该档只按延迟挑，不看吞吐） |
| 分流 | 智能 / 全局 / 直连 | 模式（单说「模式」分不清是哪一层）、智能模式 |
| 隐私 | 全部加密 / 智能 / 直连 | 加密模式 |
| 锁定 / 解锁 | 把出口固定在某个节点 / 放开 | 锁定出口、解除锁定（作按钮名） |
| 公开源 / 订阅源 | 公开抓取站点 / 使用者自带的订阅链接 | 抓取源、节点源、机场 |
| 可用 | 隧道内已读到目标站 TLS 响应 | 成功、在线 |

## Relay Desktop（Windows 桌面版）

Python + tkinter。抓取、验证、转发、订阅导出、Web 控制台在同一份源码里。

### 运行

解压 `Relay-win64.zip` 后运行 `Relay.exe`。包内已带 `bin\sing-box.exe`，无需另装 Python 或依赖。

首次启动会监听 `127.0.0.1:8888`。点「快速开始」抓取并验证节点后，把浏览器代理指向该地址即可使用；
点顶栏「系统代理」则整机生效。

从源码运行：

```bash
pip install -r requirements.txt
python main.py
```

### 功能

- **代理抓取**：内置 31 个公开源（22 个明文列表 + 9 个订阅源），其中 27 个带 GitHub 镜像回退；抓取后按地址与端口卫生规则过筛，抓取状态实时回显
- **协议转发**：HTTP / HTTPS / SOCKS4 / SOCKS4a / SOCKS5，以及 SS / VMess / VLESS / Trojan（经外接内核）
- **订阅解析**：Base64 整体解码、逐行分享链接（`ss://` `vmess://` `vless://` `trojan://`）、Clash / sing-box 配置
- **节点验证**：TCP 连通、CONNECT 隧道、TLS 证书校验、测速；判定「可用」需在隧道内读到目标站 TLS 响应
- **本地代理**：默认 `127.0.0.1:8888`，出口失效自动切换，可锁定出口
- **分流**：智能 / 全局 / 直连三档，国内直连、海外走代理
- **系统代理**：接管 Windows 系统代理，两阶段提交、必达恢复、异常崩溃前自动还原
- **导入导出**：JSON / CSV / TXT，加密节点导出为分享链接
- **订阅导出**：`/sub?target=` 生成 Clash(mihomo) / Surge / Surfboard / Quantumult X / Shadowrocket / v2rayN / Hiddify(sing-box) / 分享链接八种格式，只导出已验证节点并按评分排序
- **分发**：把本机节点池作为订阅提供给同一网络的设备，独立钥匙（`sub_key`）、开关与轮换，与控制台口令互不复用
- **出口自检**：经本软件实际打开 Google / YouTube / Facebook / GitHub，逐站给出状态码、字节数、耗时与页面标题，可保存为 JSON
- **状态看板**：`127.0.0.1:8888` 直接打开，含节点池健康度、候选前 5、最近请求与订阅地址
- **控制台**：`127.0.0.1:8888/ui`（根路径同页），总览 / 节点 / 网页 / 分发 / 导入 / 智能体 / 扩展 / 插件八个视图，深浅主题、搜索筛选排序分页、批量验证导出、拖拽导入、订阅预览与二维码、插件热插拔
- **自备订阅**：`relayctl feeds add <url>` 或控制台接入已有订阅（Clash / V2Ray / sing-box / Surge / Quantumult X），URL 脱敏保存，用量与到期取自订阅响应头
- **隐私模式**：`encrypt-all`（默认，全部经加密节点，不做明文兜底）/ `smart`（国内直连）/ `direct`
- **持久化**：测量结果分类型计时（可用 10 分钟 / 延迟 30 分钟 / 速度 24 小时），选路方式重启沿用
- **后台保活**：看门狗 20 秒体检（服务存活 / 系统代理指向 / 外部改动 / 出口连续失败）；关窗收进托盘（托盘不可用时退到任务栏），`Ctrl+Q` 退出；全局唤回键默认 `Ctrl+Alt+R`，可在「配置 · 启动与键盘」改键或停用
- **启动与隐私**：开机自启（只写当前用户启动项）、启动直接进通知区、任务栏与 Alt+Tab 不出现按钮，三项都在「配置 · 启动与键盘」里开关，状态来自读回而非界面自述
- **插件化内核**：`core/kernel.py` 的 effect 可回滚，插件可装、可卸、可重载，卸载时清理它注册的路由与副作用

### 面向脚本与 Agent

```bash
python -m relayctl doctor                 # 自检：为什么不能用了
Relay.exe --selftest --json out.json      # 出口自检，结果留档
python -m relayctl fetch https://x.com --raw
python -m relayctl sub --target clash --top 5
python -m relayctl mcp                    # MCP stdio
python -m relayctl serve --port 8888      # 无界面常驻
python cloud_serve.py                     # 服务端入口：监听 $PORT，读 .cloud-data/
```

- **MCP**：4 个只读工具 + 3 个 resource，带 `annotations` 与 `outputSchema`
- **HTTP**：`/api/v1/health`（探针）、`/api/v1/openapi.json`（自描述）、`/api/v1/meta`、`/api/agent/fetch?url=`
- **Web**：`/go?url=` 经节点访问受限页面，`/pac` 供浏览器自动代理，`/api/feeds` 管理自备订阅
- **节点包**：Ed25519 签名的 `relay.bundle.v1`，`/api/v1/federation/bundle` 导出，`/exchange` 验签合并

### 控制台

```bash
python -m console --demo            # 演示数据（48 个节点），只看界面
python -m console --port 8765       # 独立起控制台，读本地数据目录
```

桌面版启动本地代理后，主界面「控制台」按钮打开 `http://127.0.0.1:<端口>/`，与代理共用同一端口。
同一端口既服务控制台又转出流量，按 Host 区分：发给本机的请求进控制台，其余照常转发。

### 数据源分布

| 类别 | 解析方式 | 数量 |
|------|----------|------|
| 明文列表（`plain`） | 按行 `ip:port` 或 `scheme://ip:port` | 27 |
| 订阅源（`auto`） | 自动识别 Clash YAML / sing-box JSON / Base64 / 分享链接 | 9 |

协议分布：HTTP 11、SOCKS5 8、SOCKS4 5、HTTPS 3、订阅源 9（协议由内容决定）。

### 最近三版

当前桌面版 **v3.17.15**。逐版细节见 [`CHANGELOG.md`](CHANGELOG.md)。

| 版本 | 主要变化 |
|---|---|
| v3.17.15 | Android 节点菜单按生命周期收口：「一键找可用」顶栏已有常驻入口，菜单不再重复；「分批探测」与「验证待测」同属待测探测，合并为一档并清掉死代码；链路自检、批量测速、导出口径按真实实现改写。四端验证范围命名收口：filtered 统一叫「重测当前列表」，Web 验证待测 scope 对齐 pending，重测当前列表补齐国家筛选字段，能力矩阵据实登记 |
| v3.17.14 | 快捷键与开机自启收进「配置 · 启动与键盘」：全局唤回键可改可停、注册失败说明原因；开机自启写当前用户启动项并读回校验；可设启动直接进通知区、任务栏与 Alt+Tab 不出现按钮。修掉键位表与快捷站点清单共用 `settings["shortcuts"]` 导致改键后站点消失、有站点时改键不生效 |
| v3.17.13 | 结构描边与分隔线分成两级（控件边界看得见、分隔线仍轻），像素尺寸随界面缩放换算（200% 下描边仍是完整一条），禁用态按按钮形态分档（工具类只降文字不再加框），关窗瞬间的延迟回调不再摸已销毁控件 |
| v3.17.12 | 圆角按钮改用精确多边形成边（禁用态描边不再只剩顶上一线），顶栏先扣分隔线再装控件（底边描边不被切），工具条分组改用留白不再画与边框同色的竖线 |
| v3.17.11 | 卡面只报判定站点，其余站点证据移入长按；修掉超时连锁取消导致所有按钮失灵、主机名解析无时限导致验证永不结束、进度按 await 顺序上报导致停在 0/N |
| v3.17.10 | 加减按钮按住连加，并发上限 64 的由来写进说明；桌面「验证与选路」补同时探测的节点，`core/ready.py` 去掉写死的 16 与 32；ViewModel 回退值改引 PrefRange |
| v3.17.9 | 数值设置的范围与默认值收成一处（`PrefRange`），「同时探测的节点」上限提到内核并发的 64 并在「找可用」里真正生效；修掉延迟上限、速度下限、复测间隔、需要几个四处界面与判定不一致，步进到端点即落底 |
| v3.17.8 | 安卓日志页改逐行 LazyColumn、日志流式尾读、崩溃去重；站点名只由实测证据推导，失败的探测不再记为可达；设置页两个「并发」改名，「候选节点数」移进高级，日志页去掉与三页重复的「诊断报告」|
| v3.17.7 | 安卓下拉刷新改贴顶 2dp 跟手细线（原先的容器在深色主题下是压在搜索框上的黑块），卡面只留延迟与实测速度、失败次数移到长按操作单，名称行收成一句灰字；锁定出口后维持线程只复测不换节点；桌面 Ctrl+Q 进快捷键表，可改可见 |
| v3.17.6 | 安卓节点条：速度只报实测下载（延迟不再推导「快」），站点可达写全名，仅 HTTP 节点如实标「仅 HTTP 明文」，订阅名里的方括号标签摘成 chip 并统一中西文间距，失败原因类别码译成中文 |
| v3.17.5 | 抓取前置三道筛（保留地址、端口越界、单主机端口超 64 整台剔除），源按连续失败与内容指纹分四态并可单源重试，内置源 36 降到 31；对话框按内容算高度；右键悬停改浅底；无可用出口时控制台照常打开 |
| v3.17.3 | 验证范围收成四档、四端同名：验证待测 / 重测当前列表 / 全部重测 / 重验失败；清理失效改读设置里的最大失败次数；分批探测结束不再静默删节点 |
| v3.17.2 | 悬停不再画下划线：侧栏署名改用浅底色与字色表示可点，文字级链接同一套反馈；生成物同步测试改判生成器的幂等性，不再要求先提交才能跑测试 |
| v3.17.1 | 指向自身的链接统一走路径形式（`/go/<base64>`、`/go/raw/<base64>`）：发布网关既拦 query 里值为完整 URL 的参数、又校验每个请求的凭据，而 HTML 改写出的每个资源链接原本两样都缺，公网下表现为正文一片空白；凭据转义只做一次，避免 `&amp;amp;` 把参数名污染成 `amp;sharecode`；取数降级链补上「GET + 参数名不变」的 `?url=<base64>` 一级 |
| v3.17.0 | 公网部署下目标 URL 增加四种传法（`?q=` / `?u=` / `?target=` / `?url_b64=` / `?url=okx:` 与请求头），并新增 `POST /api/agent/fetch` 走请求体，避开发布网关对 `?url=` 的本地 DNS 误判；握手并发按节点隔离、出口自检改串行并用同入口端口复核，节点探测支持按业务口径的 `test_url`；控制台按 `deployment` 字段区分桌面与公网两种形态，公网部署给出公网订阅地址；`node` / `strict_exit` / `drift` 与订阅的 `mode` / `domains` / `all` / `limit` / `controller` 在 HTTP、CLI、MCP 三端同名同义 |
| v3.16.1 | 删除类操作改报全库条数并先确认；桌面清理失效保留未检测与已锁定节点 |
| v3.16.0 | 能力名收敛成「导出订阅 / 对外供应」两件事；安卓「数据源」统一改称「公开源」；可用口径补上证书可信，证书异常单列一档 |
| v3.15.1 | 订阅的用量与到期拆成两行两列，日期不再被省略号砍掉 |
| v3.14.0 | 首页节点数改全库计数；订阅行动作收进「⋯」菜单，地址与用量不再被挤断，停用也能刷新；到期写成具体日期；安卓与 Web 的写死色值改令牌并加守卫 |
| v3.13.0 | 按钮配色与可点状态收成一份设计规格（`assets/design/ui-states.json`），生成桌面、Web、Android 三端代码；点不动统一透明底加描边加弱化文字并给原因；清掉按钮文字前的空图标占位；文档补按钮语义与状态一节 |
| v3.12.17 | 弹窗里「编辑选中 / 删除选中 / 测试选中 / 刷新选中 / 上移 / 下移」接选中态，没选中即置灰并说明；进度条按进行中 / 完成 / 出错 / 闲置四色；翻页到边界置灰；控制台未启动时置灰；菜单禁用项用弱化文字；清掉两处写死色值 |
| v3.12.16 | 桌面按钮改成「动作性质 + 此刻状态」两张维度：能点按性质配色，不能点转灰底描边并说明原因；恢复不再用危险红，直连时不可点；系统代理开关按生效状态着色；补悬停与按下反馈 |
| v3.12.15 | 供应钥匙只读、写操作必须控制台口令（平台分享码默认也只读）；节点判死按取数链路复核一次，不再出现「面板说不可用、实际能用」；按节点统计握手失败并自动降权；订阅分享面板的读接口对只读访客放行；修复跳转成环取数返回 None、批量验证端口段与连坐 |
| v3.12.14 | 修复测报告剩余问题：默认跟随 3xx 重定向（此前"成功但没内容"）；上游 4xx/5xx 与代理故障分层（`failure_kind`）；明文 HTTP 不再被强制 TLS 握手；节点验证与取数走同一条链路；`/api/nodes/check` 支持重验失败节点与强制重验；节点显示实测出口 IP 与地域存疑；三把凭据分层（sharecode / sub_key / token），显式错误凭据直接 403；订阅链接以请求头实际端口为准，只监听回环时不再给局域网死链 |
| v3.12.11 | 修「验证/重测必崩」：表头统计把筛选结果的 `(索引, 节点)` 当节点用；修「本次总量」被源个数覆盖导致只留 36 条；流量行不再把加法念给用户；抓取结束给读到 → 去重 → 入池 → 新增全场漏斗；界面错误只报一句人话 |
| v3.12.10 | 本地代理改为「有可用出口才起监听」，没有出口写「待启动」且不占端口；验证出可用节点后自动补起；`_ensure_online` 先看出口再改系统代理 |
| v3.12.9 | 数据源统计四态恒等（正常 + 失败 + 未测 = 源数）、失败带原因、条数改为源内条数并标「采用 N」、内置源只可停用、单源测试与清理失效；安卓 AUTO 解析补齐 Clash/sing-box/Base64 分流 |
| v3.12.8 | 节点池上限跟随「本次总量」（原写死 1500，抓 3000 也被砍回 1500）；新增 `ProxyInfo.regionCode()` 作为唯一地区口径，列表/筛选取同一函数并在字段为空时按节点名推断，国家选择器只列库内真实地区 |
| v3.12.7 | 数字口径整治：流量计数收敛为单一记账点，请求 = 经代理 + 直连 + 失败 + 控制台恒成立；节点池分档改为互斥（证书异常与不可用不再重复计数）；安卓节点页标题走 SQL 聚合的全库可用数，底部标「筛选后 / 库内」双分母；「全部重测」按筛选全集而非当前页；字节单位四端统一 KiB/MiB/GiB |
| v3.12.6 | 找可用不再按固定条数取样：先测 480 条起步样本，够数即停，不够翻倍扩样直到候选全量（桌面与安卓同口径），结论如实写成「候选 N 条已全部测完，仍无节点满足」；设置页讲明覆盖口径受抓取数量限制、不受并发源数影响 |
| v3.12.5 | 速度与证书两列走内核实测：经内核 socks 用 curl 取状态码、字节、证书校验码，速度列不再整列未测得、证书列不再整列「—」；「启动本地代理 / 快速开始 / 锁定节点」统一为接通语义（监听 + 可用出口 + 系统代理），诊断里如实标注浏览器此刻是否经过本软件 |
| v3.12.4 | 「快速开始」遵守检测范围：自备订阅节点只验待测，10 分钟内测过且仍可用的直接复用，不再每次全量重测 |
| v3.12.3 | 局域网监听不再打断本机网络：本机自检、看门狗、系统代理一律改用 127.0.0.1，本机来源免口令；锁定出口不被自检偷偷换掉；监听与设置不一致时自动重开；Windows 控制台中文不再崩 |
| v3.12.2 | 「打开」链接落到 404 白页与只读页误跳转一并修好；Web 端打开记录可清除；主题图标换掉日月形；抓取量三项可配（桌面与安卓）并接线；安卓补「验证待测 / 全部重测」两档；关窗真正收进通知区；「全机代理」统一改称「系统代理」 |
| v3.12.1 | 修启动时可能结束非本程序进程导致桌面消失：窗口标题命中后必须核对属主镜像；系统外壳进程列入禁止名单；单实例互斥量改用保存的错误码；DPI 感知移到建窗之前 |
| v3.12.0 | 文案与实现对齐：桌面「分发」补二维码；选路方式「最快」改名「延迟最低」；关窗落点文案与实际行为一致；Android「建议直连应用」只报本机已安装数量，读不到时说明原因与出路；Web 订阅表补用量列 |
| v3.11.0 | 设置项全部接线：连接超时、延迟与速度门槛、最大失败次数同时作用于验证与选路；「慢不等于不通」两端统一判据；Web 错误提示与移动端布局修正 |

## 测试

```bash
pip install -r requirements-dev.txt
pytest -q      # 单元测试：协议解析、转发握手、验证、存储、锁定、跨端一致性
ruff check .   # 静态检查
```

CI 见 `.github/workflows/ci.yml`，包含 Python 检查与 Android 构建。

### 打包

```powershell
powershell -ExecutionPolicy Bypass -File build.ps1 portable   # onedir 绿色版
powershell -ExecutionPolicy Bypass -File build.ps1 installer  # 单文件 exe
```

正式发布包由 CI 构建：`Actions → Windows portable build → Run workflow`，在 `windows-latest` 上运行 PyInstaller 并带上 `bin/sing-box.exe`，产物为 zip。

### 技术栈

Python 3.10+ / tkinter / requests / beautifulsoup4 / cryptography / PyInstaller

## Relay Android

Kotlin + Compose。抓取、验证、一键连接 VPN；加密节点经 libbox 内核转发。

- **代理抓取**：内置 31 个公开源（与桌面同一份配置），自动去重并按同一套卫生规则过筛
- **分层验证**：TCP 连通、HTTP、HTTPS 站点标记，跳过有效期内已测节点，并发数可调
- **一键连接**：明文节点走内建 VPN 隧道，加密节点经 sing-box（libbox）转发
- **流量统计**：实时速度与累计流量
- **分流**：国内直连、海外走代理，可指定直连应用
- **导入**：订阅解析、二维码扫描、分享链接
- **签名**：release APK 使用独立 keystore（不入库）

技术栈：Kotlin + Jetpack Compose（Material 3）、Room + DataStore、VpnService + libbox、OkHttp。

构建：

```bash
# 1) 构建 libbox 内核 AAR（需 Go 1.23+ 与 Android NDK 26，产物不入库）
bash android/scripts/build-libbox.sh

# 2) 构建 APK（需 JDK 17 + Android SDK）
cd android && ./gradlew assembleRelease
# 输出 app/build/outputs/apk/release/app-release.apk
```

CI 中由 GitHub Actions 执行上述两步。

## 项目结构

```
.
├── android/              # Android 客户端
│   ├── app/src/main/     # Kotlin 源码
│   ├── scripts/          # libbox 内核构建脚本
│   └── build.gradle.kts
├── core/                 # 桌面端核心：抓取 / 验证 / 转发 / 协议 / 存储
│   ├── protocols/        # SS / VMess / VLESS / Trojan 实现
│   ├── fetcher.py        # 多源并发抓取与镜像回退
│   ├── checker.py        # 验证与测速
│   ├── local_proxy.py    # 本地代理服务器与系统代理管理
│   └── store.py          # 节点池持久化
├── data/                 # 内置数据源与运行时文件
├── tests/                # pytest
├── ui/                   # 桌面界面（tkinter）：style 组件、actions 判定表、dialogs、tokens/state_spec 生成物
├── console/              # Web 控制台（api/ 服务层、plugins/ 能力插件、web/ 前端）
├── relayctl/             # 命令行与 MCP stdio
├── assets/design/        # 设计源：tokens.json（颜色/字号）+ ui-states.json（按钮语义与状态）
├── assets/icons/         # 图标源（svg，四端复用）
├── deploy/               # 服务器部署脚本与清单（DEPLOY.md / verify.sh）
├── tools/gen_tokens.py   # 生成各端令牌与图标产物
├── bin/sing-box          # 外接内核（可选，存在即启用）
├── skills/relay-proxy/   # Agent Skill
├── docs/                 # 六篇文档（见 docs/README.md）
├── .github/workflows/    # CI
├── config.py             # 全局配置与常量
├── main.py               # 桌面端入口
├── cloud_serve.py        # 服务端入口（无 GUI）
└── README.md
```

## 外接内核

自研 Python 协议栈与真实服务端不互通（各家服务端对同一协议的细节实现不一致），加密协议交给内核：

```bash
# bin/sing-box 存在即自动可用，也可用 RELAY_SINGBOX 指定路径
python -m relayctl engine                      # 查看内核状态
python -m relayctl engine start <节点id>        # 用指定节点启动
python -m relayctl engine stop
```

覆盖 ss / vmess / vless（含 REALITY、uTLS、ws、grpc）/ trojan / hysteria2 / tuic。
启动前先用内核自身的 `check` 校验配置，失败时带原始报错返回。

## 新增一个能力

能力定义在 `core/capabilities.py` 的注册表里，注册一次，HTTP / CLI / MCP / Web 控制台四面同时生效：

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
python -m relayctl cap list          # 全部能力（当前 26 项）
python -m relayctl events            # SSE 事件流
```

控制台「扩展」页不为任何功能写专属代码：面板由 `/api/v1/ui/manifest` 描述，前端用通用渲染器画 `stats / bars / table / list / code` 五种块。详见 [`docs/01-架构与实现.md`](docs/01-架构与实现.md)。

## 许可证

[GPL-3.0](LICENSE) © 2026 知行工作室 · [https://w3b.pub/](https://w3b.pub/) · support@w3b.pub
