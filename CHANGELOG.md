# 更新日志

按版本倒序。只详写当前这一代实现（3.7.7 起）为什么长成这样；更早的版本已经没有对应的可用产物，压成一行索引，写全只会让人读到过时的结论。

## v3.8.2
这一版没有一个新按钮，全部是「不该出的事故」的堵口。

### 1. 局域网开放代理：拒绝启动，而不是默默开
`LocalProxyServer` 绑 `0.0.0.0` 却没设口令时，同网段任何人都能把本机当跳板——
而且他们走的是你的节点池。现在这种组合直接抛 `PermissionError` 拒绝启动，
文案写清原因（要对外就用 `relayctl serve --host 0.0.0.0 --token …`，或设 `auth_token`）。
回环地址不受影响，本机自用仍是零配置。

### 2. 抓取默认校验证书，降级要留痕
原来所有抓取一律 `verify=False`：中间人能把清单里的 IP 换成自己的，让这些 IP
直接成为你的出口。现在默认 `verify=True`，只有证书链本身不可信（`SSLError`）才降级重试一次，
并把降级的主机记进 `INSECURE_FALLBACKS`，诊断里看得到是哪一家。
订阅地址的抓取本来就走 `urllib` 的默认校验，未受影响。

### 3. 静态资源不再靠 startswith 判断越界
`/ui` 的静态文件路径用 `startswith(WEB_DIR)` 判越界，`/web` 与 `/webX` 前缀相同被判成「在目录内」。
改 `os.path.commonpath` 精确比较，`..` 与同前缀目录都读不出来。

### 4. 界面不再因为切内核而假死
一键流程结束时在 **Tk 主线程**里同步等内核切换（最多 6 秒），这几秒窗口是死的，
Windows 会给标题栏加「未响应」——3.7.2 修过一次同类问题，这一处是回归。
现在切内核一律丢到后台线程；`ENGINE.start` 由 `_engine_lock` 串行，
两个线程同时要求换出口时后到的复用前一个的结果，不会再各自拉起一份内核进程。

### 5. 后台线程不再直接碰控件
九处异常兜底在 worker 线程里直接调 `_set_busy`（改 Tk 控件）。Tk 只允许主线程碰控件，
这类调用多数时候「看着正常」，然后在某次重绘时崩掉。现在统一走 `_ui_async`。

### 6. 云端入口的口令不进日志
`cloud_serve.py` 原来把完整 `token` 打进 stdout。平台日志多人可见，等于公开后台入口。
现在只回显前 4 位，完整值只在 `settings.json` 里。

### 7. 文档里不存在的接口，删掉
`docs/04` 写着「`/api/v1/ports` 只读回显」，服务端从来没有这个路由。
改成 `relay.settings.local_host/port` 与 `/api/v1/meta` 的 `gateway`。
新增测试：把 README 与 docs 里所有 `/api/…` 路径拿去和真实路由表比对，对不上就红。

### 8. 防线
`tests/test_hardening.py`（8 条）：非回环无口令拒绝启动、有口令可启动、回环免口令、
静态越界 404、抓取先校验后降级、主线程不许同步切内核、切内核必须串行、
云端口令不许整串进日志。

## v3.8.0
这一版只做一件事：**把「看着能用、其实没用」的地方全部变成真的**。

### 1. 排序：三端此前都不真
| 位置 | 之前 | 现在 |
|---|---|---|
| 控制台 `relay.nodes` | 下拉有 5 个选项，后端 `_rows()` 直接忽略 `sort`，永远按评分排 | 统一走 `core/sorting.py`，5 个键全部实现 |
| 控制台 schema | 手写 `enum: ["score","latency"]`，与界面对不上 | 由 `core.sorting.SORT_KEYS` 生成，界面选项只能取真实现的键 |
| 桌面表头 | 「延迟」「速度」两列把方向写死（`reverse` 被忽略），点表头只换箭头不换顺序 | 方向一律听 `_sort_desc`；「可用」列按语义固定为可用优先、组内按延迟 |
| Android 节点页 | 同一份 `compareBy` 没有并列兜底，全部未测时排序等于原序，且没有任何说明 | 同值按地址兜底；数据不足时列表上方直说「这 35 条都还没测过延迟，顺序是原样」 |

排序规则只有一份：`core/sorting.py`。可用优先、缺数据垫底、方向可翻转、同值按 (协议, 地址, 端口) 稳定。

### 2. 假配置
- `keepTopN`（智能筛选保留 Top N）：只存不读、界面也没有入口 → 删除。
- `autoPickTopN`（连接前自动挑的候选数）：设置里能存，代码里被 `val n = 10` 写死 → 改为读用户设置。
- 新增静态防线 `tests/test_no_fake.py`（11 条）：下拉选项必须真实现、表头列必须有排序分支、每个 `SortKey` 必须有标签和 comparator、设置项必须有人读、引导文案里的按钮必须真的存在、不许有空点击与「敬请期待」式空承诺。

### 3. 视觉与四端对齐
- 设计令牌 `assets/design/tokens.json` 成为唯一来源，新增完整字阶（`display/title/body/label/caption`，含字号、字重、字距、行高），由 `tools/gen_tokens.py` 生成 `tokens.css` / `ui/tokens.py` / `Tokens.kt` / `colors.xml`；重写暗/亮两套配色（暗色底 `#0C0E12`、主色 `#7C8BFF`；亮色底 `#F5F6F8`、主色 `#3B5BDB`），语义色 success/warn/danger/info 统一。
- Android `AppTypography` 全部引用字阶令牌；桌面新增 `FONT_FAMILY` / `FONT_MONO` / `FONT_SCALE`，标题与表头按字阶取值。
- 能力注册表补齐 `relay.subshare` / `relay.subscription` / `relay.bundle` / `relay.fetch` / `relay.sources` 的 ui 面板与 mcp 映射，「对外供应订阅」第一次有了 CLI/MCP/控制台入口（此前只有一条 HTTP 路由）；`tests/test_surface_parity.py` 钉住「声明 ui 必须有块、只读能力必须四端齐、action 必须 http+cli」。

## v3.7.7
同一份 CokeCloud 订阅，Hiddify 5.9.15（开源客户端）能正常上网，Relay 不能 —— 说明差别不在节点，在**隧道怎么建**。把 Hiddify 的内核（`hiddify/hiddify-core`，`v2/config/builder.go`）和官方 SFA（`SagerNet/sing-box-for-android`，`VPNService.kt`）放在一起读，差异只有一处，但很关键：

| | Hiddify / 官方 SFA | Relay ≤3.7.6 |
|---|---|---|
| TUN 参数来源 | 内核算好，经 `openTun(TunOptions)` 交给宿主 | 宿主自己硬编码 `10.0.2.1/24`、`mtu 1400`、DNS、路由 |
| `auto_route` | `true` | `false` |
| 地址 / 路由 / DNS | 全照 `options.inet4Address` / `inet4RouteAddress` / `dnsServerAddress` | 与内核无关的第二份参数 |

宿主自己那份参数一旦和内核不一致，症状就是「隧道明明在跑，包却进不来 / 整机脱机」——而且日志里看不出谁对谁错，因为两边各自都「成功」了。

本版按成熟实现改：

1. **`tun.auto_route=true`**：地址、MTU、DNS、路由由内核算好，经 `openTun(TunOptions)` 交出来。
2. **`openTunForKernel(options)`**：宿主照单建 VpnService——`inet4Address`/`inet6Address` 逐条 `addAddress`、`options.mtu` 设 MTU、`dnsServerAddress` 逐条 `addDnsServer`、`inet4RouteAddress`/`inet6RouteAddress` 逐条 `addRoute`；只有内核没给（或给空）时才退回本机全量收口。日志记 `来源=内核 TunOptions / 地址N条 / 路由N条`，一眼能看出这次是谁定的。
3. **DNS 改 fake-ip（FlClash 的默认模式）**：国内域名照旧由阿里 DNS 真解析；其余 A/AAAA 立刻给假地址（`198.18.0.0/15` / `fc00::/18`），真实解析推迟到拨号那一刻经节点做。以前每个域名都要等一次「经节点出境的 DoH 往返」，节点一侧 DoH 被限速/干扰时所有域名一起失败，症状就是整机脱机、Android 的联网探测都过不去。
4. **内核编入 `with_clash_api`**：3.7.6 的「换出口只切 selector」要有本地控制口才成立；此前默认 tags 只有 `with_utls,with_gvisor`，缺它等于换节点还得重建隧道。

验证：生成的内核配置过 `sing-box check`，全量 pytest 与 `ruff` 全绿。

## 更早的版本（只留索引）

这些版本对应的安装包已不再提供，细节留在 git 历史里；下面每行只说明它解决了什么，避免同样的坑重踩。

| 版本 | 一句话 |
|---|---|
| v3.8.1 | 品牌与图标收成一份源（渐变方圆形 + 几何 R），ico / favicon / Android 三层自适应图标同源；14 个手写 Android 图标迁回 `assets/icons` |
| v3.7.6 | 出口改由 selector 承担，换节点只改指向不重建 TUN；配置指纹按集合计算、重复启动幂等 |
| v3.7.5 | 智能模式真正分流：CN 域名/IP 在内核直连（`geosite-cn` / `geoip-cn` 随包发布），海外才走节点 |
| v3.7.4 | 连接中禁止重载内核（真机日志 4 分钟重载 62 次），候选池改为连接时一次性部署 |
| v3.7.3 | 连接与探测分家：连接不再把内核缩成单节点，测速不再借当前出口代测，tun fd 每次重建 |
| v3.7.2 | 补上 `sniff` 让 `hijack-dns` 真正命中；域名改 DoH 经节点解析；TUN 收编 IPv6；智能模式补 Google 段；CI 签名固定 |
| v3.7.1 | 覆盖安装后由新进程接管占锁的旧进程；`libbox` 编入 `with_gvisor`；tun 入站仅在 VPN 服务运行时注入 |
| v3.7.0 | Android 弃掉自写的用户态 TCP 栈，TUN 交给 sing-box 内核（gvisor 栈）——3.6.x 修不动的根因 |
| v3.6.5 | 分层探测保留每层失败原因，区分「连不上节点」与「节点到目标站失败」 |
| v3.6.4 | 修窗口卡死、明文代理测速恒「未测得」、可用数与实际不符 |
| v3.6.3 | 原子写盘、系统代理被强杀后自愈、失败留痕、抓取可随时停止、不再弹黑色命令行窗口 |
| v3.6.2 | 节点表头与单元格对齐；「达标」改「可用」并就地解释；国家/来源可筛、可补全 |
| v3.6.1 | Android 出站 IPv4 优先，DNS 加备用上游 |
| v3.6.0 | 四端共用一套设计令牌与图标源；新增无 GUI 的服务端入口 `cloud_serve.py` |
| v3.5.1 | 文档 15 篇收成 6 篇，三端能力对照进 README |
| v3.5.0 | 桌面端补齐「对外供应」：把本机节点池当订阅给出去 |
| v3.4.0 | 订阅导出补齐，出口自检与快筛改 POST |
| v3.3.36 | 错误码映射纠正（409/404 不再一律变 400），抓取源改部分更新 |
| v3.3.35 | 能力描述统一成「做什么，得到什么」，控制台扩展页文案取自插件自述 |
| v3.3.34 | 「来源」补齐成三端同等能力，文案去掉易误判的措辞 |
| v3.3.28 ~ v3.3.33 | 一批收口小修：锁定节点真正生效、署名与标题统一、一键流程清单可编辑、订阅二维码用可达地址、自动保存不再覆盖他人写入 |
