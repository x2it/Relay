"""「慢」不等于「不通」：四端同一条判据，机器化盯住别回退。

历史上这条判据被写过两次错：桌面把「随后读到 body 字节」也算进 TLS 判定，
安卓给整条 OkHttp 调用套了 8s callTimeout，于是首字节慢的节点被判成不可用，
用户看到「可用 0」，但那个节点其实能打开 Google。
"""

import pathlib

from core import checker

ROOT = pathlib.Path(__file__).resolve().parents[1]


class _SlowTLS:
    """握手成功、随后读 body 直接超时的 TLS 连接"""

    def settimeout(self, _t):
        pass

    def sendall(self, _b):
        pass

    def recv(self, _n):
        raise TimeoutError("read timed out")

    def close(self):
        pass


def test_slow_body_does_not_reverse_handshake(monkeypatch):
    class _Ctx:
        def wrap_socket(self, _sock, server_hostname=None):  # noqa: ARG002
            return _SlowTLS()

    monkeypatch.setattr(checker.ssl, "create_default_context", lambda: _Ctx())
    meta = {}
    ok, cert, detail = checker._tls_verdict(object(), "www.google.com", timeout=1, meta=meta)
    assert ok is True, "握手成功且证书可信，读 body 超时不能翻转成不可用"
    assert cert == checker.CERT_OK
    assert detail == ""
    assert isinstance(meta.get("handshake_ms"), int)


def test_latency_excludes_body_read(monkeypatch):
    """延迟＝建隧道 + 握手，不能把首字节等待算进去（否则被延迟上限再淘汰一次）"""
    class _Sock:
        def close(self):
            pass

    monkeypatch.setattr(checker, "_open_tunnel", lambda *a, **k: _Sock())

    def _fake_verdict(_sock, _host, _timeout, meta=None):
        meta["handshake_ms"] = 37
        return True, checker.CERT_OK, ""

    monkeypatch.setattr(checker, "_tls_verdict", _fake_verdict)
    ok, latency, cert, _detail = checker._test_connect_tunnel({"ip": "1.2.3.4", "port": 8080})
    assert ok is True and cert == checker.CERT_OK
    assert 37 <= latency < 2000, latency


def test_android_probes_have_no_call_timeout():
    """安卓两个探测器的 callTimeout 必须是 0（只留 connect/read），禁止再套总时长"""
    for name in ("ValidationTester.kt", "SpeedTester.kt"):
        src = (ROOT / "android/app/src/main/java/com/freeproxy/app/net" / name).read_text(encoding="utf-8")
        for line in src.splitlines():
            if "callTimeout(" in line:
                assert "callTimeout(0" in line.replace(" ", ""), f"{name}: {line.strip()}"
