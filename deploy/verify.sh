#!/usr/bin/env bash
# Relay 部署自检：一条命令确认部署是否真的可用。
#
# 用法：
#   bash deploy/verify.sh                 # 默认 127.0.0.1:8765
#   BASE=http://host:port bash deploy/verify.sh
#   TOKEN=xxxx bash deploy/verify.sh
#
# 检查项：
#   1. 服务可达
#   2. 节点池里有真实节点（且没有演示假节点）
#   3. 订阅可导出
#   4. CLI 可用（relayctl）
set -uo pipefail

BASE="${BASE:-http://127.0.0.1:8765}"
TOKEN="${TOKEN:-}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
FAIL=0

ok()   { printf "  \033[32m✓\033[0m %s\n" "$1"; }
bad()  { printf "  \033[31m✗\033[0m %s\n" "$1"; FAIL=$((FAIL+1)); }
info() { printf "  \033[90m·\033[0m %s\n" "$1"; }

echo "═══ Relay 部署自检 ═══"
echo "  目标：$BASE"

if [ -z "$TOKEN" ]; then
  # 从最近的启动日志里捞 token
  TOKEN=$(grep -ho "token=[^ ]*" "$ROOT"/.cloud-data/*.log 2>/dev/null | head -1 | cut -d= -f2)
  [ -z "$TOKEN" ] && TOKEN=$(grep -ho "token=[^ ]*" /tmp/relay*.log 2>/dev/null | head -1 | cut -d= -f2)
fi
if [ -z "$TOKEN" ]; then
  info "未拿到访问口令，请用 TOKEN=xxx bash deploy/verify.sh 指定"
  info "（token 在服务启动日志里，形如 token=xxxx）"
else
  info "访问口令：${TOKEN:0:6}…"
fi

Q=""
[ -n "$TOKEN" ] && Q="token=$TOKEN"

# ① 服务可达
echo
echo "① 服务可达"
CODE=$(curl -sS -m 12 -o /tmp/relay_v_health.json -w '%{http_code}' \
       "$BASE/api/v1/health?$Q" 2>/dev/null || echo 000)
if [ "$CODE" = "200" ]; then
  ok "HTTP 200"
  python3 - <<'PY' 2>/dev/null || true
import json
d=json.load(open('/tmp/relay_v_health.json'))
print(f"    version={d.get('version')}  status={d.get('status')}  demo={d.get('demo')}")
PY
else
  bad "HTTP $CODE —— 服务没起来？检查启动日志"
fi

# ② 节点池
echo
echo "② 节点池（真实节点，非演示）"
CODE=$(curl -sS -m 12 -o /tmp/relay_v_state.json -w '%{http_code}' \
       "$BASE/api/state?$Q" 2>/dev/null || echo 000)
if [ "$CODE" = "200" ]; then
  python3 - <<'PY'
import json, sys
d=json.load(open('/tmp/relay_v_state.json'))
c=d.get('counts') or {}
total=c.get('total') or 0
alive=c.get('alive') or 0
demo=d.get('demo')
print(f"    total={total}  alive={alive}  https={c.get('https')}  untested={c.get('untested')}")
if demo:
    print("    \033[31m✗ 处于演示模式：节点是假的\033[0m")
    sys.exit(1)
if total == 0:
    print("    \033[31m✗ 节点池是空的：先跑 deploy/seed_real_nodes.py\033[0m")
    sys.exit(1)
if alive == 0:
    print("    \033[33m! 还没有可用节点：跑 POST /api/nodes/check 验证\033[0m")
    sys.exit(0)
print("    \033[32m✓ 真实节点就位\033[0m")
PY
  [ $? -ne 0 ] && FAIL=$((FAIL+1))
else
  bad "HTTP $CODE"
fi

# ③ 订阅可导出
echo
echo "③ 订阅导出"
CODE=$(curl -sS -m 20 -o /tmp/relay_v_sub.yaml -w '%{http_code}' \
       "$BASE/sub?target=clash&$Q" 2>/dev/null || echo 000)
if [ "$CODE" = "200" ]; then
  python3 - <<'PY'
import sys
try:
    import yaml
    d=yaml.safe_load(open('/tmp/relay_v_sub.yaml'))
    ps=d.get('proxies',[])
    print(f"    节点数={len(ps)}")
    if ps and any(str(p.get('server','')).startswith('10.') for p in ps):
        print("    \033[31m✗ 订阅里混进了演示假节点\033[0m"); sys.exit(1)
    if not ps:
        print("    \033[33m! 订阅为空：可能是速度门槛未过（沙箱/容器常见），"
              "加 &max_latency=0&min_speed=0 可看全部 alive 节点\033[0m")
        sys.exit(0)
    print("    \033[32m✓ 订阅可导出且无假节点\033[0m")
except ImportError:
    print("    (未装 pyyaml，跳过解析)")
except Exception as e:
    print(f"    解析失败: {e}"); sys.exit(1)
PY
  [ $? -ne 0 ] && FAIL=$((FAIL+1))
else
  bad "HTTP $CODE"
fi

# ④ CLI
echo
echo "④ CLI（relayctl）"
if (cd "$ROOT" && python3 -m relayctl --api "$BASE$([ -n "$TOKEN" ] && echo "?$Q")" status >/tmp/relay_v_cli.txt 2>&1); then
  ok "relayctl 可用"
  head -2 /tmp/relay_v_cli.txt | sed 's/^/    /'
else
  info "relayctl 调用失败（不影响 Web 使用）："
  head -3 /tmp/relay_v_cli.txt 2>/dev/null | sed 's/^/    /'
fi

echo
if [ "$FAIL" -eq 0 ]; then
  echo "  \033[32m全部通过\033[0m"
else
  echo "  \033[31m$FAIL 项未通过\033[0m"
fi
exit "$FAIL"
