# Relay 电脑端部署说明（给部署智能体读）

> 目标：在 Windows / macOS / Linux 上部署一套**使用真实节点**的 Relay 控制台，
> 让桌面端、Web 控制台、订阅、API、CLI 全部可用。

---

## 一、这个包里有什么

```
horizon/                     项目源码（v3.12.11，与线上同一份）
├── cloud_serve.py           独立 HTTP 服务入口（无 GUI，服务器/容器用）
├── main.py                  桌面端 GUI 入口（Windows 双击用）
├── console/                 Web 控制台（页面 + API + 插件）
├── core/                    节点池、订阅生成、验证、出站自检
├── relayctl/                CLI / MCP 客户端
├── ui/                      桌面端界面
├── android/                 Android 客户端源码
├── assets/design/tokens.json   四端共用的设计令牌（唯一真相）
├── assets/icons/*.svg          四端共用的图标源文件
├── tools/gen_tokens.py         设计资产生成器
├── deploy/
│   ├── seed_real_nodes.py   把真实订阅导入节点池
│   └── DEPLOY.md            本文件
└── .cloud-data/             ★ 运行时数据（真实订阅节点、访问口令）
    ├── proxies.json         真实节点池（按你导入的订阅为准）
    └── settings.json        访问口令等设置
```

**重要**：`.cloud-data/` 是**运行时数据**，含你的付费节点凭据。
- 它**不在** git 版本库里（`.gitignore` 已覆盖 `.cloud-data/`）
- 它**要**跟着部署包走，否则部署出来是空的
- 如果你要把项目开源，**先删掉这个目录**再推仓库

---

## 二、部署步骤

### 1. 解压并检查环境

```bash
cd horizon
python3 --version          # 需要 3.10+
```

### 2. 安装依赖

```bash
pip3 install -r requirements.txt
```

依赖只有 5 个，都很轻：`requests`、`beautifulsoup4`、`cryptography`、`segno`、`pyinstaller`。

### 3. 导入真实节点（如果包里的 `.cloud-data/proxies.json` 已有节点，这步可跳过）

```bash
python3 deploy/seed_real_nodes.py
```

脚本会：
1. 读 `.cloud-data/proxies.json`，确认节点数与协议分布
2. 打印每个节点的服务器地址（**凭据脱敏**），便于核对
3. 若节点池为空，从 `fixtures/sub_clash.yaml` 导入

### 4. 验证节点（必做，否则订阅是空的）

**这一步最容易被忽略**：订阅导出有两道门槛——
① 只给 `alive=True` 的节点；② 还要满足**延迟 ≤1500ms 且速度 ≥200KB/s**。

刚导入的节点 `alive=False`，此时去请求 `/sub` 会返回 0 个节点——
**这是设计如此，不是 bug**。消息里会提示：
「当前代理池没有满足条件的节点；请先在 Relay 里『抓取代理 → 验证全部』」

```bash
# 启动服务（另开一个终端）
python3 cloud_serve.py
# 从启动日志里取 token=...

# 触发全量验证（会逐个建隧道并下载样本测速，可能要几分钟）
curl -X POST "http://127.0.0.1:8765/api/nodes/check?token=<token>" \
     -H "Content-Type: application/json" -d '{"scope":"untested"}'

# 轮询任务进度
curl "http://127.0.0.1:8765/api/tasks?token=<token>"
```

验证完再看订阅，节点数才是非 0 的：

```bash
curl "http://127.0.0.1:8765/sub?target=clash&token=<token>" | head -20
```

也可以直接在 Web 控制台点「一键流程」，它会串起
导入 → 验证 → 选优 → 出站自检。

> **速度为 0 怎么办？**
> 速度靠**真实下载**测出来（`generate_204` 响应体是空的，测不出速率）。
> 如果所有节点延迟正常但速度全是 0，通常是这台机器的网络限制——
> 比如容器/沙箱里 sing-box 进程出不了网、或被代理策略拦。
> 在普通桌面系统上不会有这个问题。若确实需要放宽门槛，
> 在订阅 URL 上加 `&max_latency=0&min_speed=0`（注意参数名是
> `max_latency` / `min_speed`，不带 `_ms` / `_kbps` 后缀，仅排查用）。

### 5. 启动

**方式 A：桌面 GUI（Windows 双击）**
```bash
python3 main.py
```

**方式 B：Web 控制台（无 GUI，服务器/远程更合适）**
```bash
python3 cloud_serve.py
# 或
python3 -m console --host 0.0.0.0 --port 8765
```

启动后终端会打印 `token=...`，这是**访问口令**。

### 6. 验证部署是否正确

```bash
# ① 健康检查
curl "http://127.0.0.1:8765/api/v1/health?token=<token>"
#    未验证时 status=no_nodes 是正常的；验证后应为 ok

# ② 节点池（应显示真实节点，不是 demo）
curl "http://127.0.0.1:8765/api/state?token=<token>"
```

**判断标准**：`/api/state` 返回的 `demo` 字段必须是 `false`，
`counts.total` 应该等于你导入的真实节点数，不是演示池的 48。

---

## 三、常见坑（都是真踩过的）

| 现象 | 原因 | 处理 |
|---|---|---|
| 控制台显示 48 个节点、IP 形如 `10.x.x.x` | 走了 demo 模式 | 用 `RELAY_CLOUD_DEMO=0` 启动（默认已是 0），并检查 `data` 目录路径 |
| API 全部 401 | 缺访问口令 | URL 加 `?token=<token>`，token 在启动日志里 |
| 跨机器访问 403 | 缺平台访问凭据 | 云端部署需要 `RELAY_PUBLIC_ACCESS_QUERY=sharecode=xxx` |
| 「找可用」全灭但 PC 端能用 | 沙箱/容器网络策略限制了 sing-box 出网 | 换到有出网权限的机器；这是环境限制不是代码问题 |
| 中文显示成方块 | 缺中文字体 | Linux：`apt install fonts-noto-cjk` |
| 端口被占 | 8888/8765 冲突 | `--port <其它端口>` |

---

## 四、给智能体的三条硬约束

1. **不要开启 demo 模式**。`cloud_serve.py` 默认已是 `RELAY_CLOUD_DEMO=0`，
   只有显式设 `RELAY_CLOUD_DEMO=1` 才会注入 48 个假节点。
2. **不要把 `.cloud-data/` 提交到任何公开仓库**。它含付费节点凭据。
   仓库已在 `.gitignore` 覆盖，但 CI/打包脚本仍要主动排除。
3. **不要在日志或回复里打印节点密码、uuid、sub_key、token 的完整值**。
   需要核对时打印脱敏形式（末 4 位）。

---

## 五、四端一致性（已验证，改动时勿破坏）

四端共用同一份设计令牌与图标源：

```
assets/design/tokens.json  ──gen_tokens.py──►  console/web/tokens.css
                                                ui/tokens.py
                                                android/.../theme/Tokens.kt
assets/icons/*.svg         ──gen_tokens.py──►  内联 SVG sprite
                                                ui/icons.py
                                                android/.../res/drawable/ic_*.xml
```

改完设计资产后必须跑：

```bash
python3 tools/gen_tokens.py          # 生成
python3 tools/gen_tokens.py --check  # CI 校验（真只读，不会改文件）
```

四端主色当前都是 `#6B8AFF`（暗色）/ `#3A63E0`（浅色）。
