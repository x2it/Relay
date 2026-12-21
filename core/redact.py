# -*- coding: utf-8 -*-
"""凭据与日志脱敏（一处实现，全项目复用）。

为什么需要：订阅 URL、节点 UUID、SS 密码、REALITY 公钥都属于凭据。
这些东西一旦进入日志、错误回显、界面表格、导出包，就等于把账号送人了。
原则只有三条：

1. **能不显示就不显示**：只回显末尾 4 位，够辨认、不够冒用。
2. **脱敏不改变结构**：保留 scheme / host / port，方便排障对号入座。
3. **日志默认不含完整 URL**：请求记录只留 host，不留 path 与 query。

注意：这不是加密。真凭据仍然存在本地 `data/`（文件权限 600），
本模块只负责"别把凭据写在会被看到的地方"。
"""
from __future__ import annotations

import re
from typing import Any, List
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

# 视为凭据的键名（大小写不敏感）
SENSITIVE_KEYS = (
    "token", "password", "passwd", "pwd", "uuid", "id", "auth", "key",
    "public-key", "publickey", "pbk", "short-id", "shortid", "sid", "psk",
    "secret", "apikey", "api_key", "sub",
)

_KV_RE = re.compile(
    r"(?i)\b(" + "|".join(re.escape(k) for k in SENSITIVE_KEYS) + r")\s*[=:]\s*"
    r"([^\s&\"',;]{4,})")


def tail(value: str, keep: int = 4) -> str:
    """只留末尾 keep 位：既够辨认是不是同一个，又不足以冒用。"""
    s = str(value or "")
    if len(s) <= keep + 2:
        return "*" * len(s)
    return "*" * (len(s) - keep) + s[-keep:]


def mask_url(url: str, keep_path: bool = True) -> str:
    """把 URL 里的凭据换成 *，保留 scheme/host/port 便于排障。"""
    if not url:
        return ""
    try:
        parts = urlsplit(url)
    except ValueError:
        return tail(url, 8)
    netloc = parts.netloc
    if "@" in netloc:                      # 去掉 user:pass@
        host = netloc.rsplit("@", 1)[1]
        netloc = "***@" + host
    query = []
    for k, v in parse_qsl(parts.query, keep_blank_values=True):
        query.append((k, tail(v) if k.lower() in SENSITIVE_KEYS else v))
    path = parts.path if keep_path else "/…"
    # 形如 /s/<token> 这类把凭据放在路径里的订阅，也要打码
    if path and len(path.strip("/").split("/")[-1]) >= 16 and "/" in path.strip("/"):
        head, _, last = path.rpartition("/")
        if re.fullmatch(r"[A-Za-z0-9._-]{16,}", last):
            path = f"{head}/{tail(last)}"
    return urlunsplit((parts.scheme, netloc, path,
                       urlencode(query, safe="*"), ""))


def redact_text(text: str) -> str:
    """把日志/错误里形如 `token=xxx`、`password: xxx` 的值打码。"""
    if not text:
        return ""
    return _KV_RE.sub(lambda m: f"{m.group(1)}={tail(m.group(2))}", str(text))


def redact_lines(lines: List[Any], limit: int = 200) -> List[str]:
    """批量脱敏，并截断长度，避免日志无限长。"""
    out = []
    for line in (lines or [])[-limit:]:
        out.append(redact_text(str(line))[:400])
    return out


def redact_obj(obj: Any) -> Any:
    """递归脱敏 dict/list，用于接口回显前的兜底（不动正常字段）。"""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if str(k).lower() in SENSITIVE_KEYS and isinstance(v, str) and v:
                out[k] = tail(v)
            elif str(k).lower().endswith("url") and isinstance(v, str):
                out[k] = mask_url(v)
            else:
                out[k] = redact_obj(v)
        return out
    if isinstance(obj, list):
        return [redact_obj(x) for x in obj]
    return obj
