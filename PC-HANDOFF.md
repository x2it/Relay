# Relay · PC 端交接说明（给 PC 端接手方 / 智能体）

> 完整技术背景见 `HANDOFF.md`（含 Android 端逐项证据链）。
> 本文只讲**你要做的事**：把 PC 端跑通并做成可反向移植到 Android 端的成熟方案。

---

## 0. 一句话现状

- 用户的**付费订阅是有效的**（39 节点：31 SS + 8 VLESS-Reality），在别的 App 上都能用。
- **PC 端路径实测 31/39 可用，3~8 秒跑完**（本机、同机验证，见 §2）。
- **Android 端同一批节点 0/39**：打标 0、可用 0，连上后网站打不开。
- 用户诉求：**先让 PC 端彻底跑通，再把成熟方案反向移植到 Android 端**；
  同时要求「系统性的、根本的一次性解决」，不要猜式补丁、不要半途交付。

---

## 1. 包内容（解压后 `relay/`）

| 路径 | 说明 |
|---|---|
| `core/` | PC 端核心。`batch_probe.py` = ★ 已验证可用的批量探测（单内核常驻全部节点 + Clash API 并发测真隧道） |
| `core/engine.py` | 单节点模式：配置生成 + 内核生命周期 |
| `core/importer.py` | 订阅解析（Clash YAML / SS / VLESS / …），`parse_clash()` 返回 `ImportResult(proxies, skipped)` |
| `core/store.py` | 节点存储 / 打标（`valid_google` / `valid_github` / `last_sites_ok` 等列） |
| `console/` `ui/` `relayctl/` | TUI / Web UI / 命令行 |
| `bin/sing-box` | 内核二进制（linux-amd64，1.14.10），可直接运行 |
| `fixtures/sub_clash.yaml` | ★ 用户真实订阅快照（39 节点）。**含节点凭据，仅限本机使用，勿外传** |
| `tools/diag/pc_baseline.py` | ★ 一键复现 PC 端基线（见 §2） |
| `tools/diag/mixed_inbound_verify.py` | ★ 复现 Android 独有路径（OkHttp → mixed 入站 → 真 SS 出站），实测 L2/L3 均 200 |
| `tools/diag/dns_pollution_lab.py` | 国内 DNS 污染对照实验（选择性污染，验证「目标域名是否由境外节点解析」） |
| `android/` | Android 端 Kotlin + Compose + libbox(gomobile)，含 `app/libs/libbox.aar` |
| `HANDOFF.md` | 完整证据链：已证实/已排除的根因、代码坐标、版本演进 |

---

## 2. 复现 PC 端基线（30 秒）

```bash
cd relay
python3 tools/diag/pc_baseline.py
```

实测输出（本机，2026-12-24）：

```
[订阅] .../relay/fixtures/sub_clash.yaml
[解析] 共 39 条; 跳过 0 条
  - ss: 31
  - vless: 8
[内核] .../relay/bin/sing-box
   sing-box version 1.14.10
[探测] 用时 7.7s，可用 31/39
    1005 ms  ss       ...
     468 ms  ss       ...
   ...
    FAIL  vless    <node-host>   ...:8443
```

- **31 个 SS 全部可用**（延迟 317~3801ms）。
- **8 个 VLESS-Reality 在沙箱网络下全部失败**：sing-box / Xray / mihomo 三内核交叉验证同样失败
  （`reality verification failed` / `REALITY authentication failed`）→ 属**沙箱网络路径或服务端侧**，
  不是客户端实现问题。（此前「mihomo 成功」是它的 GLOBAL 组偷偷走直连的**假阳性**。）
- 脚本路径已做可移植处理：项目根、订阅、内核二进制全部自动探测，
  也可用 `RELAY_ROOT` / `RELAY_SUB` / `RELAY_SINGBOX` 覆盖。

---

## 3. PC 端要交付的东西

1. **PC 端自身跑通且不回归**：`python3 -m pytest tests/ -q` 全绿；`python3 main.py` 正常；
   批量探测在 39 节点规模下稳定、耗时可接受。
2. **把 PC 端方案打磨成「可直接移植到 Android」的形态**——这是用户明确指定的路线。
   Android 端最大的结构性差异是：内核是 **gomobile 嵌入进程**（`libbox.aar`），
   不是独立 CLI 进程，且必须实现全套 `PlatformInterface`。
   建议二选一并给出理由：
   - **方案 A**：给 Android 重建带 `with_clash_api` tag 的 `libbox.aar`
     （见 `android/scripts/build-libbox.sh`，`FULL=1` 构建完整 tag），
     这样两端探测方式完全一致，PC 端逻辑可**逐行**移植。
   - **方案 B**：保留 Android 端「多入站端口 + route 分流」等效方案，
     但请把 PC 端 `BatchProber` 的**语义**（并发、批次、超时、失败分类、达标判定）
     抽象成与内核无关的接口层，让两端共用同一套判定逻辑。
3. **失败原因分类**：不要输出 39 条相同的 `unknown`。至少区分
   `dns`（节点域名解析失败）/ `dial`（TCP 连不上）/ `tls` / `code:XXX` / `timeout:dns|dial|tls|read`。
4. **国内网络环境必须考虑**：DNS 污染、目标站封锁、UDP/QUIC 干扰。
   已验证的结论：**目标域名应由境外节点解析**（SS 协议把域名传给服务端），
   本地 DNS 只用于解析**节点服务器域名**——`tools/diag/dns_pollution_lab.py` 是对照实验。

---

## 4. PC 端当前已知可改进点（已核实，欢迎直接改）

1. `core/batch_probe.py` 的 DNS 只有 `{"type":"local"}`，**缺 `dns-remote`**；
   而 `core/engine.py::build_config`（单节点模式）有。两者不一致。
   目前实测无影响（目标域名由远端解析），但若将来加 `route.rules` 的 `action: resolve`，
   或需要本地解析境外域名，就会踩污染坑 → **建议对齐**。
2. `BatchProber` 的 `route.final` 是 `direct`，靠 Clash API 的 `/proxies/{tag}/delay`
   指定具体 outbound 测——**这个用法正确，保留**。
3. 节点「可用 / 打标」是两个维度（`data/model/ProxyInfo.kt` 与 PC 端 store 对应字段）：
   - **可用** = L1 TCP 通 **且** 至少成功完成一次完整探测（`https_tunnel=true`）。
   - **打标** = 通过���哪些目标站点（google / github / facebook）。
   两者同时为 0 是**同一个 L2/L3 故障的两个视图**，不是两个独立问题。

---

## 5. 硬约束（务必遵守）

1. **禁止假能力、假描述**：UI 文案必须与实现严格一致（历史上已发现并修过两处「假描述」注释）。
2. **真实失败原因要可见**：不要用笼统的「失败」吞掉具体错误码。
3. 注释用中文，说明「为什么」而非「做了什么」。
4. 改动后必须跑全量测试 + 构建，并校验产物版本号与 ABI。
5. 涉及内核/网络，改动前先读 **SFA**（`SagerNet/sing-box-for-android`）与
   **ClashMetaForAndroid** 的对应实现，**不要闭门造车**。
6. 国内网络环境必须考虑：DNS 污染、目标站封锁、UDP/QUIC 干扰。
7. 用户已明确：不接受「做了一半甩手」，要**系统性的、根本的一次性解决**。

---

## 6. 与 Android 端的差异对照（移植清单）

| 维度 | PC 端（✅ 31/39） | Android 端（❌ 0/39） |
|---|---|---|
| 内核载体 | sing-box **CLI 独立进程** 1.14.10 | libbox **gomobile 嵌入进程**（v1.14.3 源码自编译） |
| 探测方式 | Clash API `/proxies/{tag}/delay`（内核自己发请求） | OkHttp → mixed 入站 → 内核；`libbox.aar` 未带 `with_clash_api` tag |
| 平台接口 | **无**（纯 CLI，不碰 PlatformInterface） | `PlatformInterface` 全套由我们实现（接口监控 / 网卡枚举 / DNS / protect） |
| DNS | `dns-local` + `dns-remote` | 仅 `dns-local`（Android 无 `/etc/resolv.conf`，委托 `InetAddress.getAllByName`） |
| 路由 | `route.final = relay-out`，`auto_detect_interface=true` | `route.final = node`，**不**开 `auto_detect_interface`（Android 上会卡死扫描） |
| TUN | sing-box 自己开 | **自研** `VpnService` TUN + `mixed` 入站转发 |
| 出站保护 | 不需要 | `autoDetectInterfaceControl` → `protect(fd)`；`addDisallowedApplication` 已排除本应用 |

---

## 7. ★ Android 端真机根因（已锁定，移植时务必避开这个坑）

真机 v3.3.22 诊断报告给出了决定性证据：**内核反复报 `ERROR network: missing default interface`**，
且同一时刻所有节点探测失败、连上 VPN 后 DNS 全部解析失败。

源码级因果（sing-box v1.14.3）：

- `route/network.go:497` → `DefaultInterface() == nil` ⇒ `pauseManager.NetworkPause()` **暂停全部出站** + 报错；
- `experimental/libbox/monitor.go::updateDefaultInterface` → **传 `index = -1` 会把 `defaultInterface` 置 nil**；
  `index` 必须是 `getInterfaces()` 列表里真实存在的 index。

我们原来的实现正好踩中：`NetworkInterface.getByName()` 在 Android 上常返回 null → 传 -1；
且 `activeNetwork` 在自研 VPN 起来后就是我们自己的 VPN 网络 → interfaceName 查不到 → 还是 -1。

> **教训（两端通用）**：Android 端凡是「内核自己管接口/出站」的路径，
> 都必须逐字对照 **SFA**（`sing-box-for-android`）的实现：
> 排除 VPN 网络、取不到 index 时重试而非置空、上报要同步。
> PC 端虽然是 CLI 不碰 PlatformInterface，但同一份「探测/出站语义」移植到 Android 时，
> 这三个坑会原样复现。详见 `HANDOFF.md` §0.0。

已排除的假设（**别重复排查**）：订阅数据/解析错、配置生成错、内核二进制错、
国内 DNS 污染导致目标域名解析失败、出站环路进 TUN、`protect(fd)` 抛异常打断出站、
`netip.MustParsePrefix` 传纯 IP 导致的 native panic、Reality 客户端实现错。

详细证据、代码坐标与版本演进见 `HANDOFF.md`。
