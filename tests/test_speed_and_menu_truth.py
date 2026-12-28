# -*- coding: utf-8 -*-
"""速度列不许恒为「未测得」，右键不许弹不出来，双击不许被覆盖。

三条都是用户亲眼见到的现象：
- 网络明明能用，35 个节点「速度」全是「未测得」，内核验证路径根本没测速；
- 右键点下去没菜单，菜单项按文案找，文案改了就成了 TclError；
- 双击表头跑去锁节点，`<Double-1>` 绑了两次，后一次把分区判断覆盖了。
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _read(*parts) -> str:
    return ROOT.joinpath(*parts).read_text(encoding="utf-8")


def test_engine_path_really_measures_speed():
    src = _read("core", "checker.py")
    body = src.split("def _check_via_engine", 1)[1].split("def _check_encrypted", 1)[0]
    # 走内核路径的测速与证书都从同一条 curl 实测里取，不再另起一套自研 SOCKS
    assert "measure_via_socks" in body, \
        "内核路径的测速必须经同一个 socks 口：走内置协议栈量不出真实速率"
    assert "curlprobe.cert_verdict" in body
    # 必须在引擎 stop 之前测：端口一停就测不了
    assert body.index("measure_via_socks") < body.rindex("stop()")


def test_socks_speed_measurement_exists():
    src = _read("core", "speedtest.py")
    assert "def measure_via_socks" in src
    assert "def _socks5_connect" in src
    # 走 SOCKS5 CONNECT，不引第三方依赖
    assert "import socks" not in src and "import PySocks" not in src


def test_right_click_uses_index_not_label():
    src = _read("ui", "main_window.py")
    assert "MENU_ITEM_RESTORE = 1" in src
    body = src.split("def _on_right_click", 1)[1].split("def ", 1)[0]
    assert "entryconfigure(MENU_ITEM_RESTORE" in body
    # 例外必须吞掉：菜单项缺失不该让右键完全不响应
    assert "except Exception" in body


def test_double_click_is_bound_once():
    src = _read("ui", "main_window.py")
    assert src.count('bind("<Double-1>"') == 1


def test_scroll_host_hides_bar_when_content_fits():
    src = _read("ui", "main_window.py")
    body = src.split("def _scroll_host", 1)[1].split("def _build_view_conf", 1)[0]
    assert "pack_forget()" in body
    # 滚轮只在指针位于本容器内时生效
    assert "winfo_containing" in body
    # 只看真实调用，注释里解释「为什么弃用 bind_all」不算
    code = "\n".join(line for line in body.splitlines()
                     if not line.strip().startswith("#"))
    code = re.sub(r'"""[\s\S]*?"""', "", code)
    assert "bind_all" not in code


def test_socks5_handshake_tolerates_fragmented_replies(monkeypatch):
    """SOCKS5 握手回复被拆包时必须收满再判断。

    用户现场：网络能用、延迟有数、速度整列「未测得」。根因就是这里用
    单次 `recv(n)` 当「必须收到 n 字节」，内核的回复一被拆开就误判为拒绝，
    于是每个节点的测速都失败。这条用分片流把这个行为钉住。
    """
    from core import speedtest

    class Fragmented:
        """每次 recv 只吐 1 字节，模拟 TCP 分片。"""

        def __init__(self):
            self.inbox = bytearray(b"\x05\x00"          # greeting 回复
                                   b"\x05\x00\x00\x01"  # CONNECT 回复
                                   b"\x7f\x00\x00\x01"  # 绑定地址
                                   b"\x00\x50")         # 绑定端口
            self.sent = b""

        def sendall(self, data):
            self.sent += data

        def recv(self, n):
            if not self.inbox:
                return b""
            out = bytes(self.inbox[:1])
            del self.inbox[:1]
            return out

        def settimeout(self, _t):
            pass

        def close(self):
            pass

    fake = Fragmented()
    monkeypatch.setattr(speedtest.socket, "create_connection",
                        lambda *a, **k: fake)
    sock = speedtest._socks5_connect(("127.0.0.1", 1080), "speed.cloudflare.com",
                                     443, 3.0)
    assert sock is fake
    assert b"\x03\x14speed.cloudflare.com" in fake.sent
