# -*- coding: utf-8 -*-
"""智能分流的判定依据：哪些域名算「境外」，需要走节点。

为什么需要这份清单：
    旧逻辑是「未知域名一律走代理」。这在境外站点上是省事的，但国内长尾域名
    （各地政务、银行、学校、地方门户、小程序接口、CDN 回调）无穷多，永远列不全，
    于是「开着智能模式，国内网站却打不开/转半天」——表现就是断网。

    正确方向反过来：**默认直连**，只有确认是境外的才走节点。境外高频站点是有限集，
    可以维护；国内长尾无法穷举，不该被当作"默认要出国"。

    清单判定只用于「先走哪条路」。两条路都会兜底：走节点失败会自动回落到直连，
    直连失败（域名不在清单里但其实被墙）会回落到节点（见 local_proxy 的 fallback）。
    所以清单不需要完美，只需要把最常见的境外站点盖住。
"""
from __future__ import annotations

from typing import Optional

# 命中即以「等于」或「以 .域名 结尾」视为境外（子域自动覆盖）
OVERSEAS_DOMAINS = frozenset({
    # 搜索 / 谷歌全家桶
    "google.com", "google.com.hk", "googleapis.com", "gstatic.com",
    "googleusercontent.com", "googlevideo.com", "withgoogle.com",
    # 视频
    "youtube.com", "youtu.be", "ytimg.com", "ggpht.com", "yt3.ggpht.com",
    "netflix.com", "nflxvideo.net", "nflximg.net", "twitch.tv", "ttvnw.net",
    "vimeo.com", "dailymotion.com", "tiktok.com", "tiktokcdn.com",
    # 社交 / 通讯
    "twitter.com", "x.com", "t.co", "twimg.com",
    "facebook.com", "fb.com", "fbcdn.net", "instagram.com", "cdninstagram.com",
    "whatsapp.com", "whatsapp.net", "telegram.org", "t.me", "telegram.me",
    "telesco.pe", "discord.com", "discordapp.com", "discord.gg",
    "reddit.com", "redd.it", "quora.com", "pinterest.com",
    "line.me", "naver.com", "kakao.com",
    # 开发 / 代码托管 / 包管理
    "github.com", "githubusercontent.com", "githubassets.com", "github.io",
    "gitlab.com", "bitbucket.org", "npmjs.com", "npmjs.org", "pypi.org",
    "python.org", "docker.com", "docker.io", "golang.org", "rust-lang.org",
    "nodejs.org", "huggingface.co", "vercel.app", "netlify.app",
    "herokuapp.com", "readthedocs.io", "stackoverflow.com",
    "sstatic.net", "medium.com", "substack.com", "notion.so", "notion.site",
    "figma.com", "slack.com", "trello.com", "atlassian.com", "jira.com",
    # AI 服务
    "openai.com", "chatgpt.com", "anthropic.com", "claude.ai",
    "gemini.google.com", "perplexity.ai", "midjourney.com",
    # 百科 / 新闻 / 邮箱
    "wikipedia.org", "wikimedia.org", "wiktionary.org",
    "bbc.com", "bbc.co.uk", "nytimes.com", "reuters.com", "theguardian.com",
    "bloomberg.com", "wsj.com", "economist.com", "apnews.com",
    "protonmail.com", "proton.me", "gmail.com", "outlook.com", "live.com",
    # 云 / 基础设施
    "cloudflare.com", "cloudflare-dns.com", "amazonaws.com", "aws.amazon.com",
    "azure.com", "digitalocean.com", "linode.com", "vultr.com",
    "archive.org", "mega.nz", "speedtest.net", "ookla.com",
    "spotify.com", "scdn.co", "soundcloud.com",
    "duckduckgo.com", "archive.ph",
})

# 明显是某一国/地区的国家顶级域：命中即以境外处理
# 刻意不含 .co / .io / .ai / .me / .tv / .xyz —— 国内公司同样在用，
# 误判的代价是「国内站点被绕出国」，比漏判更伤体验。
OVERSEAS_SUFFIXES = (
    ".jp", ".kr", ".tw", ".hk", ".sg", ".us", ".uk", ".de", ".fr", ".nl",
    ".ru", ".ca", ".au", ".ch", ".se", ".no", ".fi", ".dk", ".it", ".es",
    ".pl", ".tr", ".in", ".id", ".th", ".vn", ".my", ".ph", ".nz", ".za",
    ".br", ".mx", ".ar", ".ie", ".be", ".at", ".pt", ".gr", ".cz", ".hu",
    ".ro", ".ua", ".il", ".ae", ".sa",
)


def host_base(host: str) -> str:
    """取纯域名：去端口、去大小写、去末尾点。"""
    h = (host or "").strip().lower()
    if h.startswith("["):  # [::1]:8080
        h = h.split("]", 1)[0].lstrip("[")
    elif ":" in h:
        h = h.split(":", 1)[0]
    return h.rstrip(".")


def is_overseas(host: str) -> Optional[bool]:
    """True=境外（建议走节点）／False=国内（建议直连）／None=看不出，交给调用方定。

    IP 直连一律返回 None：归属地不做本地猜测（那是 geoip 查库的事），
    由调用方的双向兜底决定走哪条通。
    """
    h = host_base(host)
    if not h:
        return None
    if h == "localhost" or h.endswith(".localhost") or h.endswith(".local"):
        return False
    parts = h.split(".")
    if len(parts) == 4 and all(p.isdigit() for p in parts):
        return None
    for d in OVERSEAS_DOMAINS:
        if h == d or h.endswith("." + d):
            return True
    if any(h.endswith(s) for s in OVERSEAS_SUFFIXES):
        return True
    # 明确的国内后缀
    if h.endswith(".cn") or h.endswith(".中国") or h.endswith(".com.cn"):
        return False
    return False


def split_lists(direct, proxy):
    """把用户自定义清单归一成小写后缀集合（保持旧行为，供 RuleEngine 用）。"""
    def _norm(items):
        return {host_base(x) for x in (items or []) if host_base(x)}
    return _norm(direct), _norm(proxy)
