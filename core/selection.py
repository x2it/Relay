# -*- coding: utf-8 -*-
"""选路落地：把「锁定某个节点」真正变成「浏览器就走这个节点」。

问题：
    以前「锁定」只改 rotator 里的一个指针，有三条路会让人得到
    「我锁了那个 IP，可是 Google 打不开；点快速开始反而打开了」：

    1. **锁的节点没验过隧道**。TCP 通、延迟好看，CONNECT 却建不起来，
       锁上之后浏览器必然 ERR_SSL_PROTOCOL_ERROR / ERR_SOCKET_NOT_CONNECTED。
    2. **内核没跟着换**。sing-box 还指着上一个节点，浏览器实际走的不是锁的那个，
       界面却写着「已锁定 ip:port」，说的是 A、走的是 B。
    3. **只锁了内存，没落盘**。下次启动选路回到自动，用户以为锁还在。

    所以锁定必须是一件一次性做完的事：真测隧道 → 锁 → 切内核 → 从本地代理端口
    再确认一次（这一条才等价于「浏览器能不能打开」）。任何一步失败就回滚，
    不留半截状态。桌面右键、Web 控制台、API 都走这里，口径只有一份。
"""
from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

from core import state as runtime_state
from core import tunnel_check, store

# 判定「这个出口现在真能让浏览器上网」用的目标：gstatic 的 204 探针页。
# 它遍布 Google 边缘节点，TLS 握手成功即说明隧道确实到了目标。
PROBE_TIMEOUT = 8.0


def _engine_apply(server, node: Dict[str, Any], timeout: float = 6.0) -> Tuple[bool, str]:
    """把内核出站切到 node；内核不可用时回退内置协议栈（而不是把代理关掉）。"""
    if server is None:
        return False, "本地代理未启动"
    try:
        from core.engine import ENGINE
    except Exception:  # noqa: BLE001 - 内核模块出问题不影响代理主功能
        server.set_engine(None)
        return False, "内核未就绪，已用内置协议栈"
    if not getattr(ENGINE, "binary", ""):
        server.set_engine(None)
        return False, "未装内核，已用内置协议栈"
    try:
        st = ENGINE.start(node)
    except Exception as exc:  # noqa: BLE001
        server.set_engine(None)
        return False, f"内核启动异常（{exc.__class__.__name__}），已回退内置协议栈"
    if not (st.running and st.socks):
        server.set_engine(None)
        return False, f"内核没起来（{st.last_error or '未知原因'}），已回退内置协议栈"
    host, port = st.socks.split(":")
    server.set_engine((host, int(port)))
    # 等内核真的在监听：不等的话紧接着的自检一定失败，看起来像"换了节点还是打不开"
    import time
    deadline = time.time() + timeout
    while time.time() < deadline:
        if server.engine_alive():
            return True, "内核已切到该节点"
        time.sleep(0.15)
    server.set_engine(None)
    return False, "内核起来了但端口没通，已回退内置协议栈"


def _confirm(server, timeout: float = PROBE_TIMEOUT) -> Tuple[bool, str]:
    """从本地代理端口做一次浏览器视角的自检：这才等于「能不能打开网站」。"""
    if server is None or not server.is_running():
        return False, "本地代理未运行"
    host = server.client_host() if hasattr(server, "client_host") else server.host
    return tunnel_check.probe_via_local_proxy(host, server.port, timeout=timeout)


def _persist(node: Optional[Dict[str, Any]]) -> None:
    if node is None:
        runtime_state.set_selection("auto")
    else:
        runtime_state.set_selection("locked", runtime_state.node_key(node))


def lock_to(server, node: Dict[str, Any], *, verify: bool = True,
            timeout: float = PROBE_TIMEOUT) -> Tuple[bool, str]:
    """锁定并真正生效。返回 (成功, 给人看的一句话)。

    判据只有一条：**从本地代理端口能不能打开网站**（等价于浏览器的路）。
    直连隧道探测（`probe_node`）只用来解释失败原因，不再当作准入门槛，
    以前先直连探测、失败就不锁，会把一些"经内核转发能用、直连探测却过不去"的
    节点挡在门外，用户看到的就是「一键流程能开 Google，手动选这个节点却启用不了」。

    顺序：锁 → 切内核 → 浏览器视角自检；任一步不过就回滚到进来之前的样子，
    不留「锁着但打不开」的半截状态。
    """
    if not node:
        return False, "没有选中节点"
    addr = f"{node.get('ip')}:{node.get('port')}"
    prev = server.rotator.locked_proxy() if server is not None else None
    proxy_up = bool(server is not None and server.is_running())

    if not proxy_up:
        # 本地代理没起，就没有浏览器视角可验：直连探测只当预览，不拦锁
        note = ""
        if verify:
            ok, detail = tunnel_check.probe_node(node, timeout=timeout)
            note = (" · 直连隧道通过" if ok
                    else f" · 直连探测没过（{detail}），启动代理后会自动复验")
        if server is not None:
            server.rotator.lock(node)
        _persist(node)
        return True, f"已锁定 {addr}（本地代理未运行，启动后即走该节点）{note}"

    server.rotator.lock(node)
    _persist(node)
    _, engine_note = _engine_apply(server, node)
    ok2, detail2 = _confirm(server, timeout=timeout)
    if ok2:
        return True, f"已锁定 {addr} · 浏览器路径自检通过（{engine_note}）"

    # 没过：回滚，再说清楚是「这个节点本身不行」还是「本地链路暂时不行」
    if prev is not None:
        server.rotator.lock(prev)
        _persist(prev)
        _engine_apply(server, prev)
    else:
        server.rotator.unlock()
        _persist(None)
        server.set_engine(None)
    probe_ok, probe_detail = (False, "未探测")
    if verify:
        probe_ok, probe_detail = tunnel_check.probe_node(node, timeout=timeout)
    if not probe_ok:
        why = (f"{addr} 打不开 HTTPS（{probe_detail}），这类免费节点常常只能过 HTTP，"
               "换一个；用「单独验证」可复测")
    else:
        why = (f"节点直连能通，但从本地代理端口没打开（{detail2}），已保留原来的出口，"
               "再点一次或换个节点")
    return False, why + f"\n（{engine_note}）"


def unlock(server) -> Tuple[bool, str]:
    """解除锁定，恢复自动选路；内核交回内置协议栈（避免继续指着旧节点）。"""
    if server is not None:
        server.rotator.unlock()
        server.set_engine(None)
    _persist(None)
    return True, "已解除锁定，恢复自动切换"


def adopt_existing_lock(server) -> Tuple[bool, str]:
    """把已经存在的锁（例如启动时从磁盘恢复的）落到内核上，并确认能用。

    启动流程以前只 `rotator.lock()`，内核/内置栈各说各话；这里补上"锁了就要走它"。
    锁的节点不可用时自动解除，别让用户顶着一个死节点以为在加速。
    """
    if server is None:
        return False, "本地代理未运行"
    node = server.rotator.locked_proxy()
    if node is None:
        return False, "没有锁定节点"
    if not store.usable(node):
        server.rotator.unlock()
        _persist(None)
        return False, f"锁定的 {node.get('ip')}:{node.get('port')} 已失效，改为自动选路"
    return lock_to(server, node, verify=False)
