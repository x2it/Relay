"""对外供应：把本机节点池当订阅给出去。

守三件事：
1) 没设口令、没有钥匙时，本机自用照旧能取订阅（不能把自己挡在门外）；
2) 一旦有了钥匙，没带钥匙的取用一律 403；
3) 轮换后旧钥匙立刻失效、新钥匙立刻可用。
"""
import json


from console.api import build_default_app
from core import subserve


def _app():
    return build_default_app(demo=True)


def test_no_key_means_local_use():
    app = _app()
    res = app.handle("GET", "/sub", {"target": ["clash"]}, b"", {}, peer="127.0.0.1")
    assert res.status == 200


def test_key_gates_subscription():
    key = subserve.rotate()
    app = _app()
    assert app.handle("GET", "/sub", {"target": ["clash"]}, b"", {}, peer="127.0.0.1").status == 403
    ok = app.handle("GET", "/sub", {"target": ["clash"], "token": key}, b"", {}, peer="10.0.0.9")
    assert ok.status == 200


def test_rotate_invalidates_old_key():
    old = subserve.rotate()
    new = subserve.rotate()
    assert old != new
    assert subserve.check(old) is False
    assert subserve.check(new) is True


def test_share_api_state_and_toggle():
    app = _app()
    body = json.loads(app.handle("GET", "/api/sub/share", {}, b"", {}, peer="127.0.0.1").body)
    for k in ("enabled", "key", "host", "port", "reachable", "urls", "stats"):
        assert k in body

    off = json.loads(app.handle("POST", "/api/sub/share", {}, json.dumps({"enabled": False}).encode(),
                                {"content-type": "application/json"}, peer="127.0.0.1").body)
    assert off["enabled"] is False

    on = json.loads(app.handle("POST", "/api/sub/share", {}, json.dumps({"enabled": True}).encode(),
                               {"content-type": "application/json"}, peer="127.0.0.1").body)
    assert on["enabled"] is True
    assert on["key"], "开启对外供应时必须已有钥匙，否则链接里没有钥匙"
    assert all(u["url"].endswith(on["key"]) or on["key"] in u["url"] for u in on["urls"])


def test_hits_are_counted():
    key = subserve.rotate()
    app = _app()
    app.handle("GET", "/sub", {"target": ["clash"], "token": key}, b"", {}, peer="10.0.0.9")
    st = subserve.stats()
    assert st["hits"] >= 1
    assert st["by_target"].get("clash", 0) >= 1


def test_own_qr_url_carries_key():
    """自己的二维码不能被自己的鉴权挡住。"""
    key = subserve.rotate()
    app = _app()
    ep = json.loads(app.handle("GET", "/api/sub/preview", {"target": ["clash"]}, b"", {}, peer="127.0.0.1").body)
    assert key in ep["url"]
