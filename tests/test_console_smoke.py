# -*- coding: utf-8 -*-
"""接口面冒烟：所有不带路径参数的 GET 接口都不许返 5xx / 401。

为什么值得一条测试：插件里的校验失败如果没转成可读响应，就会冒成 500，
界面上只表现为一次「保存失败」，功能其实坏了。这里把整面墙一次拍完，
新增插件时忘写 `apply`、忘了转错误码，都能在这里立刻现形。

对端固定传 127.0.0.1：真实浏览器就是这么访问的；传 None 会被当外部请求，
整面墙全是 401，等于什么都没验。
"""
import pytest

from console.api import build_default_app

SKIP_PATHS = {"/api/export"}          # 会往流里写文件，单独验
EXPECT_FAIL = {"/go"}                  # 缺 url 参数时本来就该给「取数失败」页


def _get_paths(app):
    paths = []
    for method, pattern, _fn in list(app.router._routes):
        if method == "GET" and ":" not in pattern and pattern not in SKIP_PATHS:
            paths.append(pattern)
    return sorted(set(paths))


@pytest.fixture(scope="module")
def app():
    return build_default_app(demo=True)


def test_every_get_route_answers(app):
    bad = []
    for path in _get_paths(app):
        if path in EXPECT_FAIL:
            continue
        res = app.handle("GET", path, {}, peer="127.0.0.1")
        code = getattr(res, "status", 200)
        if code >= 500 or code == 401:
            bad.append((path, code, (getattr(res, "body", b"") or b"")[:80]))
    assert not bad, f"接口报错：{bad}"


def test_error_responses_are_json(app):
    """失败也要给可读 JSON，不能吐 traceback。"""
    res = app.handle("GET", "/api/qr", {}, peer="127.0.0.1")     # 缺 data
    assert getattr(res, "status", 200) == 400
    assert b"error" in (getattr(res, "body", b"") or b"").lower()


def test_plugins_all_mounted(app):
    """插件清单里的每个模块都要真的挂上，缺 apply 的会在这里露出来。"""
    res = app.handle("GET", "/api/plugins", {}, peer="127.0.0.1")
    assert getattr(res, "status", 200) == 200


def test_error_res_rejects_status_in_detail_slot():
    """状态码传进 detail 位置时当场报错——否则会静默变成 400 + 一个 "detail": 409。"""
    import pytest as _pytest

    from console.api import error_res

    with _pytest.raises(TypeError):
        error_res("not_found", "没有这条", 404)
