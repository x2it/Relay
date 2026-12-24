# Relay · 免费代理工具箱

[![CI](https://github.com/x2it/Relay/actions/workflows/ci.yml/badge.svg)](https://github.com/x2it/Relay/actions/workflows/ci.yml)
![Version](https://img.shields.io/github/v/release/x2it/Relay)
![License](https://img.shields.io/badge/License-GPL--3.0-blue.svg)

免费代理工具箱：一键抓取、多级验证、转发公开代理与加密节点。Windows 桌面版 + Android 版，极简极客视觉，知行工作室出品。

**Relay** is a free proxy toolbox with a Windows desktop edition (Python + tkinter) and an Android edition (Kotlin + Compose). It fetches public proxies from 44 open sources, validates them in layers, and forwards traffic through a local HTTP proxy or a VPN tunnel.


## 安全与合规

- 控制台默认只监听 `127.0.0.1`；绑定外部地址必须设置访问口令，否则启动即失败。
- 订阅 URL、节点 UUID/口令在界面与日志中一律脱敏（只留末 4 位），仓库内不落任何真实凭据。
- 请求记录只保留 host 与耗时，不留 path/query；无磁盘访问日志、无遥测。
- 隐私模式默认 `encrypt-all`：目标域名在节点侧解析，本地看不到你访问了什么。

完整威胁模型、日志规范与免责声明见 [`docs/06-安全与持久化.md`](docs/06-安全与持久化.md)。

> 免责声明（摘要）：本项目是网络调试与可观测性工具，请在遵守所在地法律法规与你所接入网络条款的前提下使用；
> 不提供节点售卖或账号共享，不对第三方节点作任何担保，请勿通过不可信节点传输敏感信息。

## 两个版本

| 版本 | 平台 | 路径 | 当前版本 |
|------|------|------|------|
| Relay Desktop | Windows 桌面 | 根目录 | v3.5.0 |
| Relay Android | Android | `android/` | v3.5.0（源码版本） |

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

Python + tkinter 的桌面代理工具，与 Android 版功能对齐。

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

> 当前桌面版 v3.5.0：桌面端补齐「对外供应」，三端能力对照写进 README，文档从 15 篇收成 6 篇；详见下方 v3.5.0。
> v3.4.0：新增「对外供应」（把本机节点池当订阅给出去），出口自检改 POST，控制台查询串解析修正；详见下方 v3.4.0。
> v3.3.36：错误码与来源编辑修到位，新增 `tools/smoke.py` 接口自检；详见下方 v3.3.36。
> v3.3.35：模块描述统一句式；详见下方 v3.3.35。
> v3.3.34：三端来源管理对齐（订阅源 / 抓取源可在 Web 控制台增改启停删），「达标」口径就地写明，分发页说明改写；详见下方 v3.3.34。
> v3.3.28：新增「出口真可用性自检」——打开 Google/YouTube/Facebook/GitHub 之前，先按浏览器视角在这条隧道里完成一次真实 TLS 握手；不通就自动换到已验证可用节点再打开浏览器，不再出现「显示已连接但浏览器报 ERR_SSL_PROTOCOL_ERROR」。锁定节点时也会拒绝「TCP 通但建不了隧道」的节点。订阅二维码依赖 `segno`，已移入运行时依赖，并统一渲染为白底黑块，深色主题下也能扫（此前透明底在深色卡片上看不见）。节点列表的协议列走统一的展示名映射，订阅里的 hysteria2 / tuic / SSR 不再显示成生硬的小写标识。
> v3.3.28：把「一键」补全成真正的一步——点「打开 Google/YouTube/Facebook/GitHub」时，如果还没验证、没启动代理或没有达标节点，就自动验证自己导入的订阅（不再混进几万个公共节点里慢慢排队）、锁定最快达标节点、把内核出站同步到该节点，再打开浏览器；换节点后也会等内核生效再自检，不再出现"换了节点照样打不开"。列表的「HTTPS」列正式改名为「达标」（协议列里的 HTTPS 才表示协议），协议筛选项改为加密优先、明文兜底；订阅导入提示改成「可识别 / 本次新增 / 节点池合计」三段，不再让人猜两个数字为什么对不上。
> v3.5.0：这一版做的是「补齐与收口」，不加新概念。
> ① 桌面端补上「对外供应」：与 Web 分发页同一份实现（`core/subserve.py`），配置页里一行进去就是开关、三种格式的地址（可复制）、被取用次数与最近客户端、换钥匙；只监听 127.0.0.1 时就地说明「外部设备连不上，先去本地监听改 0.0.0.0」，不再让人对着一条扫不通的地址猜。
> ② 三端能力对照写进 README：哪些能力三端都有、哪些只在桌面与 Web、为什么 Android 不做「对外供应」——手机地址随网络变、进程随时被回收，当订阅源是看着能用实际连不上，所以宁可没有入口，也不放一个点了没反应的开关。
> ③ 文档从 15 篇收成 6 篇（架构与实现 / 接口与演进 / 视觉与文案 / 多端与能力对齐 / 跨端体验与验证 / 安全与持久化）：按「一件事一篇」合并，历史版本的功能清单并入落地结论，不再一个版本开一篇；全仓库 30 余处交叉引用同步改完。
> v3.4.0：这一版补上「两端都能当订阅」里缺的那一半，顺手把三处会被误当真能力的细节做实。
> ① 以前只能订阅别人：`/sub` 早就能吐 Clash / v2rayN 等 8 种格式，但没有「对外」可言——口令就是控制台口令，给出去等于把控制台一并给了。现在多一把独立钥匙 `sub_key`：开关、钥匙、用量（次数 / 最近时间 / 客户端 UA / 按格式分布，不记 IP）都在分发页「对外供应」卡片里，可一键开启、可原地轮换，旧链接换成新钥匙即失效。只设钥匙不设口令时，你自己的二维码会自动带上钥匙，不会出现「我自己的订阅地址打不开」。
> ② `/api/v1/egress`（出口自检）与 `/api/v1/quickscan`（快筛）本来是真跑几十秒网络任务的写操作，却绑在 GET 上：浏览器预取、链接预览、随手刷新都可能触发一次扫描。现在两者只认 POST，GET 直接匹配不到路由；OpenAPI 清单、文档与前端调用同步改完。
> ③ 控制台的查询串解析会把「值本身就是字符串」的入参截成第一个字符（`token=abc` 变成 `a`），直接调用接口时鉴权必然失败、参数悄悄走样。现在列表与裸字符串都按原值取。
> ④ 测试补上对外供应的守卫：无钥匙时本机可用、有钥匙时无钥匙一律 403、轮换后旧钥匙立刻失效、开关与用量如实回显、自己的预览地址带钥匙；并把配置与统计隔离到临时目录，跑测试不再改掉开发机的钥匙。
> v3.3.36：这一版是把「错误码」和「改个名字」这两处常年别扭的地方修到根上。
> ① `error_res(code, message, detail, status)` 的第三个位置是给人看的补充说明，状态码要用 `status=` 传；插件里 8 处把它当第三个参数传了，于是「这个地址已经在列表里了」本该 409、实际回 400，响应体里还多出一个 `"detail": 409`。现在 8 处全部改正，并且 `error_res` 收到整数会直接抛 TypeError——同一个坑不许再踩第二次。
> ② 抓取源的「编辑」以前必须连地址一起提交，而界面上的地址是脱敏的，等于改个名字要把地址重打一遍。现在 PATCH 支持部分更新，缺省字段沿用原值。
> ③ 来源管理不再用浏览器弹窗：新增与编辑都在清单正下方的内联表单里完成，出错就地提示、填过的内容不丢，编辑时地址留空即「不改地址」；两个表单互斥，不会同时挂着两条半成品。
> ④ 验证方式也补了一环：`python tools/smoke.py` 把控制台所有不带参数的 GET 接口一次扫完（以回环地址为对端，和真实浏览器一致），报出 5xx、401 与抛异常的路由；`tests/test_console_smoke.py` 把同一件事固化成回归守卫，插件忘写 `apply`、忘了把校验失败转成可读响应，都会当场失败。
> ⑤ 顺手修掉测试之间互相污染的老毛病：能力注册表是进程级单例，同一进程里建第二个 console 应用会因「能力已存在」装不上插件、接口整片 404。现在注册表按用例隔离，插件改为动态取注册表而不是在导入时抓一个别名。
> v3.3.35：把每个模块的描述改写成同一句式——「做什么，得到什么」，不再是一串功能词堆在一起、各自一套标点。改的是控制台「扩展」页里每条能力脚底下那行字，也是插件自述的唯一来源：例如「管理公开节点来源：新增、编辑、启停、删除，与桌面端共用一份配置」→「公开节点来源台账，可增删改与启停，与桌面端同一份」；「一个模块注册一次，HTTP / CLI / MCP / 控制台四处自动生效」→「模块注册一次，HTTP、CLI、MCP 与控制台同时生效」。导入页两张卡片的副标题同步收口：「你自己买的机场订阅，地址只落本机」→「导入你自己的订阅，地址只留本机」，「公开节点来源，与桌面端同一份配置」→「公开节点来源台账，与桌面端同一份」。顺带统一了分隔符号：列举一律用顿号，斜杠只留给真正的二选一，冒号不再用来切功能清单。
> v3.3.34：把「来源」补齐成三端同等的能力，并把文案里最容易让人误判的地方说清楚。
> ① Web 控制台此前只有后端接口、没有界面：订阅源只能靠命令行改，抓取源（公开节点来源）整块缺位。现在「导入」页上半部就是两张清单——订阅源与抓取源，各自可新增、改名改址、启停、删除，并显示节点数 / 最后抓取结果；订阅地址一律脱敏展示，token 不出进程；抓取源与桌面端读写同一份 `sources.json`，不另起一套模型。
> ② 「达标」这个口径被追问过两次「是不是能打开任意网页」，所以在概览卡片脚下常驻一句「能建 HTTPS 隧道（以 Google 为例）」，桌面「关于」里也写明：达标 = 能对 www.google.com:443 建 CONNECT 隧道，具体某站能否打开看「出口自检」。
> ③ 分发页原先那段加粗的「做不到的部分说清楚」读起来像免责声明，改成正常语速的一句说明：订阅里固化的是「只导出已验证节点 + 按评分排序 + url-test 组」，第三方客户端会自己重测，拿不到 Relay 的实时选优。
> ④ 顺带修掉两处会误导人的实现细节：`POST /api/feeds/toggle` 只认查询串，Web 按 JSON 体调用会静默不生效，现在两种入参都收；前端路由交叉校验测试原来只认 `router.add("GET", "…")` 这种字面量写法，插件里成批注册的元组表会被误报成「前端调用未注册」，已修正识别方式。
> v3.3.33：把「锁定节点」做成真的生效——以前它只改内存里的一个指针：锁的节点没验过隧道（TCP 通、CONNECT 建不起来）、内核还指着上一个节点、下次启动选路又回到自动，于是出现「我锁了那个 IP 却打不开 Google，点一键流程反而打开了」。现在锁定统一走 `core/selection.py`：先直连该节点做一次 TLS 握手，过了才锁；锁完立刻把 sing-box 切过去，再从本地代理端口做一次浏览器视角的自检，任一步失败就回滚到上一个出口。桌面右键、Web 控制台、API 选路共用这一份实现，菜单里语义重复的「设为当前上游」已合并删除；一键流程与「打开站点」也不再偷偷换掉你锁的节点，换掉会明说。测速同样收敛成一份实现（`core/speedtest.py`）：取样从 2 MB 降到 256 KB、下载源失败自动换下一个，速度列不再是整列空白；测不出时显示「未测得」而不是看着像没做的「—」。订阅源补齐「编辑」：改名不动节点，换地址按新来源重算并清掉旧的刷新结论，桌面、Web（`PATCH /api/feeds`）、Android 三端同一语义——以前机场换域名只能删了重加，启用状态和命名全丢。提示也收敛了：验证/抓取这类长任务的提示走 `ui/notify.py`，同一时刻只留一个模态提示、同类消息去重，连续报错不再叠出一串窗口要人挨个点，验证本身也加了重入保护（连点不会起两轮）。
>
> v3.3.32：一键流程里「打开 …」那一栏从写死的四个网站变成可编辑清单（默认 Google / YouTube / Facebook / X / GitHub，X 就排在 Facebook 与 GitHub 之间），菜单底部新增「编辑快捷站点…」：改名称、改网址、删除、上移下移、恢复默认，存进设置后立即生效，清空也不会被默认值偷偷覆盖；安卓的检测目标站同步加上 X，顺序与桌面一致。顺带收掉顶栏重复：出品方只出现在窗口标题与关于卡，顶栏改成一句「一键接通 · 智能选路」，同一句也作为「关于」的定位语。对话框高度按内容算过（原先把「保存 / 取消」挤到可视区外），快捷站点菜单与版本化测试一并锁定。
> v3.3.31：把「谁做的」写清楚——窗口标题从功能描述「节点加速控制台」改为「Relay · 知行工作室（w3b.pub）」，顶栏 wordmark 后跟一个可点的出品方署名（悬停变主色、点开 https://w3b.pub/），「配置 · 关于」补上 © 2026 知行工作室 + GPL-3.0 + 源码地址，Web 控制台侧栏页脚与页面标题同步；三端只保留这一处身份署名，不再各自编一套。安卓端对齐同一轮改动：设置页「关于」加出品方署名（点开官网）、移除「匿名度」筛选（自有订阅里没有该字段，绝大多数节点是 UNKNOWN，留着等于假筛选），版本号随 3.3.31。
> v3.3.30：三处「看着能用其实不能用」的地方一起收掉。
> ①「经节点打开网页」不再改写 HTML：现代站点全是相对路径的样式与脚本，改写后就是一坨裸文本（Hugging Face / OKX / Etherscan 都是这样）。现在默认 302 到原站，由浏览器经 Relay 完整取回全部资源；本机代理没跑或没选出口时，先给一页说清楚缺什么，并保留「文本模式」作为只读兜底。
> ②节点列表去掉「匿名度」列（数据源从不提供，永远是「—」，纯占位）和与「达标」列重复的状态点列；列宽改成按窗口宽度分配（权重+最小宽度），右侧「延迟/速度」不再被挤出屏幕；斑马行底色原来和卡片完全同色（#171B21），现在拉开一档并给表头加描边，行、列都能看清，也才拖得动列宽。
> ③口径统一成「达标」：底部、节点池卡片、验证进度、快速扫描、控制台概览里不再出现「HTTPS 可用」这种和列名对不上的说法；底栏的一次性提示（「已恢复」「正在打开…」）9 秒后自动消失，不会一直挂着过期动作。
> v3.3.29：订阅二维码改成「手机真能连上」的地址——以前写死 127.0.0.1，手机扫到的是它自己的回环地址，必然导入失败。现在优先用你此刻访问控制台的主机名、否则用本机局域网 IP，二维码静区补到规范宽度、尺寸放大到 248px，深色主题下也能扫；如果当前只监听本机，二维码旁会直说「手机扫了连不上」并给一个「开启手机访问」按钮，一键切到局域网监听（自动生成访问口令），不需要时也能关回去。
> v3.3.28：修掉一个会真丢数据的写入竞态——界面在跑时，另一个入口（订阅导入、CLI、第二个实例）刚写进去的节点，会被界面的下一次自动保存覆盖成空。现在落盘前会先对一次盘：盘上有、内存里没有的节点原样补回，只有同一节点才用内存状态覆盖；用户主动删掉的节点照旧会被删。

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

### 技术栈

Python 3.10+ / tkinter / requests / beautifulsoup4 / cryptography / PyInstaller

---

## Relay Android

轻量代理应用：抓取公开代理、多级验证、一键连接 VPN 隧道，加密节点经 sing-box 内核转发。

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
├── ui/                   # 桌面版极简极客风格 UI
├── console/              # Web 控制台（api/ 服务层 · plugins/ 能力插件 · web/ 前端）
├── relayctl/             # 命令行 + MCP stdio 服务（cap/events/engine/doctor/serve…）
├── bin/sing-box          # 外接内核（可选，下载后即启用）
├── skills/relay-proxy/   # Agent Skill（给 Claw / Codex 这类智能体用）
├── docs/                 # 调研 / 架构 / 接口 / 并发 / 真实验证（见 docs/README.md）
├── .github/workflows/    # CI（Python 检查 + Android 构建）
├── config.py             # 全局配置与常量
├── main.py               # 桌面版入口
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
