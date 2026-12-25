# -*- coding: utf-8 -*-
"""国家自检（core/geoip）的行为约束。

这些断言守的是三条产品口径：
1. 订阅给了国家的节点，绝不被反查结果覆盖（订阅信息更可信）；
2. 查不到就保持空，界面显示「未知」，不猜、不编；
3. 结果进缓存，同一 IP 不重复打接口（免费接口限速）。
"""
import json

import pytest

from core import geoip


class _Resp:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status = status

    def read(self, _n=0):
        return json.dumps(self._payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


@pytest.fixture(autouse=True)
def _clear_cache():
    geoip._cache.clear()
    yield
    geoip._cache.clear()


def _fake_urlopen(mapping):
    def _open(req, timeout=0):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        for key, payload in mapping.items():
            if key in url:
                if isinstance(payload, Exception):
                    raise payload
                return _Resp(payload)
        raise OSError("no route")
    return _open


def test_lookup_reads_iso_code(monkeypatch):
    monkeypatch.setattr(geoip.urllib.request, "urlopen",
                        _fake_urlopen({"api.country.is": {"country": "sg"}}))
    assert geoip.lookup("1.2.3.4") == "SG"


def test_lookup_falls_back_to_second_source(monkeypatch):
    monkeypatch.setattr(geoip.urllib.request, "urlopen", _fake_urlopen({
        "api.country.is": OSError("blocked"),
        "ip-api.com": {"status": "success", "countryCode": "JP"},
    }))
    assert geoip.lookup("5.6.7.8") == "JP"


def test_lookup_unknown_stays_empty(monkeypatch):
    monkeypatch.setattr(geoip.urllib.request, "urlopen",
                        _fake_urlopen({"api.country.is": {}, "ip-api.com": {"status": "fail"}}))
    assert geoip.lookup("9.9.9.9") == ""
    assert "9.9.9.9" not in geoip._cache


def test_fill_never_overwrites_subscription_country(monkeypatch):
    monkeypatch.setattr(geoip.urllib.request, "urlopen",
                        _fake_urlopen({"api.country.is": {"country": "US"}}))
    proxies = [{"ip": "1.1.1.1", "country": "SG"}, {"ip": "2.2.2.2", "country": ""}]
    filled = geoip.fill(proxies)
    assert filled == 1
    assert proxies[0]["country"] == "SG"       # 订阅给的，不动
    assert proxies[1]["country"] == "US"       # 反查补的


def test_fill_counts_only_successes(monkeypatch):
    monkeypatch.setattr(geoip.urllib.request, "urlopen",
                        _fake_urlopen({"api.country.is": {}, "ip-api.com": {"status": "fail"}}))
    proxies = [{"ip": "3.3.3.3", "country": ""}]
    assert geoip.fill(proxies) == 0
    assert proxies[0]["country"] == ""


def test_fill_reports_progress_to_total(monkeypatch):
    monkeypatch.setattr(geoip.urllib.request, "urlopen",
                        _fake_urlopen({"api.country.is": {"country": "DE"}}))
    seen = []
    geoip.fill([{"ip": f"10.0.0.{i}", "country": ""} for i in range(1, 4)],
               progress=lambda d, t: seen.append((d, t)))
    assert seen[-1] == (3, 3)


def test_lookup_is_cached(monkeypatch):
    calls = []

    def _open(req, timeout=0):
        calls.append(1)
        return _Resp({"country": "FR"})

    monkeypatch.setattr(geoip.urllib.request, "urlopen", _open)
    geoip.lookup("7.7.7.7")
    geoip.lookup("7.7.7.7")
    assert len(calls) == 1
