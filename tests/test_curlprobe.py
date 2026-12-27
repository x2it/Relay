# -*- coding: utf-8 -*-
"""内核路径的实测口径：状态码、速度、证书都要从同一次真实访问里取。

用户看到的是「网络明明能用，速度整列未测得、证书整列是 —」。这两件事
不是数据不够，是那条验证路径根本没测。所以这里锁三件事：

1. 解析 curl 的 write-out 时，吞吐只算首字节之后的传输期；
2. 0 字节就是 0 字节，不许编一个看起来合理的数字；
3. curl 的证书校验码要翻成四端统一的结论，非 0 一律判「证书异常」。
"""
from pathlib import Path

from core import curlprobe
from core.checker import CERT_BAD, CERT_OK

ROOT = Path(__file__).resolve().parents[1]


def test_parse_uses_transfer_window_not_total_time():
    # 262144 字节、首字节 0.70s、总耗时 1.20s → 吞吐是 262144 / 0.5 = 524288 B/s
    got = curlprobe._parse("200 262144 300000 0 1.20 0.70")
    assert got["size"] == 262144
    assert 520000 <= got["bps"] <= 530000
    assert got["ssl"] == 0


def test_parse_rejects_garbage():
    assert curlprobe._parse("") is None
    assert curlprobe._parse("000 0 0 0 0.00") is not None  # 连接失败也是结论
    assert curlprobe._parse("nonsense") is None


def test_cert_verdict_maps_curl_codes():
    assert curlprobe.cert_verdict({"ssl": 0}) == (CERT_OK, "")
    bad, detail = curlprobe.cert_verdict({"ssl": 60})
    assert bad == CERT_BAD and "证书" in detail
    assert curlprobe.cert_verdict({"ssl": 9999})[0] == CERT_BAD


def test_cert_verdict_without_result_is_unknown():
    assert curlprobe.cert_verdict(None) == ("", "")


def test_speed_kbps_is_zero_when_no_bytes(monkeypatch):
    monkeypatch.setattr(curlprobe, "probe", lambda *a, **k: {"size": 0, "bps": 0.0})
    assert curlprobe.speed_kbps("127.0.0.1:1080") == (0.0, "")


def test_speed_kbps_falls_back_to_second_source(monkeypatch):
    calls = []

    def fake(socks, url, timeout=12.0):
        calls.append(url)
        return {"size": 1024, "bps": 2048.0} if url == curlprobe.SPEED_URLS[1] else {"size": 0, "bps": 0.0}

    monkeypatch.setattr(curlprobe, "probe", fake)
    kbps, used = curlprobe.speed_kbps("127.0.0.1:1080")
    assert used == curlprobe.SPEED_URLS[1]
    assert abs(kbps - 2.0) < 1e-6
    assert len(calls) == 2


def test_probe_spawns_through_core_proc():
    """子进程必须经 core.proc，Windows 上才不会闪黑框。"""
    src = ROOT.joinpath("core", "curlprobe.py").read_text(encoding="utf-8")
    assert "procmod.run(" in src
    assert "subprocess.run(" not in src
