# -*- coding: utf-8 -*-
"""重启后不能断网：系统代理必须有人负责收尾。

现场：程序没退出就关机 → 注册表里 ProxyServer 仍指向 127.0.0.1:8888，
重启后那个端口没人监听，全机网络瘫，用户还得先把程序打开才恢复。
约束：① 开机启动项里要有一次自愈；② 正常退出后要把它清掉；
③ 自愈必须能认出「谁的标记都没有、但代理指向死端口」这种老版本残留。
"""
from pathlib import Path

from core.local_proxy import SystemProxyManager

ROOT = Path(__file__).resolve().parents[1]


def _read(*parts) -> str:
    return ROOT.joinpath(*parts).read_text(encoding="utf-8")


def test_login_heal_is_installed_when_taking_over():
    src = _read("core", "local_proxy.py")
    enable = src.split("def enable", 1)[1].split("def restore", 1)[0]
    assert "install_login_heal()" in enable


def test_login_heal_is_removed_after_clean_restore():
    src = _read("core", "local_proxy.py")
    body = src.split("def restore", 1)[1].split("def _clear_marker", 1)[0]
    assert "remove_login_heal()" in body


def test_orphan_heal_looks_at_registry_and_port():
    src = _read("core", "local_proxy.py")
    body = src.split("def heal_orphan", 1)[1].split("def is_proxy_broken", 1)[0]
    # 先看注册表是否指着本机端口，再确认端口是否真的没人监听
    assert "ProxyServer" in body and "ProxyEnable" in body
    assert "create_connection" in body
    assert "self.restore()" in body


def test_heal_cli_entry_exists():
    src = _read("main.py")
    assert '"--heal-proxy" in sys.argv' in src
    assert "heal_orphan()" in src


def test_startup_failure_does_not_leave_broken_proxy():
    src = _read("main.py")
    crash = src.split("def _crash_on_start", 1)[1].split("def _notify_already_running", 1)[0]
    assert "crash.log" in crash
    assert "heal_orphan()" in crash


def test_orphan_heal_is_a_noop_on_non_windows():
    # 非 Windows 上读注册表必然失败，函数必须静默返回 None 而不是抛异常
    assert SystemProxyManager().heal_orphan() is None


def test_never_kill_by_stale_pid_record():
    """重启后进程号会被复用：照着旧记录 taskkill，可能杀掉资源管理器（用户：黑屏）。

    锁定规则：结束任何进程之前，必须确认该 pid 的镜像名确实是 Relay.exe。
    """
    src = _read("main.py")
    assert "def _pid_is_relay" in src
    body = src.split("def _take_over_from_older_build", 1)[1].split("def _notify", 1)[0]
    assert "_pid_is_relay(pid)" in body
    # 校验必须发生在 _kill 之前
    assert body.index("_pid_is_relay(pid)") < body.index("_kill(pid)")
