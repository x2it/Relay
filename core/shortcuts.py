# -*- coding: utf-8 -*-
"""快捷站点：快速开始里"打开某个网站"的那份清单。

为什么单独一层
--------------
这张清单原来是 `main_window._show_oneshot_menu` 里写死的四个元组，于是
「加一个站」要改代码、「删掉不用的站」根本没入口、「调整顺序」也只能改源码。
现在把清单变成数据：默认值在这里，用户改动存进 settings["shortcuts"]，
桌面菜单、编辑对话框读的是同一份，校验也只在这一个地方做。

规矩（每条都有理由，不是随手定的）
--------------------------------
- 只管 http/https：菜单项会直接丢给系统浏览器，file:// 之类的入口没有意义；
- 缺协议时补 https://，主机名必须像个域名（有点、非空），否则这条进不来；
- label 留空就用主机名，最多 20 字，避免菜单被撑到屏幕外；
- url 去重（同一个站两次没有意义），上限 12 条（一屏菜单的可读上限）；
- 用户清空就是清空，不会偷偷把默认清单塞回来——只有显式 reset() 才回默认。
"""
from __future__ import annotations

from typing import Dict, List, Optional
from urllib.parse import urlsplit

MAX_SITES = 12
MAX_LABEL = 20

# 默认清单：顺序就是菜单顺序。X 放在 Facebook 之下、GitHub 之上
# （社交类相邻，代码托管单独一组收尾）。
DEFAULT_SITES: List[Dict[str, str]] = [
    {"label": "Google", "url": "https://www.google.com/"},
    {"label": "YouTube", "url": "https://www.youtube.com/"},
    {"label": "Facebook", "url": "https://www.facebook.com/"},
    {"label": "X", "url": "https://x.com/"},
    {"label": "GitHub", "url": "https://github.com/"},
]


def host_of(url: str) -> str:
    """取主机名做兜底标签；解析不出来就原样返回。"""
    try:
        return (urlsplit(url).hostname or "").strip() or url
    except Exception:
        return url


def normalize_url(raw: str) -> Optional[str]:
    """把用户输入洗成一个能直接交给浏览器的 http(s) 地址；不合法返回 None。"""
    text = (raw or "").strip()
    if not text:
        return None
    if "://" not in text:
        text = "https://" + text.lstrip("/")
    try:
        parts = urlsplit(text)
    except Exception:
        return None
    if parts.scheme not in ("http", "https"):
        return None
    host = (parts.hostname or "").strip()
    if not host or "." not in host or " " in host:
        return None
    return text


def _clean_label(label: str, url: str) -> str:
    text = (label or "").strip() or host_of(url)
    return text[:MAX_LABEL]


def clean(items) -> List[Dict[str, str]]:
    """洗一遍清单：丢掉不合法的、按 url 去重、截断上限。"""
    out: List[Dict[str, str]] = []
    seen = set()
    for item in items or []:
        if not isinstance(item, dict):
            continue
        url = normalize_url(item.get("url", ""))
        if not url or url in seen:
            continue
        seen.add(url)
        out.append({"label": _clean_label(item.get("label", ""), url), "url": url})
        if len(out) >= MAX_SITES:
            break
    return out


def load(settings: Optional[dict] = None) -> List[Dict[str, str]]:
    """读清单：没存过就是默认；存过（哪怕是空列表）就认用户的。"""
    if settings is None:
        from core import store
        settings = store.load_settings()
    raw = settings.get("shortcuts")
    if raw is None:
        return [dict(s) for s in DEFAULT_SITES]
    return clean(raw)


def save(items, settings: Optional[dict] = None) -> List[Dict[str, str]]:
    """洗一遍再写回 settings；空清单也照写，不回落默认。"""
    from core import store
    cleaned = clean(items)
    if settings is None:
        settings = store.load_settings()
    settings["shortcuts"] = cleaned
    store.save_settings(settings)
    return cleaned


def defaults() -> List[Dict[str, str]]:
    return [dict(s) for s in DEFAULT_SITES]


def add(items, label: str, url: str) -> List[Dict[str, str]]:
    """追加一条；返回新清单（不写盘，由调用方决定何时 save）。"""
    target = normalize_url(url)
    if not target:
        raise ValueError("网址要以 http:// 或 https:// 开头，并且带完整域名")
    current = clean(items)
    if any(s["url"] == target for s in current):
        raise ValueError("这个网址已经在清单里了")
    if len(current) >= MAX_SITES:
        raise ValueError(f"最多 {MAX_SITES} 条，先删掉不用的再加")
    current.append({"label": _clean_label(label, target), "url": target})
    return current


def update(items, index: int, label: str, url: str) -> List[Dict[str, str]]:
    """改第 index 条；返回新清单。"""
    current = clean(items)
    if not (0 <= index < len(current)):
        raise ValueError("先选中一条再修改")
    target = normalize_url(url)
    if not target:
        raise ValueError("网址要以 http:// 或 https:// 开头，并且带完整域名")
    for i, site in enumerate(current):
        if i != index and site["url"] == target:
            raise ValueError("这个网址已经在清单里了")
    current[index] = {"label": _clean_label(label, target), "url": target}
    return current


def remove(items, index: int) -> List[Dict[str, str]]:
    current = clean(items)
    if not (0 <= index < len(current)):
        raise ValueError("先选中一条再删除")
    del current[index]
    return current


def move(items, index: int, delta: int) -> List[Dict[str, str]]:
    """上移/下移一位；越界就原样返回，不报错（按钮该灰就灰）。"""
    current = clean(items)
    target = index + delta
    if not (0 <= index < len(current)) or not (0 <= target < len(current)):
        return current
    current[index], current[target] = current[target], current[index]
    return current
