# -*- coding: utf-8 -*-
"""稳定性与安全的硬约束：这几条一旦破了就是"把本机交给别人"或"界面卡死"。

每条对应一次真实事故：
- 绑 0.0.0.0 不设口令 → 同网段任何人可把本机当跳板（局域网开放代理）；
- 静态资源用 startswith 前缀比较 → `/webX/` 这类同级目录被放出去；
- 抓取默认关证书校验 → 中间人塞回来的 IP 直接成为用户出口；
- 界面线程同步等内核切换（最多 6 秒）→ 标题栏「未响应」。
"""
from __future__ import annotations

import socket
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def test_proxy_refuses_non_loopback_without_token():
    from core.local_proxy import LocalProxyServer, ProxyRotator

    srv = LocalProxyServer(ProxyRotator([{"ip": "1.2.3.4", "port": 80,
                                          "protocol": "http"}]), "0.0.0.0", _free_port())
    try:
        srv.start()
    except PermissionError as e:
        assert "口令" in str(e)
    else:
        srv.stop()
        raise AssertionError("绑 0.0.0.0 且没有口令时不该启动成功")


def test_proxy_allows_non_loopback_with_token():
    from core.local_proxy import LocalProxyServer, ProxyRotator

    srv = LocalProxyServer(ProxyRotator([{"ip": "1.2.3.4", "port": 80,
                                          "protocol": "http"}]), "0.0.0.0",
                           _free_port(), auth_token="t0ken")
    srv.start()
    try:
        assert srv.is_running()
    finally:
        srv.stop()


def test_loopback_still_starts_without_token():
    from core.local_proxy import LocalProxyServer, ProxyRotator

    srv = LocalProxyServer(ProxyRotator([{"ip": "1.2.3.4", "port": 80,
                                          "protocol": "http"}]), "127.0.0.1", _free_port())
    srv.start()
    try:
        assert srv.is_running()
    finally:
        srv.stop()


def test_static_serving_cannot_escape_web_dir(tmp_path):
    """`..` 与同名前缀目录都不能被读出来。"""
    from console.api import ConsoleApp

    app = ConsoleApp.__new__(ConsoleApp)
    for bad in ("../data/settings.json", "..%2fconfig.py", "static/../../config.py"):
        resp = app.serve_static(bad.replace("%2f", "/"))
        assert resp.status == 404, f"{bad} 不该被读出来"


def test_fetcher_verifies_tls_by_default(monkeypatch):
    """抓取默认走证书校验；只有证书本身不可信才降级，并留痕。"""
    from core import fetcher

    calls = []

    class _Resp:
        text = "1.2.3.4:8080"

    def _fake_get(url, **kw):
        calls.append(kw.get("verify"))
        if kw.get("verify") is True:
            import requests
            raise requests.exceptions.SSLError("bad chain")
        return _Resp()

    monkeypatch.setattr("requests.get", _fake_get)
    fetcher.INSECURE_FALLBACKS.clear()
    assert fetcher._get("https://bad-cert.example/list") == "1.2.3.4:8080"
    assert calls[0] is True, "第一次必须带校验"
    assert calls[-1] is False, "失败后才允许降级重试"
    assert "bad-cert.example" in fetcher.INSECURE_FALLBACKS, "降级必须留痕"


def test_ui_never_blocks_main_thread_on_engine_switch():
    """一键流程里切内核必须丢给后台线程；源码级钉住。"""
    src = (ROOT / "ui" / "main_window.py").read_text(encoding="utf-8")
    block = src[src.index("def _oneshot_after_check"):src.index("def _oneshot_after_check") + 3000]
    block = block[:block.index("\n    def ")] if "\n    def " in block else block
    assert "threading.Thread(" in block, "切内核要在后台线程做"
    for line in block.splitlines():
        if "_engine_apply_blocking(" in line:
            raise AssertionError("主线程回调里不许同步切内核：" + line.strip())


def test_engine_switch_is_serialized():
    """两个线程同时要求换出口时不许各拉一份内核进程。"""
    src = (ROOT / "ui" / "main_window.py").read_text(encoding="utf-8")
    assert "self._engine_lock = threading.Lock()" in src
    body = src[src.index("def _engine_apply_blocking"):]
    body = body[:body.index("\n    @staticmethod")]
    assert "_engine_lock.acquire" in body and "release()" in body


def test_cloud_token_not_printed_in_full():
    src = (ROOT / "cloud_serve.py").read_text(encoding="utf-8")
    assert "token={token}" not in src, "口令整串进日志等于公开后台"
    assert "token[:4]" in src
