# -*- coding: utf-8 -*-
"""证书被替换的节点必须被过滤掉，而不是标成「可用」。

用户现场：点了免费池里的节点，浏览器打开 x.com 是「你的连接不是专用连接」。
根因是验证时把证书校验关掉了（CERT_NONE），只要隧道能建、能收到字节就算可用。
这里钉三件事：① 真起一个自签证书的 TLS 服务，校验必须判成 bad；
② 判成 bad 的节点不进 usable、不算「仅 HTTP」、不当出口；
③ 四端口径同一个字段（桌面 cert / Web cert / 安卓 failReason=cert）。
"""
from __future__ import annotations

import io
import socket
import ssl
import sys
import threading
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import checker, store  # noqa: E402

CERT_PEM = """\
-----BEGIN CERTIFICATE-----
MIIDEzCCAfugAwIBAgIUG4HR7++KNoLopF7FuHwdsakOBtkwDQYJKoZIhvcNAQEL
BQAwGTEXMBUGA1UEAwwOd3d3Lmdvb2dsZS5jb20wHhcNMjYxMjI2MTA1NDE5WhcN
MzYxMjIzMTA1NDE5WjAZMRcwFQYDVQQDDA53d3cuZ29vZ2xlLmNvbTCCASIwDQYJ
KoZIhvcNAQEBBQADggEPADCCAQoCggEBAMzuqXRYsgdkvgdAPYMhpdnC4hH9f1sl
xT4ZI4wLzFkD85CcNGv78p6YZD1w0jb3dippldGTJ8g1eUzfxFGizeggooAjA634
KXT1OSZxpmBcx9eE1t+Q+LPN/jdscHmNGmssiKbfIHQfwFJ1aLYAVOWCRlocdAFz
ivg6ZAQzi19NyDsrodUfowWqQEwEopifA6iEudZnvukAoLwCMDhgC5g0r91lvG2S
FN78Ih6EBnTVSDkcXvCXborzvJ75oJSiEmnWX40YhzzTTBj+yH/fzefa/jM/zCUR
u9L3y9E0k2+dbpdi3NhE90zmWZej+AhPwaY1Yk10DItAHtoAp2Hg3N0CAwEAAaNT
MFEwHQYDVR0OBBYEFOW5OCp3WtgxXu6dNWG4xWQ61NOuMB8GA1UdIwQYMBaAFOW5
OCp3WtgxXu6dNWG4xWQ61NOuMA8GA1UdEwEB/wQFMAMBAf8wDQYJKoZIhvcNAQEL
BQADggEBALTSHrmEB4FwV9hjqH/6ctv0rz9yH29zKaeapP0eTaG9SH80+fJPnWTT
RNlusazPwQJwC6e1hCvAefElc+ARJyI7V01aNdm0pOzO+HT5U/Bfshur5c/RUM/Z
8Lh0uy0cBqpe7CCFYQ5SXVjkLFXW7u3ju19ANwDYn5v6pR56OrVfgb4YrsLDvjSR
2wl0U8B+651tloNBtNEf4Rr3e/CPNQb1pyP3VL03sGSajOwbEodTAyc00/trc+BF
JZRpkucrPEM8f7nlWd1Ymu/lIpG+MSTZavHVZ9QIktJyfbxKY7F3BEKF6EqPoTLT
kneLUuSWnDxchDuHIRo9zPTJgJVrOxk=
-----END CERTIFICATE-----
"""

KEY_PEM = """\
-----BEGIN PRIVATE KEY-----
MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSjAgEAAoIBAQDM7ql0WLIHZL4H
QD2DIaXZwuIR/X9bJcU+GSOMC8xZA/OQnDRr+/KemGQ9cNI293YqaZXRkyfINXlM
38RRos3oIKKAIwOt+Cl09TkmcaZgXMfXhNbfkPizzf43bHB5jRprLIim3yB0H8BS
dWi2AFTlgkZaHHQBc4r4OmQEM4tfTcg7K6HVH6MFqkBMBKKYnwOohLnWZ77pAKC8
AjA4YAuYNK/dZbxtkhTe/CIehAZ01Ug5HF7wl26K87ye+aCUohJp1l+NGIc800wY
/sh/383n2v4zP8wlEbvS98vRNJNvnW6XYtzYRPdM5lmXo/gIT8GmNWJNdAyLQB7a
AKdh4NzdAgMBAAECggEALNpvrE9dZ9Dc5qlgzTqoGilVYaqiHUj/CsBlz1kluLXs
sVH/B0N1rtCb3/a5i95Ntqq1Z9FVe7R4gCLZzSRc/Nlnt7PyMjmGmVqyz39Acwbb
log0n2oThQcpBOhvFauUhLCSmDNt3vy0E1gvOuaHrlP9IevoWAj5+aqOCX1em9T+
HNOZC949bnJer/xp9IyPCk7lXBYQq1pWmZT7Ytasr3FTTSA6br3kpGJSSOL+ehs0
OJJ/KnLrphW0WVIRjDqpCfNsZideUENabWdOVa1S44dAJgd4WIuYqJx8EkbbobBd
J8MrEoBSOLIrDrJA/RVq/YgfUgu6Fe8Or2MJhJMIAQKBgQDp9Je9d/HJIwT32BGG
1ZdVMwAhE4Oy+v/fhMc3w5EQo1Q4Qsv85oK8lbIphYELWfnVQLPycvaembsIlCXK
RrHstKjBisoM811NEImprI6czLEHad8ppXllYoC822yqHd4/awjfcozUfiXixhlI
cuIIxU3FOhLaVVnpceHfWMitwQKBgQDgPfsD7WWnZrflLjgJCnH8lBvyX1BUb3LM
kWbbecTaAjDNTEuoIWWFphzgjcfh4pKpljMsJxFa2MhLQtMScbM65jbI0Gj0XkbU
5nIOLKFsM2Xda7jmddDbJbNepupbrJ/vxx3UdjiNKJ+O7rdhfwp9kr/6RUwiVSWp
gzebyAyuHQKBgQC2Mz2FWgccDMDOwCAOMQO1X42nNMppNh7VlVOM8ypjmb96PVMd
9us0MSTaP1WbYIw37zb1B2FXbQQDD1VK7bmdTajraconQdSUst9zG6bJKIRp8KLS
jUM4mPkHm59J8Q7nttTnKA/TYRbiQELqcEXmbLo/chXCoZvvOTieN0e6QQKBgDjU
XGY9ZtLK/HXvhbH83LB3VLHTKAeOCxj/DIM41AOwJHATEuV0OUdqtszOAcckZajm
8OcSq5pLcE9qixWUjSizKVUxRDgSIH9aO7ON6gcC66D26PA3EYxIfLHTOXesQwhA
fTXYFDLqBa3yn7TsvlresxqZL1dQHvBb2d74DwadAoGARK6541ePe/yrEFf7HPx0
Auk5a4JuaWZWVGbCqFktNJM7mGIQif366hQxwRnFor1TC0JJfQZ2Nz+j240+4qMV
N7sLFKSnNyA1bp9W+oOi4+qwzpckC3VqXmUbb4DvHooOoHtADDX/jDEzm/S3Fc9Y
iCkB7CdjK8zipxWdt0qaKlo=
-----END PRIVATE KEY-----
"""


# ---------------------------------------------------------------- 真 TLS 行为

def _serve_self_signed(certfile: str, keyfile: str, ready: threading.Event,
                       box: dict):
    """起一个只握手、不回内容的 TLS 服务（模拟中间人节点）。"""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(certfile, keyfile)
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(4)
    box["port"] = srv.getsockname()[1]
    ready.set()
    try:
        for _ in range(4):
            conn, _addr = srv.accept()
            try:
                tls = ctx.wrap_socket(conn, server_side=True)
                try:
                    tls.recv(1024)
                    tls.sendall(b"HTTP/1.0 200 OK\r\nContent-Length: 2\r\n\r\nhi")
                finally:
                    tls.close()
            except Exception:
                pass
    finally:
        srv.close()


def test_self_signed_certificate_is_judged_bad(tmp_path):
    """一个能握手、能返回字节、但证书是自签的连接，必须判成「证书异常」。"""
    cert = tmp_path / "c.pem"
    key = tmp_path / "k.pem"
    cert.write_text(CERT_PEM, encoding="utf-8")
    key.write_text(KEY_PEM, encoding="utf-8")
    ready, box = threading.Event(), {}
    t = threading.Thread(target=_serve_self_signed,
                         args=(str(cert), str(key), ready, box), daemon=True)
    t.start()
    assert ready.wait(5), "本地 TLS 服务没起来"

    s = socket.create_connection(("127.0.0.1", box["port"]), timeout=5)
    got, state, detail = checker._tls_verdict(s, "www.google.com", timeout=5)
    assert state == checker.CERT_BAD, (state, detail)
    assert got is False, "证书不可信时不能算「隧道内读到目标站数据」"
    assert detail, "必须给一句人话原因（诊断与界面都要用）"


def test_cert_reason_is_human_readable():
    class FakeSSLError(Exception):
        verify_code = 18
        verify_message = "self-signed certificate"
    text = checker.cert_reason(FakeSSLError())
    assert "自己签的" in text and "self-signed" in text


# ---------------------------------------------------------------- 过滤判据

def test_bad_cert_is_not_usable_nor_http_only():
    p = {"ip": "1.2.3.4", "port": 8080, "alive": True, "https_ok": False,
         "cert": "bad", "last_check": "2026-12-26 10:00", "latency_ms": 120}
    assert store.cert_bad(p) is True
    assert store.usable(p) is False
    assert store.http_only(p) is False, "证书异常不是「仅 HTTP」，两件事不能混"
    c = store.tally([p])
    assert c["unsafe"] == 1 and c["usable"] == 0 and c["http_only"] == 0


def test_unknown_cert_keeps_old_behaviour():
    """没测过证书的老节点不能被误判：只按 https_ok 算可用（否则升级后全网不可用）。"""
    p = {"ip": "1.2.3.4", "port": 8080, "alive": True, "https_ok": True,
         "cert": "", "last_check": "2026-12-26 10:00"}
    assert store.usable(p) is True


def test_rotator_never_picks_bad_cert():
    from core.local_proxy import ProxyRotator
    bad = {"ip": "9.9.9.9", "port": 1, "protocol": "http", "alive": True,
           "https_ok": True, "cert": "bad", "latency_ms": 10}
    good = {"ip": "8.8.8.8", "port": 2, "protocol": "http", "alive": True,
            "https_ok": True, "cert": "ok", "latency_ms": 300}
    r = ProxyRotator(lambda: [bad, good])
    for _ in range(5):
        cur = r.pick_https()
        assert cur is not None and cur["ip"] == "8.8.8.8", "证书异常的节点不许当出口"


def test_pool_score_demotes_bad_cert():
    from core import pool
    bad = {"ip": "9.9.9.9", "port": 1, "alive": True, "https_ok": True, "cert": "bad"}
    good = {"ip": "8.8.8.8", "port": 2, "alive": True, "https_ok": True, "cert": "ok"}
    assert pool.score(bad) < pool.score(good)


# ---------------------------------------------------------------- 源码守卫

def _read(*parts):
    return io.open(ROOT.joinpath(*parts), encoding="utf-8").read()


def test_availability_check_verifies_certificate():
    """判「可用」的那条 TLS 里不允许再出现 CERT_NONE —— 那正是漏掉 MITM 的原因。"""
    src = _read("core", "checker.py")
    code = "\n".join(line for line in src.splitlines()
                     if not line.strip().startswith("#"))
    shop = code.split("def _tls_verdict", 1)[1]
    shop = shop.split("\ndef ", 1)[0]          # 只看真正做握手的那段代码
    assert "ssl.CERT_NONE" not in shop, "握手段不许再关证书校验"
    assert "CERT_BAD" in shop
    assert "create_default_context" in src
    assert "SSLCertVerificationError" in src
    assert "CERT_BAD" in src


def test_all_four_surfaces_show_cert_state():
    desktop = _read("ui", "main_window.py")
    from config import STATUS_LABELS
    assert STATUS_LABELS["unsafe"] == "证书异常"
    assert 'STATUS_LABELS["unsafe"]' in desktop   # 措辞只在词表里写一次
    assert 'STATUS_LABELS["unsafe"] and not store.cert_bad(p)' in desktop, \
        "状态筛选里要能选到这一档"
    assert 'def _cert_mark' in desktop and "证书" in desktop
    web = _read("console", "web", "app.js")
    assert "证书异常" in web
    android = _read("android", "app", "src", "main", "java", "com", "freeproxy",
                    "app", "net", "ValidationTester.kt")
    assert '"cert"' in android
    assert "SSLPeerUnverifiedException" in android
