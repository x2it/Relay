# -*- coding: utf-8 -*-
"""Relay 主入口。"""
import sys
import os
import time
import ctypes
import subprocess
import threading
import json as _json

# 让打包后能正确找到模块
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def _harden_console_io() -> None:
    """控制台编码不容纳中文时不要崩。

    Windows 上 --selftest / --version 之类在 cp1252 控制台里打中文会抛
    UnicodeEncodeError，整个自检直接挂掉，日志里只剩一屏 traceback。
    这里只把「编码不认识的字」替换掉，输出照旧，不改变任何判断。
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream is not None and hasattr(stream, "reconfigure"):
                stream.reconfigure(errors="replace")
        except Exception:
            pass


_harden_console_io()

import tkinter as tk
from tkinter import TclError
from ui.main_window import MainWindow
from config import APP_NAME, APP_VERSION, BRAND_NAME


# ---------- 单实例：Windows 命名互斥量 ----------
_MUTEX_HANDLE = None


def _claim_single_instance() -> bool:
    """尝试占用单实例互斥量。

    返回 True 表示本次是唯一实例；False 表示已有实例在运行。
    handle 保存在模块全局，防止被 GC 释放导致互斥量失效。
    """
    global _MUTEX_HANDLE
    if os.name != "nt":
        return True
    # 必须用 use_last_error=True 的句柄调，否则 ctypes 不保存错误码，
    # `GetLastError()` 读到的可能是上一次无关调用的残留值，那会把「就我一个」
    # 误判成「已经有实例在跑」，接着走去接管别人窗口的路径（历史上这一步
    # 顺着标题撞车杀掉了 explorer，用户看到的是「第一次运行桌面黑了」）。
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    except Exception:
        return True
    handle = kernel32.CreateMutexW(None, False, "Local\\Relay_SingleInstance_Mutex")
    err = ctypes.get_last_error()
    if not handle:
        # 创建失败（极少数受限环境）：宁可让它启动，也不要在这里做任何「接管」动作
        return True
    if err == 183:  # ERROR_ALREADY_EXISTS
        kernel32.CloseHandle(handle)
        return False
    _MUTEX_HANDLE = handle
    return True


def _window_pid(hwnd: int) -> int:
    """窗口属于哪个进程。"""
    pid = ctypes.c_ulong(0)
    ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


def _process_image(pid: int) -> str:
    """进程的可执行文件全路径；取不到返回空串。"""
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    k32 = ctypes.windll.kernel32
    h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = ctypes.c_ulong(1024)
        if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return buf.value
    finally:
        k32.CloseHandle(h)
    return ""


def _process_started_at(pid: int) -> float:
    """进程启动时刻（Unix 秒）；取不到返回 0。"""
    class FILETIME(ctypes.Structure):
        _fields_ = [("dwLowDateTime", ctypes.c_ulong),
                    ("dwHighDateTime", ctypes.c_ulong)]

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    k32 = ctypes.windll.kernel32
    h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return 0.0
    try:
        created, exited, kern, user = FILETIME(), FILETIME(), FILETIME(), FILETIME()
        if not k32.GetProcessTimes(h, ctypes.byref(created), ctypes.byref(exited),
                                   ctypes.byref(kern), ctypes.byref(user)):
            return 0.0
        ticks = (created.dwHighDateTime << 32) | created.dwLowDateTime
        return ticks / 10_000_000.0 - 11644473600.0  # FILETIME(1601) → Unix(1970)
    finally:
        k32.CloseHandle(h)


# 这些进程一旦被结束，用户看到的就是「桌面黑屏、任务栏没了」，只能重启 explorer。
# 单实例接管在极端情况下会碰到它们的 pid（窗口标题撞车、进程号复用），
# 所以这里做成硬闸门：不管上层判断错成什么样，都不许对这些镜像动手。
_SHELL_IMAGES = {
    "explorer.exe", "winlogon.exe", "csrss.exe", "dwm.exe", "wininit.exe",
    "services.exe", "lsass.exe", "smss.exe", "sihost.exe", "taskhostw.exe",
    "ctfmon.exe", "searchhost.exe", "startmenuexperiencehost.exe",
    "shellexperiencehost.exe", "textinputhost.exe", "runtimebroker.exe",
}


def _is_shell_process(pid: int) -> bool:
    """这个 pid 是不是「动一下就黑屏」的系统外壳进程。"""
    img = _process_image(pid)
    return bool(img) and os.path.basename(img).lower() in _SHELL_IMAGES


def _is_our_process(pid: int) -> bool:
    """这个 pid 是不是「我们自己这一份程序」。

    打包版：镜像名与当前 exe 同名（Relay.exe），且同在一个安装目录下；
    源码运行：解释器是 python/pythonw，只能按同名判断（标题已在 `_find_app_window`
    里卡过一道，撞车概率极低，但绝不允许因此去杀非同名进程）。
    """
    img = _process_image(pid)
    if not img:
        return False
    # 只比镜像名，不比目录：覆盖升级要接管的正是另一份目录里的旧 exe（Relay.exe）。
    return os.path.basename(img).lower() == os.path.basename(sys.executable).lower()


def _retire_stale_instance() -> bool:
    """占着单实例锁的如果是「已经被替换掉的旧程序」，结束它并接管。

    覆盖安装后旧进程常驻托盘：双击新版只会把旧窗口提到前台，用户看到的
    还是旧界面、旧版本号，等于「装了没生效」。判定看两条事实：
    ① 运行中的 exe 路径与当前 exe 不同（另一份安装）；
    ② 运行中的 exe 文件被改写过，exe 的修改时间晚于进程启动时间，
       说明进程跑的是替换前的旧文件。
    命中任一条，就结束旧进程，等它释放互斥量后由当前版本接管。
    """
    hwnd = _find_app_window()
    if not hwnd:
        return False
    pid = _window_pid(hwnd)
    if pid <= 0:
        return False
    # 第一道闸门：占着这个窗口的必须真的是「Relay 这个程序」。
    # 只按标题找窗口是不够的，解压出来的文件夹窗口、浏览器标签页都可能叫
    # 「Relay …」，照着标题去 taskkill 会杀掉 explorer.exe，用户看到的就是
    # 「第一次运行，桌面黑了，得重启 explorer」。所以这里先验镜像名，
    # 再验它不在系统外壳名单里，两条都过了才允许往下判断 stale。
    if _is_shell_process(pid) or not _is_our_process(pid):
        return False
    other = _process_image(pid)
    me = os.path.abspath(sys.executable)
    stale = False
    if other:
        same = os.path.normcase(os.path.abspath(other)) == os.path.normcase(me)
        if not same:
            stale = True
        else:
            try:
                if os.path.getmtime(me) > _process_started_at(pid) + 1:
                    stale = True
            except Exception:
                pass
    if not stale:
        return False
    try:
        subprocess.run(["taskkill", "/F", "/PID", str(pid)],
                       capture_output=True, timeout=10,
                       creationflags=0x08000000)  # CREATE_NO_WINDOW
    except Exception:
        return False
    for _ in range(24):
        time.sleep(0.25)
        if _claim_single_instance():
            return True
    return False


def _instance_file() -> str:
    from config import DATA_DIR
    return os.path.join(DATA_DIR, "instance.json")


def _write_instance(stamp: dict) -> None:
    """把自己的 pid / 版本 / exe 写下来，供下一次启动判断「该叫醒还是该替换」。"""
    try:
        os.makedirs(os.path.dirname(_instance_file()), exist_ok=True)
        with open(_instance_file(), "w", encoding="utf-8") as f:
            _json.dump(stamp, f, ensure_ascii=False)
    except Exception:
        pass


def _read_instance() -> dict:
    try:
        with open(_instance_file(), encoding="utf-8") as f:
            d = _json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _kill(pid: int) -> bool:
    if pid <= 0 or pid == os.getpid():
        return False
    if _is_shell_process(pid):
        return False
    try:
        subprocess.run(["taskkill", "/F", "/PID", str(pid)],
                       capture_output=True, timeout=10,
                       creationflags=0x08000000)  # CREATE_NO_WINDOW
        return True
    except Exception:
        return False


def _pid_is_relay(pid: int) -> bool:
    """这个 pid 现在真的是 Relay 吗？

    必须查：`instance.json` 里记的是「上次那个进程号」，进程号会被系统复用。
    关机重启后那个号很可能已经属于别的程序（资源管理器、杀软……），照着旧记录
    `taskkill /F` 一下，用户看到的就是「又点了一次图标，电脑黑屏了」。
    只有镜像名确实是 Relay.exe 才允许结束。
    """
    if pid <= 0 or pid == os.getpid():
        return False
    img = _process_image(pid)
    if not img:
        return False
    return os.path.basename(img).lower() == os.path.basename(sys.executable).lower()


def _take_over_from_older_build() -> bool:
    """占着锁的实例如果是别的版本，就结束它并由当前版本接管。

    覆盖安装最常见的现场：旧版还在托盘里跑，新版双击只把旧窗口提到前台，
    界面还是旧版本、旧文案，用户以为「装了没生效」。这里用实例文件里的
    版本号判断，比「exe 路径是否相同」可靠（同路径覆盖升级时路径必然相同）。
    """
    stamp = _read_instance()
    pid = int(stamp.get("pid") or 0)
    ver = str(stamp.get("version") or "")
    # 版本不同 + 那个号现在确实是 Relay，才结束它；否则只当作过期记录清掉
    if not _pid_is_relay(pid):
        if stamp:
            try:
                os.remove(_instance_file())
            except Exception:
                pass
        return False
    if ver and ver != APP_VERSION and _kill(pid):
        for _ in range(24):
            time.sleep(0.25)
            if _claim_single_instance():
                return True
    return False


def _crash_on_start(exc: BaseException) -> None:
    """界面起不来时：把原因写进日志、把系统代理修回去、给一句白话。

    「新版双击没反应」这类反馈最难查，因为打包后没有 stderr。这里把 traceback
    落到 `data/crash.log`，同时执行一次代理自愈，否则界面没起来、代理还指着
    一个不存在的端口，用户看到的就是「装了个新版，然后整台机器断网」。
    """
    import traceback
    detail = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    try:
        from config import DATA_DIR
        os.makedirs(DATA_DIR, exist_ok=True)
        path = os.path.join(DATA_DIR, "crash.log")
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} v{APP_VERSION} =====\n")
            f.write(detail)
        print(f"[Relay] 启动失败，详情见 {path}")
    except Exception:
        pass
    try:
        from core import errlog
        errlog.record(exc, "main.startup")
    except Exception:
        pass
    try:
        from core.local_proxy import SystemProxyManager
        mgr = SystemProxyManager()
        mgr.recover_leftover()
        mgr.heal_orphan()
    except Exception:
        pass
    try:
        from tkinter import messagebox
        messagebox.showerror(
            f"{APP_NAME} 启动失败",
            "界面没能起来，已把系统代理恢复原状，网络不受影响。\n\n"
            f"原因：{type(exc).__name__}: {exc}\n"
            "详情见数据目录下的 crash.log。")
    except Exception:
        pass


def _notify_already_running():
    """已有实例时提示用户（无 tk 依赖）。"""
    ctypes.windll.user32.MessageBoxW(
        None, f"{APP_NAME} 已在运行，请勿重复打开。", APP_NAME, 0x40)
def _find_app_window() -> int:
    """找主窗口：标题以「Relay」开头（3.3.31 起），旧标题「节点加速控制台」作兜底。"""
    user32 = ctypes.windll.user32
    hits = []
    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def _cb(hwnd, _lparam):
        n = user32.GetWindowTextLengthW(hwnd)
        if n > 0:
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            if (buf.value.startswith("Relay") or BRAND_NAME in buf.value
                    or "节点加速控制台" in buf.value):
                hits.append(hwnd)
        return True

    user32.EnumWindows(WNDENUMPROC(_cb), 0)
    # 标题会撞车（「Relay」文件夹窗口、浏览器标签页都算），所以候选窗必须属于
    # 我们自己这份程序；否则「叫醒已有实例」会把别人的窗口提上来，接管逻辑更会
    # 顺着这个 pid 去结束别人（历史事故：杀掉 explorer，桌面黑屏）。
    hits = [h for h in hits if _is_our_process(_window_pid(h))]
    for h in hits:
        if user32.IsWindowVisible(h):
            return h
    return hits[0] if hits else 0


_SHOW_EVENT_NAME = "Local\\Relay_ShowWindow"


def _activate_existing_instance() -> bool:
    """叫醒已有实例：把它从托盘/后台提上来，而不是甩一句「已在运行」。"""
    created = False
    try:
        kernel32 = ctypes.windll.kernel32
        user32 = ctypes.windll.user32
        ev = kernel32.CreateEventW(None, False, False, _SHOW_EVENT_NAME)
        if ev:
            kernel32.SetEvent(ev)
            created = True
        hwnd = _find_app_window()
        if hwnd:
            user32.ShowWindow(hwnd, 9)          # SW_RESTORE
            user32.SetForegroundWindow(hwnd)
            return True
    except Exception:
        pass
    return created


def _spawn_show_listener(win):
    """运行中实例：等第二个进程发来的「把我叫出来」信号。"""
    try:
        kernel32 = ctypes.windll.kernel32
        ev = kernel32.CreateEventW(None, False, False, _SHOW_EVENT_NAME)
    except Exception:
        return
    if not ev:
        return

    def loop():
        while True:
            try:
                if kernel32.WaitForSingleObject(ev, 1000) == 0:
                    win.root.after(0, win.restore_window)
            except Exception:
                return

    threading.Thread(target=loop, daemon=True, name="relay-show-listener").start()




def _set_window_icon(root: tk.Tk):
    """设置窗口图标（打包与开发环境均生效）。

    标题栏(iconbitmap) / 任务栏(iconphoto) / 托盘 用同一份 ico，
    否则会出现"标题栏一个图标、任务栏另一个图标"的不一致。
    """
    candidates = []
    if getattr(sys, "frozen", False):
        candidates.append(os.path.join(sys._MEIPASS, "assets", "Relay.ico"))
    candidates.append(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "assets", "Relay.ico"))
    for c in candidates:
        if os.path.exists(c):
            try:
                root.iconbitmap(c)
                root.wm_iconbitmap(default=c)
            except Exception:
                pass
            # 任务栏图标：PhotoImage 不认 ico，先转一张临时 png
            try:
                from PIL import Image
                import tempfile
                png = os.path.join(tempfile.gettempdir(), "relay_window_icon.png")
                Image.open(c).convert("RGBA").resize((64, 64)).save(png)
                img = tk.PhotoImage(file=png)
                root.iconphoto(True, img)
                root._relay_icon = img  # 防止被回收后图标丢失
            except Exception:
                pass
            return


def main():
    # 无界面自检：安装后验证这台机器能否真的出去（不进界面、不占单实例锁）
    # `Relay.exe --heal-proxy`：开机自愈。由开机启动项调用，只为修好
    # 「上次没退出就被关机，系统代理指向一个已经没人的端口」这种现场。
    if "--heal-proxy" in sys.argv:
        try:
            from core.local_proxy import SystemProxyManager
            mgr = SystemProxyManager()
            msgs = [m for m in (mgr.recover_leftover(), mgr.heal_orphan()) if m]
            for m in msgs:
                print(f"[Relay] {m}")
        except Exception as exc:  # noqa: BLE001 - 自愈失败必须留痕
            try:
                from core import errlog
                errlog.record(exc, "main.heal_proxy")
            except Exception:
                pass
        return

    # `Relay.exe --cleanup`：一键清理「上次没退干净」留下的内核进程。
    # 现场是：点过退出，窗口没了，但 bin\sing-box.exe 还在跑，安装目录删不掉
    # （「文件夹正在使用」）。清理范围只两种，别的客户端正在用的那份不碰：
    #   ① 孤儿内核：父进程已经不在了（上次是被强杀/断电）；
    #   ② 住在 Relay 目录里的内核：路径里带 relay，一眼是我们自己的安装。
    if "--cleanup" in sys.argv:
        from core import exitclean, proc as _proc
        hits = {}
        for it in _proc.strays(name="sing-box"):
            if it["orphan"] or "relay" in os.path.normcase(it["path"] or ""):
                hits[it["pid"]] = it
        killed = [pid for pid in hits if _proc.kill_tree(pid)]
        for pid, it in hits.items():
            mark = "已结束" if pid in killed else "结束失败"
            print(f"[cleanup] {it['path'] or it['name']} (pid {pid}) {mark}")
        if not hits:
            print("[cleanup] 没有残留内核进程：上次是干净退出")
        else:
            print(f"[cleanup] 共 {len(killed)}/{len(hits)} 个已结束，安装目录现在可以删除")
        exitclean.write([{"step": "cleanup", "ok": len(killed) == len(hits), "ms": 0}],
                        killed=killed, note="--cleanup")
        return

    # `Relay.exe --version`：不用打开界面就能确认「手上这个 exe 是哪一版」。
    # 覆盖安装后「界面没变」的疑问，最后都落在这句上。
    if "--version" in sys.argv or "-V" in sys.argv:
        print(f"{APP_NAME} {APP_VERSION}")
        return

    if "--selftest" in sys.argv:
        from core import selftest
        sys.exit(selftest.main([a for a in sys.argv[1:] if a != "--selftest"]))

    # 无界面导入订阅：脚本 / Agent / 排障用，和界面走同一份 core.feeds
    if "--import-sub" in sys.argv:
        import json as _json
        argv = [a for a in sys.argv[1:] if a != "--import-sub"]
        url = argv[0] if argv and not argv[0].startswith("-") else ""
        rest = argv[1:] if url else argv
        out_path = ""
        for i, a in enumerate(rest):
            if a == "--json" and i + 1 < len(rest):
                out_path = rest[i + 1]
        from core import feeds, store
        rep = feeds.ingest(url=url)
        if rep.get("items"):
            merged, added = store.merge_proxies(store.load_proxies(), rep["items"])
            store.save_proxies(merged)
            rep["added"], rep["total"] = added, len(merged)
        line = (f"[import] {rep.get('count', 0)} 个节点（{rep.get('format') or '未知格式'}）"
                f" 新增 {rep.get('added', 0)}  {rep.get('error') or ''}")
        if out_path:
            with open(out_path, "w", encoding="utf-8") as f:
                _json.dump(rep, f, ensure_ascii=False, indent=2)
        if sys.stdout is not None:
            print(line)
        else:
            try:
                import ctypes
                ctypes.windll.user32.MessageBoxW(None, line, "Relay · 订阅导入", 0x40)
            except Exception:
                pass
        sys.exit(0 if rep.get("items") else 1)

    # 无界面验证节点池：与界面「验证全部」同一条路径（加密节点走真实内核）
    if "--verify" in sys.argv:
        import json as _json
        argv = [a for a in sys.argv[1:] if a != "--verify"]
        out_path = ""
        limit = 0
        for i, a in enumerate(argv):
            if a == "--json" and i + 1 < len(argv):
                out_path = argv[i + 1]
            if a == "--limit" and i + 1 < len(argv):
                try:
                    limit = int(argv[i + 1])
                except Exception:
                    limit = 0
        from core import checker, store
        pool = store.load_proxies()
        targets = pool[:limit] if limit else pool
        rows = []
        for n in targets:
            checker.check_one(n)
            rows.append({"node": f"{n.get('protocol')}://{n.get('ip')}:{n.get('port')}",
                         "name": n.get("name", ""), "alive": bool(n.get("alive")),
                         "https_ok": bool(n.get("https_ok")), "latency_ms": n.get("latency_ms", 0)})
        alive = sum(1 for r in rows if r["alive"])
        store.save_proxies(pool)  # 验证结论写回节点池，界面/接口读到的才是真实状态
        rep = {"checked": len(rows), "alive": alive, "items": rows}
        if out_path:
            with open(out_path, "w", encoding="utf-8") as f:
                _json.dump(rep, f, ensure_ascii=False, indent=2)
        line = f"[verify] 验证 {len(rows)} 个，可用 {alive} 个"
        if sys.stdout is not None:
            print(line)
        sys.exit(0 if alive else 1)

    # 无界面自动选路：给一个站点，现测现选，输出真能打开它的最快节点
    if "--autopick" in sys.argv:
        import json as _json
        argv = [a for a in sys.argv[1:] if a != "--autopick"]
        site, out_path = "google.com", ""
        for i, a in enumerate(argv):
            if a == "--site" and i + 1 < len(argv):
                site = argv[i + 1]
            if a == "--json" and i + 1 < len(argv):
                out_path = argv[i + 1]
        from core import ready
        url = site if "://" in site else f"https://{site}"
        from core import store as _store
        rep = ready.find_ready(ready.ReadyBar(url=url, need=1),
                               workers=_store.load_settings().get("probe_workers", 16))
        best = (rep.get("ready") or [None])[0]
        out = {"site": site, "message": rep.get("message"),
               "probed": rep.get("probed"),
               "node": ({"ip": best.get("ip"), "port": best.get("port"),
                         "protocol": best.get("protocol"),
                         "latency_ms": best.get("latency_ms"),
                         "speed_kbps": best.get("speed_kbps")} if best else None)}
        if out_path:
            with open(out_path, "w", encoding="utf-8") as f:
                _json.dump(out, f, ensure_ascii=False, indent=2)
        if sys.stdout is not None:
            if best:
                print(f"[pick] {site} -> {best.get('ip')}:{best.get('port')}"
                      f" ({best.get('protocol')}, {best.get('latency_ms')}ms)")
            else:
                print(f"[pick] {site} 没有可用节点：{rep.get('message')}")
        sys.exit(0 if best else 1)

    # 无界面快筛：几十秒判断免费池今天有没有戏（与界面/网页同一份 core.quickscan）
    if "--quickscan" in sys.argv:
        import json as _json
        argv = [a for a in sys.argv[1:] if a != "--quickscan"]
        out_path = ""
        limit, budget = 160, 60.0
        for i, a in enumerate(argv):
            if a == "--json" and i + 1 < len(argv):
                out_path = argv[i + 1]
            if a in ("--limit", "--sample") and i + 1 < len(argv):
                try:
                    limit = int(argv[i + 1])      # 0 = 不限，全量快筛
                except Exception:
                    limit = 160
            if a == "--budget" and i + 1 < len(argv):
                try:
                    budget = max(5.0, float(argv[i + 1]))
                except Exception:
                    budget = 60.0
        from core import detection, quickscan, store
        if limit < 0:
            limit = detection.SAMPLE_DEFAULT
        rep = quickscan.scan(store.load_proxies(), budget_s=budget, limit=limit)
        if out_path:
            with open(out_path, "w", encoding="utf-8") as f:
                _json.dump(rep, f, ensure_ascii=False, indent=2)
        if sys.stdout is not None:
            print("[quick] " + quickscan.summary_text(rep))
            print("[quick] " + rep["advice"])
        sys.exit(0 if rep["verdict"] == quickscan.VERDICT_OK else 1)

    # 单实例：已有实例在运行时，先判断它是不是「被替换掉的旧程序」。
    # 是旧程序就结束它、由当前版本接管（覆盖安装后必须看到新版本）；
    # 是同一份程序才唤醒它，避免开两个实例抢同一个端口。
    if not _claim_single_instance():
        if not _take_over_from_older_build() and not _retire_stale_instance():
            if not _activate_existing_instance():
                _notify_already_running()
            return

    _write_instance({"pid": os.getpid(), "version": APP_VERSION,
                     "exe": os.path.abspath(sys.executable),
                     "started": time.strftime("%Y-%m-%d %H:%M:%S")})

    # 上一次如果是被强杀 / 断电 / 蓝屏，我们起的内核可能还活着，继续锁着 bin 目录：
    # 于是「装了新版却删不掉旧目录」。开局先把自己这份程序目录里的残留内核清掉。
    try:
        from core import proc as _proc
        _gone = _proc.kill_strays(name="sing-box", prefix=_base_dir())
        if _gone:
            print(f"[Relay] 启动前清掉上次残留的内核进程：{_gone}")
    except Exception:
        pass

    # 数据迁移先于界面：老版本数据升级到当前结构，失败也不阻塞启动
    try:
        from core import migrations
        rep = migrations.ensure()
        if rep.get("changed") or rep.get("errors"):
            print(f"[Relay] 数据迁移 v{rep.get('from')}→v{rep.get('to')}："
                  f"{rep.get('changed')} {rep.get('errors') or ''}")
    except Exception as exc:
        print(f"[Relay] 数据迁移跳过：{exc}")

    # 任务栏归组：不加这句，Windows 会把进程挂到 python.exe 的图标上，
    # 于是标题栏是我们的图标、任务栏却是解释器图标，正是"内外图标不一致"。
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("com.x2it.relay")
    except Exception:
        pass

    # 上次被强杀/断电时系统代理可能还指着本地端口：先自愈再开界面。
    # 否则用户看到的第一件事是「浏览器打不开任何网页」，而现场的开关看起来是「关」。
    try:
        from core.local_proxy import SystemProxyManager
        leftover_msg = SystemProxyManager().recover_leftover()
        if leftover_msg:
            print(f"[Relay] {leftover_msg}")
    except Exception as exc:  # noqa: BLE001 - 自愈失败不能挡启动
        from core import errlog
        errlog.record(exc, "main.recover_leftover")

    # 高 DPI 自适应必须在创建第一个窗口之前设：放到 tk.Tk() 之后等于没设，
    # 已创建的窗口还会在感知切换时被系统重排一次（模糊、控件错位就是这么来的）。
    try:
        from ctypes import windll
        try:
            windll.shcore.SetProcessDpiAwareness(1)     # 系统级 DPI 感知
        except Exception:
            windll.user32.SetProcessDPIAware()          # Win7/8 兜底
    except Exception:
        pass

    try:
        root = tk.Tk()
        _set_window_icon(root)
        app = MainWindow(root)
    except Exception as exc:  # noqa: BLE001 - 启动失败必须留痕 + 别把网络留在坏状态
        _crash_on_start(exc)
        return

    # Tk 的回调异常默认只往 stderr 打印；打包成 exe 后没有 stderr，等于完全静默：
    # 按钮点下去没反应、界面状态错乱，用户和我们都看不到是哪一行炸的。
    # 这里统一接住：记一条到 errlog（诊断面板第 7 节能看到），并在状态行说一句。
    def _tk_exception(exc_type, exc, tb):
        from core import errlog
        # 控件已销毁的竞态：后台线程收尾或上一轮 after 回调碰到刚被关掉的窗口，
        # Tk 只会报 invalid command name "...!roundedbutton2"。用户关窗那一刻
        # 这个动作本来就没意义了，既不是功能坏了，也不该进诊断第 7 节制造恐慌。
        if exc_type is TclError or isinstance(exc, TclError):
            msg = str(exc)
            if "invalid command name" in msg or "application has been destroyed" in msg:
                return
        # 只记一条摘要不够用：真机上出现过只留
        # 「Misc.configure() takes from 1 to 2 positional …」而查不到是哪一行，
        # 所以把出错位置（文件:行）一并带进 detail。
        spot = ""
        try:
            import traceback
            frames = traceback.extract_tb(tb)
            if frames:
                last = frames[-1]
                spot = f"{os.path.basename(last.filename)}:{last.lineno} {last.name}"
        except Exception:
            spot = ""
        try:
            errlog.record(exc, "ui.callback", spot)
        except Exception:
            pass
        # 界面只给一句人话：类名与英文原文（'tuple' object has no attribute
        # 'get'）对用户没有信息量，反而像程序在把内部日志吐到脸上。
        # 真要排查，诊断第 7 节里有 where / kind / message / 出错行，可一键复制。
        try:
            if isinstance(exc, (AttributeError, TypeError, KeyError, IndexError,
                                NameError, UnboundLocalError)):
                text = "界面操作出错 · 已记入诊断（第 7 节可复制反馈）"
            else:
                text = f"界面操作出错 · {exc}"
            app.prog_lbl.configure(text=text)
        except Exception:
            pass

    root.report_callback_exception = _tk_exception
    root.protocol("WM_DELETE_WINDOW", app.on_close)
    _spawn_show_listener(app)
    import atexit
    atexit.register(lambda: _global_cleanup(app))
    root.mainloop()
    # 主循环结束 = 用户要退出（或界面崩了）。走到这里必须确保进程真的结束：
    # 否则残留的 exe / 内核进程会把安装目录锁住，用户删不掉、覆盖安装失败。
    _finalize(app)


def _base_dir() -> str:
    """这份程序所在的目录（打包后 = exe 同级）。"""
    return os.path.dirname(os.path.abspath(sys.executable))


def _global_cleanup(app=None) -> None:
    """所有退出路径共用的收尾（正常退出、异常退出、atexit）。

    只做「不依赖窗口」的三件事：系统代理还原、内核停止、本目录残留内核清理。
    每件事单独兜底，任何一步失败都不影响其它步，退出路径上不许再抛异常。
    """
    try:
        mgr = getattr(app, "sys_proxy_mgr", None)
        if mgr is not None and mgr.is_applied:
            mgr.emergency_restore()
    except Exception:
        pass
    try:
        from core.engine import ENGINE
        ENGINE.stop()
    except Exception:
        pass
    try:
        from core import proc as _proc
        _proc.kill_strays(name="sing-box", prefix=_base_dir())
    except Exception:
        pass


def _finalize(app=None) -> None:
    """主循环之后的最后一环：做完该做的，然后确定性地结束进程。

    为什么必须 `os._exit`：Tk 主循环退出后，解释器还要等所有非 daemon 线程、
    还要跑 atexit。托盘后端线程、控制台连接线程、内核监督线程里任何一个卡住，
    Relay.exe 就会「窗口没了、进程还在」，把安装目录锁死，用户看到的就是
    「点了退出，文件夹正在使用，删不掉」。这里先把清理做完（还原代理、停内核、
    关日志、刷输出），再硬退出，不给任何线程拖住进程的机会。
    """
    _global_cleanup(app)
    try:
        import logging
        logging.shutdown()
    except Exception:
        pass
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream is not None:
                stream.flush()
        except Exception:
            pass
    os._exit(0)


def _entry():
    """最外层兜底：`main()` 里的异常一律落 `crash.log`，不静默消失。

    「双击没反应 / 开着开着没了」这类反馈，打包后 stderr 是空的，只有落盘能查。
    """
    try:
        main()
    except SystemExit:
        raise
    except BaseException as exc:  # noqa: BLE001 - 顶层不允许漏
        _crash_on_start(exc)
        raise


if __name__ == "__main__":
    _entry()
