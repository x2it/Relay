# -*- coding: utf-8 -*-
r"""退出必须退干净：进程真的结束、内核真的停、目录不再被占。

用户的口径是「点了退出，文件夹删不掉，说明没退干净」。这条链路有三处会漏：
  ① 内核对（sing-box）从来没被停过——退出后它继续占着 bin\sing-box.exe；
  ② 退出流程中间抛异常就再也走不到 destroy，窗口僵着、进程赖着；
  ③ 主循环结束后还有线程没结束，解释器不退出，Relay.exe 自己锁住目录。

所以这里的断言分两类：能在任何平台真跑的（真起进程、真杀、真判死活），
和只能靠源码守卫的（Windows 界面，vm 上没有显示器）。
"""
from __future__ import annotations

import io
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import proc as proc_mod  # noqa: E402


# ---------------------------------------------------------------- 真进程行为

def _spawn_sleeper(name_hint: str = "relay-test-child") -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)", name_hint],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def test_is_alive_tracks_real_process():
    p = _spawn_sleeper()
    try:
        assert proc_mod.is_alive(p.pid)
        assert proc_mod.image_path(p.pid)
    finally:
        p.kill()
        p.wait(timeout=10)
    assert not proc_mod.is_alive(p.pid)


def test_kill_tree_really_ends_the_process():
    """停内核的三级兜底里，最后一级必须是「确认消失」，不是「发过信号」。"""
    p = _spawn_sleeper()
    assert proc_mod.kill_tree(p.pid, timeout=10) is True
    assert not proc_mod.is_alive(p.pid)
    assert p.poll() is not None


def test_engine_stop_confirms_the_process_is_gone():
    """引擎 stop 必须真把子进程停掉，并且把 pid 归零（界面据此说「未运行」）。"""
    from core.engine import SingBoxEngine
    eng = SingBoxEngine()
    p = _spawn_sleeper()
    eng._proc = p
    eng._socks_port = 0
    eng._status.running = True
    eng._status.pid = p.pid
    assert eng.stop() is True
    assert p.poll() is not None
    assert eng._status.pid == 0
    assert eng._status.running is False


def test_strays_only_reports_matching_processes():
    """残留扫描只认「镜像名匹配 + 在指定目录里」，绝不误伤别的程序。"""
    p = _spawn_sleeper("relay-test-stray")
    try:
        mine = proc_mod.strays(name="python", prefix=os.path.dirname(sys.executable))
        assert all(it["pid"] != 0 for it in mine)
        # 换一个不存在的名字 → 一定扫不到任何东西（不会把什么都算残留）
        assert proc_mod.strays(name="sing-box-nonexistent") == []
    finally:
        p.kill()
        p.wait(timeout=10)


# ---------------------------------------------------------------- 源码守卫

def _read(*parts: str) -> str:
    return io.open(ROOT.joinpath(*parts), encoding="utf-8").read()


def test_quit_stops_the_engine():
    """退出步骤表里必须有「内核」——以前就是漏了这一条，目录才被锁住。"""
    src = _read("ui", "main_window.py")
    steps = src.split("def _shutdown_steps(", 1)[1].split("def _stop_hotkey", 1)[0]
    assert '"内核"' in steps, "退出必须停 sing-box，否则 bin 目录一直被占"
    assert "ENGINE.stop()" in steps


def test_every_quit_step_is_isolated_and_window_always_dies():
    """单步失败不能挡住退出：每一步单独 try，destroy 必须在最后无条件执行。"""
    src = _read("ui", "main_window.py")
    quit_fn = src.split("def quit_app(", 1)[1].split("\n    def ", 1)[0]
    assert "for name, step in self._shutdown_steps()" in quit_fn
    assert "except Exception as exc" in quit_fn, "单步异常必须就地接住"
    assert quit_fn.index("self.root.destroy()") > quit_fn.index("_shutdown_steps()")
    assert "exitclean.write(" in quit_fn, "退出结果必须落盘，才能被诊断面板核对"
    # 幂等：多条路径（顶栏/托盘/热键）同时触发也只退一次
    assert "_quitting" in quit_fn


def test_stop_server_also_stops_engine():
    """「关掉本地代理」也要停内核：否则关了之后目录照样删不掉。"""
    src = _read("ui", "main_window.py")
    body = src.split("def _stop_server(", 1)[1].split("\n    def ", 1)[0]
    assert "ENGINE.stop()" in body


def test_mainloop_end_is_followed_by_hard_exit():
    """主循环之后必须硬退出：任何卡住的线程都不许把进程留在后台。"""
    src = _read("main.py")
    body = src.split("root.mainloop()", 1)[1]
    assert "_finalize(app)" in body
    fin = src.split("def _finalize(", 1)[1].split("\ndef ", 1)[0]
    assert "os._exit(0)" in fin
    # 硬退出之前，该做的三件事都得先做完
    assert "_global_cleanup(app)" in fin
    assert "logging.shutdown()" in fin
    assert "flush()" in fin
    cleanup = src.split("def _global_cleanup(", 1)[1].split("\ndef ", 1)[0]
    assert "emergency_restore()" in cleanup
    assert "ENGINE.stop()" in cleanup
    assert "kill_strays(" in cleanup


def test_cleanup_entry_point_exists():
    """给了用户一条不用进界面的清理命令：`Relay.exe --cleanup`。"""
    src = _read("main.py")
    assert '"--cleanup" in sys.argv' in src
    block = src.split('"--cleanup" in sys.argv', 1)[1].split("--version", 1)[0]
    assert "kill_tree(" in block
    assert 'it["orphan"]' in block, "孤儿内核要清"
    assert '"relay" in os.path.normcase' in block, "住在 Relay 目录里的内核也清"
    assert "for it in _proc.strays(" in block, "先把候选列出来再动手，不是盲目全杀"


def test_startup_sweeps_leftover_engine():
    """上次被强杀/断电留下的内核，开局就该清掉，否则新版也删不掉旧目录。"""
    src = _read("main.py")
    block = src.split("_write_instance(", 1)[1].split("from core import migrations", 1)[0]
    assert "kill_strays(" in block
