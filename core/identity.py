# -*- coding: utf-8 -*-
"""身份与可验证数据：Ed25519 签名 + 节点包（bundle）。

为什么需要：节点列表是「别人给的资源」，用户和下游 Agent 都需要判断
「这份列表是谁发布的、有没有被改过」。所以节点不再只是裸 JSON，而是签名的
bundle——内容哈希 + 发布者公钥 + 签名，谁都能验，不需要中心服务器。

实现刻意保持零依赖（纯标准库 Ed25519，RFC 8032），避免为了签名给
一个代理工具塞进几十 MB 的加密库。
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from typing import Any, Dict, List, Optional, Tuple

# ---------------------------------------------------------------- Ed25519
_P = 2 ** 255 - 19
_L = 2 ** 252 + 27742317777372353535851937790883648493
_D = -121665 * pow(121666, _P - 2, _P) % _P
_I = pow(2, (_P - 1) // 4, _P)


def _sha512(data: bytes) -> bytes:
    return hashlib.sha512(data).digest()


def _inv(x: int) -> int:
    return pow(x, _P - 2, _P)


def _xrecover(y: int) -> int:
    xx = (y * y - 1) * _inv(_D * y * y + 1)
    x = pow(xx, (_P + 3) // 8, _P)
    if (x * x - xx) % _P != 0:
        x = (x * _I) % _P
    if x % 2 != 0:
        x = _P - x
    return x


_BY = 4 * _inv(5) % _P
_BX = _xrecover(_BY)
_B = (_BX % _P, _BY % _P, 1, _BX * _BY % _P)


def _ed_add(p, q):
    x1, y1, z1, t1 = p
    x2, y2, z2, t2 = q
    a = (y1 - x1) * (y2 - x2) % _P
    b = (y1 + x1) * (y2 + x2) % _P
    c = t1 * 2 * _D * t2 % _P
    d = z1 * 2 * z2 % _P
    e, f, g, h = b - a, d - c, d + c, b + a
    return (e * f % _P, g * h % _P, f * g % _P, e * h % _P)


def _ed_mul(s: int, p):
    q = (0, 1, 1, 0)
    while s > 0:
        if s & 1:
            q = _ed_add(q, p)
        p = _ed_add(p, p)
        s >>= 1
    return q


def _ed_encode(p) -> bytes:
    x, y, z, _ = p
    zi = _inv(z)
    x, y = x * zi % _P, y * zi % _P
    bits = [(y >> i) & 1 for i in range(255)] + [x & 1]
    return bytes(sum(bits[i * 8 + j] << j for j in range(8)) for i in range(32))


def _ed_decode(s: bytes):
    if len(s) != 32:
        raise ValueError("公钥长度必须是 32 字节")
    bits = [(s[i // 8] >> (i % 8)) & 1 for i in range(256)]
    y = sum(bits[i] << i for i in range(255))
    x = _xrecover(y)
    if x & 1 != bits[255]:
        x = _P - x
    p = (x, y, 1, x * y % _P)
    if not _ed_on_curve(p):
        raise ValueError("公钥不在曲线上")
    return p


def _ed_on_curve(p) -> bool:
    x, y, z, t = p
    # ed25519: -x² + y² = 1 + d·x²y²  →  -x² + y² - z² - d·t² = 0
    return ((y * y - x * x - z * z - t * t * _D) % _P == 0
            and (x * y - z * t) % _P == 0)


def _expand(seed: bytes) -> Tuple[int, bytes]:
    if len(seed) != 32:
        raise ValueError("私钥种子必须是 32 字节")
    h = _sha512(seed)
    a = int.from_bytes(h[:32], "little")
    a &= (1 << 254) - 8
    a |= 1 << 254
    return a, h[32:]


def public_key(seed: bytes) -> bytes:
    a, _ = _expand(seed)
    return _ed_encode(_ed_mul(a, _B))


def sign(seed: bytes, msg: bytes) -> bytes:
    a, prefix = _expand(seed)
    pub = _ed_encode(_ed_mul(a, _B))
    r = int.from_bytes(_sha512(prefix + msg), "little") % _L
    rs = _ed_encode(_ed_mul(r, _B))
    k = int.from_bytes(_sha512(rs + pub + msg), "little") % _L
    s = (r + k * a) % _L
    return rs + s.to_bytes(32, "little")


def verify(pub: bytes, msg: bytes, sig: bytes) -> bool:
    if len(sig) != 64 or len(pub) != 32:
        return False
    try:
        rs, s = sig[:32], int.from_bytes(sig[32:], "little")
        if s >= _L:
            return False
        a = _ed_decode(pub)
        r = _ed_decode(rs)
        k = int.from_bytes(_sha512(rs + pub + msg), "little") % _L
        left = _ed_mul(s, _B)
        right = _ed_add(r, _ed_mul(k, a))
        return _ed_encode(left) == _ed_encode(right)
    except Exception:
        return False


def new_seed() -> bytes:
    return os.urandom(32)


def fingerprint(pub: bytes) -> str:
    """人类可读的身份指纹：前 16 个 hex，够短也够认。"""
    return hashlib.sha256(pub).hexdigest()[:16]


# ---------------------------------------------------------------- 身份文件
DEFAULT_IDENTITY = "identity.json"


def load_identity(path: str) -> Optional[Dict[str, Any]]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        seed = bytes.fromhex(data["seed"])
        if len(seed) != 32:
            return None
        return {"seed": seed, "name": data.get("name", "relay"), "path": path}
    except (OSError, ValueError, KeyError):
        return None


def ensure_identity(path: str, name: str = "relay") -> Dict[str, Any]:
    ident = load_identity(path)
    if ident:
        return ident
    seed = new_seed()
    ident = {"seed": seed, "name": name, "path": path}
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"name": name, "seed": seed.hex(),
                   "created_at": time.strftime("%Y-%m-%d %H:%M:%S")}, f, indent=2)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return ident


# ---------------------------------------------------------------- bundle
SCHEMA = "relay.bundle.v1"
# 参与签名的字段（顺序固定，避免"签的和验的不是同一份内容"）
SIGNED_FIELDS = ("schema", "publisher", "pubkey", "created_at", "count", "hash")


def canonical(payload: Dict[str, Any]) -> bytes:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def nodes_hash(nodes: List[Dict[str, Any]]) -> str:
    """节点集内容哈希：只看影响"用哪个节点"的字段，忽略本机统计值。"""
    rows = sorted(
        (n.get("ip"), int(n.get("port") or 0), n.get("protocol"))
        for n in nodes
    )
    return hashlib.sha256(canonical({"v": 1, "rows": [(a, b, c) for a, b, c in rows]})
                          ).hexdigest()[:32]


def _strip(n: Dict[str, Any]) -> Dict[str, Any]:
    """只带走"节点是什么"，不带本机的延迟/速度/评分（那些是本机观测）。"""
    keep = ("ip", "port", "protocol", "country", "anonymity", "source", "config")
    return {k: n[k] for k in keep if n.get(k) not in (None, "", [], {})}


def build_bundle(nodes: List[Dict[str, Any]], seed: bytes, name: str = "relay",
                 limit: int = 500, only_alive: bool = True) -> Dict[str, Any]:
    items = [n for n in nodes if (n.get("alive") or not only_alive)]
    items.sort(key=lambda n: (not n.get("alive"), n.get("latency_ms") or 99999))
    items = items[:limit]
    pub = public_key(seed)
    payload = {
        "schema": SCHEMA,
        "publisher": name,
        "pubkey": pub.hex(),
        "created_at": int(time.time()),
        "count": len(items),
        "hash": nodes_hash(items),
    }
    sig = sign(seed, canonical(payload))
    out = dict(payload)
    out.update({"sig": sig.hex(), "nodes": [_strip(n) for n in items]})
    return out


def verify_bundle(bundle: Dict[str, Any]) -> Tuple[bool, str]:
    """验签 + 校验内容哈希。返回 (ok, reason)。"""
    if not isinstance(bundle, dict) or bundle.get("schema") != SCHEMA:
        return False, "schema 不匹配"
    try:
        pub = bytes.fromhex(bundle.get("pubkey") or "")
        sig = bytes.fromhex(bundle.get("sig") or "")
    except ValueError:
        return False, "公钥/签名不是合法 hex"
    payload = {k: bundle.get(k) for k in SIGNED_FIELDS}
    if not verify(pub, canonical(payload), sig):
        return False, "签名无效"
    nodes = bundle.get("nodes") or []
    if not isinstance(nodes, list):
        return False, "nodes 不是数组"
    if len(nodes) != int(bundle.get("count") or 0):
        return False, "数量与声明不符"
    if nodes_hash(nodes) != bundle.get("hash"):
        return False, "内容哈希不符（可能被改动）"
    for n in nodes:
        if not n.get("ip") or not n.get("port"):
            return False, "节点缺少 ip/port"
    return True, "ok"


def bundle_summary(bundle: Dict[str, Any]) -> Dict[str, Any]:
    try:
        pub = bytes.fromhex(bundle.get("pubkey") or "")
        fp = fingerprint(pub)
    except ValueError:
        fp = ""
    ts = int(bundle.get("created_at") or 0)
    return {
        "publisher": bundle.get("publisher"),
        "fingerprint": fp,
        "count": bundle.get("count"),
        "hash": bundle.get("hash"),
        "created_at": time.strftime("%Y-%m-%d %H:%M", time.localtime(ts)) if ts else "",
    }


def merge_bundle(nodes: List[Dict[str, Any]], bundle: Dict[str, Any],
                 tag_prefix: str = "peer") -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    """把 peer bundle 并进本机池：同一 ip:port:protocol 保留本机已有条目。"""
    seen = {(str(n.get("ip")), int(n.get("port") or 0), n.get("protocol"))
            for n in nodes}
    added = 0
    dup = 0
    fp = bundle_summary(bundle)["fingerprint"] or "unknown"
    out = list(nodes)
    for n in bundle.get("nodes") or []:
        key = (str(n.get("ip")), int(n.get("port") or 0), n.get("protocol"))
        if key in seen:
            dup += 1
            continue
        item = dict(n)
        item.setdefault("source", f"{tag_prefix}:{fp[:8]}")
        item.update({"alive": None, "https_ok": None, "latency_ms": 0,
                     "speed_kbps": 0.0, "last_check": ""})
        out.append(item)
        seen.add(key)
        added += 1
    stats = {"added": added, "dup": dup, "total": len(out)}
    return out, stats
