# -*- coding: utf-8 -*-
"""重启后不能断网：系统代理必须有人负责收尾。

现场：程序没退出就关机 → 注册表里 ProxyServer 仍指向 127.0.0.1:8888，
重启后那个端口没人监听，全机网络瘫，用户还得先把程序打开才恢复。
约束：① 开机启动项里要有一次自愈；② 正常退出后要把它清掉；
③ 自愈必须能认出「谁的标记都没有、但代理指向死端口」这种老版本残留。
"""
import re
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
    # 先看注册表是否指着本地端口，再确认端口是否真的没人监听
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


def test_window_match_requires_our_image():
    """标题撞车不许当真：解压出来的「Relay-win64」文件夹窗口、标题里带 Relay 的
    浏览器标签页都会命中标题匹配。拿这个 pid 去 taskkill，掉的就是 explorer.exe
    ——用户看到的就是「第一次运行桌面黑了，重启 explorer 才好」。"""
    src = _read("main.py")
    body = src.split("def _find_app_window", 1)[1].split("_SHOW_EVENT_NAME", 1)[0]
    assert "_is_our_process(_window_pid(h))" in body, \
        "找到的窗口必须验过属主镜像，不能只按标题"
    assert "_SHOW_EVENT_NAME" not in body


def test_shell_processes_are_never_killed():
    """系统外壳进程是黑屏的直接原因，做硬闸门：不管上层判断错成什么样都不许动。"""
    src = _read("main.py")
    assert "_SHELL_IMAGES" in src
    for name in ("explorer.exe", "winlogon.exe", "dwm.exe", "sihost.exe"):
        assert name in src
    kill = src.split("def _kill(", 1)[1].split("def _pid_is_relay", 1)[0]
    assert "_is_shell_process(pid)" in kill
    retire = src.split("def _retire_stale_instance", 1)[1].split("def _instance_file", 1)[0]
    retire = re.sub(r'"""[\s\S]*?"""', "", retire)
    # 注释里也会提到 taskkill（讲为什么），只比代码行
    retire = "\n".join(l for l in retire.splitlines() if not l.strip().startswith("#"))
    # 两道闸门都要在 taskkill 之前
    assert "_is_shell_process(pid)" in retire and "_is_our_process(pid)" in retire
    assert retire.index("_is_shell_process(pid)") < retire.index("taskkill")
    assert retire.index("_is_our_process(pid)") < retire.index("taskkill")


def test_mutex_claim_uses_saved_last_error():
    """`ctypes.windll` 不保存错误码，`GetLastError()` 可能读到上一次无关调用的残留：
    「就我一个」被误判成「已有实例」，接着去接管别人的窗口（黑屏事故的上游）。"""
    src = _read("main.py")
    body = src.split("def _claim_single_instance", 1)[1].split("def _window_pid", 1)[0]
    assert 'WinDLL("kernel32", use_last_error=True)' in body
    assert "ctypes.get_last_error()" in body
    assert "ctypes.GetLastError()" not in body
    # 创建失败时不许进入任何「接管」分支
    assert "if not handle:" in body


def test_dpi_awareness_set_before_any_window():
    """DPI 感知必须在 tk.Tk() 之前：建窗之后再设等于没设，还会触发一次系统重排。"""
    src = _read("main.py")
    main = src.split("def main", 1)[1]
    main = "\n".join(l for l in main.splitlines() if not l.strip().startswith("#"))
    assert main.index("SetProcessDpiAwareness") < main.index("tk.Tk()")
