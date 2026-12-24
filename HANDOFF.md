# Relay 项目交接说明（2026-12-24）

> 面向接手开发者 / 智能体。本文档记录**当前真实状态、已证实的根因、关键代码坐标、可复现的验证方法**，
> 避免重复走已排除的弯路。
>
> **PC 端接手方请先读 `PC-HANDOFF.md`**（任务、交付标准、移植清单），本文是它的证据附件。

---

## 0.0 ★★★ 真机根因已锁定（2026-12-24 14:10，v3.3.22 真机报告）

> 一句话：**我们实现 `PlatformInterface` 的方式违反了 sing-box 的契约，
> 把内核的默认接口置成了 nil，内核随即 `NetworkPause()` 暂停了全部出站。**
> 这一条同时解释了「打标 0 / 可用 0」「L1 通但 L2/L3 全灭」「连上 VPN 后网站打不开、DNS 全部解析失败」三个症状。

### 证据（真机 v3.3.22 诊断报告 + 内核日志）

设备：OPPO PHY110 / Android 17 (API 37) / arm64-v8a。

内核日志中反复出现：

```
+0800 2026-12-24 14:09:16 ERROR network: missing default interface
+0800 2026-12-24 14:11:23 ERROR network: missing default interface
```

对应 App 日志（同一时刻）：

```
14:09:16 I sing-box fleet started: 8 outbounds, vpnIndex=-1
14:09:16 D 解析 🇯🇵 日本01[直连] → <node-host> = <node-ip>
14:09:17 E 探测失败 🇭🇰 香港01[直连] reason=code:400 port=21006 | 内核: ERROR network: missing default interface
...
14:09:21 E 探测失败 🇯🇵 日本02[直连] reason=code:502 port=21004 | 内核: ERROR ... dial tcp 147.79.1.132:8443: i/o timeout
```

以及 VPN 连上之后：

```
14:10:52 W DNS resolve failed: www.google.com.
14:10:52 W DNS resolve failed: sgshort.wechat.com.        ← 一秒内 13 条
14:10:52 E VPN start failed: read failed: EBADF (Bad file descriptor)
```

### 根因链（sing-box v1.14.3 源码级证据）

1. `route/network.go:497`：
   ```go
   defaultInterface := r.interfaceMonitor.DefaultInterface()
   if defaultInterface == nil {
       r.pauseManager.NetworkPause()      // ← 暂停整个路由网络！
       r.logger.Error("missing default interface")
       return
   }
   ```
2. `experimental/libbox/monitor.go::updateDefaultInterface`：
   ```go
   if interfaceIndex32 == -1 {
       m.defaultInterface = nil            // ← index=-1 直接把默认接口置空
       ...
   }
   newInterface, err := m.networkManager.InterfaceFinder().ByIndex(int(interfaceIndex32))
   ```
   → **`index=-1` = 内核默认接口置 nil = 全部出站被暂停**；
   `ByIndex` 找不到该 index 同样拿不到默认接口。

3. 我们的旧实现（`SingBoxManager.RelayPlatform`）正好踩中：
   ```kotlin
   // 旧：取不到 index 就传 -1
   val javaIface = runCatching { java.net.NetworkInterface.getByName(name) }.getOrNull()
   runCatching { l.updateDefaultInterface(name, javaIface?.index ?: -1, false, false) }
   ```
   - `NetworkInterface.getByName()` 在 Android 上**经常返回 null**（Java 层接口枚举受限）→ index=-1 → 内核置空；
   - `cm.activeNetwork` 在我们自己的 VPN 起来后**就是 VPN 网络** → `interfaceName` 是我们自己的 TUN 名 → Java 层查不到 → index=-1；
   - 上报是 `mainHandler.post` **异步**的，而内核在 `startDefaultInterfaceMonitor` 返回后立刻就要用默认接口 → 竞态窗口内默认接口为 nil。

4. 同时 `getInterfaces()` 里 `javaIfaces.firstOrNull { it.name == name } ?: continue`
   会把「Java 层枚举不到」的接口整个**踢出内核接口列表** →
   内核按 index 找不到 → 同样拿不到默认接口。

> 对照 **SFA**（`sing-box-for-android`，`bg/DefaultNetworkMonitor.kt`）：
> 它排除 VPN 网络（`takeUnless(::isVPN)`）、取不到 index 时**重试 10 次**、
> **绝不传 -1**。我们三条全错。

### v3.3.23 修复清单（本轮）

| # | 问题 | 修法 | 文件 |
|---|---|---|---|
| 1 | 上报 index=-1 → 内核置空默认接口 → NetworkPause | 拿不到 index 时用**稳定合成值**（`abs(name.hashCode())%100000+1000`），**永不传 -1**；`getInterfaces()` 用同一规则产出 index | `SingBoxManager.RelayPlatform` |
| 2 | `activeNetwork` 是我们自己的 VPN 网络 | 排除 `TRANSPORT_VPN`；退而求其次找一条非 VPN 且有 INTERNET 能力的网络 | 同上 |
| 3 | 上报异步，与内核启动竞态 | `startDefaultInterfaceMonitor` 里**同步**上报一次当前默认网络 | 同上 |
| 4 | `getInterfaces()` 把接口踢出内核列表 | 不再 `continue` 丢弃接口；地址拿不到时用 `LinkProperties.linkAddresses` 兜底 | 同上 |
| 5 | `findConnectionOwner` 抛异常 → 每条连接刷一条错误 | Android Q+ 用 `ConnectivityManager.getConnectionOwnerUid`；查不到返回空 owner，**不抛异常** | 同上 |
| 6 | **有效节点因历史失败 + 30 分钟 TTL 被跳过，从未被真机测过** | 「找可用」对**加密节点强制重测**（不受 TTL 限制） | `ReadyFinder.findReady` |
| 7 | 分批探测每批都 reload 内核 → 反复重启、打断 VPN、抹掉前几批日志 | 批次大小改为 `MAX_FLEET_NODES`（一次全部常驻，只 reload 一次） | `ReadyFinder` |
| 8 | 诊断报告里 `filesDir 可写` 判断写反（createNewFile 后 delete 再 exists 恒为 false） | 改用 `createNewFile()` 的返回值 | `SingBoxManager.envSnapshot` |
| 9 | TUN 读取 EBADF 无从判断成因 | 读失败时记录异常原文 + fd 有效状态；v3.3.24 进一步把关闭 fd 引发的 EBADF 视为正常停止 | `ProxyVpnService.runTunLoop` |
| 10 | 报告里看不到默认接口状态 | 环境快照新增「默认接口: name (index=N)」 | `SingBoxManager.envSnapshot` |

### 下一轮真机验证的判定标准

1. 内核日志里**不再出现** `ERROR network: missing default interface`；
2. 环境快照里「默认接口」不为「未上报」；
3. 「找可用」应把 **39 个加密节点全部重测**（不再只测 10 个）；
4. 付费订阅的 31 个 SS 节点应出现 `outbound/shadowsocks[n_*]` 的 httpbin 出站记录，
   并给出 `code:200`（沙箱实测 `http://httpbin.org/ip` 现在返回 200 + origin，站点本身没问题）。

### ★ 附加证据：Android 独有的 mixed 入站路径已在沙箱实测通过

PC 基线走内核 Clash API，Android 走 `OkHttp → sing-box mixed 入站 → 出站`，两者路径不同。
`python3 tools/diag/mixed_inbound_verify.py` 用真实订阅节点复现后者：

```
[优选] 490 ms 节点 #8
[入站] mixed 127.0.0.1:45137 (与 Android OkHttp 探测同路径)
[200] http://httpbin.org/ip -> { "origin": "209.33.160.105" }
[200] https://www.google.com/ -> <!doctype html>...
[内核日志] (无 ERROR)
```

结论：**L2/L3 请求格式、mixed 入站、出站配置均正确**。真机日志里所有
`code:400` / `code:502` / `DNS resolve failed` 都是 `missing default interface`
触发 `NetworkPause()` 后的连带症状，不是探测协议或订阅的问题。

---

## 0.1 v3.3.22：让诊断报告必然有信息

### 真机 v3.3.21 诊断报告实测为空

用户真机导出的 v3.3.21 诊断报告全文：

```
内核: (未初始化)
版本: 3.3.21
===== sing-box 内核日志 =====
(内核日志文件未初始化)
===== App 运行日志 =====
(无)
===== 崩溃堆栈 =====
(无)
```

**三项全空 = 没有任何可分析的信息**，这不是结论，是取证流程的缺陷。原因有三条，全部已修：

| 空项 | 根因 | v3.3.22 修法 |
|---|---|---|
| `内核: (未初始化)` | `kernelLogFile` 只在 `ensureSetup()` 里赋值，而 `ensureSetup` 只在**真正连接/找可用**时才走到 | `SingBoxManager.kernelLogPath()` 改为**未 setup 也返回预期路径**；进程启动即 `bootstrap()` |
| `(内核日志文件未初始化)` | 同上，文件从未被创建 | `bootstrap()` 里先建文件并写入 `[relay] ... libbox setup begin` 标记行 → 文件永远存在且非空 |
| `App 运行日志: (无)` | `VpnStateManager.recentLogs` 是**纯内存**环形缓冲，进程一重启就没了；而用户导出报告的时机常在「重启 App 之后」 | 新增 `AppLog`：每条日志同步写 `<filesDir>/relay-app.log`，进程重启也不丢 |

### v3.3.22 附带修掉的一个「证据销毁」级缺陷

`ensureFleet()` 旧实现在**每次 reload 前** `kernelLogFile.writeText("")` 清空内核日志。
而「找可用」是**分批**跑的（`chunked(min(concurrency, 64))`，39 节点 → 5 批），
每批都会 reload 内核 → **前 4 批的内核报错全被抹掉，最后只剩最后一批**——
而最后一批恰好是失败证据最少的一批。
→ v3.3.22 改为：**只在首次创建时清空**，之后只追加分隔行，全部历史证据保留。

### v3.3.22 全部改动清单

| 文件 | 改动 |
|---|---|
| `AppLog.kt`（新增） | 运行日志落盘（512KB 上限，保留尾部 800 行），跨进程不丢 |
| `vpn/VpnStateManager.kt` | `appendLog` 同步写盘 |
| `vpn/SingBoxManager.kt` | `bootstrap()` / `envSnapshot()` / `kernelLogPath()` 未 setup 也返回路径 / 不再清空内核日志 / 启动失败写**完整堆栈**到内核日志 / `setupError` 记录，避免重复调 Go setup |
| `FreeProxyApp.kt` | `onCreate` 里 `AppLog.init()` + `SingBoxManager.bootstrap()` |
| `ui/screens/CrashLogDialog.kt` | 诊断报告新增「环境快照」段（设备/ABI/内核 setup 状态/端口数/当前错误）；App 日志读**落盘文件**；报告为空时直接给出取证步骤提示 |
| `ui/screens/KernelSelfCheckDialog.kt`（新增） | 「内核自检」：不依赖任何节点，只回答「sing-box 内核在这台设备上能不能起来」——与依赖节点的链路自检（`SelfTestDialog`）互补 |
| `ui/screens/SettingsScreen.kt` | 新增「内核自检」入口 |
| `android/app/build.gradle.kts` | versionCode 39 / versionName 3.3.24（见 §0.0） |

### 下一步取证（给用户的话术）

1. 装 **3.3.22** → 打开 App（进程启动即写环境快照与内核 setup 结果）
2. 设置 →「内核自检」→ 看内核是否起来、报什么错
3. 节点页 → 点「找可用」→ 等它跑完
4. 设置 →「日志与诊断」→「诊断报告」→「复制」→ 发回

---

## 0.2 PC 端已实测跑通，差异 100% 在两端实现

### 基线实测（同一台机器、同一份订阅、同一批节点）

在沙箱里用 PC 端代码直接跑：

```bash
cd relay && python3 tools/diag/pc_baseline.py
```

结果（`tools/diag/pc_baseline.py` 已在包内，可直接复现）：

```
[解析] 共 39 条; 跳过 0 条
  - ss: 31
  - vless: 8
[内核] /workspace/relay/bin/sing-box   sing-box version 1.14.10
[探测] 用时 3.1s，可用 31/39
     502 ms  ss   ...:18738
     551 ms  ss   ...:21553
     613 ms  ss   ...:51007
    ... (SS 全部可用，延迟 502~2843ms)
    FAIL    vless ...:8443   (8 个 Reality 节点全部失败)
```

**结论**：
- 订阅数据正确、解析正确、内核二进制正确、节点真实可用 —— **PC 端路径 31/39 可用，3.1 秒完成**。
- 8 个 VLESS-Reality 失败，与沙箱内 sing-box/Xray/mihomo 三内核结果一致（见 §3.6），
  属沙箱网络/服务端侧，非客户端实现问题。
- Android 端同批节点 0/39 → **差异 100% 在 Android 端实现**，不在数据、不在内核。

### 两端逐项差异表（Android 端移植清单）

| 维度 | PC 端（✅ 31/39） | Android 端（❌ 0/39） | 移植建议 |
|---|---|---|---|
| 内核载体 | sing-box **CLI 独立进程** 1.14.10 | libbox **gomobile** 嵌入进程（v1.14.3 源码自编译） | 版本对齐到 1.14.10+ |
| 探测方式 | Clash API `/proxies/{tag}/delay`（内核自己发起请求） | OkHttp → mixed 入站 → 内核 | Android 端 `libbox.aar` 未带 `with_clash_api` tag；可用「多入站端口」等效，但真延迟由内核测更准 |
| 平台接口 | **无**（纯 CLI，不碰 PlatformInterface） | `PlatformInterface` 全套由我们实现 | Android 端必须实现对；这是两端最大的结构性差异 |
| DNS | `dns-local` + `dns-remote`(1.1.1.1, detour=节点) | 仅 `dns-local` | 补 `dns-remote`（见下方说明） |
| 路由 | `route.final = relay-out`，`auto_detect_interface=true` | `route.final = node`，**无** auto_detect_interface（v3.3.16 移除，Android 上会卡死扫描） | 保持不开启是对的 |
| TUN | sing-box 自己开（`openTun`） | **自研** `VpnService` TUN + `mixed` 入站转发 | Android 架构更复杂，socket 归属需额外注意 |
| 出站保护 | 不需要 | `autoDetectInterfaceControl` → `protect(fd)` | 本应用已 `addDisallowedApplication` 排除出 TUN，protect 只是保险 |
| 网络接口 | 内核自己枚举 | 我们实现 `getInterfaces()` + `NetworkCallback` 监控 | **必须传 CIDR**（§3.3），且语义需逐字对照 SFA |

### 已用实验排除的假设（别重复排查）

| 假设 | 排除方式 | 结论 |
|---|---|---|
| 订阅数据 / 解析错 | PC 端同一份订阅 31/39 可用 | ❌ 排除 |
| 内核二进制 / 配置生成错 | 同配置 CLI 跑通，真实出口 IP 正确 | ❌ 排除 |
| **国内 DNS 污染导致目标域名解析失败** | `tools/diag/dns_pollution_lab.py`：选择性污染（只污染 google/httpbin 等，节点域名正常）→ **A 组依然 200/204 通过** | ❌ 排除。sing-box 的**目标域名由境外节点解析**（SS 协议把域名传给服务端），本地 DNS 只用于解析**节点服务器域名** |
| 出站流量环路进自己 TUN | `addDisallowedApplication(packageName)` 确认在 `establish()` 前调用 | ❌ 排除 |
| `protect(fd)` 异常打断出站 | v3.3.20 已包 `runCatching` | ✅ 已修（但建议改为**抛异常**让 Go 感知失败，而不是静默吞掉 —— Go 侧签名是 `AutoDetectInterfaceControl(fd int32) error`，抛异常才等价于返回 error） |
| Reality 客户端实现错 | 字节级比对 + ClientHello 抓包 + 三内核交叉 | ❌ 排除（客户端无 bug） |
| `netip.MustParsePrefix` panic | v3.3.20 已改传 CIDR | ✅ 已修 |

### PC 端自身待改进点（供 PC 端 agent 注意）

1. `core/batch_probe.py` 的 DNS 只有 `{"type":"local"}`，**缺 `dns-remote`**；
   而 `core/engine.py::build_config`（单节点模式）有。两者不一致。
   目前实测无影响（目标域名由远端解析），但**若将来加 `route.rules` 的 `action: resolve`，
   或需要本地解析境外域名，就会踩污染坑** —— 建议把 batch_probe 的 DNS 与 build_config 对齐。
2. `BatchProber` 的 `route.final` 是 `direct`，靠 Clash API 的 `/proxies/{tag}/delay` 指定具体 outbound 测 —— 这个用法正确，保留。

### Android 端剩余定位方案（不再盲改）

Android 端**必须靠真机观测**收敛最后一步。v3.3.21 已把观测能力补齐（只加观测、不改行为）：

| 新增能力 | 实现位置 | 作用 |
|---|---|---|
| **内核日志落盘** | `SingBoxManager.buildFleetConfig` 的 `log.output` → `<filesDir>/singbox-kernel.log` | Android 上 libbox 没有日志导出接口；让 sing-box 自己写文件，是拿到内核真实报错的唯一途径（DNS 解析失败 / 出站拨号失败 / TLS 握手失败 / Reality 校验失败） |
| **内核日志读取** | `SingBoxManager.kernelLogTail(maxLines)` / `clearKernelLog()` | 供 UI 展示与导出 |
| **失败原因分类** | `ValidationTester.logKernelError()` | 每次 L2/L3 失败，把内核日志里的 ERROR 行一并写进 App 运行日志 |
| **失败原因带端口** | `ValidationTester.reasonWithPort()` | 如 `reset@21007`，一眼看出请求是否真的走到了该节点的 fleet 入站 |
| **节点解析结果记录** | `ValidationTester.testL1()` | 记录 `InetAddress.getAllByName(nodeHost)` 的真实结果（Java 解析 vs 内核解析不一致，是「L1 通、L2 全灭」的典型根因） |
| **三视图日志页** | `ui/screens/CrashLogDialog.kt` → 崩溃日志 / 内核日志 / **诊断报告**（内核 + App 日志 + 崩溃堆栈合并） | 设置 →「日志与诊断」，一键复制全部信息 |
| **失败原因分类统计** | `ReadyFinder.summarizeFailures()` | 找可用结束后给出「｜失败原因：DNS 解析失败 12 条、连接超时 27 条」，而不是 39 条相同的 unknown |

**用户取证流程（发给用户的话术）**：
1. 装 3.3.21 → 节点页 → 点「找可用」→ 等它跑完
2. 设置 →「日志与诊断」→ 切到「诊断报告」→ 点「复制」
3. 把复制出来的文本发回（包含内核日志 + App 日志 + 节点解析结果 + 失败分类）

拿到这份报告即可**一锤定音**，无需再猜。

### 仍然需要排查的假设（若有报告再动）

1. **失败原因分类**：`ValidationTester` 目前只给笼统的 `failReason`。应细分为
   `dns`（内核解析节点域名失败）/ `dial`（TCP 连不上）/ `tls` / `http_code:XXX` / `timeout:dns|dial|tls|read`。
2. **打印节点域名解析结果**：用 `InetAddress.getAllByName(nodeHost)` 打印实际 IP 列表，与订阅里的 IP 比对。
   若拿到 IPv6 优先且 IPv6 路径不通 → 强制 `strategy: prefer_ipv4` 并在 DNS 层过滤 IPv6。
3. **导出内核日志**：libbox 提供日志订阅接口，把最近一次探测期间的内核 ERROR 行落到
   `VpnStateManager` 的日志页，供用户一键截图反馈。
4. **确认 fleet 端口生效**：`SingBoxManager.probePort(proxy)` 若 fleet 部署失败会**静默回落到 2080**
   （VPN 主入站）→ 探测请求打到用户当前节点，语义错乱。应在 fleet 失败时显式报错而非回落。

---

## 0.3 一句话现状

- **PC 端（Python）**：`core/batch_probe.py` 采用「单 sing-box 进程常驻全部节点 + Clash API 并发测真隧道」，
  这是**已验证可用**的成熟架构，CLI 跑同一批订阅节点**出口 IP 正确、目标站 204/200 正常**。
- **Android 端（Kotlin + libbox）**：2026-12-23 之前是「单节点内核 + 探测/VPN 抢同一个实例」的架构，
  已重构为 fleet 架构，但**用户实测「打标 0 / 可用 0」仍未解决**。
- 当前 Android 版本：`versionCode 39 / versionName 3.3.24`（`android/app/build.gradle.kts`）。
- 建议策略（用户明确要求）：**先让 PC 端智能体把 PC 端跑通，再把成熟方案反向移植到 Android 端**。
  PC 端任务书见 `PC-HANDOFF.md`。

---

## 1. 目录结构

```
relay/
├── main.py, config.py          # PC 端入口与全局配置
├── core/                       # PC 端核心
│   ├── batch_probe.py          # ★ 已验证可用的批量探测（单内核 + Clash API 并发）
│   ├── store.py, ...           # 节点存储 / 打标
├── console/                    # PC 端 TUI
├── ui/                         # PC 端 Web UI
├── relayctl/                   # 命令行控制
├── tests/                      # PC 端测试（pytest）
├── bin/sing-box                # sing-box 二进制（linux-amd64，PC 端可直接运行）
├── docs/                       # 已有文档
└── android/                    # Android 端
    ├── app/src/main/java/com/freeproxy/app/
    │   ├── vpn/SingBoxManager.kt      (664 行) ★ 内核封装 + 平台接口实现
    │   ├── vpn/ProxyVpnService.kt     (1129 行) 自研 TUN + 流量统计 + 通知栏
    │   ├── vpn/DnsForwarder.kt        DoH 分流 DNS
    │   ├── vpn/Tunnel.kt, RoutePolicy.kt
    │   ├── net/ValidationTester.kt     (534 行) ★ L1~L4 验证
    │   ├── net/ReadyFinder.kt          (191 行) ★ 「找可用」调度
    │   ├── net/ReadyCriteria.kt        ★ 「够用标准」定义
    │   ├── net/OkHttpFactory.kt        (386 行) 代理客户端工厂
    │   ├── data/ProxyRepository.kt     验证结果写回 DB
    │   ├── data/model/ProxyInfo.kt     ★ 节点模型（可用/打标字段）
    │   ├── discover/SubscriptionParser.kt, SubscriptionFetcher.kt
    │   └── ui/                          Compose UI
    └── app/libs/libbox.aar        ★ sing-box v1.14.3 的 gomobile 绑定（构建必需，勿删）
```

---

## 2. 关键概念：「打标」与「可用」是**两个维度**

用户容易混淆，明确如下（`data/model/ProxyInfo.kt`）：

| 概念 | 字段 | 语义 |
|---|---|---|
| **可用**（布尔） | `workCount >= 1`、`isUsable()`、`tunnelReady()` | 节点整体可用：L1 TCP 通 **且** 至少成功过一次探测、`httpsTunnel=true` |
| **打标**（集合） | `validGoogle` / `validGithub`（DB 列名遗留 `validYoutube`）/ `validFacebook` / `lastSitesOk`（逗号分隔，如 `"google,github"`） | 具体通过了**哪些目标站点**的检测（L3/L4 层） |

- 一个节点可以「**可用**」但只打标了 google、没有 facebook —— 这是正常状态，不是 bug。
- 「找可用」的达标口径由 `net/ReadyCriteria.kt` 的 `ReadyBar` 决定：
  目标站点（默认 Google）→ L3 通过 + 延迟 ≤ 1500ms + 已测速节点速度 ≥ 200KB/s + 需要 2 个。
- `ProxyInfo.reaches(bar)` 用 `lastSitesOk` 判断**是否已达标**，用于复用历史探测结果、避免重复探测。

---

## 3. 已证实（带证据）的根因链 —— 不要重复排查

### 3.1 Android DNS 解析缺失（已修，v3.3.17）

- Android **没有 `/etc/resolv.conf`**；sing-box 的 local DNS 读不到时退化为查询 `127.0.0.1:53 / [::1]:53`（无人监听）。
- 复现（Linux 隐藏 resolv.conf）：日志 `read udp [::1]:53: connection refused`，节点域名解析失败 → 隧道 502。
- 修复：实现 `PlatformInterface.localDNSTransport()`（`SingBoxManager.kt` `RelayLocalDns`），把内核 DNS 委托给
  `java.net.InetAddress.getAllByName`（走 netd，遵循系统私有 DNS；本应用已被 `addDisallowedApplication` 排除出 TUN，不会环回）。

### 3.2 LocalDNSTransport 回调契约错误（已修，v3.3.18）

- sing-box v1.14.3 `experimental/libbox/dns.go` 的 `platformTransport.Exchange` 是**同步**用法：
  ```go
  lookupErr := p.iif.Lookup(response, network, question.Name)
  if lookupErr == nil { lookupErr = response.error }
  return dns.FixedResponse(..., response.addresses, TTL)
  ```
  Java 侧**必须在返回前**完成 `ctx.success()` / `ctx.errorCode()`。异步（丢线程池后 return）会让 Go 读到
  「NOERROR + 空地址」→ 内核认为域名无解析结果 → 节点全判无效。
- 实证（v1.14.3 源码实跑）：
  ```
  sync  (返回前完成回调):  rcode=0 answers=[1.2.3.4]   ✅
  async (丢线程池后返回):  rcode=0 answers=[]          ❌  ← v3.3.17 的行为
  ```

### 3.3 getInterfaces 传纯 IP 导致 Go native panic（已修，v3.3.20）

- sing-box v1.14.3 `experimental/libbox/service.go:137`：
  `common.Map(iteratorToArray[string](netInterface.Addresses), netip.MustParsePrefix)`
- `netip.MustParsePrefix("192.168.1.5")`（无 `/prefixlen`）→ **panic** → 跨 JNI 杀掉整个进程 → 点「连接」闪退。
- 实证：`plain IP -> GO PANIC: netip.ParsePrefix("192.168.1.5"): no '/'` / `CIDR -> OK: 192.168.1.5/24`
- 修复：`getInterfaces()` 按 SFA 的 `InterfaceAddress.toPrefix()` 返回 **CIDR**。

### 3.4 protect(fd) 异常会打断所有出站（已修，v3.3.20）

- `autoDetectInterfaceControl(fd)` 调 `ProxyVpnService.protect(fd)`，**一旦抛异常传回 Go，sing-box 出站 dial 直接失败**。
- 而 L1 验证走 Java Socket，不受影响 —— 恰好解释「L1 有延迟(104~121ms)、L2/L3 全灭、连上打不开网站」。
- 修复：包 `runCatching` 吞异常（本应用已被系统级排除出 TUN，protect 非必需）。

### 3.5 架构性竞态（已重构，v3.3.19）

- 旧架构：`ValidationTester.kernelGuard` 每测一个节点就 `SingBoxManager.ensureRunning()`，
  把**全进程唯一的内核实例**从「用户正在连接的节点」切到「被测节点」→ 探测与 VPN 互相踩踏、反复 stop/start。
- 新架构：`SingBoxManager.ensureFleet()` 一次把整批节点常驻同一内核，每个节点独立 mixed 入站端口 `21001+`，
  `route` 按入站分流；VPN 主入站 `2080` 的 `final` 恒指向用户当前连接的节点。

### 3.6 Reality 节点：客户端生成**无 bug**（结论，勿再查）

- 用户订阅 39 节点 = 31 SS(chacha20-ietf-poly1305) + 8 VLESS-Reality(xtls-rprx-vision) + 4 条伪信息节点。
- Reality 参数**字节级核对与订阅完全一致**（pk / short_id match）。
- 抓包对比：mihomo / sing-box 生成的 ClientHello **同构**（都是 X25519 + GREASE，无 MLKEM768）；
  SessionId 布局、AEAD 选择（AES-GCM/ChaCha20）、校验逻辑三方一致。
- 沙箱网络下 **sing-box / Xray / mihomo 三内核全部失败**（`reality verification failed` / `REALITY authentication failed`）。
  → 是**沙箱网络路径或服务端侧**问题，不是客户端实现问题。之前「mihomo 成功」是它的 GLOBAL 组偷偷走直连的**假阳性**。
- 沙箱时钟已核对无误（排除 Reality 的 MaxTimeDiff 校验）。
- **SS 节点链路在沙箱完整可跑通**（真实出口 IP、Google 204），说明配置生成 + 转发链路本身是对的。

### 3.7 Windows / PC 端

- PC 端 `core/batch_probe.py` 用的就是「单内核 + Clash API 并发」，**这一侧目前是对的**。
- Android 端的 `libbox.aar` 构建**未包含 `with_clash_api` tag**（见 `android/scripts/build-libbox.sh`），
  所以 Android 端无法直接用 Clash API，才改用「多入站端口」等效方案。
  → 若 PC 端智能体要移植，可考虑给 Android 重建带 `with_clash_api` 的 libbox.aar。

---

## 4. 当前 Android 端**仍未解决**的问题（交接重点）

用户实测（2026-12-23，v3.3.20）：**「打标数量 0、可用数量 0」**，L1 延迟能测出 104~121ms，但 L2/L3 全灭。

已排除：订阅数据错、订阅解析错、配置生成错、DNS 传输缺失、回调契约错、native panic、protect 异常、架构竞态。

尚未定位的最可疑点（按优先级）：

1. **平台接口监控实现可能仍有偏差**。sing-box `platformInterfaceWrapper.UsePlatformDefaultInterfaceMonitor()`
   在 v1.14.3 里**硬编码为 true**，所以 Android 上内核一定走我们实现的接口监控。
   内核日志曾出现 `ERROR network: missing default interface`（Linux 上复现时），
   说明 `GetInterfaces()` / `updateDefaultInterface` 的语义需要再逐字对照 SFA。
   参考：`/tmp/sb143/experimental/libbox/service.go`、`/tmp/sb143/experimental/libbox/monitor.go`、
   SFA `app/src/main/java/io/nekohasekai/sfa/bg/PlatformInterfaceWrapper.kt`。
2. **Android 上 `InetAddress.getAllByName` 是否被 TUN 干扰**。若解析成功但拿到的是**被污染的 IP**（国内 DNS 污染），
   节点域名会解析到错误地址 → 表现为「L1 有延迟（连的可能是被劫持/另一台机器）但 L2 全灭」。
   → 建议在 Android 端把**节点域名先在本机解析并打印**，与订阅里 IP 列表对照。
3. **探测目标站的 DNS 污染**。L3 目标是 `www.google.com`，若由**国内 DNS** 解析 → 污染 IP → 全灭。
   需要确认：目标域名是由**境外节点**解析（正确做法），还是被内核用本地 DNS 解析（错误做法）。
   sing-box v1.14.3 中 `route.default_domain_resolver` **只用于解析出站服务器域名**（节点域名），
   目标域名应由远端节点解析 —— 但这条需要实测确认。
4. **验证链路是否真的走了 fleet 端口**。`SingBoxManager.probePort(proxy)` 返回 `probePorts[proxy.id] ?: LOCAL_PORT`，
   若 fleet 部署失败会**静默回落到 2080**（VPN 主入站）→ 探测请求打到用户当前节点，语义错乱。

### 建议的下一步取证（Android 端）

- 在 `ValidationTester` 里把每次探测的**完整失败原因**（DNS 错误码 / TLS 错误 / 超时阶段 / 目标 IP）落库并展示；
  节点卡片已有失败原因展示位（v3.3.19 加的），请让用户截图该字段。
- 加一条「DNS 对照」诊断：用 `InetAddress.getAllByName(nodeHost)` 打印实际解析到的 IP，与订阅 IP 列表比对。
- 导出内核日志（`Libbox` 日志订阅）到 App 内「崩溃日志」页，供用户一键反馈。

---

## 5. 复现与验证工具（沙箱内已具备）

| 工具 | 路径 | 用途 |
|---|---|---|
| sing-box v1.14.3 CLI | `/workspace/sing-box-1.14.3-linux-amd64/sing-box` | 同一份配置 CLI 跑通 = 配置生成正确 |
| Xray / mihomo | `/workspace/xray`, `/workspace/mihomo` | 跨内核交叉验证 Reality |
| 订阅快照 | `/root/.codebuddy/artifact/2f8a7d30-9c21-4f0b-1da3-867c38f0c000/e2e/sub_clash.yaml` | 用户真实订阅（492KB，39 节点） |
| E2E 脚本 | 同上目录 `e2e_run.py` / `matrix.py` / `cmp_3kernels.py` / `dns_android_sim.py` | 复现与定界脚本 |
| libbox Go 侧集成测试 | `/tmp/sb143/experimental/libbox/android_sim_test.go`、`multi_inbound_test.go`、`prefix_panic_test.go` | 用**真实 sing-box Go 代码**复现 Android 行为 |

> 注：`/tmp/sb143`、`/tmp/sfa_src` 等是沙箱内克隆的参考仓库（sing-box v1.14.3 / SFA / xtls-reality），
> 不在本包内，需要时重新 clone。

---

## 6. 构建与交付

### PC 端
```bash
cd relay
python3 -m pytest tests/ -q          # 测试
python3 main.py                      # 运行（入口见 main.py）
```

### Android 端
```bash
cd relay/android
ANDROID_HOME=/opt/android-sdk ./gradlew testDebugUnitTest --console=plain
ANDROID_HOME=/opt/android-sdk ./gradlew assembleRelease --console=plain
# 产物: app/build/outputs/apk/release/app-release.apk
```
- 架构：**arm64-v8a** 单一 ABI；`minSdk 24`。
- `libbox.aar` 为 gomobile 构建产物（`scripts/build-libbox.sh`，源码为 sing-box v1.14.3）。
  默认 tag 仅 `with_utls`；`FULL=1` 才构建完整 tag（含 `with_clash_api`）。
- 版本号递增位置：`android/app/build.gradle.kts` 的 `versionCode` / `versionName`。

### 交付物沿革
| 版本 | 内容 |
|---|---|
| 3.3.17 | 实现 `localDNSTransport()`（Android DNS 解析修复） |
| 3.3.18 | 修正 LocalDNSTransport 同步回调契约 |
| 3.3.19 | fleet 架构 + 平台接口监控 + 通知栏实时网速 + 失败原因可视化（**引入 native panic 闪退**） |
| 3.3.20 | 修 native panic（CIDR）、回调重入、VPN 出口退化、找可用无响应 |
| 3.3.21 | **诊断增强**：内核日志落盘 + 三视图日志页（崩溃/内核/诊断报告）+ 失败原因分类统计 + 失败原因带端口 + 节点解析结果记录。**不含行为变更**，用于一锤定音定位 0/39 的最后一环 |
| 3.3.22 | **取证能力补齐**：运行日志落盘（`AppLog`）+ 进程启动即内核 setup + 环境快照 + 内核日志路径恒可得 + **不再清空内核日志**（原先分批探测会抹掉前几批的失败证据）+ 完整堆栈落盘 + 「内核自检」入口 |
| 3.3.23 | **★ 根因修复**：默认接口永不传 -1 + 排除 VPN 网络 + 同步上报 + `getInterfaces()` 不丢弃接口 + `findConnectionOwner` 不抛异常 + 加密节点强制重测 + 单批探测 + 默认接口可观测。见 §0.0 |
| **3.3.24** | **连接稳定性收尾**：`stopVpn()` 异步取消协程后立即关闭 TUN fd 导致的 `read failed: EBADF` 不再误报为「VPN 启动失败」；TUN 读到 EOF(-1) 直接退出循环，消除 100% CPU 忙等 |

---

## 7. 代码风格与约束（务必遵守）

1. **禁止假能力、假描述**：所有 UI 文案必须与实现严格一致。
   历史已发现并修正过两处「假描述」注释（「失败回退 TCP DNS」实际不存在）。
   新增功能时同步核对文案。
2. **真实失败原因要可见**：不要用笼统的「失败」吞掉具体错误码。
3. 注释用中文，说明「为什么」而非「做了什么」。
4. 改动后必须跑：`testDebugUnitTest` 全量 + `assembleRelease`，并校验 APK 的 `versionCode/versionName` 与 ABI。
5. 涉及 TUN/内核/网络，改动前先读 SFA（`SagerNet/sing-box-for-android`）与
   ClashMetaForAndroid 的对应实现，**不要闭门造车**。
6. 国内网络环境必须考虑：DNS 污染、目标站封锁、UDP/QUIC 干扰。

---

## 8. 用户原始诉求（不要跑偏）

> 「明明是我订阅的节点，在其他地方测试有效，在你抓口令的时候，你没有把它验证出来是可用的。」
> 「不是清理失效是问题，是你把有效的做成无效的。而有效的也不能打开相应的网站，这个才是问题的根源呀。」

**本质**：有效节点被误判为无效（误杀），且连上后真实网站打不开。两个症状同根同源。
用户明确要求「**系统性的、根本的一次性解决**」，并要求成熟项目对标、考虑国内封锁污染。
