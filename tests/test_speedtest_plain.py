# -*- coding: utf-8 -*-
"""明文代理测速：以前所有协议都往 connect_proxy 里塞，明文节点必抛
「非加密协议」，于是速度整列恒为「未测得」。这里锁住新的分派与兜底。

口径：
- 明文代理（http/socks）走 requests 流式下载，能算出 KB/s；
- 加密节点走自建隧道，一个源失败换下一个；
- 全部失败返回 0.0，界面显示「未测得」——不是假 0，也不是编的数字。
"""
from core import speedtest


class _FakeResp:
    def __init__(self, chunks, status=200):
        self._chunks = chunks
        self.status_code = status
        self.closed = False

    def iter_content(self, size=65536):
        for c in self._chunks:
            yield c

    def close(self):
        self.closed = True


def test_plan_includes_plaintext_source():
    plan = speedtest._plan(256 * 1024)
    assert any(not s["tls"] for s in plan), "必须有至少一个明文源做兜底"
    for s in plan:
        assert "{" not in s["path"], "路径模板必须已经填好参数"
        assert s["path"].startswith("/")


def test_plain_proxy_gets_real_speed(monkeypatch):
    import requests

    got = []

    def _get(url, **kw):
        got.append(url)
        return _FakeResp([b"x" * 131072] * 3)   # 384 KB

    monkeypatch.setattr(requests, "get", _get)
    kbps = speedtest.measure({"protocol": "http", "ip": "1.1.1.1", "port": 8080},
                             want_bytes=256 * 1024, timeout=5)
    assert kbps > 0
    assert got, "必须真的发出请求"


def test_plain_proxy_tries_next_source_on_error(monkeypatch):
    import requests

    calls = []

    def _get(url, **kw):
        calls.append(url)
        if len(calls) == 1:
            raise OSError("blocked")
        return _FakeResp([b"y" * 65536] * 4)

    monkeypatch.setattr(requests, "get", _get)
    kbps = speedtest.measure({"protocol": "socks5", "ip": "2.2.2.2", "port": 1080},
                             want_bytes=128 * 1024, timeout=5)
    assert kbps > 0
    assert len(calls) >= 2


def test_plain_proxy_all_sources_fail_is_zero(monkeypatch):
    import requests

    def _get(url, **kw):
        raise OSError("blocked")

    monkeypatch.setattr(requests, "get", _get)
    assert speedtest.measure({"protocol": "http", "ip": "3.3.3.3", "port": 3128},
                             timeout=1) == 0.0


def test_encrypted_proxy_uses_tunnel(monkeypatch):
    """加密节点不能被拿去走 requests：那是把配置当明文代理用。"""
    import requests

    def _boom(*a, **kw):
        raise AssertionError("加密节点不应走 requests 路径")

    monkeypatch.setattr(requests, "get", _boom)
    monkeypatch.setattr(speedtest, "_measure_tunnel", lambda *a, **kw: 42.0)
    assert speedtest.measure({"protocol": "vless", "ip": "4.4.4.4", "port": 443}) == 42.0


def test_body_timer_starts_at_first_chunk():
    resp = _FakeResp([b"a" * 1024, b"b" * 1024])
    body, dt = speedtest._read_http_body(resp, 4096, deadline=9e18)
    assert body == 2048
    assert dt > 0
