# -*- coding: utf-8 -*-
"""加密协议关键逻辑测试：SS 加密方式/密钥派生、地址编码、VMess KDF、VLess/Trojan 控制头。

不发起真实网络连接：VLess/Trojan 构造函数只向 FakeSock 写控制头，直接校验字节。
"""
import hashlib
import socket
import struct
import uuid as uuid_mod

from core.protocols import ss, vmess, vless, trojan
from core.protocols.addr import (
    encode_socks_addr, decode_socks_addr,
    encode_v2ray_addr, decode_v2ray_addr,
)

UUID = "b831381d-6324-4d53-ab92-7510788b939e"


class FakeSock:
    """只记录发送字节的假 socket。"""

    def __init__(self):
        self.sent = b""

    def sendall(self, data):
        self.sent += data

    def recv(self, n):
        return b""


# ---------------- SS ----------------

def test_ss_supported_methods():
    for m in ("aes-128-gcm", "aes-192-gcm", "aes-256-gcm",
              "chacha20-ietf-poly1305", "rc4-md5",
              "aes-128-cfb", "aes-256-cfb", "chacha20-ietf"):
        assert ss.is_supported(m), m
    for m in ("bf-cfb", "aes-256-ctr", "", None):
        assert not ss.is_supported(m)


def test_ss_evp_bytes_to_key_deterministic():
    k1 = ss._evp_bytes_to_key(b"password", 32)
    k2 = ss._evp_bytes_to_key(b"password", 32)
    assert k1 == k2 and len(k1) == 32
    assert ss._evp_bytes_to_key(b"other", 32) != k1


# ---------------- 地址编码 ----------------

def test_socks_addr_ipv4_roundtrip():
    raw = encode_socks_addr("1.2.3.4", 443)
    assert raw[0] == 0x01
    assert raw[1:5] == socket.inet_aton("1.2.3.4")
    assert raw[5:7] == (443).to_bytes(2, "big")
    host, port, consumed = decode_socks_addr(raw)
    assert host == "1.2.3.4" and port == 443 and consumed == len(raw)


def test_socks_addr_domain_roundtrip():
    raw = encode_socks_addr("example.com", 8080)
    assert raw[0] == 0x03
    host, port, _ = decode_socks_addr(raw)
    assert host == "example.com" and port == 8080


def test_socks_addr_ipv6_roundtrip():
    raw = encode_socks_addr("::1", 443)
    assert raw[0] == 0x04
    host, port, _ = decode_socks_addr(raw)
    assert host == "::1" and port == 443


def test_v2ray_addr_ipv4_and_domain_roundtrip():
    raw = encode_v2ray_addr("9.9.9.9", 443)
    assert raw[:2] == (443).to_bytes(2, "big") and raw[2] == 0x01
    host, port, _ = decode_v2ray_addr(raw)
    assert host == "9.9.9.9" and port == 443

    raw2 = encode_v2ray_addr("example.org", 80)
    assert raw2[2] == 0x02
    host, port, _ = decode_v2ray_addr(raw2)
    assert host == "example.org" and port == 80


# ---------------- VMess KDF ----------------

def test_vmess_fnv1a_empty():
    # 空输入返回 FNV 初始 basis
    assert vmess._fnv1a32(b"") == struct.pack(">I", 0x811C9DC5)


def test_vmess_cmd_key_deterministic():
    k1 = vmess._cmd_key(UUID)
    k2 = vmess._cmd_key(UUID)
    assert k1 == k2 and len(k1) == 16
    assert vmess._cmd_key("00000000-0000-0000-0000-000000000000") != k1


def test_vmess_kdf16_length():
    assert len(vmess._kdf16(b"master", "path-a", "path-b")) == 16


# ---------------- VLess 控制头 ----------------

def test_vless_header_bytes():
    sock = FakeSock()
    vless.VLessStream(sock, UUID, "example.com", 443)
    h = sock.sent
    assert h[0] == 0x00                      # version = 0
    assert h[1:17] == uuid_mod.UUID(UUID).bytes
    assert h[17] == 0x00                      # addons 长度 = 0
    assert h[18] == 0x01                      # command = TCP
    # 其后为 v2ray 风格目标地址
    host, port, consumed = decode_v2ray_addr(h, 19)
    assert host == "example.com" and port == 443
    assert consumed == len(h)


# ---------------- Trojan 控制头 ----------------

def test_trojan_header_bytes():
    sock = FakeSock()
    trojan.TrojanStream(sock, "s3cret", "example.com", 443)
    h = sock.sent
    expected_pwd = hashlib.sha224(b"s3cret").hexdigest().encode()
    assert h.startswith(expected_pwd + b"\r\n")
    rest = h[len(expected_pwd) + 2:]
    host, port, consumed = decode_socks_addr(rest)
    assert host == "example.com" and port == 443
    assert rest[consumed:] == b"\r\n"


# ---------------- SS AEAD 协议合规性（回归锁死） ----------------
# 以下三项曾是导致「节点明明可用却全部握手失败」的真实缺陷：
#   1) nonce 用大端 —— 各实现均为小端计数器；
#   2) 长度字段用小端 —— 规范是大端；
#   3) 目标地址单独发一个 chunk —— 服务端要求「地址 + 首包数据」合并。
# 一旦回退，表现为 TCP 可连但 TLS 握手立即 EOF / message authentication failed。

def test_ss_aead_nonce_is_little_endian_counter():
    """nonce 必须是 12 字节小端计数器（与 sing-box / shadowsocks-libev 一致）。"""
    assert ss.AEADStream._nonce(0) == b"\x00" * 12
    assert ss.AEADStream._nonce(1) == b"\x01" + b"\x00" * 11
    assert ss.AEADStream._nonce(256) == b"\x00\x01" + b"\x00" * 10
    assert len(ss.AEADStream._nonce(99999)) == 12


def test_ss_aead_length_field_is_big_endian():
    """chunk 长度头必须是 2 字节大端。"""
    sock = FakeSock()
    st = ss.AEADStream(sock, "chacha20-ietf-poly1305", b"pw",
                       "example.com", 443)
    salt_len = st._salt_len
    # 手动构造一个 chunk 并解出长度字段，验证字节序
    payload = b"hello"
    enc = st._encode_chunk(payload)
    # 用发送方向密钥解出长度头
    from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
    ln_ct, pl_ct = enc[:2 + st.TAG], enc[2 + st.TAG:]
    ln_plain = ChaCha20Poly1305(st._enc_key).decrypt(
        (st._enc_nonce - 2).to_bytes(12, "little"), ln_ct, None)
    assert ln_plain == struct.pack(">H", len(payload)), "长度头必须大端"
    pl = ChaCha20Poly1305(st._enc_key).decrypt(
        (st._enc_nonce - 1).to_bytes(12, "little"), pl_ct, None)
    assert pl == payload
    # 握手阶段只发 salt，地址随首个数据包合并发出
    assert sock.sent == b"" or len(sock.sent) == salt_len


def test_ss_aead_merges_address_into_first_chunk():
    """目标地址必须与首包数据合并成同一个 chunk，不能单独先发。"""
    sock = FakeSock()
    st = ss.AEADStream(sock, "aes-256-gcm", b"pw", "example.com", 443)
    assert st._pending_addr is not None, "地址应暂存，等待与首包合并"
    # 握手只发了 salt
    assert len(sock.sent) == st._salt_len
    st.sendall(b"GET / HTTP/1.1\r\n")
    assert st._pending_addr is None, "首个 chunk 发出后地址应已合并"
    from core.protocols.addr import encode_socks_addr
    # 第一个 chunk 的 payload = 地址 + 首包数据
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    body = sock.sent[st._salt_len:]
    ln_ct, pl_ct = body[:2 + st.TAG], body[2 + st.TAG:]
    ln_plain = AESGCM(st._enc_key).decrypt((0).to_bytes(12, "little"), ln_ct, None)
    plen = struct.unpack(">H", ln_plain)[0]
    plain = AESGCM(st._enc_key).decrypt((1).to_bytes(12, "little"),
                                        pl_ct[:plen + st.TAG], None)
    assert plain.startswith(encode_socks_addr("example.com", 443))
    assert plain.endswith(b"GET / HTTP/1.1\r\n")


def test_ss_aead_recv_returns_short_read_immediately():
    """recv 不得为了凑满 n 字节而阻塞：解出一个 chunk 就返回。

    凑满才返回会把一次 281ms 的响应拖成 10s 超时（上层重试后表现为「极慢」）。
    """
    class ScriptedSock:
        """按脚本返回密文：一次给全部，之后阻塞超时。"""

        def __init__(self, data):
            self._data = data
            self._served = False

        def sendall(self, d):
            pass

        def recv(self, n):
            if not self._served:
                self._served = True
                return self._data
            raise socket.timeout

        def settimeout(self, t):
            pass

    # 构造一条「服务端响应」：salt + 一个 chunk
    password = b"pw"
    method = "chacha20-ietf-poly1305"
    key_len, salt_len, _ = ss.AEAD_CIPHERS[method]
    master = ss._evp_bytes_to_key(password, key_len)
    salt = b"\x11" * salt_len
    key = ss._hkdf_sha1(master, salt, ss._MASTER_INFO, key_len)
    from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
    payload = b"HTTP/1.1 204 No Content\r\n"
    enc = (ChaCha20Poly1305(key).encrypt((0).to_bytes(12, "little"),
                                         struct.pack(">H", len(payload)), None)
           + ChaCha20Poly1305(key).encrypt((1).to_bytes(12, "little"), payload, None))

    sock = ScriptedSock(salt + enc)
    st = ss.AEADStream(sock, method, password, "example.com", 443)
    st._pending_addr = None
    # 只要一个 chunk 的数据，尽管请求 65536 字节也不能阻塞
    got = st.recv(65536)
    assert got == payload, "应立刻返回已解出的 chunk，而不是等凑满 65536 字节"
