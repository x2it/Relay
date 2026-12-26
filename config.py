# -*- coding: utf-8 -*-
"""Relay 桌面版 · 全局配置与常量（对齐 Android v1.4.1）。

terminal 暗色主题 + 36 个实测有效内置开源数据源（按 parser/protocol 区分实际能力，含加密节点订阅）。
版本 v1.7.2：
  · 修复「设置」对话框 pack+grid 混用父容器导致输入框不渲染（端口/Token/地址/延迟阈值/速度阈值均不可改）
  · 设置内切换暗/浅色主题时，对话框与主窗口即时重绘（事件 <<RelayThemeChanged>>）
  · 127.0.0.1:8888 看板：修复 HTTPS 支持 0 的计数 bug（代理协议默认支持 CONNECT）
  · 看板新增：节点池健康度颜色标签、已验证/已抓取进度、Top5 候选延迟/速度/HTTPS 能力表、最近请求流水、自检清单
  · 看板最近请求：每个分支统一 ctx 采集（host/via/ok/ms），finally 入队，面板可读
版本 v1.7.1：
  · 修复 smart 模式下本机/局域网地址被误转发给上游代理导致"访问不了本地"
  · 应用启动自动拉起本地代理（127.0.0.1:8888），系统代理一键开关
  · 新增单实例（命名互斥量，二开弹提示后退出）
  · LIST 过滤栏两下拉维度正交：「协议」按类型 / 「能力」按能否打 HTTPS 站点
  · 过滤栏全标签中文化，裸 Entry 统一成 RelayEntry 聚焦描边
  · 选择标记统一为 [✓]/[ ]，导航保留 [HOME][LIST][CONF] terminal 风格
  · 新增常驻「? 帮助」入口（本地代理用法、模式说明、自检清单）
  · 验证过程中「验证全部」按钮变「− 取消验证」，分块 submit 快速取消
"""
import os
import sys

# 应用基础信息
APP_NAME = "Relay"
APP_VERSION = "3.10.0"

# ---------- 出品方身份（唯一来源：标题栏、顶栏署名、关于卡、Web 页脚都读这里） ----------
BRAND_NAME = "知行工作室"
BRAND_SITE = "w3b.pub"
BRAND_URL = "https://w3b.pub/"
BRAND_REPO = "github.com/x2it/Relay"
# 顶栏那句"我是干什么的"：一句话、不加感叹号、不吹能力。
# 四端共用同一句，改一处四端同时变；副标与定位句只出现在关于页/商店页，
# 顶栏放不下就不放 —— 宁可少一句，也不让标题栏被截断。
BRAND_TAGLINE = "山高水长，总有去处"
BRAND_SUBTAGLINE = "一切能打开的地方，都叫远方"
BRAND_ABOUT = "你在这边，世界在那边，中间交给我们。"
APP_COPYRIGHT = "© 2026 知行工作室"

# 数据目录：打包后放在 exe 同级，绿色版可携带
if getattr(sys, "frozen", False):
    _BASE = os.path.dirname(sys.executable)
    # PyInstaller onefile: 内嵌数据解压到 sys._MEIPASS
    # 首次运行时，将内嵌的 data/ 拷贝到 exe 同级目录（持久化）
    _BUNDLE_DATA = os.path.join(sys._MEIPASS, "data")
    if os.path.isdir(_BUNDLE_DATA):
        import shutil
        for fname in os.listdir(_BUNDLE_DATA):
            src = os.path.join(_BUNDLE_DATA, fname)
            dst = os.path.join(os.path.join(_BASE, "data"), fname)
            if not os.path.exists(dst):
                os.makedirs(os.path.join(_BASE, "data"), exist_ok=True)
                try:
                    shutil.copy2(src, dst)
                except Exception:
                    pass
else:
    _BASE = os.path.dirname(os.path.abspath(__file__))

# 部署隔离：设置 RELAY_DATA_DIR 可把状态文件放到独立目录，
# 便于线上实例与本机数据分开，不误带本机订阅凭据。默认仍是项目下的 data/。
DATA_DIR = os.environ.get("RELAY_DATA_DIR") or os.path.join(_BASE, "data")
os.makedirs(DATA_DIR, exist_ok=True)

# 代理列表持久化文件
PROXY_DB = os.path.join(DATA_DIR, "proxies.json")
# 最近一次验证可用的节点快照（供快速开始 / Web 复用）
SNAPSHOT_FILE = os.path.join(DATA_DIR, "snapshot.json")
SNAPSHOT_MAX = 200
SNAPSHOT_TTL = 3600  # 1 小时
# 自定义公开源配置
SOURCES_FILE = os.path.join(DATA_DIR, "sources.json")
# 用户设置
SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")

# 默认本地代理监听
DEFAULT_LOCAL_HOST = "127.0.0.1"
DEFAULT_LOCAL_PORT = 8888

# 验证测速参数
CHECK_TIMEOUT = 8            # 单代理连通性超时(秒)
CHECK_TEST_URL = "https://www.google.com/generate_204"
CHECK_SPEED_URL = "https://www.google.com/generate_204"
CHECK_WORKERS = 160          # 并发线程数（快筛阶段还会再放大）
POOL_CAP = 1000              # 节点池上限，超出按分数淘汰
SCREEN_TIMEOUT = 1.2         # 第一段 TCP 快筛超时(秒)
SPEED_SAMPLE_BYTES = 200_000  # 测速下载字节数

# 抓取参数
FETCH_TIMEOUT = 60           # 单源抓取超时(秒) - CDN下载大文件需更长
FETCH_WORKERS = 6            # 并发公开源数
FETCH_RETRIES = 2            # 单源失败重试次数

# ---------- terminal 暗色主题（对齐 Android Theme.kt） ----------
# 色板来自 assets/design/tokens.json（跨端唯一真相），由 tools/gen_tokens.py 生成到
# ui/tokens.py。桌面/Web/Android 三端读同一份定义，因此不会出现「一端改色、另一端没改」
# 的割裂感。需要改色：改 tokens.json 后重跑 python3 tools/gen_tokens.py。
try:
    from ui.tokens import THEME_TOKENS as _TOKENS
except Exception:  # 冻结打包或未生成时退回内置值，不让应用起不来
    _TOKENS = {}

_COLOR_BG = "#0F1216"
COLOR_CARD = "#171B21"
COLOR_BAR = "#0F1216"
COLOR_HOVER = "#1F242B"
COLOR_PRIMARY = "#6B8AFF"
COLOR_PRIMARY_HOVER = "#5A7AFF"
COLOR_PRIMARY_SOFT = "#263258"
COLOR_PRIMARY_DARK = "#2F5BD6"
COLOR_ON_PRIMARY = "#FFFFFF"
COLOR_DANGER = "#D64545"
COLOR_DANGER_HOVER = "#B93B3B"
COLOR_DANGER_STRONG = "#E5484D"
COLOR_DANGER_STRONG_HOVER = "#C93A3F"
COLOR_TEXT = "#E7E9EC"
COLOR_TEXT_MUTED = "#9AA2AC"
COLOR_TEXT_FAINT = "#6B7280"
COLOR_BORDER = "#2C323B"
COLOR_ROW_ALT = "#1B2129"
COLOR_ROW_HOVER = "#1F242B"
COLOR_GOOD = "#2BA47A"
COLOR_BAD = "#D64545"
COLOR_WARN = "#D9822B"

# ---------- 主题系统：暗色(默认) / 浅色，运行时可切换 ----------
# 色板从 ui/tokens.py（由 assets/design/tokens.json 生成）读入，与 Web 端
# console/web/tokens.css、Android colors.xml 出自同一份定义。
def _build_themes():
    """把生成的主题令牌映射成桌面端需要的 COLOR_* 键。

    桌面端有些键是 Web/Android 没有的（滚动条、菜单、行斑马），这些保留原有
    手工值；共享语义的键（背景/卡片/主色/文字/描边/语义色）一律取令牌，
    这样四端改一处就一起变。
    """
    base = {
        "dark": {
            "COLOR_SCROLL": "#3E4653", "COLOR_SCROLL_TRACK": "#12161B",
            "COLOR_SCROLL_HOVER": "#6B8AFF",
            "COLOR_ENTRY_BG": "#1B2027", "COLOR_MENU_BG": "#171B21",
            "COLOR_ROW_ALT": "#1B2129", "COLOR_ROW_HOVER": "#232A33",
            "COLOR_DANGER_STRONG": "#E5484D", "COLOR_DANGER_STRONG_HOVER": "#C93A3F",
            "COLOR_PRIMARY_DARK": "#2F5BD6",
        },
        "light": {
            "COLOR_SCROLL": "#C3CBD8", "COLOR_SCROLL_TRACK": "#EEF2F7",
            "COLOR_SCROLL_HOVER": "#3A63E0",
            "COLOR_ENTRY_BG": "#FFFFFF", "COLOR_MENU_BG": "#FFFFFF",
            "COLOR_ROW_ALT": "#F3F6FA", "COLOR_ROW_HOVER": "#EEF2F7",
            "COLOR_DANGER_STRONG": "#E5484D", "COLOR_DANGER_STRONG_HOVER": "#C93A3F",
            "COLOR_PRIMARY_DARK": "#2747B8",
        },
    }
    # 令牌名 → 桌面 COLOR_* 名
    mapping = {
        "bg": "COLOR_BG", "surface": "COLOR_CARD", "surface_2": "COLOR_HOVER",
        "surface_3": "COLOR_ROW_HOVER",
        "border": "COLOR_BORDER", "divider": "COLOR_ROW_ALT",
        "text": "COLOR_TEXT", "text_muted": "COLOR_TEXT_MUTED",
        "text_faint": "COLOR_TEXT_FAINT",
        "primary": "COLOR_PRIMARY", "primary_hover": "COLOR_PRIMARY_HOVER",
        "primary_soft": "COLOR_PRIMARY_SOFT",
        "primary_soft_hover": "COLOR_PRIMARY_SOFT_HOVER",
        "on_primary": "COLOR_ON_PRIMARY",
        "danger": "COLOR_DANGER", "danger_hover": "COLOR_DANGER_HOVER",
        "success": "COLOR_GOOD", "warn": "COLOR_WARN",
    }
    out = {}
    for theme, extra in base.items():
        d = dict(extra)
        src = (_TOKENS or {}).get(theme) or {}
        for token, key in mapping.items():
            # ui/tokens.py 里的键是 COLOR_<TOKEN>（如 COLOR_SURFACE_2）
            val = src.get("COLOR_" + token.upper())
            if val:
                d[key] = val
        # 导航条与页面底同色（桌面端原本如此），保持不变
        d["COLOR_BAR"] = d["COLOR_BG"]
        # 斑马行：比卡片底深/浅一档，保证表格能看清行
        d["COLOR_ROW_ALT"] = d.get("COLOR_ROW_ALT", d["COLOR_HOVER"])
        d["COLOR_BAD"] = d["COLOR_DANGER"]
        out[theme] = d
    return out


_THEMES = _build_themes()


class _Theme:
    """当前主题色板。切换后属性即时更新，UI 构建时读取最新值。

    用法：from config import theme
          theme.COLOR_BG / theme.set("light")
    """
    def __init__(self):
        self._name = "dark"
        self._apply("dark")

    @property
    def name(self):
        return self._name

    def set(self, name):
        if name not in _THEMES:
            name = "dark"
        self._name = name
        self._apply(name)

    def _apply(self, name):
        for k, v in _THEMES[name].items():
            setattr(self, k, v)


theme = _Theme()

# 主题可选列表（供设置页展示）
THEME_OPTIONS = ["dark", "light"]
THEME_LABELS = {"dark": "暗色", "light": "浅色"}
DEFAULT_THEME = "dark"

# 界面字体与数字字体分开：正文用系统 UI 字体（中文按雅黑渲染，不出「方块感」），
# 数字/地址/端口用等宽（对齐、好扫读）。字号阶梯来自 assets/design/tokens.json 的
# type 段（px → pt 取近似整数），与 Web 的 --fs-*、Android 的 Type* 同源。
FONT_FAMILY = "Microsoft YaHei UI"
FONT_FAMILY_FALLBACK = "Segoe UI"
FONT_MONO = "Consolas"            # 数字 / 地址 / 端口 / 日志


def _pt(px: str) -> int:
    """px 字号换算成 tkinter 的 pt（16px ≈ 12pt，取整数避免半像素发虚）。"""
    try:
        return max(8, round(float(str(px).replace("px", "")) * 0.75))
    except (TypeError, ValueError):
        return 10


try:
    from ui.tokens import TYPE as _TYPE
except Exception:                             # 未生成时用与令牌一致的兜底值
    _TYPE = {"display": {"size": "28px"}, "title_l": {"size": "22px"},
             "title_m": {"size": "17px"}, "title_s": {"size": "15px"},
             "body": {"size": "15px"}, "body_s": {"size": "13px"},
             "label": {"size": "13px"}, "caption": {"size": "11px"}}

FONT_SCALE = {name: _pt(spec["size"]) for name, spec in (_TYPE or {}).items()
              if isinstance(spec, dict) and "size" in spec}
FONT_SIZE = FONT_SCALE.get("body_s", 10)       # 兼容旧调用点：列表/表格正文


# ---------- 内置数据源 ----------
def _src(name, url, parser="plain", protocol="http", mirrors=None, timeout=20_000):
    return {
        "name": name, "url": url, "parser": parser, "protocol": protocol,
        "mirrors": mirrors or [],
        "timeout": timeout, "enabled": True,
        "last_status": "N", "last_count": 0, "last_fetched_at": 0,
    }


def _gh_mirrors(url):
    """GitHub RAW 镜像：gh-proxy.com / ghfast.top（与 Android 一致）。"""
    origin = "https://raw.githubusercontent.com/"
    if not url.startswith(origin):
        return []
    suffix = url[len(origin):]
    return [
        "https://gh-proxy.com/https://raw.githubusercontent.com/" + suffix,
        "https://ghfast.top/https://raw.githubusercontent.com/" + suffix,
    ]


_GH = "https://raw.githubusercontent.com/"

# 36 个内置开源数据源（A/B/D/E 四类，经 2026-12 实测剔除超时/404/零产出/极低产源）
DEFAULT_SOURCES = [
    # ============== A 类：JSON/API 源 (1) ==============
    _src("proxy-list.download HTTP",
         "https://www.proxy-list.download/api/v1/get?type=http",
         protocol="http"),

    # ============== B 类：GitHub RAW (24) ==============
    _src("github/TheSpeedX HTTP", _GH + "TheSpeedX/PROXY-List/master/http.txt",
         protocol="http", mirrors=_gh_mirrors(_GH + "TheSpeedX/PROXY-List/master/http.txt")),
    _src("github/TheSpeedX SOCKS4", _GH + "TheSpeedX/PROXY-List/master/socks4.txt",
         protocol="socks4", mirrors=_gh_mirrors(_GH + "TheSpeedX/PROXY-List/master/socks4.txt")),
    _src("github/TheSpeedX SOCKS5", _GH + "TheSpeedX/PROXY-List/master/socks5.txt",
         protocol="socks5", mirrors=_gh_mirrors(_GH + "TheSpeedX/PROXY-List/master/socks5.txt")),
    _src("github/ShiftyTR HTTP", _GH + "ShiftyTR/Proxy-List/master/http.txt",
         protocol="http", mirrors=_gh_mirrors(_GH + "ShiftyTR/Proxy-List/master/http.txt")),
    _src("github/ShiftyTR HTTPS", _GH + "ShiftyTR/Proxy-List/master/https.txt",
         protocol="https", mirrors=_gh_mirrors(_GH + "ShiftyTR/Proxy-List/master/https.txt")),
    _src("github/hookzof SOCKS5", _GH + "hookzof/socks5_list/master/proxy.txt",
         protocol="socks5", mirrors=_gh_mirrors(_GH + "hookzof/socks5_list/master/proxy.txt")),
    _src("github/clarketm", _GH + "clarketm/proxy-list/master/proxy-list-raw.txt",
         protocol="http", mirrors=_gh_mirrors(_GH + "clarketm/proxy-list/master/proxy-list-raw.txt")),
    _src("github/monosans HTTP", _GH + "monosans/proxy-list/main/proxies/http.txt",
         protocol="http", mirrors=_gh_mirrors(_GH + "monosans/proxy-list/main/proxies/http.txt")),
    _src("github/monosans SOCKS4", _GH + "monosans/proxy-list/main/proxies/socks4.txt",
         protocol="socks4", mirrors=_gh_mirrors(_GH + "monosans/proxy-list/main/proxies/socks4.txt")),
    _src("github/monosans SOCKS5", _GH + "monosans/proxy-list/main/proxies/socks5.txt",
         protocol="socks5", mirrors=_gh_mirrors(_GH + "monosans/proxy-list/main/proxies/socks5.txt")),
    _src("github/prxchk HTTP", _GH + "prxchk/proxy-list/main/http.txt",
         protocol="http", mirrors=_gh_mirrors(_GH + "prxchk/proxy-list/main/http.txt")),
    _src("github/prxchk SOCKS4", _GH + "prxchk/proxy-list/main/socks4.txt",
         protocol="socks4", mirrors=_gh_mirrors(_GH + "prxchk/proxy-list/main/socks4.txt")),
    _src("github/prxchk SOCKS5", _GH + "prxchk/proxy-list/main/socks5.txt",
         protocol="socks5", mirrors=_gh_mirrors(_GH + "prxchk/proxy-list/main/socks5.txt")),
    _src("github/jetkai HTTP", _GH + "jetkai/proxy-list/main/online-proxies/txt/proxies-http.txt",
         protocol="http", mirrors=_gh_mirrors(_GH + "jetkai/proxy-list/main/online-proxies/txt/proxies-http.txt")),
    _src("github/jetkai SOCKS4", _GH + "jetkai/proxy-list/main/online-proxies/txt/proxies-socks4.txt",
         protocol="socks4", mirrors=_gh_mirrors(_GH + "jetkai/proxy-list/main/online-proxies/txt/proxies-socks4.txt")),
    _src("github/jetkai SOCKS5", _GH + "jetkai/proxy-list/main/online-proxies/txt/proxies-socks5.txt",
         protocol="socks5", mirrors=_gh_mirrors(_GH + "jetkai/proxy-list/main/online-proxies/txt/proxies-socks5.txt")),
    _src("github/ALIILAPRO HTTP", _GH + "ALIILAPRO/Proxy/main/http.txt",
         protocol="http", mirrors=_gh_mirrors(_GH + "ALIILAPRO/Proxy/main/http.txt")),
    _src("github/zloi-user HTTP", _GH + "zloi-user/hideip.me/main/http.txt",
         protocol="http", mirrors=_gh_mirrors(_GH + "zloi-user/hideip.me/main/http.txt")),
    _src("github/zloi-user HTTPS", _GH + "zloi-user/hideip.me/main/https.txt",
         protocol="https", mirrors=_gh_mirrors(_GH + "zloi-user/hideip.me/main/https.txt")),
    _src("github/zloi-user SOCKS4", _GH + "zloi-user/hideip.me/main/socks4.txt",
         protocol="socks4", mirrors=_gh_mirrors(_GH + "zloi-user/hideip.me/main/socks4.txt")),
    _src("github/zloi-user SOCKS5", _GH + "zloi-user/hideip.me/main/socks5.txt",
         protocol="socks5", mirrors=_gh_mirrors(_GH + "zloi-user/hideip.me/main/socks5.txt")),
    _src("github/roosterkid HTTPS", _GH + "roosterkid/openproxylist/main/HTTPS_RAW.txt",
         protocol="https", mirrors=_gh_mirrors(_GH + "roosterkid/openproxylist/main/HTTPS_RAW.txt")),
    _src("github/vakhov HTTP", _GH + "vakhov/fresh-proxy-list/master/http.txt",
         protocol="http", mirrors=_gh_mirrors(_GH + "vakhov/fresh-proxy-list/master/http.txt")),
    _src("github/vakhov SOCKS5", _GH + "vakhov/fresh-proxy-list/master/socks5.txt",
         protocol="socks5", mirrors=_gh_mirrors(_GH + "vakhov/fresh-proxy-list/master/socks5.txt")),

    # ============== D 类：TXT/CSV 镜像池 (2) ==============
    _src("openproxylist.xyz HTTP", "https://openproxylist.xyz/http.txt",
         protocol="http"),
    _src("openproxylist.xyz SOCKS5", "https://openproxylist.xyz/socks5.txt",
         protocol="socks5"),

    # ============== E 类：订阅源（2026-12 实测可取，全部公开仓库/公开站点） ==============
    # 说明：仅保留实测有产出的源；失效/极低产源已剔除，避免无谓超时与池子膨胀。
    _src("sub/haiwanai 每日实测", _GH + "haiwanai/free-nodes/main/sub.yaml",
         parser="auto", protocol="auto", timeout=25_000,
         mirrors=_gh_mirrors(_GH + "haiwanai/free-nodes/main/sub.yaml")),
    _src("sub/anaer", _GH + "anaer/Sub/main/clash.yaml",
         parser="auto", protocol="auto", timeout=25_000,
         mirrors=_gh_mirrors(_GH + "anaer/Sub/main/clash.yaml")),
    _src("sub/ermaozi", _GH + "ermaozi/get_subscribe/main/subscribe/v2ray.txt",
         parser="auto", protocol="auto", timeout=25_000,
         mirrors=_gh_mirrors(_GH + "ermaozi/get_subscribe/main/subscribe/v2ray.txt")),
    _src("sub/ALIILAPRO", _GH + "ALIILAPRO/v2rayNG-Config/main/sub.txt",
         parser="auto", protocol="auto", timeout=25_000,
         mirrors=_gh_mirrors(_GH + "ALIILAPRO/v2rayNG-Config/main/sub.txt")),
    _src("sub/mahdibland", _GH + "mahdibland/ShadowsocksAggregator/master/Eternity",
         parser="auto", protocol="auto", timeout=25_000,
         mirrors=_gh_mirrors(_GH + "mahdibland/ShadowsocksAggregator/master/Eternity")),
    _src("sub/roosterkid", _GH + "roosterkid/openproxylist/main/V2RAY_RAW.txt",
         parser="auto", protocol="auto", timeout=25_000,
         mirrors=_gh_mirrors(_GH + "roosterkid/openproxylist/main/V2RAY_RAW.txt")),
    _src("sub/v2rayfree.cc", "https://v2rayfree.cc/sub/clash.yaml",
         parser="auto", protocol="auto", timeout=25_000),
    _src("sub/NoMoreWalls", _GH + "peasoft/NoMoreWalls/master/list.txt",
         parser="auto", protocol="auto", timeout=25_000,
         mirrors=_gh_mirrors(_GH + "peasoft/NoMoreWalls/master/list.txt")),
    _src("sub/V2RayAggregator", _GH + "mahdibland/V2RayAggregator/master/sub/sub_merge.txt",
         parser="auto", protocol="auto", timeout=25_000,
         mirrors=_gh_mirrors(_GH + "mahdibland/V2RayAggregator/master/sub/sub_merge.txt")),
]

# 协议标签
PROTOCOL_LABELS = {
    "http": "HTTP", "https": "HTTPS", "socks4": "SOCKS4", "socks5": "SOCKS5",
    "ss": "SS", "vmess": "VMess", "vless": "VLESS", "trojan": "Trojan",
}
ALL_PROTOCOLS = list(PROTOCOL_LABELS.keys())
ENCRYPTED_PROTOCOLS = ("ss", "vmess", "vless", "trojan")

# 状态词单一事实源（四端共用口径，窄列短式）
STATUS_LABELS = {
    "https": "HTTPS", "http_only": "仅 HTTP", "dead": "不可用", "untested": "未检测",
    "unsafe": "证书异常",
}
STATUS_HINT = "可用 = 隧道内已读到目标站 TLS，且证书可信"


# ---------- 代理模式 ----------
# global: 全局走代理；smart: 按规则自动分流；direct: 全直连(调试)
PROXY_MODE_GLOBAL = "global"
PROXY_MODE_SMART = "smart"
PROXY_MODE_DIRECT = "direct"
PROXY_MODES = [PROXY_MODE_GLOBAL, PROXY_MODE_SMART, PROXY_MODE_DIRECT]
MODE_LABELS = {
    PROXY_MODE_GLOBAL: "全局",
    PROXY_MODE_SMART: "智能",
    PROXY_MODE_DIRECT: "直连",
}

# 智能模式下默认直连的国内常见域名（匹配域名后缀，子域命中即直连）
DIRECT_DOMAINS_CN = [
    "baidu.com", "qq.com", "tencent.com", "sogou.com", "so.com",
    "163.com", "sina.com.cn", "sina.com", "sohu.com", "ifeng.com",
    "taobao.com", "tmall.com", "jd.com", "pinduoduo.com", "1688.com",
    "suning.com", "douyin.com", "douyincdn.com",
    "bilibili.com", "bilibili.cn", "hdslb.com", "iqiyi.com", "youku.com",
    "v.qq.com", "mgvtv.com", "kuaishou.com",
    "weibo.com", "weibo.cn", "zhihu.com", "xiaohongshu.com", "tieba.baidu.com",
    "aliyuncs.com", "aliyun.com", "tencentcloudapi.com", "myqcloud.com",
    "qcloud.com", "huaweicloud.com", "cdn.douyinpic.com",
    "alipay.com", "alipayobjects.com", "amap.com", "bdstatic.com",
    "bdimg.com", "gtimg.com", "qpic.cn",
    "gov.cn", "edu.cn", "ac.cn",
    "cn",
]

# 默认强制走代理的域名（优先级更高）
PROXY_DOMAINS = [
    "google.com", "googleapis.com", "gstatic.com", "googlevideo.com",
    "youtube.com", "ytimg.com", "facebook.com", "fbcdn.net",
    "twitter.com", "twimg.com", "x.com",
    "github.com", "githubusercontent.com", "githubassets.com",
    "wikipedia.org", "wikimedia.org",
    "instagram.com", "whatsapp.com", "telegram.org",
    "openai.com", "claude.ai", "anthropic.com",
    "netflix.com", "nflxvideo.net", "spotify.com", "disneyplus.com",
]
