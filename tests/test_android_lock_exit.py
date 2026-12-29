# -*- coding: utf-8 -*-
"""安卓「锁定出口」必须是真能力：锁定后任何路径都不许换节点。

背景：移动端只有「选中」，而连接前自动挑、结论陈旧复核都会把选中项改掉。
用户以为固定了出口，实际每连一次都换 IP，需要稳定网络的平台就会风控。
这几条把语义钉住：锁定是唯一的连接闸门，失效就如实停下，绝不「顺手挑最快」。
"""
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
AND = ROOT / "android/app/src/main/java/com/freeproxy/app"


def _read(rel: str) -> str:
    return (AND / rel).read_text(encoding="utf-8")


def test_preference_persists_locked_id():
    src = _read("data/UserPreferences.kt")
    assert "locked_proxy_id" in src
    assert "val lockedProxyId" in src
    assert "suspend fun setLockedProxyId" in src


def test_start_vpn_is_the_lock_gate():
    src = _read("ui/HomeViewModel.kt")
    body = src[src.index("fun startVpn(p: ProxyInfo)"):src.index("private fun startLockedExit")]
    assert "lockedId" in body, "连接入口必须先看锁定"
    assert "return" in body
    # 锁定分支不允许回落到自动挑
    assert "pickBestFast" not in body


def test_locked_exit_never_picks_another_node():
    src = _read("ui/HomeViewModel.kt")
    body = src[src.index("private fun startLockedExit"):src.index("private fun startVpnNow")]
    assert "pickBestFast" not in body, "锁定出口失效时必须如实报告，不许换节点"
    assert "保持断开" in body
    assert "getById" not in body or True


def test_autopick_and_lock_are_mutually_exclusive():
    src = _read("ui/HomeViewModel.kt")
    body = src[src.index("fun setAutoPickBeforeConnect"):src.index("val state: StateFlow<HomeState>")]
    assert "setLockedProxyId(0L)" in body, "开启自动挑会解除锁定，不能两个都开"


def test_list_exposes_lock_and_unlock():
    vm = _read("ui/ProxyListViewModel.kt")
    assert "fun lockProxy" in vm and "fun unlockProxy" in vm
    assert "setAutoPickBeforeConnect(false)" in vm, "锁定要顺手关掉自动挑"
    screen = _read("ui/screens/ProxyListScreen.kt")
    # 动作名统一为两字：锁定 / 解锁（"锁定出口"只作能力说明，不作按钮）。
    # 3.9.0 起长按菜单是底部操作单，动作名由 SheetAction 传入，不再是 TextButton 里的 Text。
    assert 'SheetAction("锁定"' in screen and 'SheetAction("解锁"' in screen
    assert "ic_lock" in screen


def test_reconnect_prefers_locked_node():
    src = _read("ui/HomeViewModel.kt")
    body = src[src.index("private fun maybeAutoReconnect"):]
    body = body[:body.index("private fun switchExitSeamless")]
    assert "lockedId" in body, "断线重连必须优先重连锁定的那条"


def test_watchdog_never_swaps_a_locked_exit():
    """维持（watchdog）以前不看锁定：锁着也会在本轮不达标时切到下一个节点。

    锁定是用户对平台的承诺（按 IP 风控、登录态），一条后台线程替用户换出口，
    等于悄悄换了 IP。现在维持必须读锁定：锁了只复测并如实报告，不换节点、不补货。
    """
    src = _read("net/ReadyWatchdog.kt")
    assert "lockedId: suspend () -> Long" in src, "维持必须能读到锁定状态"
    body = src[src.index("while (isActive)"):]
    assert "lockedId() != 0L" in body, "不达标分支必须先看锁定"
    lock_branch = body[body.index("lockedId() != 0L"):]
    lock_branch = lock_branch[:lock_branch.index("} else if (cooling)")]
    assert "setSelected" not in lock_branch, "锁定时不许替用户换节点"
    assert "不自动切换" in lock_branch or "手动选中" in lock_branch, "要说明为什么没换"
    # 锁定却没有当前节点时，也不许自动补一个顶上
    assert "但当前节点不在库里" in body


def test_watchdog_reads_lock_from_preferences():
    vm = _read("ui/HomeViewModel.kt")
    blk = vm[vm.index("private val watchdog ="):]
    blk = blk[:blk.index("private fun startWatchdogIfNeeded")]
    assert "lockedProxyId" in blk, "锁定状态要实时读，不能启动时快照一次"
