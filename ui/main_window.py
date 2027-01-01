# -*- coding: utf-8 -*-
"""Relay 主窗口，terminal 暗色风格（对齐 Android）。"""
import os
import queue
import time
import threading
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk, messagebox, filedialog

import config
from config import (APP_VERSION, BRAND_NAME, BRAND_REPO, BRAND_SITE, BRAND_SUBTAGLINE,
                    BRAND_TAGLINE,
                    BRAND_URL, FONT_FAMILY, FONT_SIZE,
                    MODE_LABELS,
                    theme)
from ui.actions import action_states
from ui.style import (LinkLabel, apply_style, apply_tree_tags, apply_text_tags, RoundedButton, StatusBar, Card, Icon, NavItem,
                     set_progress_state,
                      TermLine, RelayEntry, BrandMark, SectionTitle, Select,
                     alive, after_alive, px)
from ui import theme_service
from ui import keymap
from ui import notify as ui_notify
from ui.dialogs import (ListenDialog, RoutingDialog, AppearanceDialog, ShortcutDialog,
                        KeymapDialog,
                        SourcesDialog, SubscriptionsDialog, SubscriptionDialog,
                        ShareDialog, HelpDialog, StartupDialog)
from core import shortcuts as core_shortcuts
from core import sorting
from core import store, fetcher, checker, session, geoip
from core import netinfo
from core import detection as DETECTION
from core import state as runtime_state
from core.local_proxy import LocalProxyServer, ProxyRotator, SystemProxyManager
from core.protocols import (UI_PROTOCOL_ORDER, PROTOCOL_LABELS, ENCRYPTED_PROTOCOLS,
                            proto_label)
from config import STATUS_HINT, STATUS_LABELS


def oneshot_entries(settings) -> list:
    """快速开始 ▾ 里「打开 …」那几行：(菜单文案, 网址)。

    单独抽出来是为了让菜单内容可测：顺序严格等于「快捷站点」清单顺序，
    用户改了什么菜单就是什么，不再有第二份写死的名单。
    """
    return [(f"打开 {site['label']}", site["url"])
            for site in core_shortcuts.load(settings)]


def _mid(text: str, limit: int = 24) -> str:
    """长主机名中段省略：保留头尾，比一刀切末尾更好认（sgp02…report.com）。"""
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    head = max(6, limit // 2 - 2)
    tail = max(6, limit - head - 1)
    return f"{text[:head]}…{text[-tail:]}"


def app_base() -> str:
    """这份程序所在的目录（打包后 = exe 同级目录，开发时 = 仓库根）。

    退出时要扫「本安装目录里的残留内核」，用的就是它：只看我们自己这份
    程序带的 bin，不碰别的客户端。
    """
    import sys
    return os.path.dirname(os.path.abspath(sys.executable))


def _host_of(url: str) -> str:
    """从一个 URL 里取主机名，取不到就原样返回（状态栏只说域名，不铺整条链接）。"""
    try:
        from urllib.parse import urlparse
        parsed = urlparse(url if "://" in url else f"http://{url}")
        return parsed.hostname or url
    except Exception:
        return url


# 「匿名度」列删除：数据源从不提供该字段，永远显示「—」，是纯占位；
# 「状态点」列删除：与「可用」列的 ✓ 表达同一件事，两个标记只会让人分神。
# 右键菜单里「恢复自动选路」的固定索引：启用状态按索引改，不按文案改
MENU_ITEM_RESTORE = 1

COLUMNS = ("idx", "ip", "port", "protocol", "https", "cert", "country",
           "latency", "speed", "source", "last_check")
COL_HEADERS = {
    "idx": "#", "ip": "IP 地址", "port": "端口", "protocol": "协议",
    "https": "可用", "cert": "证书", "country": "国家",
    "latency": "延迟", "speed": "速度",
    "source": "来源", "last_check": "最后检测",
}
# 表头与单元格必须同一个对齐方式：表头默认居中、单元格按列左右对齐，
# 看起来就是「有的居中、有的左对齐」。文本列一律左对齐、数字列右对齐、
# 「可用」这种单字符标记居中，表头跟着走，视觉上才是一条线。
SORTABLE = ("idx", "ip", "port", "protocol", "https", "cert", "country",
            "latency", "speed", "source", "last_check")

COL_ANCHOR = {
    "idx": "e", "ip": "w", "port": "e", "protocol": "w", "https": "center",
    "cert": "center", "country": "w", "latency": "e", "speed": "e", "source": "w", "last_check": "w",
}

COL_WIDTH = {
    "idx": 42, "ip": 236, "port": 62, "protocol": 96, "https": 52, "cert": 56,
    "country": 62, "latency": 72, "speed": 88,
    "source": 120, "last_check": 112,
}
# 列宽是"权重 + 最小宽度"，实际宽度按窗口算（见 _fit_columns）：
# 固定像素的后果是窗口一变就横向溢出，右侧列被挤出可视区，看起来像"错位"。
COL_MIN = {
    "idx": 34, "ip": 160, "port": 52, "protocol": 78, "https": 44, "cert": 46,
    "country": 50, "latency": 62, "speed": 66,
    "source": 76, "last_check": 96,
}
COL_WEIGHT = {
    "idx": 0.5, "ip": 3.4, "port": 0.8, "protocol": 1.3, "https": 0.7, "cert": 0.7,
    "country": 0.8, "latency": 1.0, "speed": 1.0,
    "source": 1.4, "last_check": 1.4,
}
# 兼容旧配置：只作为"初始建议宽度"
_PAGE_SIZE = 200          # 列表一页多少行：一次性插 3 万行 Treeview 会卡死
COL_STRETCH = {"source"}


def _cert_mark(p):
    """证书列：是（可信）/ 否（被替换，浏览器会拦）/ —（还没判过）。"""
    state = p.get("cert")
    if state == "ok":
        return "是"
    if state == "bad":
        return "否"
    return "—"


def _latency_text(p):
    if not p.get("alive"):
        return "-"
    return f"{p.get('latency_ms', 0)}ms"


def _country_text(p):
    """国家：订阅没给、IP 也没认出来时写「未知」，不要留空白。

    空白和「加载失败」看起来一样；「未知」至少说明这一格有结论。
    """
    return (p.get("country") or "").strip().upper() or "未知"


_INTERNAL_ERRORS = (AttributeError, TypeError, KeyError, IndexError,
                    NameError, UnboundLocalError, ZeroDivisionError)


def _plain_reason(exc: BaseException) -> str:
    """把异常翻成一句用户能读的话。

    Python 的内部错误（'tuple' object has no attribute 'get' 之类）对用户没有
    任何信息量，只说明「我们写错了」；这类错误统一说「内部错误，已记入诊断」，
    具体类名与出错位置留在 errlog 里，反馈时一并带走。其余异常多半是我们自己
    抛出的人话（超时、格式不对、端口被占用），原样展示才不失真。
    """
    text = str(exc or "").strip()
    if isinstance(exc, _INTERNAL_ERRORS) or not text:
        return ("内部错误：这一步没有完成，详情已记入诊断（「诊断」第 7 节可复制反馈）")
    return text


def _traffic_line(st: dict) -> str:
    """把流量计数写成一行四个严格分区的数，界面上不摆加法。

    旧写法把「请求 / 经代理 / 直连 / 失败」四个数并排放在一起，但它们是各分支
    分别累加的，同一次请求既进过「经代理」也进过「失败」，用户拿计算器一加
    就发现 49 + 33 + 10 ≠ 82，于是整块数字都不可信。现在只有 `_tally_outcome`
    一处记账，等式恒成立；控制台与订阅请求单独成项，因为它们根本没出网。
    """
    proxy = st.get("proxy", 0)
    direct = st.get("direct", 0)
    fail = st.get("fail", 0)
    internal = st.get("internal", 0)
    # 总数用「已完成」的四项相加，而不是拿入口处就 +1 的 requests 去当分母：
    # 请求进来时 requests 先加一、结束时才有归宿，那一瞬间两个数必然不等。
    # 界面按完成数报，等式恒成立；还有几个正在处理就单列「进行中」。
    # 「已结案」是法律/保险的用词，用在一台代理的请求计数上并不专业，统一改「已完成」。
    total = proxy + direct + fail + internal
    pending = max(0, int(st.get("requests", 0)) - total)
    parts = [f"已完成 {total}", f"经代理 {proxy}", f"直连 {direct}", f"失败 {fail}"]
    # 控制台与订阅接口的请求没出网，单列一项；四个数分区相加等于完成数。
    # 早先把这道加法写进括号念给用户听（0+0+0+15+52=67），是自我解释式文案，
    # 用户读到的不是信息而是「它在替自己做算术」。等式留给诊断面板，界面只报数。
    if internal:
        parts.append(f"本机控制台 {internal}")
    if pending:
        parts.append(f"进行中 {pending}")
    return " · ".join(parts)


def _speed_text(p):
    """三态：没测过/不可用 → 「—」；测过但所有下载源都失败 → 「未测得」；测到就给数。

    以前两种情况都写「—」，用户看到整列空白只会当成假能力。
    """
    if not p.get("last_check") or not p.get("alive"):
        return "—"
    kbps = float(p.get("speed_kbps") or 0)
    if kbps <= 0:
        return "未测得"
    return f"{kbps:.0f} KB/s"


def _dot_char(p):
    if not p.get("last_check"):
        return Icon.DOT_OFF
    return Icon.DOT_ON if p.get("alive") else Icon.DOT_FAIL


def _source_text(p):
    """来源列显示得干净些：订阅显示「自备订阅」，公开源只留站点与短名。"""
    tier = str(p.get("tier") or "").lower()
    raw = (p.get("source") or "").strip()
    if tier == "own":
        return "自备订阅"
    if not raw:
        return "—"
    raw = raw.replace(" SC", "").replace("  ", " ")
    if "/" in raw:
        site, _, name = raw.partition("/")
        raw = f"{site} · {name}" if name else site
    return raw if len(raw) <= 20 else raw[:19] + "…"


def _dot_color(p):
    if not p.get("last_check"):
        return theme.COLOR_TEXT_FAINT
    return theme.COLOR_GOOD if p.get("alive") else theme.COLOR_BAD


class MainWindow:
    def __init__(self, root: tk.Tk):
        self.root = root
        apply_style(root)
        # 内核切换只允许一个在飞：UI 线程（快速开始）与开站线程可能同时要求换出口，
        # 两次 ENGINE.start 会各自拉起一份进程，后一个把前一个的端口抢走。
        self._engine_lock = threading.Lock()
        self._engine_key = ""
        # 三层信息各归其位，不互相复读：
        #   窗口标题 = 出品方（任务栏图标本身已写着产品名，标题里再重复一遍是噪音）
        #   顶栏     = 产品 + 一句它干什么（屏幕里最贵的一行，用来解释自己）
        #   关于卡   = 版权、许可证、源码（找出处的人才去点）
        root.title(f"{BRAND_NAME}（{BRAND_SITE}）")
        # 会话状态先读：窗口几何要在建控件之前定好，否则首屏会在默认位置闪一下再跳。
        # 坐标可能来自已经拔掉的副屏（x=-1920），safe_geometry 会把它拉回可见范围。
        self._session = session.load()
        self._session_id = None
        root.geometry(session.safe_geometry(self._session.get("geometry", ""),
                                            root.winfo_screenwidth(),
                                            root.winfo_screenheight()))
        if self._session.get("zoomed"):
            try:
                root.state("zoomed")
            except tk.TclError:
                pass
        root.minsize(1040, 640)
        root.configure(bg=theme.COLOR_BG)

        # 数据
        self.proxies = store.load_proxies()
        self.settings = store.load_settings()
        self.sources = store.load_sources()

        # 主题：从设置恢复（默认暗色）。必须在建控件之前生效，
        # 否则首屏会用默认色板建好，再切换时需要整树迁移一次。
        theme_service.apply(self.settings.get("theme") or "dark", restyle=False)
        apply_style(root)

        # 自动保存定时器（每 15 秒）
        self._last_save_time = time.time()
        self._auto_save_id = None
        self._start_auto_save()

        # 本地代理
        self._healing = False          # 正在为某个站点重新选路
        self._heal_host = ""
        self.rotator = ProxyRotator(
            get_proxies=lambda: self.proxies,
            auto_switch=self.settings.get("auto_switch", True),
            max_latency_ms=self.settings.get("max_latency_ms", 3000),
            min_speed_kbps=float(self.settings.get("min_speed_kbps", 0) or 0),
        )
        self.server: LocalProxyServer = None
        # 系统代理管理（两阶段提交 + 必达恢复）
        self.sys_proxy_mgr = SystemProxyManager()
        # 崩溃兜底：异常退出前先把系统代理恢复，避免"人没了网也断了"
        from core.keepalive import install_crash_guard
        install_crash_guard(self.sys_proxy_mgr,
                            log_path=os.path.join(os.path.expanduser("~"), ".relay", "crash.log"))
        self.watchdog = None
        self._really_quit = False
        # 关窗 = 退到后台继续加速；顶栏「退出」与 Ctrl+Q（可在快捷键表里改）才是真退出。
        # Ctrl+Q 不再在这里单独绑定：绑定统一走 _bind_shortcuts，否则改键之后
        # 旧的硬绑定还在，一次按键会同时触发「旧键退出」与「新键做别的事」。
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        self._hotkey = None
        self._hotkey_error = ""     # 注册失败的真实原因，界面只照抄，不自己猜
        self._busy = False
        self._check_cancel = threading.Event()  # 验证取消标志：点"取消验证"后 set
        self._check_scope_label = ""            # 本轮验证范围（待测 / 全部重测）
        self._sort_key = None      # 当前排序列: ip/port/latency/speed
        self._sort_desc = False    # 降序？
        # 规则引擎（智能分流）
        from core.local_proxy import RuleEngine
        self.rule_engine = RuleEngine(
            mode=self.settings.get("mode", "smart"),
            direct_domains=self.settings.get("direct_domains"),
            proxy_domains=self.settings.get("proxy_domains"),
        )
        self._build_ui()
        self._bind_shortcuts()
        self._restore_session()
        self._refresh_table()
        self._update_status_bar()
        # 启动时显示已加载代理数，并说清下一次点验证会测多少（范围可见，不靠猜）
        if self.proxies:
            n = store.tally(self.proxies)
            todo = DETECTION.counts(self.proxies)
            extra = "" if DETECTION.scope_of(self.settings) == DETECTION.SCOPE_ALL \
                else f" · 待测 {todo['pending']}"
            self.prog_lbl.configure(
                text=f"已加载 {n['total']} 个节点 · {n['usable']} 个可用{extra}")
        # 启动即拉起本地代理，省去手动点「启动本地代理」——但只在真有出口时
        self._auto_start_proxy()

    def _auto_start_proxy(self):
        """启动时按需拉起本地代理：有可用出口才起，否则保持待启动。

        本地代理的价值只在于「把请求转给一个能用的出口」。池里 0 个可用节点时
        先起监听，端口在听、状态写「运行中」，可每个请求都只能回 502——这既
        没有价值，又占着端口，还让人误以为已经在加速。所以这里先看出口：
        有就起（启动即可用的期望成立），没有就不起，并如实写「待启动」。
        节点验证出可用节点后由 _check_done 自动补起，用户不需要记得回来点。
        """
        if self._start_server_if_ready():
            return
        self.status.set_dot(theme.COLOR_TEXT_FAINT)
        self.status.set("local", "本地代理 待启动 · 无可用出口")

    def _start_server_if_ready(self) -> bool:
        """有可用出口才起监听；已在跑直接算成功。返回是否在跑。"""
        if self.server and getattr(self.server, "_running", False):
            return True
        alive = sum(1 for p in self.proxies if store.usable(p))
        if alive == 0:
            return False
        try:
            self._start_server()
        except Exception as exc:  # 端口占用等在 _start_server 里已提示过
            self.prog_lbl.configure(text=f"本地代理没能启动：{exc}")
            return False
        return bool(self.server and getattr(self.server, "_running", False))

    # ---------------- UI ----------------
    def _build_ui(self):
        # ---- 顶栏：品牌 + terminal 导航 + 模式/紧急恢复 ----
        top = tk.Frame(self.root, bg=theme.COLOR_BAR, height=48)
        top.pack(fill="x", side="top")
        top.pack_propagate(False)
        # 分隔线先占位：它压在 48 像素顶栏的最底部，剩下的 47 才是控件的地盘。
        # 以前按钮按 10 + 30 + 10 的写死留白塞进 48 里，正好比可用高度多 1 像素，
        # 底边描边被切掉，看起来像边框画歪了。现在控件装在这条 bar 里，垂直居中。
        TermLine(top).pack(fill="x", side="bottom")
        topbar = tk.Frame(top, bg=theme.COLOR_BAR)
        topbar.pack(fill="both", expand=True)

        # 品牌锚点：wordmark + 出品方（可点开官网），全应用只出现这一处署名
        brand_row = tk.Frame(topbar, bg=theme.COLOR_BAR)
        brand_row.pack(side="left", padx=(18, 0))
        self.brand = BrandMark(brand_row)
        self.brand.pack(side="left")
        # 顶栏只留「产品 + 它干什么」：出品方已经在窗口标题与关于卡里，这里再写一遍
        # 就是同一行字连着出现两次（截图上那处重复），既重复又挤占导航位置。
        tk.Label(brand_row, text=BRAND_TAGLINE, bg=theme.COLOR_BAR, fg=theme.COLOR_TEXT_FAINT,
                 font=(FONT_FAMILY, FONT_SIZE - 1)).pack(side="left", padx=(11, 6))
        # 版本号写在顶栏：判断「我现在跑的是不是刚装的那版」只用眼睛，不用去翻关于。
        tk.Label(brand_row, text=f"v{APP_VERSION}", bg=theme.COLOR_BAR,
                 fg=theme.COLOR_TEXT_FAINT, font=(FONT_FAMILY, FONT_SIZE - 2)
                 ).pack(side="left")

        # 导航：中文标签，与视图名共用同一行标题语义
        nav = tk.Frame(topbar, bg=theme.COLOR_BAR)
        nav.pack(side="left", padx=(26, 0))
        self.nav_home = NavItem(nav, "首页", selected=True, command=lambda: self._switch_view("home"))
        self.nav_list = NavItem(nav, "节点", command=lambda: self._switch_view("list"))
        self.nav_conf = NavItem(nav, "配置", command=lambda: self._switch_view("conf"))
        for it in (self.nav_home, self.nav_list, self.nav_conf):
            it.pack(side="left", padx=6)

        # 帮助 / 退出：帮助收成一个「?」，页面少一个长词，动作本身是通用认知。
        # 「?」= 全部口径解释（可用怎么算、锁定是什么、打不开怎么查），
        # 顶栏与各页不再摆解释性句子。
        RoundedButton(topbar, "?", command=self._open_help, kind="ghost").pack(
            side="right", padx=(6, 0))
        RoundedButton(topbar, "退出", command=self.quit_app, kind="ghost").pack(
            side="right", padx=(2, 0))

        # 紧急恢复（始终可见，小而醒目）
        self.btn_recover = RoundedButton(topbar, "恢复",
                                         command=self._on_emergency_restore,
                                         kind="recover")
        self.btn_recover.pack(side="right", padx=(6, 14))

        # 分流模式：先排控件再排标签，右对齐后读起来是「分流 [智能]」
        self.mode_var = tk.StringVar(
            value=MODE_LABELS.get(self.settings.get("mode", "smart"), "智能"))
        cb_mode = Select(topbar, textvariable=self.mode_var, width=5,
                         values=list(MODE_LABELS.values()), bg=theme.COLOR_BAR)
        cb_mode.pack(side="right", padx=(0, 12), ipady=2)
        cb_mode.bind("<<ComboboxSelected>>", lambda e: self._on_mode_change())
        # 标签只写「分流」：设置里还有「隐私」「选路方式」，三个都叫「模式」谁也分不清
        tk.Label(topbar, text="分流", bg=theme.COLOR_BAR, fg=theme.COLOR_TEXT_FAINT,
                 font=(FONT_FAMILY, FONT_SIZE)).pack(side="right", padx=(0, 6))

        # 顶栏高度按控件实际需要算：上下各 9 像素留白 + 底部 1 像素分隔线。
        # 写死 48 时，只要字号或缩放变大一点，控件就顶到分隔线上、底边描边被裁。
        top.update_idletasks()
        need = max((w.winfo_reqheight() for w in topbar.winfo_children()), default=30)
        top.configure(height=need + 19)

        # ---- 内容区：三视图容器 ----
        content = tk.Frame(self.root, bg=theme.COLOR_BG)
        content.pack(fill="both", expand=True)
        self.content = content

        self._view_home = self._build_view_home(content)
        self._view_list = self._build_view_list(content)
        self._view_conf = self._build_view_conf(content)

        self._switch_view("home")

        # 状态栏
        self.status = StatusBar(self.root)
        self.status.pack(side="bottom", fill="x")
        TermLine(self.root).pack(side="bottom", fill="x")
        self.status.set("local", f"本地代理 {self.settings['local_host']}:{self.settings['local_port']} 未运行")
        self.status.set("upstream", "当前出口 无")
        self.status.set("stats", "请求 0 · 成功 0")
        self.status.set("count", "经代理 0")

        self._sync_action_states()
        self._tick()
        # 全局唤回热键：只在真的注册成功时存在，界面文案据此决定要不要提它
        self.root.after(300, self._start_hotkey)
        # 托盘在开机后即建，不等用户点关闭才临时造。原因有两条：
        # 一是首次建图标要占线程，放在关窗那一瞬间做，1.2 秒的自证窗口在冷机
        # 上经常不够，结果只剩「最小化到任务栏」一条路；二是这类常驻工具的用户
        # 预期就是「装好就一直在通知区」，图标该在窗口露面时一并出现。
        self.root.after(600, self._ensure_tray)
        # 启动偏好（进通知区 / 任务栏不留按钮）在托盘就绪之后再应用，
        # 否则会出现"藏了却没有可见入口"的状态
        self.root.after(760, self._apply_launch_prefs)
        # 主题变更事件：设置对话框切主题时让主窗口即时重绘
        self.root.bind("<<RelayThemeChanged>>", lambda e: self._reapply_theme())

    # ---------- 主题即时应用 ----------
    def _rebuild_views(self) -> bool:
        """按当前主题重建三个页面：控件的颜色全部来自 theme token，
        比事后遍历猜「这个 frame 是卡片还是背景」可靠得多。"""
        try:
            current = getattr(self, "_current_view", "home")
            for attr in ("_view_home", "_view_list", "_view_conf"):
                w = getattr(self, attr, None)
                if w is not None:
                    w.destroy()
                    setattr(self, attr, None)
            self.root.configure(bg=theme.COLOR_BG)
            self.content.configure(bg=theme.COLOR_BG)
            self._view_home = self._build_view_home(self.content)
            self._view_list = self._build_view_list(self.content)
            self._view_conf = self._build_view_conf(self.content)
            self._switch_view(current if current in ("home", "list", "conf") else "home")
            return True
        except Exception as exc:      # 重建失败就退回逐控件刷色，不至于变全黑
            print(f"[theme] rebuild failed: {exc}")
            return False

    def _reapply_theme(self):
        """切换主题后：交给 theme_service 统一迁色（整棵控件树，含弹窗）。

        v1 起不再靠"重建页面"换肤：重建会丢滚动位置与选中行，也修不好弹窗。
        颜色迁移由 ui.theme_service 完成，自绘组件各自实现 apply_theme()。
        """
        try:
            theme_service.apply(theme.name, self.root)
            # 弹出菜单不在常规控件树里走色：显式重刷一次，否则换到浅色后仍是旧配色
            self._style_menu(getattr(self, "menu", None) or tk.Menu(self.root))
            # 进度条颜色是按状态单独配置的 style，换肤后按当前状态重算
            self._progress(getattr(self, "_progress_state", "idle"))
            return
        except Exception as exc:
            print(f"[theme] service failed, fallback to rebuild: {exc}")
        apply_style(self.root)
        self.root.configure(bg=theme.COLOR_BG)
        if self._rebuild_views():
            return

        # 收集所有已存在的 Treeview + Combobox + Toplevel（设置/公开源对话框）
        # 因为 ttk style 重配后已实例化的 Treeview.Heading 不会自动刷新，需要手动 configure
        all_toplevels = [self.root]
        try:
            all_toplevels += list(self.root.winfo_children())
        except Exception:
            pass

        def _walk(w):
            try:
                cls = w.winfo_class()
            except Exception:
                return
            if cls in ("Frame", "TFrame", "Labelframe", "TLabelframe", "Card", "Toplevel"):
                try:
                    # Toplevel/Frame → BG；Card → CARD
                    if cls == "Card":
                        w.configure(bg=theme.COLOR_CARD)
                    else:
                        w.configure(bg=theme.COLOR_BG)
                except Exception:
                    pass
            elif cls == "Treeview":
                try:
                    w.configure(
                        style="Treeview",
                        background=theme.COLOR_CARD,
                        foreground=theme.COLOR_TEXT,
                        fieldbackground=theme.COLOR_CARD,
                    )
                    apply_tree_tags(w)
                except Exception:
                    pass
            elif cls == "TCombobox":
                try:
                    w.configure(style="TCombobox")
                except Exception:
                    pass
            elif cls == "TScrollbar":
                try:
                    w.configure(style=("Vertical.TScrollbar"
                                      if "vertical" in str(w.cget("orient")).lower()
                                      else "Horizontal.TScrollbar"))
                except Exception:
                    pass
            elif cls == "Label":
                try:
                    # 依当前 bg 是否像 CARD 决定改成 CARD 还是 BG
                    cur_bg = ""
                    try:
                        cur_bg = w.cget("bg")
                    except Exception:
                        cur_bg = ""
                    is_card_like = False
                    if isinstance(cur_bg, str):
                        lo = cur_bg.lower()
                        # 卡片底色按当前与另一主题的 token 判定，不写死某一版的色值
                        cards = {str(t.get("COLOR_CARD", "")).lower()
                                 for t in config._THEMES.values()}
                        cards.discard("")
                        is_card_like = lo in cards or ("card" in lo) or ("COLOR_CARD" in lo)
                    w.configure(bg=(theme.COLOR_CARD if is_card_like else theme.COLOR_BG))
                except Exception:
                    pass
            elif cls == "Entry":
                try:
                    w.configure(bg=theme.COLOR_ENTRY_BG, fg=theme.COLOR_TEXT,
                                highlightbackground=theme.COLOR_BORDER_STRONG,
                                insertbackground=theme.COLOR_TEXT,
                                selectbackground=theme.COLOR_PRIMARY_SOFT,
                                selectforeground=theme.COLOR_PRIMARY)
                except Exception:
                    pass
            elif cls == "Text":
                try:
                    w.configure(bg=theme.COLOR_CARD, fg=theme.COLOR_TEXT,
                                insertbackground=theme.COLOR_CARD,
                                selectbackground=theme.COLOR_PRIMARY_SOFT)
                except Exception:
                    pass
            elif cls in ("Checkbutton", "Radiobutton"):
                try:
                    w.configure(bg=theme.COLOR_BG, fg=theme.COLOR_TEXT,
                                activebackground=theme.COLOR_BG,
                                selectcolor=theme.COLOR_CARD)
                except Exception:
                    pass
            elif cls == "Button":
                # 系统按钮 bg → 忽略（RoundedButton 自己会 rebuild）
                pass
            for child in w.winfo_children():
                _walk(child)

        def _walk_all():
            _walk(self.root)
            # Toplevel 对话框们（设置/公开源/帮助）如果已打开也要刷新
            try:
                for tl in self.root.winfo_toplevel().winfo_children():
                    if isinstance(tl, tk.Toplevel):
                        try:
                            tl.configure(bg=theme.COLOR_BG)
                        except Exception:
                            pass
                        _walk(tl)
            except Exception:
                pass

        _walk_all()
        # 刷新导航颜色（NavItem 存的是旧颜色）
        self.nav_home.set_selected(self.nav_home._selected)
        self.nav_list.set_selected(self.nav_list._selected)
        self.nav_conf.set_selected(self.nav_conf._selected)
        # 刷新系统代理按钮颜色
        self._update_sys_proxy_btn()
        # 刷新 4 个核心按钮颜色
        self.btn_fetch.rebuild("抓取节点", kind="soft")
        self.btn_check.rebuild(
                f"{DETECTION.button_label(DETECTION.scope_of(self.settings))}",
                kind="soft")
        self.btn_oneshot.rebuild("快速开始 ▾", kind="primary")
        self._sync_action_states()

    # ---------- 视图切换 ----------
    def _switch_view(self, name):
        self._current_view = name
        for key, w in (("home", self._view_home), ("list", self._view_list),
                       ("conf", self._view_conf)):
            w.pack_forget()
        getattr(self, f"_view_{name}").pack(fill="both", expand=True)
        self.nav_home.set_selected(name == "home")
        self.nav_list.set_selected(name == "list")
        self.nav_conf.set_selected(name == "conf")
        if name == "list":
            self._refresh_table()
        self._schedule_session_save()

    # ============ HOME 视图：总览 + 主流程 ============
    def _build_view_home(self, parent):
        # 首页内容较多：套统一滚动容器（装得下就不出滚动条），窗口再矮也裁不掉底部
        outer = tk.Frame(parent, bg=theme.COLOR_BG)
        v = self._scroll_host(outer)
        pad = tk.Frame(v, bg=theme.COLOR_BG)
        pad.pack(fill="both", expand=True, padx=16, pady=12)

        # 主流程操作卡
        toolbar = Card(pad)
        toolbar.pack(fill="x")
        tb = tk.Frame(toolbar, bg=theme.COLOR_CARD, padx=14, pady=12)
        tb.pack(fill="x")

        row1 = tk.Frame(tb, bg=theme.COLOR_CARD)
        row1.pack(fill="x")
        # 主次分明：快速开始是唯一的强调按钮，抓取/验证是它的两个步骤，其余为次要操作
        self.btn_fetch = RoundedButton(row1, "抓取节点", command=self._on_fetch,
                                       kind="soft")
        self.btn_fetch.pack(side="left", padx=(0, 6))
        # 验证放一个小组：主按钮按设置走（待测 / 全部），旁边常驻「全部重测」，
        # 想立刻一条不留地重测不用先进配置。范围设为「全部重测」时这个副按钮
        # 自动收起，两个按钮做同一件事只会让人犹豫点哪个。
        self._check_group = tk.Frame(row1, bg=theme.COLOR_CARD)
        self._check_group.pack(side="left")
        self.btn_check = RoundedButton(self._check_group, "验证待测",
                                       command=self._on_check_btn_click, kind="soft")
        self.btn_check.pack(side="left", padx=(0, 6))
        self.btn_recheck = RoundedButton(self._check_group, "全部重测",
                                         command=self._on_recheck_all, kind="ghost")
        self.btn_recheck.pack(side="left", padx=(0, 6))
        # 两个补口：筛选后只想重测眼前这一批；首验失败后节点可能早就好了却没入口捞回。
        # 做得成才显示为可点，做不成（没筛选 / 没有失败节点）就置灰并说明原因。
        self.btn_refilter = RoundedButton(self._check_group, "重测当前列表",
                                          command=self._on_recheck_filtered, kind="ghost")
        self.btn_refilter.pack(side="left", padx=(0, 6))
        self.btn_refail = RoundedButton(self._check_group, "重验失败",
                                        command=self._on_recheck_failed, kind="ghost")
        self.btn_refail.pack(side="left", padx=(0, 6))
        self._sync_check_buttons()
        self._vsep(row1)
        self.btn_oneshot = RoundedButton(row1, "快速开始 ▾",
                                         command=self._show_oneshot_menu)
        self.btn_oneshot.pack(side="left", padx=6)
        self._vsep(row1)
        self.btn_toggle = RoundedButton(row1, "启动本地代理", command=self._on_toggle_server)
        self.btn_toggle.pack(side="left", padx=6)
        # 诊断 / 控制台是「工具」，不是主流程：放到第二行。第一行只留
        # 抓取 → 验证 → 快速开始 → 启动本地代理 这条主线，窗口窄到 1024 也不挤掉按钮。
        row2 = tk.Frame(tb, bg=theme.COLOR_CARD)
        row2.pack(fill="x", pady=(10, 0))
        RoundedButton(row2, "导入", command=self._on_import, kind="ghost", padx=10).pack(side="left", padx=(0, 6))
        self.btn_export = RoundedButton(row2, "导出", command=self._on_export,
                                        kind="ghost", padx=10)
        self.btn_export.pack(side="left", padx=6)
        RoundedButton(row2, "订阅导入", command=self._on_import_subscription,
                      kind="ghost", padx=10).pack(side="left", padx=6)
        self._vsep(row2)
        self.btn_clear = RoundedButton(row2, "清理失效",
                                       command=self._on_clear_dead, kind="ghost", padx=10)
        self.btn_clear.pack(side="left", padx=6)
        self.btn_delete = RoundedButton(row2, "删除选中",
                                        command=self._on_delete, kind="danger", padx=10)
        self.btn_delete.pack(side="left", padx=6)
        self._vsep(row2)
        RoundedButton(row2, "诊断", command=self._open_diagnostic, kind="ghost", padx=10).pack(side="left", padx=6)
        self.btn_console = RoundedButton(row2, "控制台", command=self._open_console, kind="ghost", padx=10)
        self.btn_console.pack(side="left", padx=6)
        self.btn_sys_proxy = RoundedButton(row2, "系统代理：关", command=self._on_toggle_system_proxy, kind="soft")
        self.btn_sys_proxy.pack(side="right", padx=(6, 0))

        # 进程可视化行
        prog = Card(pad)
        prog.pack(fill="x", pady=(10, 0))
        prog_inner = tk.Frame(prog, bg=theme.COLOR_CARD, padx=14, pady=10)
        prog_inner.pack(fill="x")

        self.prog_bar = ttk.Progressbar(prog_inner, length=240, mode="determinate",
                                        maximum=100, value=0)
        self.prog_bar.pack(side="left")
        self.prog_lbl = tk.Label(prog_inner, text="就绪", bg=theme.COLOR_CARD,
                                 fg=theme.COLOR_TEXT_MUTED, font=(FONT_FAMILY, FONT_SIZE))
        self.prog_lbl.pack(side="left", padx=(12, 0))
        self.stat_lbl = tk.Label(prog_inner, text="", bg=theme.COLOR_CARD,
                                 fg=theme.COLOR_TEXT_FAINT, font=(FONT_FAMILY, FONT_SIZE))
        self.stat_lbl.pack(side="right")

        # 总览信息：三行对齐的「状态点 · 名称 · 数值」，读起来是一张表而不是三句话
        over = Card(pad)
        over.pack(fill="x", pady=(10, 0))
        oi = tk.Frame(over, bg=theme.COLOR_CARD, padx=18, pady=16)
        oi.pack(fill="both", expand=True)
        SectionTitle(oi, "运行状态", "出口与引擎").pack(anchor="w", pady=(0, 12))

        grid = tk.Frame(oi, bg=theme.COLOR_CARD)
        grid.pack(anchor="w")
        grid.columnconfigure(1, minsize=92)          # 名称列固定宽度，三行数值左缘对齐
        self._over_rows = {}
        for row, key in enumerate(("本地代理", "当前出口", "流量统计")):
            dot = tk.Label(grid, text="○", bg=theme.COLOR_CARD, fg=theme.COLOR_TEXT_FAINT,
                           font=(FONT_FAMILY, FONT_SIZE + 1))
            dot.grid(row=row, column=0, sticky="w", pady=4)
            tk.Label(grid, text=key, bg=theme.COLOR_CARD, fg=theme.COLOR_TEXT_FAINT,
                     font=(FONT_FAMILY, FONT_SIZE + 1),
                     anchor="w").grid(row=row, column=1, sticky="w", padx=(4, 8))
            value = tk.Label(grid, text="", bg=theme.COLOR_CARD, fg=theme.COLOR_TEXT_MUTED,
                             font=(FONT_FAMILY, FONT_SIZE + 1), anchor="w", justify="left")
            value.grid(row=row, column=2, sticky="w", pady=4)
            self._over_rows[key] = (dot, value)
        self.home_local_lbl = self._over_rows["本地代理"][1]
        self.home_upstream_lbl = self._over_rows["当前出口"][1]
        self.home_stats_lbl = self._over_rows["流量统计"][1]

        self.home_tip = tk.Label(oi, text="本地代理只管 127.0.0.1 这个端口；系统代理才让所有程序都走它",
                                 bg=theme.COLOR_CARD, fg=theme.COLOR_TEXT_FAINT,
                                 font=(FONT_FAMILY, FONT_SIZE - 1))
        self.home_tip.pack(anchor="w", pady=(14, 0))

        # 节点池：真实计数 + 比例条（可用 / 不可用 / 未检测），让首页有信息密度而不是一片空
        pool = Card(pad)
        pool.pack(fill="x", pady=(10, 0))
        pi = tk.Frame(pool, bg=theme.COLOR_CARD, padx=18, pady=14)
        pi.pack(fill="x")
        SectionTitle(pi, "节点池", "来源与可用比例").pack(anchor="w", pady=(0, 10))
        self.pool_counts_lbl = tk.Label(pi, text="", bg=theme.COLOR_CARD, fg=theme.COLOR_TEXT_MUTED,
                                        font=(FONT_FAMILY, FONT_SIZE + 1))
        self.pool_counts_lbl.pack(anchor="w")
        bar = tk.Frame(pi, bg=theme.COLOR_HOVER, height=px(6))
        bar.pack(fill="x", pady=(8, 0))
        bar.pack_propagate(False)
        self.pool_bar_ok = tk.Frame(bar, bg=theme.COLOR_GOOD)
        self.pool_bar_bad = tk.Frame(bar, bg=theme.COLOR_BAD)
        self.pool_bar_un = tk.Frame(bar, bg=theme.COLOR_BORDER_STRONG)
        for piece in (self.pool_bar_ok, self.pool_bar_bad, self.pool_bar_un):
            piece.pack(side="left", fill="y")
        bar.bind("<Configure>", lambda e: self._paint_pool_bar())
        self.pool_note_lbl = tk.Label(pi, text="", bg=theme.COLOR_CARD, fg=theme.COLOR_TEXT_FAINT,
                                      font=(FONT_FAMILY, FONT_SIZE - 1))
        self.pool_note_lbl.pack(anchor="w", pady=(8, 0))
        return outer

    def _update_pool_card(self):
        """按真实统计刷新节点池卡片（没有数据就说没有，不编造）。"""
        if not hasattr(self, "pool_counts_lbl"):
            return
        total = len(self.proxies)
        c = store.tally(self.proxies)
        ok, mid, bad = c["usable"], c["http_only"], c["dead"]
        unsafe, unknown = c.get("unsafe", 0), c["unknown"]
        extra = f" · {STATUS_LABELS['unsafe']} {unsafe}" if unsafe else ""
        self.pool_counts_lbl.configure(
            text=(f"共 {total:,} 条 · 可用 {ok} · 仅 HTTP {mid}{extra}"
                  f" · 不可用 {bad} · 未检测 {unknown}"))

        # 比例条按容器真实像素算。以前写死 600px：窗口比它窄就溢出、比它宽就
        # 右边空一截，看起来像「条没画满」，这是真实的错位，不是审美问题。
        self._pool_counts = (ok + mid, bad + unsafe, unknown)
        self._paint_pool_bar()
        if total == 0:
            note = "节点池为空：用「订阅导入」导入自己的订阅，或在控制台「节点」页抓取公开源"
        elif ok:
            own = sum(1 for p in self.proxies
                      if str(p.get("tier") or "").lower() == "own")
            note = f"其中自备订阅 {own} 个，选路优先用你导入的节点"
        elif unknown:
            note = f"还有 {unknown:,} 个没测过：点「验证待测」先过一遍，公开节点失效很快"
        else:
            note = ("这轮节点全部连不上：换几个公开源再抓，或导入自己的订阅，"
                    "公开源里的免费节点存活时间通常只有几小时")
        self.pool_note_lbl.configure(text=note)

    def _paint_pool_bar(self):
        """按当前宽度重画比例条：可用 / 不可用+证书异常 / 未检测。"""
        counts = getattr(self, "_pool_counts", None)
        if not counts or not hasattr(self, "pool_bar_ok"):
            return
        total = sum(counts) or 1
        try:
            avail = self.pool_bar_ok.master.winfo_width()
        except Exception:
            avail = 0
        if avail <= 1:                     # 还没布局完：等 <Configure> 再来一次
            return
        used = 0
        for i, (piece, count) in enumerate(zip(
                (self.pool_bar_ok, self.pool_bar_bad, self.pool_bar_un), counts)):
            if i == len(counts) - 1:       # 最后一段吃掉取整误差，右端永远齐平
                w = max(0, avail - used)
            else:
                w = int(avail * count / total)
                used += w
            piece.configure(width=w)

    # ============ LIST 视图：节点列表 ============
    def _build_view_list(self, parent):
        v = tk.Frame(parent, bg=theme.COLOR_BG)
        pad = tk.Frame(v, bg=theme.COLOR_BG)
        pad.pack(fill="both", expand=True, padx=16, pady=12)

        # 过滤栏：两行。第一行是「看哪一类」（搜索/协议/可用/国家/来源），
        # 第二行是「门槛」（延迟上限/速度下限）。挤在一行时右侧控件会被裁掉，
        # 用户只会觉得「表头点不动、筛不了」。
        filt = tk.Frame(pad, bg=theme.COLOR_BG)
        filt.pack(fill="x", pady=(0, 8))
        row1 = tk.Frame(filt, bg=theme.COLOR_BG)
        row1.pack(fill="x")
        row2 = tk.Frame(filt, bg=theme.COLOR_BG)
        row2.pack(fill="x", pady=(6, 0))

        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", lambda *_: self._request_refresh())
        tk.Label(row1, text="搜索", bg=theme.COLOR_BG, fg=theme.COLOR_TEXT_FAINT,
                 font=(FONT_FAMILY, FONT_SIZE)).pack(side="left")
        se = RelayEntry(row1, textvariable=self.search_var, width=18)
        se.pack(side="left", padx=(8, 16))
        # Ctrl+F 要能把光标放进这个框，所以留住引用；名字写死一个，别让快捷键去猜控件树
        self.search_entry = se
        se.bind("<Return>", lambda e: self._refresh_table())

        tk.Label(row1, text="协议", bg=theme.COLOR_BG, fg=theme.COLOR_TEXT_FAINT,
                 font=(FONT_FAMILY, FONT_SIZE)).pack(side="left")
        self.proto_var = tk.StringVar(value="全部")
        proto_choices = ["全部"] + [PROTOCOL_LABELS.get(k, k) for k in UI_PROTOCOL_ORDER]
        cb_proto = Select(row1, textvariable=self.proto_var, width=9,
                          values=proto_choices)
        cb_proto.pack(side="left", padx=(6, 16))
        cb_proto.bind("<<ComboboxSelected>>", lambda e: self._request_refresh())

        # "能力"维度已并入状态与协议：加密协议天然支持 HTTPS，再单列一个筛选项
        # 只会和协议筛选重复，故不再单独提供。

        tk.Label(row1, text="可用", bg=theme.COLOR_BG, fg=theme.COLOR_TEXT_FAINT,
                 font=(FONT_FAMILY, FONT_SIZE)).pack(side="left")
        self.status_var = tk.StringVar(value="全部")
        cb_status = Select(row1, textvariable=self.status_var, width=4,
                           values=["全部", "可用", STATUS_LABELS["unsafe"],
                                   "不可用", STATUS_LABELS["untested"]])
        cb_status.pack(side="left", padx=(6, 16))
        cb_status.bind("<<ComboboxSelected>>", lambda e: self._request_refresh())

        # 国家 / 来源：两个维度都能筛。选项从池子实时枚举，不写死清单
        # （免费节点的来源随时在变，写死的下拉两天就过时）。
        tk.Label(row1, text="国家", bg=theme.COLOR_BG, fg=theme.COLOR_TEXT_FAINT,
                 font=(FONT_FAMILY, FONT_SIZE)).pack(side="left")
        self.country_var = tk.StringVar(value="全部")
        self.cb_country = Select(row1, textvariable=self.country_var, width=5,
                                 values=["全部"])
        self.cb_country.pack(side="left", padx=(6, 16))
        self.cb_country.bind("<<ComboboxSelected>>", lambda e: self._request_refresh())

        tk.Label(row1, text="来源", bg=theme.COLOR_BG, fg=theme.COLOR_TEXT_FAINT,
                 font=(FONT_FAMILY, FONT_SIZE)).pack(side="left")
        self.source_var = tk.StringVar(value="全部")
        self.cb_source = Select(row1, textvariable=self.source_var, width=8,
                                values=["全部"])
        self.cb_source.pack(side="left", padx=(6, 6))
        self.cb_source.bind("<<ComboboxSelected>>", lambda e: self._request_refresh())

        tk.Label(row2, text="延迟上限", bg=theme.COLOR_BG, fg=theme.COLOR_TEXT_FAINT,
                 font=(FONT_FAMILY, FONT_SIZE)).pack(side="left")
        self.max_lat_var = tk.StringVar()
        self.max_lat_var.trace_add("write", lambda *_: self._request_refresh())
        e_lat = RelayEntry(row2, textvariable=self.max_lat_var, width=6)
        e_lat.pack(side="left", padx=(6, 4))
        tk.Label(row2, text="ms", bg=theme.COLOR_BG, fg=theme.COLOR_TEXT_FAINT,
                 font=(FONT_FAMILY, FONT_SIZE)).pack(side="left", padx=(0, 14))

        tk.Label(row2, text="速度下限", bg=theme.COLOR_BG, fg=theme.COLOR_TEXT_FAINT,
                 font=(FONT_FAMILY, FONT_SIZE)).pack(side="left")
        self.min_spd_var = tk.StringVar()
        self.min_spd_var.trace_add("write", lambda *_: self._request_refresh())
        e_spd = RelayEntry(row2, textvariable=self.min_spd_var, width=6)
        e_spd.pack(side="left", padx=(6, 4))
        tk.Label(row2, text="KB/s", bg=theme.COLOR_BG, fg=theme.COLOR_TEXT_FAINT,
                 font=(FONT_FAMILY, FONT_SIZE)).pack(side="left", padx=(0, 14))

        # 国家自检：订阅只有 IP 时不编造，也不留空，按 IP 归属地查一次，
        # 查不到就仍是「未知」。写在这里是因为它属于「筛选/整理」这一段工作。
        self.btn_country = RoundedButton(row2, "补全国家", kind="ghost",
                                        command=self._fill_countries)
        self.btn_country.pack(side="left", padx=(4, 0))

        # 表格卡片
        table_card = Card(pad)
        table_card.pack(fill="both", expand=True)

        # 表格上方一条摘要带：计数放这里，筛选栏就不会被右侧文字挤压
        tbar = tk.Frame(table_card, bg=theme.COLOR_CARD)
        tbar.pack(fill="x", padx=14, pady=(10, 6))
        self.count_lbl = tk.Label(tbar, text="", bg=theme.COLOR_CARD,
                                  fg=theme.COLOR_TEXT_MUTED,
                                  font=(FONT_FAMILY, FONT_SIZE))
        self.count_lbl.pack(side="left")
        tk.Label(tbar, text=STATUS_HINT, bg=theme.COLOR_CARD,
                 fg=theme.COLOR_TEXT_FAINT,
                 font=(FONT_FAMILY, FONT_SIZE - 1)).pack(side="right", padx=(12, 0))
        self.page_lbl = tk.Label(tbar, text="1 / 1 页", bg=theme.COLOR_CARD,
                                 fg=theme.COLOR_TEXT_FAINT,
                                 font=(FONT_FAMILY, FONT_SIZE - 1))
        self.page_lbl.pack(side="right", padx=(8, 0))
        self.btn_next = RoundedButton(tbar, "›", kind="ghost",
                                      command=lambda: self._turn_page(1))
        self.btn_next.pack(side="right", padx=(4, 0))
        self.btn_prev = RoundedButton(tbar, "‹", kind="ghost",
                                      command=lambda: self._turn_page(-1))
        self.btn_prev.pack(side="right", padx=(4, 0))

        # 口径说明：延迟与速度是两件事，且都不是 ping。写在表格脚下而不是
        # 塞进表头 tooltip，是因为这里一眼能看见，也不用悬停才知道数字怎么来的。
        tk.Label(table_card, bg=theme.COLOR_CARD, fg=theme.COLOR_TEXT_FAINT,
                 justify="left", anchor="w",
                 font=(FONT_FAMILY, FONT_SIZE - 1),
                 text=("延迟 = 经节点建立 HTTPS 隧道的耗时（含 DNS 与握手，不是 ping）；"
                       "速度 = 经节点下载 256 KB 实测速度（测不出写「未测得」，不是 0）")
                 ).pack(side="bottom", fill="x", padx=14, pady=(6, 10))

        tw = tk.Frame(table_card, bg=theme.COLOR_CARD)
        tw.pack(fill="both", expand=True, padx=1, pady=(0, 1))

        self.tree = ttk.Treeview(tw, columns=COLUMNS, show="headings")
        sortable = set(SORTABLE)
        for c in COLUMNS:
            head_anchor = COL_ANCHOR.get(c, "w")
            if c in sortable:
                self.tree.heading(c, text=COL_HEADERS[c], anchor=head_anchor,
                                  command=lambda col=c: self._on_sort(col))
            else:
                self.tree.heading(c, text=COL_HEADERS[c], anchor=head_anchor)
            anchor = COL_ANCHOR.get(c, "w")
            self.tree.column(c, width=COL_WIDTH[c], minwidth=COL_WIDTH[c] - 18,
                             anchor=anchor, stretch=(c in COL_STRETCH))
        apply_tree_tags(self.tree)

        vsb = ttk.Scrollbar(tw, orient="vertical", command=self.tree.yview)
        hsb = ttk.Scrollbar(tw, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        tw.rowconfigure(0, weight=1)
        tw.columnconfigure(0, weight=1)

        # 列宽：优先按窗口宽自适应；用户手动拖过的宽度只在放得下时沿用
        self._col_user = dict(session.load().get("columns") or {})
        self._fit_columns()
        self.tree.bind("<Configure>", lambda e: self._fit_columns(e.width), add="+")

        # 列边界指引线：Treeview 自己不画列分隔线，拖列宽时等于盲拖
        self._col_guide = tk.Frame(tw, bg=theme.COLOR_PRIMARY, width=1)

        self.tree.bind("<Motion>", self._on_col_guide, add="+")
        self.tree.bind("<Leave>", lambda e: self._hide_col_guide(), add="+")
        self.tree.bind("<ButtonRelease-1>", self._on_col_release, add="+")
        # 滚轮：竖向默认可用；Shift + 滚轮横滚；中键按住拖拽平移（像看图一样移表格）
        self.tree.bind("<Shift-MouseWheel>", self._on_wheel_x, add="+")
        self.tree.bind("<Button-2>", self._on_pan_start, add="+")
        self.tree.bind("<B2-Motion>", self._on_pan_move, add="+")

        # 双击只绑一次：_on_double_click 内部按「行 / 表头 / 列分隔线」分区处理。
        # 以前这里又绑了一次 lambda，把分区判断整个覆盖掉，双击表头也去锁节点。
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._sync_action_states(), add="+")
        self.tree.bind("<Double-1>", self._on_double_click)
        self.tree.bind("<Button-3>", self._on_right_click)
        self.tree.bind("<Motion>", self._on_motion)
        self.tree.bind("<Leave>", lambda e: self._clear_hover())

        # 右键菜单
        # 配色一律交给 _style_menu：这里写死一套、换肤时再改另一套，是"同一个菜单两个色"的来源。
        self.menu = tk.Menu(self.root, tearoff=0)
        # 「锁定此节点」= 让浏览器走这个 IP：真测隧道 + 立刻切内核，
        # 与旧菜单里那个只改指针的「设为当前出口」是同一条语义，所以合并成一个。
        self.menu.add_command(label="锁定", command=self._lock_selected)
        self.menu.add_command(label="恢复自动选路", command=self._unlock)
        self.menu.add_command(label="单独验证", command=self._on_check_selected)
        self.menu.add_command(label="复制地址", command=self._copy_selected)
        self._style_menu(self.menu)
        self.menu.add_separator()
        self.menu.add_command(label="删除", command=self._on_delete)
        return v

    def _fit_columns(self, width: int | None = None):
        """按可用宽度分配列宽：权重分剩余空间，保底用 COL_MIN。

        旧实现是固定像素 + 只有「来源」可拉伸，窗口一窄就横向滚动，
        右侧「延迟/速度」被挤出屏幕，用户看到的是"列错位"。
        """
        total = width or self.tree.winfo_width()
        if not total or total <= 1:
            total = 1080
        avail = max(320, int(total) - 8)

        user = getattr(self, "_col_user", {})
        widths = {}
        for c in COLUMNS:
            try:
                w = int(user.get(c) or COL_WIDTH.get(c, COL_MIN.get(c, 60)))
            except (TypeError, ValueError):
                w = COL_WIDTH.get(c, COL_MIN.get(c, 60))
            widths[c] = max(COL_MIN.get(c, 40), w)

        need = sum(widths.values())
        if need <= avail:
            # 有富余：按权重补给信息量最大的几列
            extra = avail - need
            weight = sum(COL_WEIGHT.get(c, 1.0) for c in COLUMNS) or 1.0
            for c in COLUMNS:
                widths[c] += int(extra * COL_WEIGHT.get(c, 1.0) / weight)
        else:
            # 放不下：先按最小宽度保命，再把剩余空间按权重分配
            base = {c: COL_MIN.get(c, 40) for c in COLUMNS}
            free = avail - sum(base.values())
            weight = sum(COL_WEIGHT.get(c, 1.0) for c in COLUMNS) or 1.0
            for c in COLUMNS:
                widths[c] = base[c] + max(0, int(free * COL_WEIGHT.get(c, 1.0) / weight))

        for c in COLUMNS:
            try:
                self.tree.column(c, width=widths[c], minwidth=COL_MIN.get(c, 40),
                                 stretch=False)
            except tk.TclError:
                pass

    # ============ CONF 视图：设置入口 ============
    def _scroll_host(self, parent):
        """给一页内容套上纵向滚动容器，返回内容区 Frame。

        两条纪律：
        - **装得下就不出滚动条**：常驻滚动条会让整页看起来「被裁过」，窗口拉大后
          还杵在那儿，是最廉价的不精致；
        - 滚轮只在这一页里生效：以前用 `bind_all`，鼠标停在表格上也去滚上一页的
          canvas，滚错位置像「卡住」。
        """
        canvas = tk.Canvas(parent, bg=theme.COLOR_BG, highlightthickness=0, bd=0)
        vsb = ttk.Scrollbar(parent, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=vsb.set)
        canvas.pack(side="left", fill="both", expand=True)
        inner = tk.Frame(canvas, bg=theme.COLOR_BG)
        holder = canvas.create_window((0, 0), window=inner, anchor="nw")
        visible = {"on": False}

        def _refresh(_e=None):
            canvas.configure(scrollregion=canvas.bbox("all"))
            need = inner.winfo_reqheight() > max(canvas.winfo_height(), 1)
            if need and not visible["on"]:
                vsb.pack(side="right", fill="y")
                visible["on"] = True
            elif not need and visible["on"]:
                vsb.pack_forget()
                canvas.yview_moveto(0)
                visible["on"] = False

        def _on_configure(e):
            canvas.itemconfigure(holder, width=e.width)
            canvas.after_idle(_refresh)

        def _wheel(e):
            w = self.root.winfo_containing(e.x_root, e.y_root)
            while w is not None:
                if w is canvas:
                    canvas.yview_scroll(-1 if getattr(e, "delta", 0) > 0 else 1, "units")
                    return
                w = getattr(w, "master", None)

        inner.bind("<Configure>", _refresh)
        canvas.bind("<Configure>", _on_configure)
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            canvas.bind(seq, _wheel)
        _refresh()
        return inner

    def _build_view_conf(self, parent):
        v = tk.Frame(parent, bg=theme.COLOR_BG)
        body = self._scroll_host(v)
        pad = tk.Frame(body, bg=theme.COLOR_BG)
        pad.pack(fill="both", expand=True, padx=16, pady=12)

        card = Card(pad)
        card.pack(fill="x")
        ci = tk.Frame(card, bg=theme.COLOR_CARD, padx=18, pady=16)
        ci.pack(fill="both", expand=True)

        SectionTitle(ci, "配置", "按用途分组，进去只改一件事").pack(anchor="w", pady=(0, 12))

        # 一级行 = 配置域（不出现"设置"这类集合名，也不放动作）；标题与二级对话框同名，
        # 描述写清「改什么 + 什么时候生效」，需要重启的项必须在描述里写明。
        # 「订阅导入」是动作而非配置域，只在首页工具栏保留唯一入口，避免同名入口两处。
        items = [
            ("本地代理", "监听地址 / 端口 / 访问 Token · 保存后立即重启监听",
             lambda: self._open_prefs(ListenDialog, restart_listener=True)),
            ("验证与选路", "抓取并发与上限 / 检测范围 / 快筛样本 / 延迟与速度门槛 / 失效自动切换 · 下次即生效",
             lambda: self._open_prefs(RoutingDialog)),
            ("订阅源", "订阅地址 / 上次刷新结果 · 刷新后立即合并并生效",
             self._open_subscriptions),
            ("分发", "把本机节点池当订阅给同一网络的设备 · 开关与钥匙即改即生效",
             self._open_share),
            ("界面外观", "暗色 / 浅色 · 切换即时生效并记住",
             lambda: self._open_prefs(AppearanceDialog)),
            ("公开源", "公开节点来源的增删、优先级与抓取状态",
             self._open_sources),
            ("分流规则", "哪些域名直连、哪些必须走代理",
             self._open_rules),
            ("启动与键盘", "开机自启 / 启动进通知区 / 任务栏隐藏 / 全局唤回键 / 窗口内快捷键 · 即改即生效",
             self._open_startup),
        ]
        for i, (title, desc, cmd) in enumerate(items):
            if i:
                tk.Frame(ci, height=px(1), bg=theme.COLOR_BORDER).pack(fill="x")
            row = tk.Frame(ci, bg=theme.COLOR_CARD, cursor="hand2")
            row.pack(fill="x", pady=1)
            left = tk.Frame(row, bg=theme.COLOR_CARD)
            left.pack(side="left", fill="x", expand=True, pady=9)
            t = tk.Label(left, text=title, bg=theme.COLOR_CARD, fg=theme.COLOR_TEXT,
                         font=(FONT_FAMILY, FONT_SIZE + 1), anchor="w")
            t.pack(anchor="w")
            d = tk.Label(left, text=desc, bg=theme.COLOR_CARD, fg=theme.COLOR_TEXT_FAINT,
                         font=(FONT_FAMILY, FONT_SIZE - 1), anchor="w")
            d.pack(anchor="w", pady=(2, 0))
            arrow = tk.Label(row, text="›", bg=theme.COLOR_CARD, fg=theme.COLOR_TEXT_FAINT,
                             font=(FONT_FAMILY, FONT_SIZE + 5))
            arrow.pack(side="right", padx=(10, 2))
            for w in (row, left, t, d, arrow):
                w.bind("<Button-1>", lambda e, c=cmd: c())
                w.bind("<Enter>", lambda e, r=row: self._conf_hover(r, True))
                w.bind("<Leave>", lambda e, r=row: self._conf_hover(r, False))

        about = Card(pad)
        about.pack(fill="x", pady=(12, 0))
        ai = tk.Frame(about, bg=theme.COLOR_CARD, padx=18, pady=14)
        ai.pack(fill="both", expand=True)
        SectionTitle(ai, "关于").pack(anchor="w", pady=(0, 8))
        tk.Label(ai, text=BRAND_TAGLINE, bg=theme.COLOR_CARD, fg=theme.COLOR_TEXT,
                 font=(FONT_FAMILY, FONT_SIZE + 1)).pack(anchor="w")
        tk.Label(ai, text=BRAND_SUBTAGLINE, bg=theme.COLOR_CARD, fg=theme.COLOR_TEXT_MUTED,
                 font=(FONT_FAMILY, FONT_SIZE)).pack(anchor="w", pady=(2, 0))
        tk.Label(ai, text=f"版本 {APP_VERSION}  ·  本地优先，节点与令牌只存在这台机器上",
                 bg=theme.COLOR_CARD, fg=theme.COLOR_TEXT_MUTED,
                 font=(FONT_FAMILY, FONT_SIZE)).pack(anchor="w")
        tk.Label(ai, text="HTTP / HTTPS / SOCKS4 / SOCKS5 与 SS / VMess / VLESS / Trojan 统一调度",
                 bg=theme.COLOR_CARD, fg=theme.COLOR_TEXT_FAINT,
                 font=(FONT_FAMILY, FONT_SIZE)).pack(anchor="w", pady=(4, 0))
        # 口径解释（「可用」到底是什么意思、某站打不开怎么查）统一放帮助里，
        # 关于卡只留身份信息：产品名、版本、协议范围、版权与源码。
        tk.Label(ai, text="「可用」的口径与自检清单见帮助",
                 bg=theme.COLOR_CARD, fg=theme.COLOR_TEXT_FAINT,
                 font=(FONT_FAMILY, FONT_SIZE - 1)).pack(anchor="w", pady=(2, 0))
        foot = tk.Frame(ai, bg=theme.COLOR_CARD)
        foot.pack(anchor="w", pady=(10, 0))
        tk.Label(foot, text="©", bg=theme.COLOR_CARD, fg=theme.COLOR_TEXT_FAINT,
                 font=(FONT_FAMILY, FONT_SIZE - 1)).pack(side="left", padx=(0, 6))
        LinkLabel(foot, f"2026 {BRAND_NAME}", BRAND_URL,
                  bg=theme.COLOR_CARD).pack(side="left")
        tk.Label(foot, text=f"· GPL-3.0 · 源码 {BRAND_REPO}", bg=theme.COLOR_CARD,
                 fg=theme.COLOR_TEXT_FAINT,
                 font=(FONT_FAMILY, FONT_SIZE - 1)).pack(side="left", padx=(8, 0))
        return v

    def _conf_hover(self, row, on):
        bg = theme.COLOR_HOVER if on else theme.COLOR_CARD
        row.configure(bg=bg)
        for w in row.winfo_children():
            if isinstance(w, tk.Frame):
                w.configure(bg=bg)
                for ww in w.winfo_children():
                    ww.configure(bg=bg)
            else:
                w.configure(bg=bg)

    def _vsep(self, parent):
        """组与组之间留一道宽一点的空隙。

        以前这里画的是 1 像素竖线，颜色与按钮描边相同，宽度又只有几像素，
        截图里看就像某个按钮的边框被切断了。分组靠留白即可，不必再画线。
        """
        bg = theme.COLOR_CARD
        try:
            bg = parent["bg"]
        except Exception:
            pass
        tk.Frame(parent, width=px(8), bg=bg).pack(side="left")

    # ---------------- 表格 ----------------
    def _on_sort(self, col):
        """表头点击排序。"""
        if self._sort_key == col:
            self._sort_desc = not self._sort_desc
        else:
            self._sort_key = col
            # 速度默认降序，其余升序；「可用」列不翻转（方向由语义决定）
            self._sort_desc = (col == "speed")
        if col == "https":
            self._sort_desc = False
        # 更新表头箭头
        arrow = " ↓" if self._sort_desc else " ↑"
        for c in SORTABLE:
            base = COL_HEADERS[c]
            self.tree.heading(
                c,
                text=(base + arrow) if c == col else base,
                anchor=COL_ANCHOR.get(c, "w"),
                command=lambda k=c: self._on_sort(k),
            )
        self._refresh_table()

    def _filter(self):
        kw = self.search_var.get().strip().lower()
        proto = self.proto_var.get()
        st = self.status_var.get()
        # 数值范围
        max_lat = None
        min_spd = None
        try:
            if self.max_lat_var.get().strip():
                max_lat = float(self.max_lat_var.get().strip())
        except ValueError:
            pass
        try:
            if self.min_spd_var.get().strip():
                min_spd = float(self.min_spd_var.get().strip())
        except ValueError:
            pass

        out = []
        for i, p in enumerate(self.proxies):
            if kw and kw not in (p["ip"] + " " + p.get("country", "") + " " + p.get("source", "")).lower():
                continue
            if proto != "全部":
                proto_key = next((k for k, v in PROTOCOL_LABELS.items() if v == proto), proto)
                if p["protocol"] != proto_key:
                    continue
            # 按判据筛，不按列上的字筛：列上写「是/否/—」是给人看的，
            # 拿它去比「可用/不可用」会让这三档永远筛出空表（以前就是这样）。
            if st == "可用" and not store.usable(p):
                continue
            if st == "不可用" and (not p.get("last_check") or store.usable(p)):
                continue
            if st == STATUS_LABELS["untested"] and p.get("last_check"):
                continue
            if st == STATUS_LABELS["unsafe"] and not store.cert_bad(p):
                continue
            country = self.country_var.get() if hasattr(self, "country_var") else "全部"
            if country != "全部" and _country_text(p) != country:
                continue
            source = self.source_var.get() if hasattr(self, "source_var") else "全部"
            if source != "全部" and _source_text(p) != source:
                continue
            # 数值筛选：仅对已检测的代理生效
            if max_lat is not None:
                if not p.get("alive") or p.get("latency_ms", 0) > max_lat:
                    continue
            if min_spd is not None:
                if not p.get("alive") or p.get("speed_kbps", 0) < min_spd:
                    continue
            out.append((i, p))

        # 排序
        # 以前「延迟」「速度」两列把方向写死成一种（reverse 被忽略），点表头
        # 只换箭头不换顺序，看着能点，其实没生效。现在统一交给
        # core.sorting：可用优先、缺数据垫底、方向一律听 _sort_desc。
        sk = self._sort_key
        if sk:
            reverse = self._sort_desc
            shared = {"latency": "latency", "speed": "speed",
                      "country": "country", "source": "source", "protocol": "proto"}
            if sk in shared:
                # 先把筛选结果按 (索引, 节点) 拆开再排，保持返回结构不变
                ordered = sorting.sort_nodes([x[1] for x in out], shared[sk], reverse)
                rank = {id(n): i for i, n in enumerate(ordered)}
                out.sort(key=lambda pair: rank.get(id(pair[1]), 0))
            elif sk == "cert":
                # 证书这一列也是二值的：可信在前，异常排在最后，方向不翻转
                out.sort(key=lambda x: 0 if x[1].get("cert") == "ok"
                         else (2 if x[1].get("cert") == "bad" else 1))
            elif sk == "https":
                # 「可用」这一列答案是二值的：可用优先、组内按延迟，不翻转方向
                ordered = sorting.sort_nodes([x[1] for x in out], "latency", False)
                rank = {id(n): i for i, n in enumerate(ordered)}
                out.sort(key=lambda pair: rank.get(id(pair[1]), 0))
            elif sk == "idx":
                out.sort(key=lambda x: x[0], reverse=reverse)
            elif sk == "port":
                out.sort(key=lambda x: x[1]["port"], reverse=reverse)
            elif sk == "last_check":
                out.sort(key=lambda x: (x[1].get("last_check") or ""), reverse=reverse)
            elif sk == "ip":
                # IP 按数值段排序更自然
                def ip_key(p):
                    try:
                        return tuple(int(x) for x in p["ip"].split("."))
                    except Exception:
                        return (0, 0, 0, 0)
                out.sort(key=lambda x: ip_key(x[1]), reverse=reverse)
        return out

    def _request_refresh(self, delay_ms: int = 80):
        """合并高频刷新：搜索框每敲一个字符、每个下拉变化都会触发一次刷新，
        3000 行全量重建 Treeview 足以把界面卡住，表现是「打字没反应」。

        80ms 内只跑最后一次；直接调用 `_refresh_table()` 的地方仍然立即刷新。
        """
        if getattr(self, "_refresh_pending", False):
            return
        self._refresh_pending = True

        def run():
            self._refresh_pending = False
            try:
                self._refresh_table()
            except tk.TclError:  # 窗口已销毁：后台回调晚到，忽略
                pass

        try:
            self.root.after(max(0, int(delay_ms)), run)
        except tk.TclError:
            self._refresh_pending = False

    def _refresh_table(self):
        if getattr(self, "_syncing_filters", False):
            return
        self._sync_filter_choices()
        self.tree.delete(*self.tree.get_children())
        rows = self._filter()
        page = getattr(self, "_page", 0)
        pages = max(1, (len(rows) + _PAGE_SIZE - 1) // _PAGE_SIZE)
        page = min(page, pages - 1)
        self._page = page
        if hasattr(self, "page_lbl"):
            self.page_lbl.configure(text=f"{page + 1} / {pages} 页")
        # 翻页按钮到边界就没作用：置灰，别让人点了没反应
        if hasattr(self, "btn_prev"):
            self.btn_prev.set_enabled(
                pages > 1 and page > 0,
                why="已经是第一页" if pages > 1 else "只有一页，不需要翻页")
        if hasattr(self, "btn_next"):
            self.btn_next.set_enabled(
                pages > 1 and page < pages - 1,
                why="已经是最后一页" if pages > 1 else "只有一页，不需要翻页")
        start = page * _PAGE_SIZE
        for n, (i, p) in enumerate(rows[start:start + _PAGE_SIZE]):
            tags = []
            if p.get("alive"):
                tags.append("ok")
            elif p.get("last_check"):
                tags.append("bad")
            if n % 2 == 1:
                tags.append("alt")
            # 「可用」列说白话：是 / 否 / —（没测过）。
            # ✓ 这种符号在中文表格里既不好读，也解释不了「✓ 到什么程度」。
            if p.get("alive") and (p.get("protocol", "http") in ENCRYPTED_PROTOCOLS
                                   or p.get("https_ok")):
                https_mark = "是"
            elif p.get("last_check"):
                https_mark = "否"
            else:
                https_mark = "—"
            self.tree.insert("", "end", iid=str(i), values=(
                start + n + 1, p["ip"], p["port"],
                proto_label(p.get("protocol", "http")), https_mark, _cert_mark(p),
                _country_text(p),
                _latency_text(p), _speed_text(p),
                _source_text(p), (p.get("last_check") or "")[5:19],
            ), tags=tuple(tags))
        # 圆点列用彩色：直接改 tag 颜色不方便，这里用 image 不可行；
        # 改为：圆点字符颜色随行 tag。简化：保留字符即可，可用行绿色。
        self._update_count(len(rows))
        self._apply_pending_selection()
        self._sync_action_states()
        self._schedule_session_save()

    def _fill_countries(self):
        """补全国家：订阅没给国家的节点，按 IP 归属地查一次。

        为什么要一个按钮：公开源大多只给 `ip:port`，国家列整列空白看起来像
        「这个功能坏了」。这里不猜、不编：查得到就填两位国家码，查不到保持
        「未知」。查的是节点 IP 本身，不经过节点，所以不可用的节点也能补。
        """
        todo = geoip.missing(self.proxies)
        if not todo:
            self.prog_lbl.configure(text="每个节点都有国家，无需补全")
            return
        if getattr(self, "_geo_running", False):
            return
        self._geo_running = True
        total = min(len(todo), geoip.MAX_PER_RUN)
        self.prog_lbl.configure(text=f"正在补全国家 0/{total}")

        def on_progress(done, count):
            try:
                self.root.after(0, lambda: self.prog_lbl.configure(
                    text=f"正在补全国家 {done}/{count}"))
            except Exception:  # noqa: BLE001
                pass

        def work():
            try:
                filled = geoip.fill(self.proxies, progress=on_progress)
            except Exception as e:  # noqa: BLE001
                self._geo_running = False
                self.root.after(0, lambda err=e: self.prog_lbl.configure(
                    text=f"补全国家失败：{err}"))
                return
            self._geo_running = False

            def done_cb():
                self._force_save()
                self._refresh_table()
                left = len(geoip.missing(self.proxies))
                msg = f"补全国家 · 新增 {filled}"
                if left:
                    msg += f" · 仍有 {left} 个未知（再点一次继续，或该 IP 查不到归属）"
                self.prog_lbl.configure(text=msg)

            self.root.after(0, done_cb)

        threading.Thread(target=work, daemon=True, name="geoip").start()

    def _sync_filter_choices(self):
        """国家/来源下拉的选项跟着池子走。

        免费节点的来源每天都在变，写死清单两天就过时；这里每次刷新按现有数据
        重新枚举，并在「当前选中项已经不存在」时退回「全部」，避免出现
        下拉里找不到、列表却是空的这种自相矛盾状态。
        """
        if not hasattr(self, "cb_country"):
            return
        self._syncing_filters = True
        try:
            countries = sorted({_country_text(p) for p in self.proxies})
            cov = ["全部"] + countries
            if tuple(self.cb_country.cget("values")) != tuple(cov):
                self.cb_country.configure(values=cov)
            if self.country_var.get() not in cov:
                self.country_var.set("全部")

            sources = sorted({_source_text(p) for p in self.proxies})
            sov = ["全部"] + sources
            if tuple(self.cb_source.cget("values")) != tuple(sov):
                self.cb_source.configure(values=sov)
            if self.source_var.get() not in sov:
                self.source_var.set("全部")
        finally:
            self._syncing_filters = False

    def _update_count(self, shown=None):
        """列表头说「筛选内」，状态栏说「全池」，两个口径各自标清楚。

        以前两处都写「可用」，但列表头那个是全池的数、筛选后的表里却有更少行，
        于是「筛选 12 / 共 36 · 可用 35」看起来像在骗人；现在表头给筛选内可用，
        状态栏给全池可用，任何人拿计算器核对都对得上。
        """
        rows = self._filter()
        if shown is None:
            shown = len(rows)
        # _filter() 返回的是 [(池内索引, 节点)]：这里必须拆包再判可用。
        # 以前直接对 pair 调 store.usable()，于是每次刷新都抛
        # 'tuple' object has no attribute 'get'，表头停在旧数字（「共 0 条」配 22 行）。
        alive_in_filter = sum(1 for _i, p in rows if store.usable(p))
        alive_all = sum(1 for p in self.proxies if store.usable(p))
        total = len(self.proxies)
        if shown == total:
            self.count_lbl.configure(text=f"共 {total} 条 · 可用 {alive_in_filter}")
        else:
            self.count_lbl.configure(
                text=f"筛选 {shown} / 共 {total} 条 · 其中可用 {alive_in_filter}")
        self.status.set("count", f"全池可用 {alive_all} / {total}")

    def _turn_page(self, delta):
        self._page = max(0, getattr(self, "_page", 0) + delta)
        self._refresh_table()

    def _selected_indices(self):
        return [int(x) for x in self.tree.selection()]

    # hover 高亮
    # ---- 列宽：看得见的边界、拖完记住 ----
    def _col_edges(self):
        edges, x = [], 0
        for c in COLUMNS:
            try:
                x += int(self.tree.column(c, "width"))
            except Exception:
                pass
            edges.append(x)
        return edges

    def _on_col_guide(self, event):
        """鼠标落在表头、且贴近某条列边界时，画一条竖线并给出左右箭头光标。"""
        guide = getattr(self, "_col_guide", None)
        if guide is None:
            return
        if event.y > 34:                      # 表头之下：交给行悬停逻辑
            self._hide_col_guide()
            return
        hit = next((e for e in self._col_edges() if abs(event.x - e) <= 4), None)
        if hit is None:
            self._hide_col_guide()
            return
        guide.place(x=max(0, hit - 1), y=0, relheight=1)
        guide.lift()
        try:
            self.tree.configure(cursor="sb_h_double_arrow")
        except Exception:
            pass

    def _hide_col_guide(self):
        guide = getattr(self, "_col_guide", None)
        if guide is not None and guide.winfo_ismapped():
            guide.place_forget()
        try:
            self.tree.configure(cursor="")
        except Exception:
            pass

    def _on_col_release(self, event):
        """松手就记住列宽：拖过之后下次打开还是这个宽度。"""
        if event.y > 34:
            return
        widths = {}
        for c in COLUMNS:
            try:
                widths[c] = int(self.tree.column(c, "width"))
            except Exception:
                pass
        try:
            if widths and session.load().get("columns") != widths:
                session.update(columns=widths)
        except Exception:
            pass
        self._hide_col_guide()

    def _on_wheel_x(self, event):
        step = -1 if event.delta > 0 else 1
        self.tree.xview_scroll(step * 3, "units")
        return "break"

    def _on_pan_start(self, event):
        self._pan_from = (event.x, event.y)
        self._pan_view = (self.tree.xview()[0], self.tree.yview()[0])
        try:
            self.tree.configure(cursor="fleur")
        except Exception:
            pass
        return "break"

    def _on_pan_move(self, event):
        start = getattr(self, "_pan_from", None)
        if not start:
            return
        dvx = self.tree.xview()[0] - self._pan_view[0]
        dvy = self.tree.yview()[0] - self._pan_view[1]
        # 位置差换算成像素：以表格可视宽高为基准
        width = max(self.tree.winfo_width(), 1)
        height = max(self.tree.winfo_height(), 1)
        nx = self._pan_view[0] - (event.x - start[0]) / width + dvx
        ny = self._pan_view[1] - (event.y - start[1]) / height + dvy
        self.tree.xview_moveto(min(max(nx, 0.0), 1.0))
        self.tree.yview_moveto(min(max(ny, 0.0), 1.0))
        self._pan_from = (event.x, event.y)
        self._pan_view = (self.tree.xview()[0], self.tree.yview()[0])
        return "break"

    def _on_motion(self, event):
        row = self.tree.identify_row(event.y)
        if not row:
            return
        if getattr(self, "_hover_row", None):
            try:
                self.tree.item(self._hover_row, tags=tuple(
                    t for t in self.tree.item(self._hover_row, "tags") if t != "hover"))
            except Exception:
                pass
        self._hover_row = row
        tags = list(self.tree.item(row, "tags"))
        if "hover" not in tags:
            tags.append("hover")
        self.tree.item(row, tags=tags)

    def _clear_hover(self):
        if getattr(self, "_hover_row", None):
            try:
                self.tree.item(self._hover_row, tags=tuple(
                    t for t in self.tree.item(self._hover_row, "tags") if t != "hover"))
            except Exception:
                pass
            self._hover_row = None

    # ---------------- 进度条：用颜色说明阶段 ----------------
    def _progress(self, state: str):
        """idle / running / done / error 四态，颜色跟着阶段走；换肤后按最后状态重刷。"""
        self._progress_state = state
        try:
            set_progress_state(self.prog_bar, state)
        except Exception:  # noqa: BLE001 - 样式失败不影响进度
            pass

    # ---------------- 按钮状态：能不能点、为什么不能 ----------------
    def _action_inputs(self) -> dict:
        """把现场状态收成判定表的输入。只读，不改任何东西。"""
        total = len(self.proxies)
        try:
            pending = DETECTION.counts(self.proxies)["pending"]
        except Exception:  # noqa: BLE001 - 计数失败就当没有待测
            pending = 0
        dead = sum(1 for p in self.proxies
                   if p.get("last_check") and not store.usable(p))
        try:
            selected = len(self.tree.selection())
        except Exception:  # noqa: BLE001
            selected = 0
        running = bool(self.server and getattr(self.server, "_running", False))
        proxy_on = bool(getattr(self.sys_proxy_mgr, "is_applied", False))
        kind = getattr(self, "_busy_kind", "")
        return {
            "busy": bool(getattr(self, "_busy", False)),
            "fetching": kind == "fetch",
            "checking": kind == "check",
            "total": total, "pending": pending, "dead": dead,
            "selected": selected, "server_running": running,
            "system_proxy_on": proxy_on,
        }

    def _sync_action_states(self) -> None:
        """把「此刻能不能点」刷到每个按钮：能点的按性质配色，不能点的转灰并挂原因。

        之前每个按钮各自 set_enabled，忙的时候互相覆盖，结果就是「恢复」「导出」
        永远是可点的红块，点下去只弹一句没法做。现在统一走 ui.actions 的一
        张表，一处改口径，全行一致。
        """
        if not hasattr(self, "btn_fetch"):
            return
        inputs = self._action_inputs()
        st = action_states(**inputs)
        busy = inputs["busy"]

        pairs = {
            "fetch": getattr(self, "btn_fetch", None),
            "recheck": getattr(self, "btn_recheck", None),
            "oneshot": getattr(self, "btn_oneshot", None),
            "export": getattr(self, "btn_export", None),
            "clear_dead": getattr(self, "btn_clear", None),
            "delete": getattr(self, "btn_delete", None),
            "sys_proxy": getattr(self, "btn_sys_proxy", None),
            "recover": getattr(self, "btn_recover", None),
            "console": getattr(self, "btn_console", None),
        }
        for key, btn in pairs.items():
            if btn is None:
                continue
            enabled, why = st[key]
            btn.set_enabled(enabled, why=why)

        # 验证：忙的时候这颗按钮已被 _set_busy 换成「停止检测」，不要覆盖
        if not busy:
            enabled, why = st["check"]
            self.btn_check.set_enabled(enabled, why=why)

        # 补全国家：每个节点都有国家时不做无意义的点击
        country = getattr(self, "btn_country", None)
        if country is not None:
            try:
                missing = len(geoip.missing(self.proxies))
            except Exception:  # noqa: BLE001
                missing = 0
            country.set_enabled(missing > 0, why="每个节点都有国家，暂时不用补全")

        # 本地代理：文字与配色跟运行状态走；忙的时候由 _set_busy 统一禁用
        toggle = getattr(self, "btn_toggle", None)
        if toggle is not None:
            if inputs["server_running"]:
                if toggle.kind != "danger":
                    toggle.rebuild("停止本地代理", kind="danger")
            else:
                if toggle.kind != "primary":
                    toggle.rebuild("启动本地代理", kind="primary")
            if not busy:
                enabled, why = st["toggle"]
                toggle.set_enabled(enabled, why=why)

    # ---------------- 抓取 ----------------
    def _set_busy(self, on, for_check: bool = False):
        """设置全局 busy 状态。for_check=True 时「验证」按钮变取消按钮。"""
        self._busy = on
        self._busy_kind = ("check" if for_check else "fetch") if on else ""
        if on and getattr(self, "_check_cancel", None) is not None:
            # 每次进入忙状态都从干净标志开始：否则「上一轮点过停止」会让这一轮
            # 一启动就立刻自我取消，看起来像什么都没发生。
            self._check_cancel.clear()
        # 抓取 / 一键 / 启动：验证中也禁用（避免重复触发）
        for b in (self.btn_fetch, self.btn_oneshot, self.btn_toggle,
                  getattr(self, "btn_recheck", None)):
            if b is not None:
                b.set_enabled(not on)
        # 验证按钮单独处理：
        #   非验证 busy（如抓取中）→ 禁用
        #   验证 busy → 可点（但切换成"取消验证"文本）
        #   非 busy → 恢复默认
        if on and not for_check:
            # 抓取阶段同样要能停：以前这里直接禁用按钮，用户点了「抓取节点」就只能等
            self.btn_check.set_enabled(True)
            self.btn_check.rebuild("停止抓取", kind="danger")
        elif on and for_check:
            self.btn_check.set_enabled(True)
            self.btn_check.set_text("取消验证")
            self.btn_check.kind = "danger"
            self.btn_check.rebuild("停止检测", kind="danger")
        else:
            self.btn_check.set_enabled(True)
            self.btn_check.kind = "soft"
            self.btn_check.rebuild(
                f"{DETECTION.button_label(DETECTION.scope_of(self.settings))}",
                kind="soft")
            self._sync_check_buttons()
        self._sync_action_states()

    def _on_fetch(self):
        if not self.sources:
            ui_notify.warn("提示", "未配置公开源")
            return
        self._set_busy(True)
        self.prog_bar["maximum"] = len(self.sources)
        self.prog_bar["value"] = 0
        self._progress("running")
        self.prog_lbl.configure(text="开始抓取…")
        self._fetch_total = 0
        self._fetch_ok = 0
        stats: dict = {}

        def work():
            try:
                def on_progress(done, total, name, count, ok):
                    self._fetch_total += count
                    if ok:
                        self._fetch_ok += 1
                    try:
                        self.root.after(0, lambda: self._fetch_progress(done, total, name, count, ok))
                    except Exception:
                        pass
                items = fetcher.fetch_all(self.sources, on_progress=on_progress,
                                          cancel_event=self._check_cancel,
                                          stats=stats,
                                          **self._fetch_limits())
                try:
                    self.root.after(0, lambda: self._fetch_done(items, dict(stats)))
                except Exception:
                    self._ui_async(self._set_busy, False)
            except Exception as e:
                try:
                    self.root.after(0, lambda err=e: self._fetch_error(err))
                except Exception:
                    self._ui_async(self._set_busy, False)

        threading.Thread(target=work, daemon=True).start()

    def _fetch_progress(self, done, total, name, count, ok):
        self.prog_bar["value"] = done
        # 逐源一行：成功写「名字 · N 条」，失败写「名字 · 失败」，不用 OK/✗ 符号
        # 加裸数字——那行是给眼睛扫的，不是给人猜的。
        self.prog_lbl.configure(
            text=f"{name} · {count:,} 条" if ok else f"{name} · 失败")
        self.stat_lbl.configure(
            text=f"源 {done}/{total}  ·  成功 {self._fetch_ok}  ·  "
                 f"已读 {self._fetch_total:,} 条")

    def _fetch_funnel_text(self, items, added, stats=None) -> str:
        """抓取结束那一行：读到多少 → 去重后多少 → 入池多少 → 新增多少 → 池内共多少。

        以前只写「新增 N · 共 M」，旁边状态栏却写着「累计 52107」，两个数差三个
        量级，用户只能怀疑有一半数字是编的。漏斗把每一步的损耗摆出来，数字自己
        就能对上，不需要再补一句解释。
        """
        stats = stats or {}
        raw = int(stats.get("raw") or 0)
        deduped = int(stats.get("deduped") or len(items))
        kept = int(stats.get("kept") or len(items))
        parts = []
        if raw:
            parts.append(f"读到 {raw:,} 条")
        parts.append(f"去重后 {deduped:,} 条")
        parts.append(f"入池 {kept:,} 条")
        if raw and raw > deduped:
            parts.append(f"剔除重复/超上限 {raw - deduped:,} 条")
        parts.append(f"新增 {added:,} 条")
        parts.append(f"池内共 {len(self.proxies):,} 条")
        return "抓取完成 · " + " · ".join(parts)

    def _fetch_done(self, items, stats=None):
        try:
            stats = stats or {}
            self.proxies, added = store.merge_proxies(self.proxies, items)
            store.save_sources(self.sources)   # 回写抓取状态
            self._force_save()
            self._refresh_table()
            self.prog_bar["value"] = 0
            self._progress("done")
            self.prog_lbl.configure(
                text=self._fetch_funnel_text(items, added, stats))
            self.stat_lbl.configure(text="")
            self._quick_scan_async()          # 抓完先给结论：这批到底有没有戏
        except Exception as e:
            ui_notify.error("操作没有完成", _plain_reason(e))
        finally:
            self._set_busy(False)

    def _fetch_error(self, e):
        self._set_busy(False)
        self.prog_bar["value"] = 0
        self._progress("error")
        self.prog_lbl.configure(text="抓取出错")
        ui_notify.error("抓取没有完成", _plain_reason(e))

    # ---------------- 验证 ----------------
    def _on_check_btn_click(self):
        """一个按钮承担两件事：空闲时按范围验证（待测 / 全部），忙时「停止」。

        忙分两种：抓取中 / 检测中。都走同一个取消标志，停止后保留已完成的结果，
        不会把已有节点清空，用户按下停止的诉求是「先给我现在能用的」。
        """
        if not self._busy:
            self._on_check_all()
            return
        if self._check_cancel is not None and not self._check_cancel.is_set():
            self._check_cancel.set()
        self.btn_check.set_enabled(False)
        self.btn_check.set_text("正在停止…")
        self.prog_lbl.configure(text="正在停止，已完成的结果会保留…")

    def _sync_check_buttons(self):
        """按钮文字跟着检测范围走；范围为全部时收起多余的「全部重测」。"""
        scope = DETECTION.scope_of(self.settings)
        if not getattr(self, "_busy", False):
            try:
                self.btn_check.set_text(f"{DETECTION.button_label(scope)}")
            except Exception:  # noqa: BLE001 - 按钮状态同步失败不该挡住主流程
                pass
        if not hasattr(self, "btn_recheck"):
            return
        if scope == DETECTION.SCOPE_ALL:
            self.btn_recheck.pack_forget()
        elif not self.btn_recheck.winfo_manager():
            self.btn_recheck.pack(side="left", padx=(0, 6))
        busy = bool(getattr(self, "_busy", False))
        if not (hasattr(self, "btn_refilter") and hasattr(self, "btn_refail")):
            return                      # 还没建出来（初始化早期），等建好再同步
        for btn, ok, why in self._aux_check_availability():
            btn.set_enabled(ok and not busy, why=why if not ok else "正在跑别的任务")

    def _aux_check_availability(self):
        """「重测当前列表」「重验失败」此刻有没有活干：没活干就置灰并给原因。"""
        out = []
        try:
            shown = len(self._filter())
        except Exception:  # noqa: BLE001 - 计数失败按「没有筛选」处理
            shown = len(self.proxies)
        total = len(self.proxies)
        if total and shown < total:
            out.append((self.btn_refilter, True, ""))
        else:
            out.append((self.btn_refilter, False, "先在筛选栏里收窄范围"))
        failed = sum(1 for p in self.proxies
                     if store.verify_state(p) == store.VERIFY_FAILED)
        out.append((self.btn_refail, failed > 0,
                    "" if failed else "没有验过但不行的节点"))
        return out

    def _on_recheck_filtered(self):
        """重测当前列表：只测筛选命中的这一批，无视新鲜度。"""
        rows = self._filter()
        if len(rows) == len(self.proxies) or not rows:
            self.prog_lbl.configure(text="先在筛选栏里收窄范围，再点「重测当前列表」")
            return
        targets, label = DETECTION.plan([p for _i, p in rows], self.settings,
                                        scope=DETECTION.SCOPE_FILTERED)
        self._check(targets, source_label=label)

    def _on_recheck_failed(self):
        """重验失败：只测「验过但不行」的节点，别让首验失败的永久沉底。"""
        targets, label = DETECTION.plan(self.proxies, self.settings,
                                        scope=DETECTION.SCOPE_FAILED)
        if not targets:
            ui_notify.info("重验失败", "没有验过但不行的节点")
            return
        self._check(targets, source_label=label)

    def _on_check_all(self):
        """按设置决定测哪些：只测待测（默认）或全部重测。

        以前这里永远是「有未测就只测未测」，按钮却写「验证全部」。
        名字承诺与行为不一致，用户自然会觉得「怎么只测了一部分」。
        现在范围由「配置 · 验证与选路」决定，按钮文字跟着范围走。
        """
        targets, label = DETECTION.plan(self.proxies, self.settings)
        if not targets:
            todo = DETECTION.counts(self.proxies)
            self.prog_lbl.configure(text=DETECTION.idle_hint(todo["pending"], todo["total"]))
            self.stat_lbl.configure(
                text="想重测点「全部重测」" if todo["total"] else "先「抓取节点」或「订阅导入」")
            return
        self._check(targets, source_label=label)

    def _on_recheck_all(self):
        """全部重测：无视新鲜度，一条不留。用户主动重测永远优先。"""
        if not self.proxies:
            ui_notify.info("提示", "节点池是空的：先「抓取节点」或「订阅导入」")
            return
        targets, label = DETECTION.plan(self.proxies, self.settings, scope=DETECTION.SCOPE_ALL)
        self._check(targets, source_label=label)

    def _on_check_selected(self):
        if getattr(self, "_check_running", False):
            self.prog_lbl.configure(text="正在验证，等这一轮结束或点「取消」")
            return
        idxs = self._selected_indices()
        if not idxs:
            ui_notify.info("提示", "请先选中要验证的节点")
            return
        self._check([self.proxies[i] for i in idxs], source_label="选中")

    def _check(self, targets, source_label=""):
        if not targets:
            return
        if getattr(self, "_check_running", False):
            # 已经有验证在跑：再来一轮只会让两块进度互相覆盖、错误提示排队弹窗
            self.prog_lbl.configure(text="正在验证，等这一轮结束或点「取消」")
            return
        self._check_running = True
        self._check_scope_label = source_label
        self._check_cancel.clear()
        self._check_t0 = time.time()
        self._set_busy(True, for_check=True)
        self.prog_bar["maximum"] = len(targets)
        self.prog_bar["value"] = 0
        self._progress("running")
        alive0 = sum(1 for p in self.proxies if store.usable(p))
        total = len(targets)

        def work():
            cancelled = False
            done_count = 0
            try:
                def on_done(p, done, total_):
                    nonlocal done_count
                    done_count = done
                    try:
                        self.root.after(0, lambda d=done, t=total_: self._check_one_done(d, t))
                    except Exception:
                        pass
                _, cancelled = checker.check_batch(
                    targets, on_done=on_done, cancel_event=self._check_cancel)
                try:
                    self.root.after(0, self._check_done, alive0, cancelled, done_count, total, source_label)
                except Exception:
                    self._ui_async(self._set_busy, False)
            except Exception as e:
                try:
                    self.root.after(0, self._check_error, e)
                except Exception:
                    self._ui_async(self._set_busy, False)

        threading.Thread(target=work, daemon=True).start()

    def _check_one_done(self, done, total):
        self.prog_bar["value"] = done
        alive = sum(1 for p in self.proxies if store.usable(p))
        if not self._check_cancel.is_set():
            now = time.time()
            t0 = getattr(self, "_check_t0", None)
            if t0 is None:
                self._check_t0 = t0 = now
            span = max(now - t0, 0.001)
            rate = done / span
            left = (total - done) / rate if rate > 0 else 0
            eta = f"{left / 60:.0f} 分" if left >= 60 else f"{left:.0f} 秒"
            alive_now = sum(1 for p in self.proxies if store.usable(p))
            # 一行太长会被裁：左边只留「进度 · 速率 · 剩余」，范围与可用数放右侧，
            # 各占一半宽度，1240 宽窗口下也不会互相顶掉（此前右侧统计会整个消失）。
            self.prog_lbl.configure(
                text=f"验证 {done}/{total} · {rate:.1f} 个/秒"
                     + (f" · 剩余约 {eta}" if done < total else ""))
            scope = self._check_scope_label or "检测中"
            self.stat_lbl.configure(
                text=f"{scope} · 可用 {alive_now}"
                     + ("" if done < total else " · 完成"))
        if alive and getattr(self, "_busy", False):
            # 有可用节点就把主流程放开：不等全量验证跑完
            for btn in (getattr(self, "btn_quick", None),):
                if btn is not None:
                    try:
                        btn.set_enabled(True)
                    except Exception:
                        pass
        # 周期性刷新表格（每若干个刷新一次，避免卡顿）
        if done % 20 == 0 or done == total:
            self._refresh_table()

    def _check_done(self, alive0, cancelled, done, total, source_label=""):
        try:
            self._force_save()
            self._refresh_table()
            alive = sum(1 for p in self.proxies if store.usable(p))
            self.prog_bar["value"] = 0
            self._progress("done" if not cancelled else "idle")
            if cancelled:
                self.prog_lbl.configure(text=f"已取消 · 已验证 {done}/{total}")
                self.stat_lbl.configure(
                    text=f"{(source_label + ' · ') if source_label else ''}可用 {alive}"
                         f" · 剩余 {max(0, total - done)} 未测")
            else:
                self.prog_lbl.configure(text=f"完成 · 已测 {total}")
                self.stat_lbl.configure(
                    text=f"{(source_label + ' · ') if source_label else ''}可用 {alive}"
                         f" · 新增 {max(0, alive - alive0)}")
        except Exception as e:
            ui_notify.error("操作没有完成", _plain_reason(e))
        finally:
            self._check_cancel.clear()
            self._check_running = False
            self._set_busy(False)
            # 刚测出可用节点就顺手把监听拉起来：用户不需要记得回来点一次，
            # 也不会因为「还没起监听」把刚验证好的节点又闲置着。
            if not cancelled and self.proxies:
                self.root.after(0, self._start_server_if_ready)
            pending = getattr(self, "_pending_open", "")
            if pending and not cancelled:
                self._pending_open = ""
                alive_now = sum(1 for p in self.proxies if store.usable(p))
                if alive_now:
                    # 重新验证后有了可用节点：接着把用户点的那一站打开
                    self.root.after(300, lambda u=pending: self._finish_open(u, retried=True))
                else:
                    ui_notify.warn(
                        "出口不通",
                        "重新验证后仍然没有可用节点。\n\n"
                        "这不是浏览器的问题：节点池里的节点当前都建不起隧道。\n"
                        "下一步：在「配置」里检查订阅源，或导入你自己的订阅后点「抓取节点」。")

    def _check_error(self, e):
        self._check_running = False
        self._set_busy(False)
        self.prog_bar["value"] = 0
        self._progress("error")
        self.prog_lbl.configure(text="验证出错")
        ui_notify.error("验证没有完成", _plain_reason(e))

    # ---------------- 快速开始 ----------------
    def _show_oneshot_menu(self):
        """快速开始下拉：连通、直达已验证站点、配置、恢复。"""
        m = self._style_menu(tk.Menu(self.root, tearoff=0))
        m.add_command(label="一键复用", command=self._on_oneshot)
        m.add_command(label="重新抓取并验证", command=lambda: self._on_oneshot(force=True))
        m.add_separator()
        for label, url in oneshot_entries(self.settings):
            m.add_command(label=label, command=lambda u=url: self._open_site(u))
        m.add_command(label="编辑快捷站点…", command=self._edit_shortcuts)
        # 「接管系统代理」不再单列：点「启动本地代理」就是接通（监听 + 系统代理），
        # 同一件事两个入口只会让人犹豫点哪个。还原直连仍只保留顶栏「恢复」。
        try:
            x = self.btn_oneshot.winfo_rootx()
            y = self.btn_oneshot.winfo_rooty() + self.btn_oneshot.winfo_height() + 4
            m.tk_popup(x, y)
        finally:
            m.grab_release()

    def _edit_shortcuts(self):
        """编辑快速开始里的「打开 …」那一栏：增删改、调顺序，存盘即生效。"""
        dlg = ShortcutDialog(self.root, core_shortcuts.load(self.settings))
        self.root.wait_window(dlg)
        if dlg.result is None:
            return
        self.settings["shortcuts"] = dlg.result
        store.save_settings(self.settings)
        n = len(dlg.result)
        self.status.set("keepalive",
                        f"快捷站点已更新：{n} 个" if n else "快捷站点已清空（可随时加回来）")

    def _open_site(self, url: str):
        """经本地代理打开站点：缺什么就自己补齐，用户点一下即可用。"""
        alive = sum(1 for p in self.proxies if store.usable(p))
        if not (self.server and self.server.is_running()) or alive == 0:
            # 一键语义：没验证、没启动、没节点，都在这条路径里自动做完，做完直接开站
            self._pending_open = url
            self.status.set("keepalive", f"准备出口中…（{_host_of(url)}）")
            self._on_oneshot()
            return
        self._finish_open(url)

    def _ui_async(self, fn, *args):
        """从后台线程安全地更新界面：Tk 只允许主线程碰控件。"""
        try:
            self.root.after(0, lambda: fn(*args))
        except Exception:
            pass

    def _reconcile_listener(self):
        """监听与设置对不上时重启监听，免得改了地址/端口/口令却还在用旧的。

        真实踩到的：设置里已经写回 127.0.0.1、口令清空，进程里那个监听却还是
        0.0.0.0 + 旧口令（开了局域网访问之后又改回来），于是本机浏览器被判 407，
        界面上只说「出口不通」，用户看到的是「节点都在、就是打不开网页」。
        """
        if not self.server or not getattr(self.server, "_running", False):
            return
        want = (self.settings.get("local_host") or "127.0.0.1",
                int(self.settings.get("local_port") or 8888),
                self.settings.get("auth_token", "") or "")
        live = (getattr(self.server, "host", ""),
                int(getattr(self.server, "port", 0) or 0),
                getattr(self.server, "auth_token", "") or "")
        if live == want:
            return
        self.status.set("keepalive", "监听与设置不一致，已按设置重开")
        self._stop_server()
        self._start_server()

    def _finish_open(self, url: str, retried: bool = False):
        """把出口调到真能打开 url 的状态，再交给默认浏览器。

        自检不通时不再「弹个窗让用户自己去点一键复用」，那等于把问题退回去。
        第一次失败就自动把池子按真隧道重验一轮，验完自动接着打开；只有第二轮仍然
        不通才提示，且提示里给出下一步。

        **所有阻塞动作都放到后台线程**：切内核要重启 sing-box（单次最长 6 秒，最多
        4 次）、建隧道自检单次最长 10 秒。这些以前同步跑在按钮回调里，Windows 会
        直接把窗口标成「（未响应）」，用户看到的就是程序挂了。
        """
        if getattr(self, "_opening", False):
            return
        self._opening = True
        # 系统代理是这条链路的必经一步：浏览器不经过 127.0.0.1，这里做什么都没意义。
        # 所以它不该做成「可关掉的开关」（关掉只等于点了打不开），而是「做了就说清楚、
        # 随时能还原」：状态栏给出还原出口，停止本地代理 / 退出 / 崩溃都会自动还原。
        try:
            if not self.sys_proxy_mgr.is_applied:
                self._on_toggle_system_proxy()
            if self.sys_proxy_mgr.is_applied:
                host, port = self.settings["local_host"], self.settings["local_port"]
                self.status.set("keepalive",
                                f"已开启系统代理（Windows 设置指向 {host}:{port}），用完点「一键恢复」还原")
        except Exception:
            pass
        threading.Thread(target=self._finish_open_worker,
                         args=(url, retried), daemon=True).start()

    def _finish_open_worker(self, url: str, retried: bool):
        import webbrowser
        try:
            if self.server:
                cur = self.server.rotator.current()
                if self.server.rotator.is_locked() and cur:
                    # 用户锁了节点就是"要用它"：先按它试，不偷偷换人
                    self._engine_apply_blocking(cur)
                elif not cur or not store.usable(cur):
                    cur = self.server.rotator.lock_best_https()
                    if cur:
                        self._engine_apply_blocking(cur)
            self._ui_async(self.status.set, "keepalive", f"正在自检出口 {_host_of(url)}")
            ok, detail = self._ensure_egress(_host_of(url))
            if ok:
                self._ui_async(self.status.set, "keepalive",
                               f"正在打开 {_host_of(url)} · {detail}")
                self._ui_async(webbrowser.open, url)
                return
            if not retried and not self._busy:
                self._pending_open = url
                self._ui_async(self.status.set, "keepalive",
                               f"出口不通，正在重新验证节点（{_host_of(url)}）")
                # configure 只认关键字参数：把 "text" 当位置参数传会抛
                # TypeError（Misc.configure() takes from 1 to 2 positional …），
                # 结果就是「出口不通后自动重验」这一步静默失败，用户只看到卡住。
                self._ui_async(lambda: self.prog_lbl.configure(
                    text="出口不通 · 自动重新验证节点…"))
                self._ui_async(self._on_check_all)
                return
            self._pending_open = ""
            locked = runtime_state.get_selection().get("mode") == "locked"
            step = ("下一步：出口是锁定的，先在「节点」页右键该节点选「解锁」，"
                    "再把选路方式改成「延迟最低」，让程序按 HTTPS 自检挑一个。"
                    if locked else
                    "下一步：在「配置」里确认订阅源可用后点「抓取节点」，"
                    "或在「节点」页「补全国家」后只验证你常用的那几个。")
            self._ui_async(
                ui_notify.warn, "出口不通",
                f"没有能打开 {_host_of(url)} 的节点。\n\n"
                f"自检结果：{detail}\n\n"
                "已自动重新验证过一轮，仍无可用出口。\n" + step)
        finally:
            self._opening = False

    def _ensure_egress(self, host: str, attempts: int = 4):
        """自检当前出口能否真正打开 host；不通就在 HTTPS 候选里换一个，最多 attempts 次。

        为什么必须自检：节点「TCP 通 + 延迟低」不代表浏览器能打开，
        隧道建不起来时，浏览器拿到的是非 TLS 字节，直接 ERR_SSL_PROTOCOL_ERROR。
        这里按浏览器视角做一次真握手，失败就自动换出口，用户点一下即可用。
        """
        from core import tunnel_check
        self._reconcile_listener()      # 先保证这个端口上真的是当前设置的监听
        tried = set()
        last = ""
        for _ in range(max(1, attempts)):
            cur = self.server.rotator.current() or {}
            if cur:
                tried.add((cur.get("ip"), cur.get("port")))
            # 同一个出口给两次机会：跨境首包 + TLS 握手偶发慢于超时是常态，
            # 一次抖动就换节点（还要重启内核）会把几秒能成的事拖成几十秒。
            ok, detail = False, ""
            for attempt in range(2):
                ok, detail = tunnel_check.probe_via_local_proxy(
                    self.server.client_host(), self.server.port, host)
                if ok:
                    return True, detail
                if attempt == 0:
                    self._ui_async(self.status.set, "keepalive",
                                   f"自检未通过，正在复测（{detail}）")
            last = detail
            # 用户亲手锁定的出口不许被自检偷偷换掉：锁定是唯一闸门，换节点等于
            # 绕开用户的选择（也等于绕开「固定出口」防风控的诉求）。只如实说原因。
            if runtime_state.get_selection().get("mode") == "locked":
                return False, detail + " · 出口处于锁定状态，未自动切换"
            nxt = self.server.rotator.lock_best_https(tried)
            if not nxt:
                break
            self._ui_async(self.status.set, "keepalive",
                           f"出口不通，已切到 {nxt.get('protocol', '')} {nxt.get('ip', '')}")
            # 换了出口必须等内核也换过去，否则还在用旧节点的 socket，自检必然接着失败
            self._engine_apply_blocking(nxt)
        return False, last

    def _owned(self):
        """自己导入的节点（订阅导入进来的）。快速开始优先只验证这批。

        为什么：抓公开源会把节点池撑到几万个，验证一轮要几十分钟；
        用户手上明明有几十条自己的节点，却排在几万条公共节点后面等着，等于用不了。
        """
        return [p for p in self.proxies if str(p.get("source") or "").startswith("sub:")]

    def _on_oneshot(self, force=False):
        """优先复用 1 小时内的可用节点快照；无快照时才抓取、验证、启动本地代理。"""
        if self._busy:
            return
        owned = self._owned()
        if owned:
            # 自己的订阅优先，但走「检测范围」同一口径：只测待测，刚测过就直接用
            self._oneshot_phase = "owned"
            targets, mode = DETECTION.oneshot_plan(owned, self.settings, store.usable)
            if mode == DETECTION.ONESHOT_REUSE:
                alive = sum(1 for p in owned if store.usable(p))
                self.prog_lbl.configure(
                    text=f"订阅节点 {alive} 个 10 分钟内已验证，直接用")
                self._oneshot_after_check()
                return
            self.prog_lbl.configure(text=f"验证自己导入的 {len(targets)} 个节点…")
            self._check_with_callback(self._oneshot_after_check, targets=targets)
            return
        snap = [] if force else store.load_snapshot()
        if snap:
            info = store.snapshot_info()
            import datetime
            hhmm = datetime.datetime.fromtimestamp(info["saved_at"]).strftime("%H:%M")
            self.proxies, _ = store.merge_proxies(self.proxies, snap)
            self._force_save()
            self._refresh_table()
            self._oneshot_phase = "reuse"
            self.prog_lbl.configure(text=f"已复用 {hhmm} 的可用节点快照 {len(snap)} 个")
            self._oneshot_after_check(reused=(len(snap), hhmm))
            return
        self._oneshot_phase = "fetch"
        self._on_fetch_with_callback(self._oneshot_after_fetch)

    def _on_fetch_with_callback(self, cb):
        if not self.sources:
            ui_notify.warn("提示", "未配置公开源")
            return
        self._set_busy(True)
        self.prog_bar["maximum"] = len(self.sources)
        self.prog_bar["value"] = 0
        self.prog_lbl.configure(text="快速开始 · 抓取中…")
        self._fetch_total = 0
        self._fetch_ok = 0
        stats: dict = {}

        def work():
            try:
                def on_progress(done, total, name, count, ok):
                    self._fetch_total += count
                    if ok:
                        self._fetch_ok += 1
                    try:
                        self.root.after(0, lambda: self._fetch_progress(done, total, name, count, ok))
                    except Exception:
                        pass
                items = fetcher.fetch_all(self.sources, on_progress=on_progress,
                                          cancel_event=self._check_cancel,
                                          stats=stats,
                                          **self._fetch_limits())
                try:
                    self.root.after(0, lambda: self._fetch_done_cb(items, cb, dict(stats)))
                except Exception:
                    self._ui_async(self._set_busy, False)
            except Exception as e:
                try:
                    self.root.after(0, lambda err=e: self._fetch_error(err))
                except Exception:
                    self._ui_async(self._set_busy, False)

        threading.Thread(target=work, daemon=True).start()

    def _fetch_done_cb(self, items, cb, stats=None):
        try:
            self.proxies, added = store.merge_proxies(self.proxies, items)
            store.save_sources(self.sources)   # 回写抓取状态
            self._force_save()
            self._refresh_table()
            # 与「抓取节点」同一条漏斗文案：读到 → 去重后 → 入池 → 新增 → 池内。
            self.prog_lbl.configure(
                text=self._fetch_funnel_text(items, added, stats))
            cb()
        except Exception as e:
            self._set_busy(False)
            ui_notify.error("操作没有完成", _plain_reason(e))

    def _oneshot_after_fetch(self):
        """抓完先快筛：60 秒内定性，没戏就直说，不让用户白等 40 分钟全量验证。"""
        self._oneshot_phase = "quick"
        self._quick_scan_async(self._oneshot_quick_done)

    def _quick_scan_async(self, on_done=None, label=""):
        """后台跑一次快筛；结果回主线程。on_done 为空时只更新状态栏。

        样本上限来自「配置 · 验证与选路」：160 是默认抽样，0 表示全量快筛。
        文案据实写「抽样」或「全量」，不拿一个词套两种行为。
        """
        from core import quickscan
        pool = list(self.proxies)
        sample = DETECTION.sample_of(self.settings)
        label = label or ("快筛中：全量试开 CONNECT 隧道…" if sample == 0
                          else f"快筛中：抽 {sample} 个试开 CONNECT 隧道…")
        self.prog_lbl.configure(text=label)
        self.stat_lbl.configure(text="")

        def work():
            try:
                rep = quickscan.scan(pool, limit=sample)
            except Exception as exc:          # 快筛自己出错不该拖垮主流程
                rep = {"verdict": quickscan.VERDICT_EMPTY, "label": "快筛失败",
                       "sampled": 0, "probed": 0, "alive": 0, "https_ok": 0,
                       "elapsed_s": 0.0, "partial": False,
                       "advice": f"快筛失败：{exc}"}
            try:
                self.root.after(0, lambda r=rep: (on_done or self._quick_scan_report)(r))
            except Exception:
                pass

        threading.Thread(target=work, daemon=True).start()

    def _quick_scan_report(self, rep):
        from core import quickscan
        self.prog_lbl.configure(text=quickscan.summary_text(rep))
        advice = rep.get("advice", "")
        # 快筛只覆盖明文协议（加密节点快筛判不出来）。池里若已有自备订阅的可用节点，
        # 「免费池没戏」就不能让用户以为整个软件不能用了——把这份底牌明说出来。
        if rep.get("verdict") in (quickscan.VERDICT_NONE, quickscan.VERDICT_EMPTY):
            own = sum(1 for p in self.proxies
                      if store.usable(p) and str(p.get("tier") or "").lower() == "own")
            if own:
                advice = f"{advice}。自备订阅里已有 {own} 个可用节点，选路会优先用它们"
        self.stat_lbl.configure(text=advice)

    def _oneshot_quick_done(self, rep):
        """快筛结论决定要不要继续全量验证。"""
        from core import quickscan
        self._quick_scan_report(rep)
        if rep.get("verdict") in (quickscan.VERDICT_OK, quickscan.VERDICT_HTTP_ONLY):
            self._oneshot_phase = "check"
            self._check_with_callback(self._oneshot_after_check)
            return
        self._set_busy(False)
        if sum(1 for p in self.proxies if store.usable(p)):
            # 池子里本来就有可用节点（之前的订阅/存量），不用重验也能直接用
            self._oneshot_after_check()
            return
        ui_notify.warn(
            "免费池当前不可用",
            rep.get("advice", "") +
            "\n\n下一步（二选一）：\n"
            "· 首页「订阅导入」粘贴自己的订阅地址，之后快速开始会优先用它\n"
            "· 换一批加密源（ss/vmess/vless/trojan），再点「全部重测」")

    def _check_with_callback(self, cb, targets=None):
        targets = list(targets if targets is not None else self.proxies)
        if not targets:
            self._set_busy(False)
            return
        self.prog_bar["maximum"] = len(targets)
        self.prog_bar["value"] = 0
        alive0 = sum(1 for p in self.proxies if store.usable(p))

        def work():
            try:
                def on_done(p, done, total):
                    try:
                        self.root.after(0, lambda d=done, t=total: self._check_one_done(d, t))
                    except Exception:
                        pass
                checker.check_batch(targets, on_done=on_done)
                try:
                    self.root.after(0, lambda: self._oneshot_check_done(alive0, cb))
                except Exception:
                    self._ui_async(self._set_busy, False)
            except Exception as e:
                try:
                    self.root.after(0, lambda err=e: self._check_error(err))
                except Exception:
                    self._ui_async(self._set_busy, False)

        threading.Thread(target=work, daemon=True).start()

    def _oneshot_check_done(self, alive0, cb):
        try:
            self._force_save()
            self._refresh_table()
            alive = sum(1 for p in self.proxies if store.usable(p))
            store.save_snapshot(self.proxies)
            self.prog_lbl.configure(text=f"验证完成 · 可用 {alive}")
            cb()
        except Exception as e:
            self._set_busy(False)
            ui_notify.error("操作没有完成", _plain_reason(e))

    def _oneshot_after_check(self, reused=None):
        alive = sum(1 for p in self.proxies if store.usable(p))
        if alive:
            store.save_snapshot(self.proxies)
        self._set_busy(False)
        if not self.server and alive > 0:
            self._start_server()
        pending = getattr(self, "_pending_open", "")
        if alive and self.server:
            from core import selection
            locked = self.server.rotator.locked_proxy()
            if locked is not None and store.usable(locked):
                # 显式锁定优先：快速开始只把出口真正切过去，不替用户改主意
                selection.lock_to(self.server, locked, verify=False)
            else:
                node = self.server.rotator.lock_best_https()
                if node:
                    # 这里在 UI 线程上。切内核要等最多 6 秒，同步做的话
                    # 这几秒里整个窗口是死的（Windows 会加「未响应」）。
                    threading.Thread(target=self._engine_apply_blocking, args=(node,),
                                     name="engine-apply", daemon=True).start()
                    if locked is not None:
                        self.status.set(
                            "keepalive",
                            f"锁定的 {locked.get('ip')}:{locked.get('port')} 已不可用，"
                            f"改用 {node.get('ip')}:{node.get('port')}")
        if pending:
            self._pending_open = ""
            if alive:
                self._finish_open(pending)
                return
        # 快速开始的终点是「浏览器能上网」，不是「端口上有人听」：
        # 只起监听不接系统代理，等于把最后一步留给用户自己猜。
        connected, conn_msg = (False, "没有可用出口")
        if alive:
            connected, conn_msg = self._ensure_online()
            self.status.set("keepalive", conn_msg)
        msg = "快速开始完成\n\n"
        if reused:
            msg += f"复用 {reused[1]} 的可用节点快照 {reused[0]} 个，未重新抓取\n"
        msg += f"可用节点：{alive} 个\n"
        msg += conn_msg if connected else f"未接通：{conn_msg}"
        ui_notify.info("快速开始", msg)

    # ---------------- 诊断面板 ----------------
    def _open_diagnostic(self):
        dlg = tk.Toplevel(self.root)
        dlg.title("连通性诊断")
        dlg.configure(bg=theme.COLOR_BG)
        dlg.transient(self.root)
        dlg.geometry(f"640x640+{self.root.winfo_rootx()+40}+{self.root.winfo_rooty()+40}")

        wrap = tk.Frame(dlg, bg=theme.COLOR_BG, padx=20, pady=18)
        wrap.pack(fill="both", expand=True)
        tk.Label(wrap, text="连通性诊断", bg=theme.COLOR_BG, fg=theme.COLOR_TEXT,
                 font=(FONT_FAMILY, 13, "bold")).pack(anchor="w")
        tk.Label(wrap, text="第 1 节先证明出口能不能打开网站，其余逐项排查 · 给出修复建议",
                 bg=theme.COLOR_BG, fg=theme.COLOR_TEXT_MUTED,
                 font=(FONT_FAMILY, FONT_SIZE - 1)).pack(anchor="w", pady=(2, 12))

        log_wrap = tk.Frame(wrap, bg=theme.COLOR_CARD, highlightbackground=theme.COLOR_BORDER_STRONG,
                            highlightthickness=px(1))
        log_wrap.pack(fill="both", expand=True)
        log = tk.Text(log_wrap, bg=theme.COLOR_CARD, fg=theme.COLOR_TEXT,
                      font=(FONT_FAMILY, FONT_SIZE - 1),
                      relief="flat", wrap="word", padx=14, pady=12,
                      spacing1=3, spacing3=3)
        log.pack(side="left", fill="both", expand=True)
        apply_text_tags(log)
        vsb = ttk.Scrollbar(log_wrap, orient="vertical", command=log.yview)
        log.configure(yscrollcommand=vsb.set, state="disabled")
        vsb.pack(side="right", fill="y")
        dlg._log = log

        btns = tk.Frame(wrap, bg=theme.COLOR_BG)
        btns.pack(fill="x", pady=(14, 0))
        tip = tk.Label(btns, text="", bg=theme.COLOR_BG, fg=theme.COLOR_PRIMARY,
                       font=(FONT_FAMILY, FONT_SIZE))
        tip.pack(side="left")
        save_btn = RoundedButton(btns, "保存报告", kind="ghost",
                                 command=lambda: self._save_diagnostic_report(dlg))
        save_btn.pack(side="right", padx=(0, 6))
        run_btn = RoundedButton(btns, "开始诊断",
                                command=lambda: self._run_diagnostic(dlg, run_btn, tip))
        run_btn.pack(side="right")

        # 打开后自动开始
        after_alive(dlg, 200, lambda: self._run_diagnostic(dlg, run_btn, tip))

    def _save_diagnostic_report(self, dlg):
        """把出口自检结果落成 JSON：用户能拿它去反馈「到底哪一步不通」。"""
        rep = getattr(self, "_last_egress", None)
        if rep is None:
            ui_notify.info("还没有结果", "先点「开始诊断」，跑完再保存。", parent=dlg)
            return
        import json
        path = filedialog.asksaveasfilename(
            parent=dlg, title="保存诊断报告", defaultextension=".json",
            initialfile=time.strftime("relay-egress-%Y%m%d-%H%M%S.json"),
            filetypes=[("JSON", "*.json")])
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(rep.to_dict(), f, ensure_ascii=False, indent=2)
        except OSError as exc:
            ui_notify.error("保存失败", str(exc), parent=dlg)
            return
        ui_notify.info("已保存", path, parent=dlg)

    def _run_diagnostic(self, dlg, btn, tip_lbl):
        """诊断全部在后台线程跑，主线程只负责把结果贴到日志里。

        为什么必须这样：出口自检要真的拉 4 个网站首页，最坏十几秒；
        同步跑会把窗口冻住，用户以为软件死了，这正是「专业」与「能用」的分界。
        """
        if not alive(dlg):
            return                      # 窗口在自动开始的 200ms 内被关掉了
        btn.set_text("诊断中…")
        btn.configure_state("disabled")
        tip_lbl.configure(text="")
        log = dlg._log
        log.configure(state="normal"); log.delete("1.0", "end"); log.configure(state="disabled")

        q: "queue.Queue" = queue.Queue()
        stop = threading.Event()

        def pump():
            # 用户随时会关掉诊断窗：窗口没了就别再动 log，也不要再排下一轮，
            # 否则线程收尾时去 configure 已销毁的控件就是 TclError。
            if not alive(dlg) or not alive(log):
                stop.set()
                return
            while True:
                try:
                    line, tag = q.get_nowait()
                except queue.Empty:
                    break
                log.configure(state="normal")
                log.insert("end", line + "\n", tag) if tag else log.insert("end", line + "\n")
                log.see("end")
                log.configure(state="disabled")
            if not stop.is_set():
                after_alive(dlg, 80, pump)

        def post(line, tag=None): q.put((line, tag))
        def write(line, tag=None): post(line, tag)
        def ok(t): post(f"  通过 · {t}", "pass")
        def bad(t): post(f"  ○ {t}", "fail")
        def w(t): post(f"  {t}", "warn")

        def work():
            try:
                self._diagnostic_body(write, ok, bad, w, post)
            except Exception as exc:
                post(f"  诊断中断：{type(exc).__name__}: {exc}", "fail")
            finally:
                stop.set()

                def _finish():
                    # 窗口已关：什么都不做（诊断结果已经没人要看）
                    if not alive(dlg):
                        return
                    btn.set_text("重新诊断")
                    btn.configure_state("normal")
                    if alive(tip_lbl):
                        tip_lbl.configure(text="诊断完成")

                after_alive(dlg, 0, _finish)

        pump()
        threading.Thread(target=work, daemon=True).start()

    def _diagnostic_body(self, write, ok, bad, w, post):
        """七节诊断：第 1 节出口自检（真实页面），第 2~6 节本地逐项排查，
        第 7 节把「被兜底吞掉的错误」摆出来，第 8 节交代「上次退出干不干净」
       ，否则功能坏了只剩「数字不动」，退出漏了只剩「文件夹正在使用」。"""
        import socket, time

        # === 1 / 6 · 出口自检：现在这个出口到底能不能打开网站 ===
        write("")
        write("1/8 出口自检（经本软件真实访问网站）", "h")
        # 先交代「浏览器现在到底经不经过本软件」：没接管系统代理时，
        # 页面能打开只能说明本机直连或页面早就在缓存里，与本软件无关。
        if getattr(self.sys_proxy_mgr, "is_applied", False):
            ok("系统代理：开 · 浏览器请求会经过本软件")
        else:
            w("系统代理：关 · 浏览器此刻是直连，网页能不能开与本软件无关")
            w("要让它走本软件，点「启动本地代理」或「快速开始」")
        if not (self.server and getattr(self.server, "_running", False)):
            w("本地代理未运行，跳过出口自检")
            w("先点「启动本地代理」，再点「重新诊断」")
        else:
            from core import egress as egress_mod
            rep = egress_mod.verify_live(self.server, timeout=20)
            self._last_egress = rep
            for item in rep.items:
                (ok if item.ok else bad)(item.line())
            (ok if rep.ok else bad)(rep.conclusion())
            if not rep.ok:
                w(rep.advice())
            write(f"  耗时 {rep.elapsed:.2f}s · 代理 {rep.proxy}", "dim")

        # === 2 / 6 ===

        # === 5 项检查 ===
        write("")
        write("2/8 本地代理端口检查", "h")
        host = self.settings["local_host"]
        port = self.settings["local_port"]
        if self.server and self.server._running:
            ok(f"本地代理服务运行中 · {host}:{port}")
        else:
            s = None
            try:
                s = socket.socket(); s.settimeout(2)
                s.connect((host, port)); s.close()
                ok(f"端口 {host}:{port} 有程序在监听（但非本软件实例）")
                w("本软件代理未在本界面启动，其他程序占了该端口，需关抢占程序或换端口")
            except Exception:
                alive_now = sum(1 for p in self.proxies if store.usable(p))
                if alive_now == 0:
                    bad(f"本地代理未启动 · 端口 {host}:{port} 上没有监听")
                    w("没有可用出口时不会先起监听（起了也只能回 502）")
                    w("先「抓取节点」再「全部重测」，测出可用节点后会自动起监听")
                else:
                    bad(f"端口 {host}:{port} 未被占用，需先点「启动本地代理」")

        write("")
        write("3/8 可用节点检查", "h")
        alive_cnt = sum(1 for p in self.proxies if store.usable(p))
        if alive_cnt > 0:
            ok(f"可用节点：{alive_cnt} / {len(self.proxies)}")
            cur = self.rotator.current()
            if cur:
                ok(f"当前出口：{cur['ip']}:{cur['port']} ({cur['protocol']}, {cur.get('latency_ms',0)}ms)"
                   + (" · 锁定中" if self.rotator.is_locked() else ""))
                if self.rotator.is_locked() and cur.get("speed_kbps", 0) < 10:
                    w(f"锁定的代理速度仅 {cur.get('speed_kbps',0):.1f} KB/s，可能打不开网页")
                    w("建议：右键解锁，让软件自动切换其他节点")
            else:
                w("还未选中出口，软件会在第一个请求时自动选")
        else:
            bad("可用节点为 0")
            w("必须先点「抓取节点」再「全部重测」，拿到可用节点后才能用")

        write("")
        write("4/8 本机能直连外网吗？（判断是否需用代理）", "h")
        try:
            s = socket.create_connection(("8.8.8.8", 53), timeout=5)
            s.close()
            ok("能 ping 到 8.8.8.8 · 本机外网可达（但不代表能访问 YouTube/Google）")
        except Exception as e:
            w(f"无法直接连 8.8.8.8:53（{e}）· 本机外网可能受限，必须靠代理")

        write("")
        write("5/8 用当前出口节点尝试访问 Google", "h")
        cur = self.rotator.pick() if self.rotator.current() is None else self.rotator.current()
        if not cur:
            bad("没有可测的出口")
        else:
            proto_lbl = proto_label(cur.get("protocol", "http"))
            write(f"  目标：{cur['ip']}:{cur['port']} ({proto_lbl})")
            # 复用 LocalProxyServer 的建立隧道逻辑
            from core.local_proxy import LocalProxyServer
            fake_rotator = self.rotator
            probe = LocalProxyServer(fake_rotator, "127.0.0.1", 0)
            proto = cur.get("protocol", "http")
            start = time.time()
            tunnel = None
            try:
                if proto in ("http", "https", "socks4"):
                    tunnel = probe._open_upstream_tunnel(cur, "www.google.com", 443)
                elif proto == "socks5":
                    s = socket.create_connection((cur["ip"], cur["port"]), timeout=12)
                    s.settimeout(15)
                    from core.local_proxy import _socks5_connect
                    if _socks5_connect(s, "www.google.com", 443):
                        tunnel = s
                    else:
                        s.close()
                else:  # 加密协议 ss/vmess/vless/trojan
                    from core.protocols import connect_proxy
                    tunnel = connect_proxy(cur, "www.google.com", 443, timeout=12)
                elapsed = int((time.time() - start) * 1000)
                if tunnel:
                    # 发一个 GET 看能不能拿到响应
                    try:
                        tunnel.sendall(b"GET /generate_204 HTTP/1.0\r\nHost: www.google.com\r\nConnection: close\r\n\r\n")
                        buf = b""
                        tunnel.settimeout(10)
                        try:
                            while True:
                                c = tunnel.recv(4096)
                                if not c: break
                                buf += c
                                if len(buf) > 4096: break
                        except Exception:
                            pass
                        tunnel.close()
                        if buf and b"204" in buf.split(b"\r\n", 1)[0]:
                            ok(f"{Icon.OK_MARK} 成功建立隧道并拿到 Google 204 · 用时 {elapsed}ms")
                        elif buf:
                            head_line = buf.split(b'\r\n', 1)[0][:80]
                            ok(f"隧道建立成功，拿到响应（{len(buf)}B，首行{head_line}） · {elapsed}ms")
                        else:
                            w(f"隧道建立但无响应返回 · {elapsed}ms（节点可能已不稳定）")
                    except Exception as e2:
                        w(f"隧道建立成功但发送 GET 失败：{e2} · {elapsed}ms")
                else:
                    elapsed = int((time.time() - start) * 1000)
                    bad(f"无法通过该代理建立 HTTPS 隧道 · {elapsed}ms")
                    w("建议：验证选中、解锁、换其他节点，或重新抓取验证一批")
            except Exception as e:
                bad(f"异常：{e}")

        write("")
        write("6/8 本机能否连到本地代理端口（模拟浏览器）", "h")
        if not self.server:
            w("本地代理未运行，跳过。建议先启动后再诊断一次")
        else:
            try:
                s = socket.create_connection((host, port), timeout=5)
                s.settimeout(10)
                s.sendall(b"GET /connect-test HTTP/1.1\r\nHost: relay.test\r\nProxy-Connection: close\r\n\r\n")
                try:
                    resp = s.recv(2048)
                except Exception:
                    resp = b""
                s.close()
                if resp:
                    ok(f"本机到 127.0.0.1:{port} 联通，返回 {len(resp)}B")
                    first_line = resp.split(b'\r\n', 1)[0][:120]
                    write(f"    首行：{first_line}", "dim")
                else:
                    w("联通但无响应（正常，该路径会走HTTP逻辑，结果不影响）")
                # 统计栏请求计数校验
                st = self.server.stats
                if st["requests"] > 0:
                    ok(f"浏览器到软件：已有 {st['requests']} 个请求进入")
                    write("    这与状态栏是同一笔账，可直接相加核对：" + _traffic_line(st), "dim")
                else:
                    w(f"软件启动后请求数为 0，浏览器代理可能没设到 {host}:{port}")
                    w("  修：Chrome 选项 - 系统 - 代理设置，地址和端口都填对")
                    w("  修：或装 SwitchyOmega，新建情景 HTTP {host}:{port} 并启用")
            except Exception as e:
                bad(f"连不上本地代理 {host}:{port}：{e}")
                w("确认代理已启动；如端口冲突去「设置」换端口")

        write("")
        write("7/8 内部失败记录（被兜底吞掉的错误）", "h")
        # 为什么要给用户看这个：界面上「数字不动」「整列未测得」这类现象，
        # 原因全在兜底里被吞掉了。这里把最近的记录原样贴出来，报问题的时候不用猜。
        from core import errlog
        _items = errlog.recent(6)
        if not _items:
            ok("没有记录：近期没有被吞掉的异常")
        else:
            _sum = errlog.summary()
            w(f"共 {_sum['total']} 次 · 保留 {_sum['kept']} 条 · 最近 {_sum['last_at']}")
            for _it in _items:
                _cnt = int(_it.get("count") or 1)
                write(f"  · {_it['at']}  {_it['where']}  {_it['kind']}: {_it['message']}"
                      + (f"（重复 {_cnt} 次）" if _cnt > 1 else ""), "dim")
            write(f"  完整日志：{_sum['log_file']}", "dim")

        write("")
        write("8/8 上次退出是否干净（进程有没有留下）", "h")
        # 「点了退出，文件夹却删不掉」的全部答案在这里：退出时的每一步、
        # 有没有残留的内核进程，都写进了 last_exit.json。
        from core import exitclean, proc as _proc
        _rep = exitclean.last()
        if not _rep:
            w("还没有退出记录（本次启动后尚未退出过）")
        else:
            (ok if _rep.get("clean") else bad)(exitclean.summary_line(_rep))
            for _r in (_rep.get("steps") or []):
                if not _r.get("ok"):
                    bad(f"{_r.get('step')}：{_r.get('error') or '未完成'}")
                else:
                    write(f"  · {_r.get('step')}  {_r.get('ms')}ms", "dim")
            if _rep.get("leftover"):
                w(f"仍有内核进程占用安装目录：{_rep['leftover']}（可用 --cleanup 清理）")
        _live = _proc.strays(name="sing-box", prefix=app_base())
        if _live:
            bad(f"此刻本目录下还有内核进程在跑：{[x['pid'] for x in _live]}")
        else:
            write("  本目录当前没有残留内核进程", "dim")

        write("")
        write("-" * 56, "dim")
        write("快速修复建议（按优先级）：", "h")
        from core import egress as egress_mod
        _running = bool(self.server and self.server._running)
        _steps = egress_mod.advice_for(
            alive_cnt,
            float((cur or {}).get("speed_kbps", 0) or 0),
            proxy_running=_running,
            proxy_addr=f"{host}:{port}",
        )
        for _i, _step in enumerate(_steps, 1):
            write(f"  {_i}. {_step}", "warn")

        write("")
        write("【结论】", "h")
        rep = getattr(self, "_last_egress", None)
        if rep is not None:
            (ok if rep.ok else bad)(f"出口：{rep.conclusion()}")
            write(f"  通过 {rep.passed_text} · 见第 1 节明细", "dim")
        else:
            w("出口自检未执行（本地代理未运行）")

    # ---------------- 本地代理服务器 ----------------
    def _on_toggle_server(self):
        if self.server:
            self._stop_server()
            self.status.set("local", "系统代理：关 · 流量直连")
            self.status.set("keepalive", "本地代理已停止 · 浏览器直连")
            return
        ok, msg = self._ensure_online()
        self.status.set("keepalive", msg)

    def _ensure_online(self) -> tuple[bool, str]:
        """接通 = 本地代理在跑 + 有可用出口 + 系统代理指向它。返回 (成功, 一句实话)。

        「启动本地代理」以前只起监听、不接系统代理，浏览器根本不经过它，
        用户看到的是「显示运行中，网页还是打不开」；「右键锁定」也只在监听已经
        在跑时才真的生效，代理停着的时候只改了一个指针却回一句「已锁定」。
        所有「让我能上网」的入口（启动本地代理 / 快速开始 / 锁定节点）统一走这一条。
        """
        # 先看出口再看监听：没有可用节点时起监听只是占端口，
        # 每个请求都只能回 502，那个「运行中」没有任何价值。
        alive = sum(1 for p in self.proxies if store.usable(p))
        if alive == 0:
            self.status.set_dot(theme.COLOR_TEXT_FAINT)
            self.status.set("local", "本地代理 待启动 · 无可用出口")
            return False, "没有可用出口：先抓取节点并验证"
        if not self.server or not getattr(self.server, "_running", False):
            self._start_server()
        if not self.server or not getattr(self.server, "_running", False):
            return False, (f"本地代理没起来（{self.settings['local_host']}:"
                           f"{self.settings['local_port']}）")
        host = self.server.client_host()
        port = int(self.server.port)
        if not self.sys_proxy_mgr.is_applied:
            if not self.sys_proxy_mgr.enable(host, port):
                return False, f"系统代理没接上（{host}:{port}）"
            self._update_sys_proxy_btn()
        self.status.set("local", f"系统代理：开 · 所有程序走 {host}:{port}")
        return True, f"已接通 · 系统代理 {host}:{port} · 浏览器直接打开即可"

    def _start_server(self):
        host = self.settings["local_host"]
        port = self.settings["local_port"]
        # 先把上次的选路恢复回来（锁定 / 最快），再起服务
        runtime_state.apply(self.rotator, self.proxies,
                            logger=lambda m: self.prog_lbl.configure(text=m))
        try:
            self.server = LocalProxyServer(self.rotator, host, port,
                                           auth_token=self.settings.get("auth_token", ""),
                                           rule_engine=self.rule_engine,
                                           privacy_mode=runtime_state.get_privacy())
            # 站点打不开时自动换出口：用户只管点，不管配置
            self.server.on_egress_fail = self._on_egress_fail
            self.server.start()
        except PermissionError as e:
            # 绑了局域网地址却没口令：这不是"端口被占用"，别让用户去改端口
            ui_notify.error("启动失败", str(e))
            self.server = None
            return
        except OSError as e:
            ui_notify.error("启动失败", f"端口 {port} 可能被占用\n{e}")
            self.server = None
            return
        # 上次锁定的节点：启动时只恢复了 rotator 指针，内核还停在别处。
        # 这里补上"锁了就走它"，不可用则自动解除，绝不让用户顶着死节点以为在加速。
        if self.rotator.is_locked():
            def _adopt():
                from core import selection
                try:
                    _, detail = selection.adopt_existing_lock(self.server)
                except Exception as exc:  # noqa: BLE001
                    detail = f"恢复锁定失败：{exc.__class__.__name__}"
                def back():
                    self._update_status_bar()
                    self._update_home_overview()
                    if detail:
                        self.status.set("keepalive", detail)
                try:
                    self.root.after(0, back)
                except Exception:
                    pass
            threading.Thread(target=_adopt, daemon=True, name="adopt-lock").start()
        # 控制台：同一端口挂 /ui（页面）与 /api/*（接口），无需额外监听
        try:
            from console.api import build_default_app
            self.console_app = build_default_app(
                proxy_server=self.server,
                hooks={
                    "fetch": lambda sources, on_progress=None: __import__(
                        "core.fetcher", fromlist=["fetch_all"]).fetch_all(
                        sources, on_progress=on_progress, **self._fetch_limits()),
                    "sources": lambda: self.sources,
                    "check": lambda proxies, on_done=None: __import__(
                        "core.checker", fromlist=["check_batch"]).check_batch(
                        proxies, on_done=on_done),
                },
            )
            # /go 决定要不要把浏览器放回原站，需要知道系统代理是否被接管
            self.console_app.system_proxy = self.sys_proxy_mgr
            self.server.console = self.console_app
        except Exception as e:  # 控制台坏掉不影响代理主功能
            self.console_app = None
            print(f"[console] attach failed: {e}")
        self._sync_action_states()
        self.status.set_dot(theme.COLOR_GOOD)
        self.status.set("local", f"本地代理 {host}:{port} 运行中")
        self._start_watchdog()

    def _open_console(self):
        """在浏览器打开本地控制台（与代理共用端口，无需另开服务）。

        控制台不只是「代理的看板」：节点库、公开源、订阅、设置、诊断都在里面，
        一个节点都没验证通过的时候它照样有价值。所以这里不再要求先有可用出口：
        没有监听就把监听拉起来（只起本地端口，不接管系统代理、不改任何网络设置），
        打开页面照常，页内自己显示「可用 0」。
        """
        import webbrowser
        running = bool(self.server and getattr(self.server, "_running", False))
        if not running:
            self._start_server()
            running = bool(self.server and getattr(self.server, "_running", False))
        if not running:
            ui_notify.error("控制台", f"本地端口 {self.settings.get('local_port')} 没能监听，"
                                     "可能是端口被占用，换一个端口再试。")
            return
        host = netinfo.connect_host(self.settings.get("local_host"), self.server.client_host())
        url = f"http://{host}:{self.server.port}/"
        alive = sum(1 for p in self.proxies if store.usable(p))
        if alive:
            self.status.set("local", f"控制台 {url}")
        else:
            self.status.set_dot(theme.COLOR_WARN)
            self.status.set("local", f"控制台 {url} · 本地代理已监听，暂无可用出口")
        webbrowser.open(url)

    def _start_watchdog(self):
        """窗口最小化/隐藏都不影响它：独立线程，按固定节奏做四项体检。"""
        from core.keepalive import Watchdog
        self.watchdog = Watchdog(server=self.server, system_proxy=self.sys_proxy_mgr,
                                 rotator=self.rotator, interval=20.0,
                                 on_event=lambda lvl, msg: self.status.set("keepalive", msg))
        self.watchdog.start()

    def _stop_watchdog(self):
        wd = getattr(self, "watchdog", None)
        if wd is not None:
            wd.stop()
            self.watchdog = None

    # ---------------- 外接内核（sing-box） ----------------
    def _engine_apply_blocking(self, node, timeout: float = 6.0) -> bool:
        """把内核出站切到指定节点，并等到它真的生效（同步版，只能在后台线程调）。

        刚锁定新节点时内核 socket 还指着旧节点，立刻按浏览器视角自检必然失败，
        看起来像「换了节点照样打不开」，所以要等 engine_alive()。

        线程约束：内部要等最多 timeout 秒，绝不能在 Tk 主线程调用；
        多个线程同时要求换出口时靠 _engine_lock 串行，后到的复用前一个的结果。
        """
        try:
            from core.engine import ENGINE
        except Exception:
            return False
        if not node or not self.server or not getattr(ENGINE, "binary", ""):
            return False
        key = self._engine_key_of(node)
        if key and key == self._engine_key and self.server.engine_alive():
            return True
        try:
            self._engine_lock.acquire(timeout=timeout)
        except Exception:
            return False
        try:
            # 拿到锁之后再判一次：等锁期间另一个线程可能已经切好
            if key and key == self._engine_key and self.server.engine_alive():
                return True
            return self._engine_start_locked(node, timeout)
        finally:
            try:
                self._engine_lock.release()
            except RuntimeError:
                pass

    @staticmethod
    def _engine_key_of(node) -> str:
        return "%s://%s:%s" % (node.get("protocol"), node.get("ip"), node.get("port"))

    def _engine_start_locked(self, node, timeout: float = 6.0) -> bool:
        from core.engine import ENGINE
        try:
            st = ENGINE.start(node)
        except Exception:
            return False
        if not (st.running and st.socks):
            self.server.set_engine(None)
            return False
        host, port = st.socks.split(":")
        self.server.set_engine((host, int(port)))
        self._engine_key = self._engine_key_of(node)
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.server.engine_alive():
                return True
            time.sleep(0.15)
        return False

    def _stop_server(self):
        self._stop_watchdog()
        # 先关系统代理（如果开着）
        if self.sys_proxy_mgr.is_applied:
            self.sys_proxy_mgr.emergency_restore()
            self._update_sys_proxy_btn()
        if self.server:
            self.server.stop()
            self.server = None
        # 内核跟着停：本地代理都关了，sing-box 留着只是白占内存和一个 exe 句柄。
        # 不停它的话，用户「关掉代理」之后安装目录依然被锁着，紧接着的覆盖安装
        # 就会失败，这正是「关了就删不掉」的来源之一。
        try:
            from core.engine import ENGINE
            ENGINE.stop()
        except Exception:
            pass
        self._engine_key = ""
        self._sync_action_states()
        self.status.set_dot(theme.COLOR_TEXT_FAINT)
        self.status.set("local", f"本地代理 {self.settings['local_host']}:{self.settings['local_port']} 未运行")

    def _on_toggle_system_proxy(self):
        """系统代理开关：一个按钮做完两步，用户不需要知道"端口上得先有人听"。

        为什么会有顺序：系统代理干的事就是把 Windows 系统代理指向
        `127.0.0.1:port`。这个端口要是没人监听，所有程序的请求就会打到死端口、
        直接被拒，全机断网。所以「先有本地代理，再改系统代理」不是多余的规矩，
        而是这件事本身的物理前提（Clash / v2rayN 内部也是这个顺序）。

        但前提归前提，**不该让用户自己去凑**：点「系统代理」时先自动起监听、
        确认端口真的能收连接，再接系统代理；任何一步不成就停在这一步、
        在状态行说清楚原因，并且保证系统代理没被改动（不会留下指向死端口的状态）。
        """
        if self.sys_proxy_mgr.is_applied:
            self.sys_proxy_mgr.restore()
            self._update_sys_proxy_btn()
            self.status.set("local", "系统代理：关 · 流量直连")
            self.status.set("keepalive", "浏览器已不再经过本地端口")
            return

        # 开：与「启动本地代理 / 快速开始 / 锁定节点」同一条路径，不另写一份
        self.status.set("keepalive", "正在接管…")
        ok, msg = self._ensure_online()
        self.status.set("keepalive", msg)
        if not ok:
            self.status.set("local", "系统代理：关 · 流量直连")
            self._update_sys_proxy_btn()

    def _on_emergency_restore(self):
        """紧急恢复网络：关闭系统代理 + 恢复原值 + 重置所有相关状态。"""
        if messagebox.askyesno("紧急恢复网络",
            "将立即关闭系统代理并还原原值，所有流量直连。\n\n"
            "是否继续？"):
            self.sys_proxy_mgr.emergency_restore()
            self._update_sys_proxy_btn()
            self.status.set("local", "代理已关闭 · 网络已恢复直连")
            ui_notify.info("已恢复", "系统代理已关闭，网络已恢复直连。\n如仍有问题请手动检查。")

    def _update_sys_proxy_btn(self):
        """系统代理按钮：开=被接管（主色实底），关=没接管（ghost，中性）。

        「开」以前是危险红，读起来像「点一下会出事」；其实它是「已生效」的
        状态标记。危险红留给真正会破坏东西的动作（停止、删除）。
        """
        if self.sys_proxy_mgr.is_applied:
            self.btn_sys_proxy.rebuild("系统代理：开", kind="soft")
        else:
            self.btn_sys_proxy.rebuild("系统代理：关", kind="ghost")
        self._sync_action_states()

    def _fetch_limits(self) -> dict:
        """抓取三限量：并发源数、单源上限、本次总量。

        以前写死在 core/fetcher.py 里，界面上看不见也改不了；现在读「配置 ·
        抓取」里的值，没配就用出厂默认，传给抓取器的永远是这三个数。
        """
        def _pick(key, default):
            try:
                v = int(self.settings.get(key) or default)
            except (TypeError, ValueError):
                return default
            return v if v > 0 else default
        return {
            "workers": _pick("fetch_workers", fetcher.FETCH_WORKERS),
            "per_source": _pick("fetch_per_source", fetcher.MAX_PER_SOURCE),
            "total": _pick("fetch_total", fetcher.MAX_FETCH_RESULTS),
        }

    def _open_prefs(self, dialog_cls, restart_listener: bool = False):
        """打开一个配置域对话框并应用结果。

        字段不跨域，动作也分开：只有「本地代理」域改地址/端口/Token 需要重启，
        选路门槛与自动切换对下一次选路即生效，主题立即整树换肤。
        """
        before = (self.settings.get("local_host"), self.settings.get("local_port"),
                  self.settings.get("auth_token", ""))
        before_theme = theme.name
        dlg = dialog_cls(self.root, self.settings)
        self.root.wait_window(dlg)
        if not dlg.result:
            return
        self.settings.update(dlg.result)
        store.save_settings(self.settings)

        if self.settings.get("theme") and self.settings["theme"] != before_theme:
            theme_service.apply(self.settings["theme"], self.root)

        if hasattr(self, "btn_check"):
            self._sync_check_buttons()

        self.rotator.auto_switch = self.settings.get("auto_switch", True)
        self.rotator.set_quality_gate(
            max_latency_ms=self.settings.get("max_latency_ms", 3000),
            min_speed_kbps=float(self.settings.get("min_speed_kbps", 0) or 0),
        )

        after = (self.settings.get("local_host"), self.settings.get("local_port"),
                 self.settings.get("auth_token", ""))
        if restart_listener and self.server and before != after:
            self._stop_server()
            self._start_server()
        self._update_status_bar()

    def _open_share(self):
        """分发：与 Web 控制台「分发」页同一份实现（core/subserve.py）。"""
        dlg = ShareDialog(self.root, self.settings)
        self.root.wait_window(dlg)

    def _open_subscriptions(self):
        """配置 · 订阅源：已登记订阅的清单、刷新、停用、移除。

        与首页工具栏的「订阅导入」分工：那边是动作（粘贴一次、导一次），
        这边是配置域（订阅登记之后的长期状态），两者不重复。
        """
        dlg = SubscriptionsDialog(self.root, pull=self._pull_feeds,
                                  on_applied=self._apply_feeds)
        self.root.wait_window(dlg)
        if dlg.action == "add":
            self._on_import_subscription()

    def _pull_feeds(self, fids=None):
        """抓取订阅（全部或指定 id），返回 (结果列表, 合并后的节点池)。

        在后台线程里跑：合并只作用于本地副本，回到主线程才写回 self.proxies，
        避免抓取过程中界面读到半合并的列表。失败原因由 feeds 如实写进结果。
        """
        from core import feeds as core_feeds
        box = {"pool": list(self.proxies)}

        class _Pool:
            def add(self, nodes):
                merged, added = store.merge_proxies(box["pool"], nodes)
                box["pool"] = merged
                return added, max(0, len(nodes) - added)

        pool = _Pool()
        if fids:
            feeds = [f for f in core_feeds.load() if f.get("id") in fids]
            results = [core_feeds.refresh_one(f, pool) for f in feeds]
        else:
            results = core_feeds.refresh_all(pool)
        return results, box["pool"]

    def _apply_feeds(self, results, merged):
        """主线程：把刷新结果落盘并刷新节点表。"""
        if merged is not None:
            self.proxies = merged
            self._force_save()
            self._refresh_table()
        ok = len([r for r in results if not r.get("error")])
        self.prog_lbl.configure(text=f"订阅刷新 · 成功 {ok}/{len(results)}")

    def _open_sources(self):
        dlg = SourcesDialog(self.root, self.sources)
        self.root.wait_window(dlg)
        if dlg.result is not None:
            self.sources = dlg.result
            store.save_sources(self.sources)
            ui_notify.info("已保存", f"共 {len(self.sources)} 个公开源")

    # ---------- 键盘快捷键 ----------
    def _bind_shortcuts(self):
        """按 `ui.keymap` 的表把键绑到动作。

        表是唯一真源：换键只改设置里的 `shortcuts`，这里不写任何键名，
        帮助页与设置对话框也从同一张表读，三处不会各说各的。
        """
        self._keys = keymap.load(self.settings)
        handlers = self._shortcut_handlers()
        # 换键时先解旧绑，否则同一次按键会同时触发新旧两个动作
        for seq in getattr(self, "_bound_sequences", ()):
            try:
                self.root.unbind(seq)
            except tk.TclError:
                pass
        bound = []
        for aid, seq in self._keys.items():
            fn = handlers.get(aid)
            if fn is None:
                continue
            try:
                self.root.bind(seq, lambda _e, f=fn: (f(), "break")[1])
                bound.append(seq)
            except tk.TclError:
                continue
        self._bound_sequences = tuple(bound)

    def _shortcut_handlers(self):
        return {
            "recheck_filtered": self._on_recheck_filtered,
            "refetch": lambda: self._on_oneshot(force=True),
            "find_search": self._focus_search,
            "oneshot": lambda: self._on_oneshot(),
            "toggle_lock": self._toggle_lock_shortcut,
            "view_home": lambda: self._switch_view("home"),
            "view_list": lambda: self._switch_view("list"),
            "view_conf": lambda: self._switch_view("conf"),
            "help_shortcuts": self._open_keymap,
            "quit": self.quit_app,
        }

    def _focus_search(self):
        """Ctrl+F：切到节点页并把光标放进搜索框，已输入的内容全选，方便直接改。"""
        self._switch_view("list")
        entry = getattr(self, "search_entry", None)
        if entry is None:
            return
        try:
            entry.focus_set()
            entry.select_range(0, "end")
            entry.icursor("end")
        except tk.TclError:
            pass

    def _toggle_lock_shortcut(self):
        """Ctrl+L：有锁定就解锁，没有锁定就锁当前选中的那一条。"""
        try:
            locked = self.server is not None and self.rotator.is_locked()
        except Exception:
            locked = False
        if locked:
            self._unlock()
        else:
            if not self._selected_indices():
                self.prog_lbl.configure(text="先选中一行，再按 Ctrl+L 锁定")
                return
            self._lock_selected()

    def _open_startup(self):
        """配置页「启动与键盘」：开机自启、启动偏好、全局唤回键、窗口内快捷键。

        每一项都是现场生效并当场读回状态：不设"保存"按钮，因为写注册表、
        注册热键这类动作没法靠一个布尔值"稍后提交"。
        """
        for t in self.root.winfo_children():
            if isinstance(t, tk.Toplevel) and t.title() == "启动与键盘":
                t.deiconify()
                t.focus_force()
                t.lift()
                return
        dlg = StartupDialog(self.root, host=self)
        dlg.focus_force()

    def _open_keymap(self):
        """F1：快捷键一览，可在里面按新键替换。"""
        for t in self.root.winfo_children():
            if isinstance(t, tk.Toplevel) and t.title() == "快捷键":
                t.deiconify()
                t.focus_force()
                t.lift()
                return
        dlg = KeymapDialog(self.root, self._keys)
        self.root.wait_window(dlg)
        if not dlg.result:
            return
        # 反过来也要判：窗口内的键若改到全局键上，全局键会把它抢走，
        # 所以这一项退回原键，其余照改，并把原因说清。
        spec = (self.settings.get("hotkey") or "").strip()
        kept = {}
        if spec:
            from ui.hotkey import tk_sequence
            try:
                want = keymap.canon(tk_sequence(spec))
            except ValueError:
                want = ""
            if want:
                for aid, seq in dlg.result.items():
                    if keymap.canon(seq) == want:
                        kept[aid] = self._keys.get(aid, seq)
        mapping = dict(dlg.result)
        mapping.update(kept)
        keymap.save(self.settings, mapping)
        store.save_settings(self.settings)
        self._bind_shortcuts()
        if kept:
            names = "、".join(keymap.label_of(a) for a in kept)
            self.prog_lbl.configure(
                text=f"已保存；{names} 与全局唤回键冲突，保留原键")
        else:
            self.prog_lbl.configure(text="快捷键已保存并立即生效")

    def _open_help(self):
        """打开帮助 & 用法对话框（常驻入口）。"""
        # 不允许多开：已有 HelpDialog 就聚焦到它
        for t in self.root.winfo_children():
            if isinstance(t, tk.Toplevel) and "帮助" in t.title():
                t.deiconify()
                t.focus_force()
                t.lift()
                return
        HelpDialog(self.root, hotkey_label=self.hotkey_label())
    # ============ 站点级自动换出口 ============
    def _on_egress_fail(self, host: str):
        """代理线程回调：真实网络动作一律交回主线程，别把代理线程拖住。"""
        try:
            self.root.after(0, lambda h=host: self._auto_heal_async(h))
        except Exception:
            pass

    def _auto_heal_async(self, host: str):
        """为「打不开的那个站点」现测现选：谁真能开、谁最快，就锁谁。"""
        if getattr(self, "_healing", False) or not self.proxies:
            return
        if not self.server:
            self._start_server()          # 要有人监听，选出来的出口才有意义
        self._healing = True
        self._heal_host = host
        self.prog_lbl.configure(text=f"{host} 打不开 · 后台正在找能开它的最快节点…")

        def work():
            from core import ready
            url = host if "://" in host else f"https://{host}"
            try:
                rep = ready.find_ready(ready.ReadyBar(url=url, need=1),
                                       workers=store.load_settings().get("probe_workers", 16),
                                       timeout=5, max_probe=240)
            except Exception as exc:
                rep = {"ready": [], "message": f"自动换出口失败：{exc}"}
            try:
                self.root.after(0, lambda r=rep: self._auto_heal_done(host, r))
            except Exception:
                self._healing = False

        threading.Thread(target=work, daemon=True).start()

    def _auto_heal_done(self, host: str, rep: dict):
        self._healing = False
        best = (rep.get("ready") or [None])[0]
        if not best:
            self.prog_lbl.configure(text=rep.get("message") or f"没有能打开 {host} 的节点")
            return
        from core import selection
        selection.lock_to(self.server, best, verify=False)
        self.prog_lbl.configure(
            text=f"已自动换出口：{best.get('ip')}:{best.get('port')}"
                 f"（{host} 实测 {int(best.get('latency_ms') or 0)}ms）· 刷新页面即可")
        self._update_status_bar()
        self._refresh_table()
        self._force_save()

    def _lock_selected(self):
        """锁定选中节点 = 让浏览器走它。验证、切内核、自检一次做完（后台线程）。"""
        idxs = self._selected_indices()
        if not idxs:
            ui_notify.info("提示", "请先选中要锁定的节点")
            return
        p = self.proxies[idxs[0]]
        addr = f"{p.get('ip')}:{p.get('port')}"
        # 锁定等于「让浏览器走这个节点」：本地代理没起、系统代理没接，
        # 光改一个指针是骗人的。先接通，再验证锁的这个真能打开网站。
        online, note = self._ensure_online()
        if not online:
            self.prog_lbl.configure(text=f"没接通：{note}")
            self.status.set("keepalive", note)
            return
        self.prog_lbl.configure(text=f"正在确认 {addr} 能不能打开网站…")

        def work():
            from core import selection
            try:
                ok, detail = selection.lock_to(self.server, p)
            except Exception as exc:  # noqa: BLE001 - 任何异常都要给用户一句白话
                ok, detail = False, f"锁定失败：{exc.__class__.__name__}: {exc}"

            def back():
                if not ok:
                    # 实测打不开就把结论写回节点：列表里这一行会变成「否」。
                    # 之前只弹一个白底系统框，表格仍写着「是」，用户看到的是
                    # 「明明显示可用，点上去说不通」，自相矛盾的界面比报错更糟。
                    try:
                        p["alive"] = False
                        p["https_ok"] = False
                        p["note"] = (detail or "").split("\n")[0][:160]
                        self._force_save()
                    except Exception:
                        pass
                    self._refresh_table()
                self._update_status_bar()
                self._update_home_overview()
                self.prog_lbl.configure(
                    text=(f"已锁定 {addr}" if ok else f"未锁定 {addr}：{detail.split(chr(10))[0][:80]}"))
                if ok:
                    self.status.set("keepalive", detail.split("\n")[0])
                else:
                    # 状态行说清楚两件事：没切过去、原来的出口还在。
                    self.status.set("keepalive",
                                    f"{addr} 用不了（{detail.split(chr(10))[0][:60]}）· 已保持原出口")
            try:
                self.root.after(0, back)
            except Exception:
                pass

        threading.Thread(target=work, daemon=True, name="lock-node").start()

    def _style_menu(self, menu):
        """把一个 tk.Menu 按当前主题上色，全应用唯一口径。

        Windows 上 Tk 的弹出菜单如果不显式给色，会按系统外观画成白底深字，
        在暗色界面里突兀得像另一个程序。所有弹出菜单都从这里取色，
        换肤时也调它，不允许各处手写颜色。

        悬停用「主色浅底 + 主色字」，不用整块高饱和主色铺满：后者在 1x 缩放下
        是一大片亮块夹着深色字，中文笔画细，看上去像糊了一层（用户描述的"花屏"）。
        浅底高亮与按钮、下拉框的悬停态是同一套，视觉上才是一家人。
        """
        try:
            menu.configure(bg=theme.COLOR_CARD, fg=theme.COLOR_TEXT,
                           activebackground=theme.COLOR_PRIMARY_SOFT,
                           activeforeground=theme.COLOR_PRIMARY,
                           disabledforeground=theme.COLOR_TEXT_FAINT,
                           bd=0, relief="flat", borderwidth=0,
                           activeborderwidth=0,
                           selectcolor=theme.COLOR_CARD,
                           font=(FONT_FAMILY, FONT_SIZE))
        except Exception:
            pass
        return menu

    def _unlock(self):
        from core import selection
        selection.unlock(self.server)
        self._update_status_bar()
        self._update_home_overview()
        self.prog_lbl.configure(text="已解锁 · 恢复自动选路")

    def _open_rules(self):
        from ui.dialogs import RulesDialog
        dlg = RulesDialog(self.root,
                          self.settings.get("direct_domains", []),
                          self.settings.get("proxy_domains", []))
        self.root.wait_window(dlg)
        if dlg.result:
            self.settings.update(dlg.result)
            store.save_settings(self.settings)
            self.rule_engine.update(direct_domains=dlg.result["direct_domains"],
                                    proxy_domains=dlg.result["proxy_domains"])
            ui_notify.info("已保存",
                                f"直连 {len(dlg.result['direct_domains'])} 条 / "
                                f"代理 {len(dlg.result['proxy_domains'])} 条\n"
                                f"当前模式：{self.mode_var.get()}")

    def _on_mode_change(self):
        from config import MODE_LABELS
        label = self.mode_var.get()
        # 反查 mode key
        mode = "smart"
        for k, v in MODE_LABELS.items():
            if v == label:
                mode = k
                break
        self.settings["mode"] = mode
        store.save_settings(self.settings)
        self.rule_engine.update(mode=mode)
        # 运行中则热更新服务器规则引擎
        if self.server:
            self.server.rule_engine = self.rule_engine
        self._update_status_bar()

    # ---------------- 导入 / 导出 ----------------
    def _on_import(self):
        path = filedialog.askopenfilename(
            title="导入代理列表",
            filetypes=[("所有支持的格式", "*.json *.csv *.txt"),
                       ("JSON", "*.json"), ("CSV", "*.csv"), ("TXT", "*.txt")])
        if not path:
            return
        try:
            items = store.import_file(path)
        except Exception as e:
            ui_notify.error("导入失败", str(e))
            return
        self.proxies, added = store.merge_proxies(self.proxies, items)
        self._force_save()
        self._refresh_table()
        ui_notify.info("导入完成", f"导入 {len(items)} 个，新增 {added} 个")

    def _on_import_subscription(self):
        """订阅导入：粘贴订阅地址或分享链接 / Base64 订阅内容。

        走 core.feeds.ingest，与 Web / CLI / MCP 同一份逻辑：地址会自动尝试等价入口
        （换协议、去显式端口、补默认端口），失败时把每一步的原因如实回显。
        """
        dlg = SubscriptionDialog(self.root)
        self.root.wait_window(dlg)
        if dlg.result is None:
            return
        urls, text = dlg.result
        self._set_busy(True)
        self.prog_lbl.configure(text="订阅导入中…")

        def work():
            from core import feeds as core_feeds
            items, notes, feeds = [], [], []
            for url in urls:
                rep = core_feeds.ingest(url=url)
                items.extend(rep.get("items") or [])
                if rep.get("feed"):
                    feeds.append(rep["feed"])       # 地址方式导入 = 已登记订阅源
                if rep.get("error"):
                    notes.append(rep["error"])
                elif rep.get("count"):
                    notes.append(f"{rep['count']} 个节点（{rep['format']}）")
            if text.strip():
                rep = core_feeds.ingest(text=text)
                items.extend(rep.get("items") or [])
                if rep.get("error"):
                    notes.append(rep["error"])
            try:
                self.root.after(0, lambda: self._subscription_done(items, notes, feeds))
            except Exception:
                self._ui_async(self._set_busy, False)

        threading.Thread(target=work, daemon=True).start()

    def _subscription_done(self, items, notes=None, feeds=None):
        notes = notes or []
        feeds = feeds or []
        if not items:
            self.prog_lbl.configure(text="订阅导入失败")
            self._set_busy(False)
            detail = "\n".join(notes[-3:]) if notes else "订阅内容里没有可识别的协议。"
            ui_notify.info("订阅导入", "没有取到节点。\n\n" + detail)
            return
        self.proxies, added = store.merge_proxies(self.proxies, items)
        self._force_save()
        self._refresh_table()
        self.prog_lbl.configure(text=f"订阅导入 · 新增 {added}")
        self._set_busy(False)
        # 文案只说做了的事：地址导入才登记订阅源，粘贴内容只是并入节点池
        if feeds:
            tail = (f"订阅已登记：{feeds[0].get('name') or '已登记'}"
                    f"（{len(feeds)} 条），可在「配置 · 订阅源」刷新或停用")
        else:
            tail = ("已并入节点池（已落盘）。粘贴的内容没有地址，无法登记为订阅源；"
                    "要能刷新，请用订阅地址导入")
        total = len(self.proxies)
        ui_notify.info("订阅导入",
                            f"可识别 {len(items)} 条 · 本次新增 {added} 条 · 节点池合计 {total} 条\n"
                            "（订阅里协议不支持或字段不全的条目已跳过）\n"
                            + ("\n".join(notes[:3]) + "\n" if notes else "")
                            + tail)

    def _on_export(self):
        # 奥卡姆剃刀：导出 = 导出当前筛选结果（需要什么就筛什么导出）
        rows = self._filter()
        data = [p for _, p in rows]
        if not data:
            data = self.proxies  # 筛选为空时回退到全部
        label = f"导出 {len(data)} 个节点"
        path = filedialog.asksaveasfilename(
            title=label,
            defaultextension=".json",
            filetypes=[("JSON", "*.json"), ("CSV", "*.csv"), ("TXT ip:port", "*.txt")],
            initialfile="proxies.json",
        )
        if not path:
            return
        try:
            ext = os.path.splitext(path)[1].lower()
            if ext == ".json":
                store.export_json(data, path)
            elif ext == ".csv":
                store.export_csv(data, path)
            else:
                store.export_txt(data, path)
            ui_notify.info("完成", f"已导出 {len(data)} 个到:\n{path}")
        except Exception as e:
            ui_notify.error("导出失败", str(e))

    def _on_export_alive(self):
        # 兼容旧调用（如果还有地方用）
        self._on_export()

    def _export(self, proxies, title):
        if not proxies:
            ui_notify.info("提示", "没有代理可导出")
            return
        path = filedialog.asksaveasfilename(
            title=title,
            defaultextension=".json",
            filetypes=[("JSON", "*.json"), ("CSV", "*.csv"), ("TXT", "*.txt")])
        if not path:
            return
        try:
            ext = os.path.splitext(path)[1].lower()
            if ext == ".json":
                store.export_json(proxies, path)
            elif ext == ".csv":
                store.export_csv(proxies, path)
            else:
                store.export_txt(proxies, path)
        except Exception as e:
            ui_notify.error("导出失败", str(e))
            return
        ui_notify.info("导出完成", f"已导出 {len(proxies)} 个节点\n{path}")

    # ---------------- 删除 ----------------
    def _on_delete(self):
        idxs = sorted(set(self._selected_indices()), reverse=True)
        if not idxs:
            return
        if not messagebox.askyesno("确认", f"删除选中的 {len(idxs)} 个节点？"):
            return
        for i in idxs:
            if 0 <= i < len(self.proxies):
                self.proxies.pop(i)
        self._force_save()
        self._refresh_table()

    def _on_clear_dead(self):
        """清理失效：删已判定不能用的节点。

        桌面这一端没有逐节点的失败计数，「失效」按验证结论算：仅 HTTP、证书异常、
        已判定连不上。未检测过的一律保留（还没测过不等于不能用），已选中/已锁定的
        也保留（用户选它是有意的，删了会连带解开出口）。删除前把条数与规则一起说出来。
        """
        locked_key = ""
        if self.rotator.is_locked() and self.rotator.locked_proxy():
            locked_key = runtime_state.node_key(self.rotator.locked_proxy())
        keep = lambda p: (store.usable(p) or not p.get("last_check")
                          or (locked_key and runtime_state.node_key(p) == locked_key))
        victims = [p for p in self.proxies if not keep(p)]
        if not victims:
            ui_notify.info("清理失效", "没有已判定不能用的节点")
            return
        detail = f"将删除已判定不能用的 {len(victims)} 个节点（仅 HTTP、证书异常、连不上），删后剩 {len(self.proxies) - len(victims)} 个。"
        if not messagebox.askyesno("清理失效", detail + "\n未检测过的节点会保留。"):
            return
        self.proxies = [p for p in self.proxies if keep(p)]
        self._force_save()
        self._refresh_table()
        ui_notify.info("清理完成", f"删除失效 {len(victims)} 个，剩 {len(self.proxies)} 个")

    # ---------------- 右键 / 双击 ----------------
    def _on_right_click(self, event):
        row = self.tree.identify_row(event.y)
        if row:
            if row not in self.tree.selection():
                self.tree.selection_set(row)
            # 按锁定状态启停「恢复自动选路」。必须用索引：按文案找时，文案一改
            # （「解除锁定（回到自动）」→「恢复自动选路」）就抛 TclError，
            # 整个右键菜单不弹，用户看到的就是「右键功能没了」。
            locked = self.rotator.is_locked()
            try:
                self.menu.entryconfigure(MENU_ITEM_RESTORE,
                                         state="normal" if locked else "disabled")
            except Exception:  # noqa: BLE001 - 菜单项缺失不该连累弹菜单
                pass
            self.menu.tk_popup(event.x_root, event.y_root)

    def _on_double_click(self, event):
        """双击的含义按「点在哪」分三种，别混成一个动作。

        - 行上：锁定此节点（与右键「锁定此节点」同一件事，不留第二套行为）；
        - 表头：反向排序（表头单击已能排序，双击是同一个意思的快捷版）；
        - 列分隔线上：该列按内容自适应宽度（面板里其他表也是这样）。

        以前不分区，双击表头也走「锁定选中节点」，于是弹「请先选中要锁定的
        节点」，用户以为表格坏了，其实只是双击落错了地方。
        """
        region = self.tree.identify_region(event.x, event.y)
        if region == "separator":
            self._fit_column_to_content(self._col_at(event.x))
            return
        if region == "heading":
            col = self._col_at(event.x)
            if col in SORTABLE:
                self._on_sort(col)
            return
        if region != "cell":
            return
        self._lock_selected()

    def _col_at(self, x):
        """像素 x 落在哪一列，返回列名（识别不到返回空串）。"""
        ident = self.tree.identify_column(x)  # "#3"
        try:
            return self.tree["columns"][int(ident.lstrip("#")) - 1]
        except (ValueError, IndexError):
            return ""

    def _fit_column_to_content(self, col):
        """双击列分隔线：该列宽度贴到最长内容（表头与数据一起算，留 24px 余量）。"""
        if not col:
            return
        try:
            font = tkfont.nametofont(ttk.Style().lookup("Treeview", "font") or "TkDefaultFont")
        except Exception:  # noqa: BLE001
            font = tkfont.nametofont("TkDefaultFont")
        widest = font.measure(COL_HEADERS.get(col, col))
        for iid in self.tree.get_children():
            val = self.tree.set(iid, col)
            if val:
                widest = max(widest, font.measure(str(val)))
        width = min(420, max(COL_MIN.get(col, 40), widest + 24))
        try:
            self.tree.column(col, width=width, minwidth=COL_MIN.get(col, 40))
        except tk.TclError:
            return
        if not hasattr(self, "_col_user"):
            self._col_user = {}
        self._col_user[col] = width
        try:
            session.update(columns=dict(self._col_user))
        except Exception:  # noqa: BLE001
            pass
        self._hide_col_guide()

    def _copy_selected(self):
        idxs = self._selected_indices()
        if not idxs:
            return
        p = self.proxies[idxs[0]]
        self.root.clipboard_clear()
        self.root.clipboard_append(f"{p['ip']}:{p['port']}")
        self.prog_lbl.configure(text=f"已复制 {p['ip']}:{p['port']}")

    # ---------------- 状态栏 ----------------
    def _update_status_bar(self):
        """底部只放"现在是什么状态"，不放重复信息、不留被窗口裁掉的残句。

        模式在顶栏已经有一个下拉，这里再说一遍只会挤掉更有用的字段；但「直连」
        是个会让人以为"已经在加速"的危险状态，必须在这里说清后果。
        """
        host = self.settings["local_host"]
        port = self.settings["local_port"]
        mode = self.settings.get("mode", "smart")
        if self.server:
            extra = "" if mode != "direct" else " · 直连模式（浏览器不走代理）"
            self.status.set("local", f"本地代理 {host}:{port} 运行中{extra}")
            self.status.set_dot(theme.COLOR_GOOD if mode != "direct" else theme.COLOR_WARN)
        else:
            self.status.set("local", f"本地代理 {host}:{port} 未运行")
            self.status.set_dot(theme.COLOR_TEXT_FAINT)
        cur = self.rotator.current()
        if cur:
            lock_tag = " · 已锁定" if self.rotator.is_locked() else ""
            self.status.set("upstream",
                            f"出口 {_mid(cur['ip'], 24)}:{cur['port']} · "
                            f"{cur['protocol']} · {int(cur.get('latency_ms') or 0)}ms{lock_tag}")
        else:
            self.status.set("upstream", "当前出口 无")
        self._update_count()

    def _update_home_overview(self):
        """HOME 视图总览：状态点 + 名称 + 数值，三行对齐。"""
        if not hasattr(self, "home_local_lbl"):
            return
        host = self.settings["local_host"]
        port = self.settings["local_port"]
        rows = self._over_rows
        if self.server:
            rows["本地代理"][0].configure(text="●", fg=theme.COLOR_GOOD)
            rows["本地代理"][1].configure(text=f"{host}:{port} · 运行中", fg=theme.COLOR_TEXT)
        else:
            rows["本地代理"][0].configure(text="○", fg=theme.COLOR_TEXT_FAINT)
            rows["本地代理"][1].configure(text=f"{host}:{port} · 未运行", fg=theme.COLOR_TEXT_MUTED)
        cur = self.rotator.current()
        if cur:
            lock_tag = " · 已锁定" if self.rotator.is_locked() else ""
            rows["当前出口"][0].configure(text="●", fg=theme.COLOR_GOOD)
            rows["当前出口"][1].configure(
                text=f"{cur['ip']}:{cur['port']} · {cur['protocol']} · "
                     f"{cur.get('latency_ms', 0)}ms{lock_tag}", fg=theme.COLOR_TEXT)
        else:
            rows["当前出口"][0].configure(text="○", fg=theme.COLOR_TEXT_FAINT)
            rows["当前出口"][1].configure(text="尚未选中 · 等待验证出可用节点",
                                          fg=theme.COLOR_TEXT_FAINT)
        alive = sum(1 for p in self.proxies if store.usable(p))
        if self.server:
            st = self.server.stats
            text = _traffic_line(st)
            rows["流量统计"][0].configure(text="●", fg=theme.COLOR_TEXT_MUTED)
        else:
            text = f"共 {len(self.proxies):,} 条 · 可用 {alive} · 本地代理未运行"
            rows["流量统计"][0].configure(text="○", fg=theme.COLOR_TEXT_FAINT)
        rows["流量统计"][1].configure(text=text, fg=theme.COLOR_TEXT_MUTED)

    def _tick(self):
        if self.server:
            st = self.server.stats
            self.status.set("stats", "流量 " + _traffic_line(st))
            cur = self.rotator.current()
            alive = sum(1 for p in self.proxies if store.usable(p))
            if cur:
                lock_tag = " · 已锁定" if self.rotator.is_locked() else ""
                self.status.set("upstream",
                                f"当前出口 {cur['ip']}:{cur['port']} · {cur['protocol']} · "
                                f"{cur.get('latency_ms', 0)}ms{lock_tag}")
            elif alive == 0:
                # 池内条数由右侧「全池可用 0 / N」负责，这里只说出入口状态，
                # 不再把「先抓取并验证」这句操作指引同时挂在状态栏和卡片说明里。
                self.status.set("upstream", "无可用出口")
            else:
                self.status.set("upstream", f"可用 {alive} 个，等待选择出口…")
        self._update_home_overview()
        self._update_pool_card()
        self.root.after(1000, self._tick)

    def on_close(self):
        """关闭窗口 = 收进通知区（托盘）；托盘没建起来就退到任务栏。两条都点得回来。

        为什么分两档：用户点「关闭」的本意是「别占我看得见的地方，但别退」。
        托盘图标只要**自证可见**（`is_up()` 看的是图标真实可见，不是线程起来了），
        就 `withdraw()` 收进通知区；托盘不可用时绝不能隐藏，那样既不占任务栏、
        也没有通知区入口，用户唯一的感觉是「它消失了，还回不来」，所以退到任务栏。
        两条路都留了唤回方式：双击托盘图标 / 点任务栏 / 全局热键（注册成功才在界面上写）。
        """
        if getattr(self, "_really_quit", False):
            self.quit_app()
            return
        self._flush_session()          # 先记住界面位置，之后被强杀也不丢
        self._tray_failed = False      # 开机那次没成的话，这时桌面会话已稳定，值得再试一次
        self._ensure_tray()            # 先尽力把托盘建起来，再决定窗口去哪
        tray_ok = False
        try:
            tray_ok = getattr(self, "_tray", None) is not None and self._tray.is_up()
        except Exception:
            tray_ok = False
        if tray_ok:
            try:
                self.root.withdraw()   # 真收进通知区：任务栏不留按钮，托盘图标是落点
            except Exception:
                tray_ok = False
        if not tray_ok:
            try:
                self.root.iconify()    # 没有托盘时唯一还能让人找回来的落点
            except Exception:
                return
        hk = self.hotkey_label()
        if tray_ok:
            self.status.set("keepalive", "已收进通知区，加速继续；双击托盘图标"
                            + (f"或按 {hk} 唤回" if hk else "唤回"))
        else:
            self.status.set("keepalive", "已最小化到任务栏，加速继续；点任务栏"
                            + (f"或按 {hk} 唤回" if hk else "唤回"))
        if not getattr(self, "_told_background", False):
            self._told_background = True
            if tray_ok:
                try:
                    self._tray.notify("已收进通知区，加速继续")
                except Exception:
                    pass

    def _start_hotkey(self):
        """按设置注册全局唤回热键；注册不上就当没有，界面上不写这个键。"""
        if getattr(self, "_hotkey", None) is not None:
            return
        spec = (self.settings.get("hotkey") or "").strip()
        if not spec:
            self._hotkey_error = "已关闭"
            return
        from ui.hotkey import GlobalHotkey
        hk = GlobalHotkey(lambda: self.root.after(0, self._toggle_from_hotkey), spec)
        if hk.start():
            self._hotkey = hk
            self._hotkey_error = ""
        else:
            # 失败原因如实留着：界面与配置页照抄，不假称"有这个键"
            self._hotkey_error = hk.error or "注册失败"

    def hotkey_label(self) -> str:
        """只在真的注册成功时返回键名；否则空串，调用方据此不写这个键。"""
        hk = getattr(self, "_hotkey", None)
        return hk.label if hk is not None else ""

    def hotkey_state(self):
        """返回 (状态, 键名, 说明)，状态取 on / off / failed。"""
        from ui.hotkey import spec_label
        if getattr(self, "_hotkey", None) is not None:
            return ("on", self._hotkey.label, "窗口收起后按它唤回")
        spec = (self.settings.get("hotkey") or "").strip()
        if not spec:
            return ("off", "", "已关闭：窗口收起后只能用托盘图标唤回")
        return ("failed", spec_label(spec),
                self._hotkey_error or "注册失败：组合被占用或系统不支持")

    def global_key_clash(self, spec: str) -> str:
        """全局键与窗口内键位是否撞车；撞了返回那个动作名，否则空串。

        全局键是系统级抢占，撞上之后窗口内那个动作就永远收不到键，所以不许撞。
        """
        from ui.hotkey import parse_spec, tk_sequence
        try:
            parse_spec(spec)
            seq = tk_sequence(spec)
        except ValueError:
            return ""
        want = keymap.canon(seq)
        for aid, cur in keymap.load(self.settings).items():
            if keymap.canon(cur) == want:
                return keymap.label_of(aid)
        return ""

    def set_hotkey(self, spec: str):
        """改键 / 停用（传空串）。成功与否以真实注册结果为凭，返回 (ok, 说明)。"""
        from ui.hotkey import GlobalHotkey, parse_spec
        spec = (spec or "").strip()
        if not spec:
            old = getattr(self, "_hotkey", None)
            if old is not None:
                old.stop()
            self._hotkey = None
            self._hotkey_error = ""
            self.settings["hotkey"] = ""
            store.save_settings(self.settings)
            return True, "全局快捷键已停用，唤回改用托盘图标"
        try:
            parse_spec(spec)
        except ValueError as exc:
            return False, str(exc)
        clash = self.global_key_clash(spec)
        if clash:
            return False, f"{spec} 已经绑给窗口内的「{clash}」，全局键会把它抢走，换一个组合"
        hk = getattr(self, "_hotkey", None)
        if hk is not None:
            ok = hk.rebind(spec)
        else:
            hk = GlobalHotkey(lambda: self.root.after(0, self._toggle_from_hotkey), spec)
            ok = hk.start()
        if not ok:
            # 旧组合已经撤掉了：如实记成"没有可用的全局键"，不留下假提示
            self._hotkey = None
            self._hotkey_error = hk.error or "注册失败"
            return False, self._hotkey_error
        self._hotkey = hk
        self._hotkey_error = ""
        self.settings["hotkey"] = spec
        store.save_settings(self.settings)
        return True, f"{hk.label} 已生效"

    def set_start_hidden(self, on: bool):
        self.settings["start_hidden"] = bool(on)
        store.save_settings(self.settings)
        return True, ("下次启动直接进通知区，不显示窗口" if on else "下次启动正常显示窗口")

    def tray_up(self) -> bool:
        tray = getattr(self, "_tray", None)
        try:
            return tray is not None and tray.is_up()
        except Exception:
            return False

    def set_hide_taskbar(self, on: bool):
        """任务栏按钮：藏之前必须确认托盘图标真的在，否则拒绝并说明。"""
        from ui import window_style
        if on and not self.tray_up():
            self._ensure_tray()
            if not self.tray_up():
                return False, "通知区图标没有建起来。藏掉任务栏按钮后就没有可见入口，本次不生效"
        ok, msg = window_style.apply_taskbar_style(self.root, bool(on))
        if ok:
            self.settings["hide_taskbar"] = bool(on)
            store.save_settings(self.settings)
        return ok, msg

    def _apply_launch_prefs(self):
        """启动偏好：进通知区 / 任务栏不留按钮。入口不可靠时不生效并说明。"""
        hide = bool(self.settings.get("hide_taskbar"))
        hidden_start = bool(self.settings.get("start_hidden"))
        if not (hide or hidden_start):
            return
        self._ensure_tray()
        if not self.tray_up():
            msg = "通知区图标没有建起来，启动偏好未生效（窗口照常显示）"
            self.status.set("keepalive", msg)
            return
        if hide:
            ok, msg = self.set_hide_taskbar(True)
            if not ok:
                self.status.set("keepalive", msg)
        if hidden_start:
            try:
                self.root.withdraw()
            except Exception:
                return
            label = self.hotkey_label()
            self.status.set("keepalive",
                            "已在通知区后台运行，加速继续"
                            + (f"；{label} 唤回" if label else "；双击托盘图标唤回"))

    def _toggle_from_hotkey(self):
        """全局唤回键：窗口在通知区/任务栏时唤回，在前台时收进通知区或任务栏。"""
        try:
            if self.root.state() == "withdrawn" or self.root.state() == "iconic":
                self.show_from_tray()
            else:
                self.on_close()
        except Exception:
            pass

    def _ensure_tray(self):
        """创建托盘图标；无托盘环境则保持原来的后台行为。幂等，开机与关窗都会调。"""
        if getattr(self, "_tray", None) is not None:
            return
        if getattr(self, "_tray_failed", False):
            return
        from ui.tray import Tray
        self._tray = Tray(
            on_show=lambda: self.root.after(0, self.show_from_tray),
            on_quit=lambda: self.root.after(0, self.quit_app),
        )
        if not self._tray.start():
            self._tray = None
            # 记下失败：开机那次没成，关窗时再试一次仍有意义（那时桌面会话已稳定），
            # 但同一时刻不反复重建，避免每点一次「关闭」就多起一个线程。
            self._tray_failed = True

    def show_from_tray(self):
        self.root.deiconify()
        self.root.lift()
        try:
            self.root.focus_force()
        except Exception:
            pass

    def _shutdown_steps(self):
        """退出要撤掉的东西，按「先断流量、再收资源、最后落盘」排序。

        每一步都必须是幂等的：`quit_app` 可能被顶栏「退出」、托盘「退出」、
        热键、关窗兜底多条路同时触发，重复调用不能互相踩。

        顺序为什么是这样：
          1. 系统代理先还原，本地端口马上要没了，指向死端口=全机断网；
          2. 停本地代理（不再接新连接）；
          3. 停内核（sing-box），**这一条以前漏了**，它会让 exe 留着锁住安装目录；
          4. 停后台线程（看门狗、热键、托盘）；
          5. 取消定时器、落盘、清实例登记，磁盘只能最后写，先写会被后面的步骤覆盖。
        """
        from core.engine import ENGINE

        def _sys_proxy():
            if self.sys_proxy_mgr.is_applied:
                self.sys_proxy_mgr.emergency_restore()

        def _local():
            if self.server:
                self.server.stop()

        def _engine():
            ENGINE.stop()

        def _timers():
            if self._auto_save_id:
                try:
                    self.root.after_cancel(self._auto_save_id)
                except Exception:
                    pass
                self._auto_save_id = None

        def _session():
            self._flush_session()

        def _store():
            store.save_proxies(self.proxies)

        def _instance():
            # 留着会让「下一次启动」把已退出的进程号当成活实例
            try:
                from config import DATA_DIR
                os.remove(os.path.join(DATA_DIR, "instance.json"))
            except Exception:
                pass

        return [
            ("系统代理", _sys_proxy),
            ("本地代理", _local),
            ("内核", _engine),
            ("看门狗", self._stop_watchdog),
            ("热键", self._stop_hotkey),
            ("托盘", self._stop_tray),
            ("定时器", _timers),
            ("会话", _session),
            ("节点池", _store),
            ("实例登记", _instance),
        ]

    def _stop_hotkey(self):
        hk = getattr(self, "_hotkey", None)
        if hk is not None:
            try:
                hk.stop()
            finally:
                self._hotkey = None

    def _stop_tray(self):
        tray = getattr(self, "_tray", None)
        if tray is not None:
            try:
                tray.stop()
            finally:
                self._tray = None

    def quit_app(self):
        """真正退出：分步撤、每步兜底、最后一定销毁窗口并让进程真的结束。

        为什么不再写成一条直线：以前只要中间任何一步抛异常（还原系统代理失败、
        存盘失败），后面的 `root.destroy()` 就再也走不到，窗口僵着，用户以为
        「退了」，进程还在，安装目录被锁住。现在每一步单独接住异常、记进
        `data/last_exit.json`，窗口的销毁放在 finally 里，谁也拦不住。
        """
        if getattr(self, "_quitting", False):
            return
        self._quitting = True
        self._really_quit = True
        try:
            self.status.set("keepalive", "正在退出：还原代理、停内核…")
            self.root.update_idletasks()
        except Exception:
            pass

        from core import exitclean, proc as proc_mod
        rows = []
        for name, step in self._shutdown_steps():
            t0 = time.time()
            try:
                step()
                rows.append({"step": name, "ok": True,
                             "ms": round((time.time() - t0) * 1000)})
            except Exception as exc:  # 单步失败不许挡住退出
                rows.append({"step": name, "ok": False,
                             "ms": round((time.time() - t0) * 1000),
                             "error": f"{type(exc).__name__}: {exc}"})

        # 最后一道：本安装目录里不许留下我们起的 sing-box。
        # 前面 ENGINE.stop 已经停过，这里再扫一遍是因为「停不掉」也是真实可能
        # （进程卡在 I/O、权限被拦），残留一个就足以让目录删不掉。
        killed, leftover = [], []
        try:
            base = app_base()
            killed = proc_mod.kill_strays(name="sing-box", prefix=base)
            leftover = [s["pid"] for s in proc_mod.strays(name="sing-box", prefix=base)]
        except Exception:
            pass
        exitclean.write(rows, killed=killed, leftover=leftover)

        try:
            self.root.destroy()
        except Exception:
            pass

    def restore_window(self):
        """从托盘/后台把窗口提上来：依次还原、短暂置顶、抢焦点，最后取消置顶。"""
        self.root.deiconify()
        try:
            self.root.lift()
            self.root.attributes("-topmost", True)
            self.root.after(200, lambda: self.root.attributes("-topmost", False))
            self.root.focus_force()
        except Exception:
            pass

    # ---------------- 自动保存 ----------------
    def _start_auto_save(self):
        """启动周期性自动保存（每 15 秒）。"""
        def tick():
            try:
                now = time.time()
                if now - self._last_save_time >= 15:
                    store.save_proxies(self.proxies)
                    self._last_save_time = now
            except Exception:
                pass
            self._auto_save_id = self.root.after(15000, tick)
        self._auto_save_id = self.root.after(15000, tick)

    def _force_save(self):
        """立即保存并重置计时器。"""
        store.save_proxies(self.proxies)
        self._last_save_time = time.time()

    # ---------------- 会话状态：窗口 / 视图 / 筛选 / 选中 ----------------
    def _restore_session(self):
        """把上次的视图、筛选、排序复位。

        只恢复"看得见的上下文"；节点池、配置、选路各有各的文件，互不代管。
        变量 set 会顺着 trace 把表刷成筛选后的结果，所以不用额外调 _refresh_table。
        """
        st = getattr(self, "_session", None) or session.load()
        flt, srt = st.get("filter") or {}, st.get("sort") or {}
        self.search_var.set(flt.get("kw", ""))
        self.proto_var.set(flt.get("proto", "全部"))
        self.status_var.set(flt.get("status", "全部"))
        self.max_lat_var.set(flt.get("max_lat", ""))
        self.min_spd_var.set(flt.get("min_spd", ""))
        self._sort_key = srt.get("key") or None
        self._sort_desc = bool(srt.get("desc", False))
        self._pending_selection = st.get("selected", "")
        view = st.get("view", "home")
        if view in ("list", "conf"):
            self._switch_view(view)
        # 拖动/缩放窗口只在停下来 600ms 后写一次，避免一次拖拽写几十次盘
        self.root.bind("<Configure>", self._on_window_configure, add="+")

    def _on_window_configure(self, _event=None):
        self._schedule_session_save(delay=600)

    def _capture_session(self):
        """把当前界面状态抽成可落盘的结构。取不到就留空，不抛异常。"""
        geo, zoomed = "", False
        try:
            state = self.root.state()
            if state == "zoomed":
                zoomed, geo = True, self._session.get("geometry", "")
            elif state != "withdrawn":
                geo = self.root.winfo_geometry()
        except tk.TclError:
            pass
        selected = ""
        try:
            cur = self.tree.selection()
            if cur:
                idx = int(cur[0])
                if 0 <= idx < len(self.proxies):
                    selected = session.remember_node_key(self.proxies[idx])
        except (tk.TclError, ValueError):
            selected = ""
        return {
            "geometry": geo,
            "zoomed": zoomed,
            "view": getattr(self, "_current_view", "home"),
            "filter": {
                "kw": self.search_var.get(),
                "proto": self.proto_var.get(),
                "status": self.status_var.get(),
                "max_lat": self.max_lat_var.get(),
                "min_spd": self.min_spd_var.get(),
            },
            "sort": {"key": self._sort_key or "", "desc": bool(self._sort_desc)},
            "selected": selected,
        }

    def _schedule_session_save(self, delay=400):
        """去抖保存：状态可能一秒变十次（拖窗口、输入筛选），只写最后一次。"""
        try:
            if getattr(self, "_session_id", None):
                self.root.after_cancel(self._session_id)
            self._session_id = self.root.after(delay, self._flush_session)
        except Exception:
            self._session_id = None

    def _flush_session(self):
        """立即落盘（原子写）。失败只影响"下次记不住"，不能影响当前运行。"""
        if getattr(self, "_session_id", None):
            try:
                self.root.after_cancel(self._session_id)
            except Exception:
                pass
            self._session_id = None
        try:
            self._session = session.save(self._capture_session())
        except Exception:
            pass

    def _apply_pending_selection(self):
        """回填上次选中的节点（可能不在当前页，需要先翻页再选中）。"""
        key = getattr(self, "_pending_selection", "")
        if not key:
            return
        self._pending_selection = ""
        for n, (_i, p) in enumerate(self._filter()):
            if session.remember_node_key(p) != key:
                continue
            page = n // _PAGE_SIZE
            if page != getattr(self, "_page", 0):
                self._page = page
                self._refresh_table()      # pending 已清空，不会递归
            else:
                try:
                    self.tree.selection_set(str(_i))
                    self.tree.see(str(_i))
                except tk.TclError:
                    pass
            return
