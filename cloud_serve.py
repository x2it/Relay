# -*- coding: utf-8 -*-
"""Relay 在线发布入口：单端口 HTTP 服务，供外部 API / CLI / 订阅互通验证。

设计要点：
- 只用独立数据目录（RELAY_DATA_DIR），不读取本机 data/ 里的用户订阅凭据；
- **默认真实模式**：节点池来自用户导入的订阅，不注入任何演示假节点。
  只有显式设置 RELAY_CLOUD_DEMO=1 才启用演示池（仅供截图与集成测试）；
- 对外绑定 0.0.0.0 必须设置访问口令：首次启动生成随机 token 并落盘，
  外部调用需带 ?token=<token>；对外供应另用独立 sub_key（/api/sub/share）。
- 监听 PORT 环境变量，配合发布平台注入的端口。
"""
from __future__ import annotations

import os
import secrets

ROOT = os.path.dirname(os.path.abspath(__file__))
os.environ["RELAY_DATA_DIR"] = os.environ.get("RELAY_CLOUD_DATA_DIR") or os.path.join(
    ROOT, ".cloud-data"
)
# 默认不启用演示池：真实部署必须用用户自己的订阅，不要假节点混进去。
# 需要截图/集成测试时显式打开。
os.environ.setdefault("RELAY_CLOUD_DEMO", "0")

from config import DATA_DIR, SETTINGS_FILE  # noqa: E402
from console.api import build_default_app   # noqa: E402
from console.server import serve            # noqa: E402
from core import store                      # noqa: E402


def ensure_token(port: int) -> str:
    s = store.load_settings()
    tok = str(s.get("auth_token") or s.get("token") or "")
    changed = False
    if not tok:
        tok = secrets.token_urlsafe(16)
        s["auth_token"] = tok
        s["token"] = tok
        changed = True
    if s.get("local_host") != "0.0.0.0" or int(s.get("local_port") or 0) != port:
        s["local_host"] = "0.0.0.0"
        s["local_port"] = port
        changed = True
    if changed:
        store.save_settings(s)
    return tok


def _hooks():
    """接入抓取 / 验证能力。

    独立运行的控制台若不传 hooks，probe 插件会返回 409
    「当前运行模式未接入验证能力」，部署到电脑端后
    「找可用」按钮就是死的，节点永远停在「未测速」，
    订阅也因此永远是空的（订阅只导出 alive 节点）。

    这里把 core 里的真实实现接上，与桌面端同一套路径。
    """
    def _fetch(sources, on_progress=None):
        from core.fetcher import fetch_all
        return fetch_all(sources, on_progress=on_progress)

    def _sources():
        return store.load_sources()

    def _check(proxies, on_done=None, test_url=None):
        from core.checker import check_batch
        kw = {"on_done": on_done}
        if test_url:
            kw["test_url"] = test_url
        return check_batch(proxies, **kw)

    return {"fetch": _fetch, "sources": _sources, "check": _check}


def main() -> int:
    port = int(os.environ.get("PORT") or 8765)
    token = ensure_token(port)
    # 读取时也默认 "0"：若环境变量被显式设为空串，不能回落到演示池。
    # 真实部署必须用用户自己的订阅节点。
    demo = os.environ.get("RELAY_CLOUD_DEMO", "0").lower() not in ("0", "false", "no", "")
    app = build_default_app(demo=demo, hooks=_hooks())
    # demo 模式下 app.settings 来自内存缺省，补上 token 以通过 serve 的对外绑定检查
    if not str((app.settings or {}).get("token") or ""):
        app.settings["token"] = token
    if not str((app.settings or {}).get("auth_token") or ""):
        app.settings["auth_token"] = token
    httpd = serve(app, "0.0.0.0", port)
    _install_exit_cleanup(app)
    print(f"[Relay Cloud] listening 0.0.0.0:{port} demo={demo} data={DATA_DIR}", flush=True)
    print(f"[Relay Cloud] settings={SETTINGS_FILE}", flush=True)
    # 口令只回显前 4 位：平台日志是多人可见的，整串打出去等于公开的后台入口。
    # 需要完整值时读 .cloud-data/settings.json 里的 auth_token。
    print(f"[Relay Cloud] token={token[:4]}… （完整值见 {SETTINGS_FILE}）", flush=True)
    print("[Relay Cloud] 抓取/验证能力：已接入", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        app.dispose()
        httpd.server_close()
    return 0


def _install_exit_cleanup(app):
    """进程退出时把拉起的 sing-box 子进程一并收掉。

    sing-box 是守护进程，父进程没了它不会自己结束。云端部署每次重启
    都会留下一个内核，白占内存与端口，日志里还会看到「地址已在使用」。
    这里挂 atexit + SIGTERM：正常退出与被平台重启都能收干净。
    """
    import atexit
    import signal

    def cleanup(*_a):
        try:
            app.dispose()
        except Exception:  # noqa: BLE001
            pass

    atexit.register(cleanup)

    def _on_term(signum, frame):  # noqa: ANN001
        cleanup()
        # 交回默认处理：恢复默认动作并退出，退出码保持惯例（128+signum）
        signal.signal(signum, signal.SIG_DFL)
        os.kill(os.getpid(), signum)

    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            signal.signal(sig, _on_term)
        except (ValueError, OSError):
            pass


if __name__ == "__main__":
    raise SystemExit(main())
