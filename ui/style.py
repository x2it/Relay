# -*- coding: utf-8 -*-
"""Relay 视觉基础件：颜色 token 的消费者、圆角按钮、卡片、导航、状态栏。

图标规范（v1，全应用唯一，见 docs/01-架构与实现.md）
-------------------------------------------------------
中文界面里，按钮上的 Unicode 符号既抢眼又不表达语义（⤓ 抓取 / ↧ 导入 / ⌫ 清空
在等宽字体下还会和文字基线错位），历史上三套图标（Unicode 字符、位图 ico、
canvas 手绘）并存，正是"图标混乱"的来源。v1 起定死一条：

  **按钮、菜单、行内操作一律纯文字；图标只用于两处，状态点与品牌字标。**

理由：中文标签本身已经说明动作，加符号只会增加噪音；状态点（●/○）是真正需要
快速扫读的信号，保留并统一尺寸与语义。

新增界面时请勿再引入符号图标；确需图形化的能力，在 Android/Web 端用矢量图标，
桌面端保持文字（同一能力在不同端允许形态不同，语义必须一致）。

字形政策（唯一口径），只允许 5 类角色字符，每个角色全应用唯一、出现位置固定：

    ●  ○        状态标记（在线 / 离线），只出现在状态列、状态栏、验证结果
    ›           进入下一级，只在行尾，只朝右
    ▾           展开菜单，只在按钮文字末尾
    ↑  ↓        排序方向，只出现在表头
    ·           行内次级分隔（状态栏、副标题）
    ©           版权署名（关于卡），全应用仅一处

「通过」一律写文字，不用对勾：对勾在中文行里比汉字小一号，还容易被读成「已勾选」。
其他一律用文字（"帮助""恢复""取消""删除"）。禁止 emoji、⚡⚠★✓ 等符号，
也禁止 [x]/[ ] 这类 ASCII 伪图标，跨字体会错位，是"拼凑感"的根因。

"""
import math
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk

from config import (FONT_FAMILY, FONT_SCALE, FONT_SIZE, theme)
from ui.state_spec import DISABLED as _DISABLED, KINDS as KIND_SPEC, PRESS_MIX


def txt(text: str) -> str:
    """规整标签文案：折叠连续空白并去掉首尾空格（拼图标占位后不留空穴）。"""
    return " ".join((text or "").split())


# ---------- 像素尺寸的 DPI 换算 ----------
# 字号是 point，tk 会随 tk scaling 自动放大；但高度、圆角、描边粗细、1px 分隔线
# 都是像素，写死 1 在 200% 缩放下只剩半个视觉像素，于是「描边看起来缺一截」。
# 所有「px 数值」一律过一遍 px()，四端尺寸口径才一致。
_BASE_SCALING = 1.3333          # 96 DPI 下 tk scaling 的默认值，即 100%


def ui_scale() -> float:
    """当前界面缩放（1.0 = 100%，1.5 = 150%，2.0 = 200%）。"""
    try:
        s = float(tk._default_root.tk.call("tk", "scaling")) / _BASE_SCALING
    except Exception:                      # noqa: BLE001 - 无 root 或取值失败按 100%
        return 1.0
    return min(3.0, max(1.0, s))


def px(n: float = 1) -> int:
    """把设计稿像素换算成当前缩放下的物理像素（至少 1）。"""
    return max(1, int(round(n * ui_scale())))


def alive(widget) -> bool:
    """控件是否还活着。

    后台线程跑完再摸界面时，对话框可能已经被用户关掉；此时任何 configure /
    itemconfigure 都会抛 TclError: invalid command name ...!roundedbutton2。
    凡「稍后再改界面」的路径必须先问一句 alive()。
    """
    try:
        return bool(widget.winfo_exists())
    except Exception:                      # noqa: BLE001 - 已销毁
        return False


def after_alive(widget, ms: int, fn):
    """延迟回调：控件已销毁就不排程，真正执行时再确认一次。"""
    if not alive(widget):
        return None

    def _run():
        if alive(widget):
            fn()

    try:
        return widget.after(ms, _run)
    except Exception:                      # noqa: BLE001 - 窗口正在销毁
        return None


# ---------- 标记体系（仅状态，不含操作图标） ----------
class Icon:
    """状态标记：只表达状态，不做装饰。按钮文字前缀一律不带占位符号。"""

    EXPORT_ALIVE = ""
    # 状态类（规范：禁止 [x]/[X]）
    DOT_ON = "●"       # 可用 / 开
    DOT_OFF = "○"      # 未检测 / 关
    DOT_FAIL = "○"     # 不可用（空心，配合红色文字区分）
    DOT_RUN = "●"      # 运行中
    OK_MARK = "OK"
    FAIL_MARK = "ERR"
    # 选择类（对话框里的开关语义）
    SEL_ON = "●"
    SEL_OFF = "○"
    SEP = "·"          # 分隔



class NavItem(tk.Frame):
    """导航项：文字 + 选中时 2px 主色下划线。

    选中态只靠"主色 + 加粗 + 下划线"表达，不再用 `[首页]` 这类括号标记：
    括号在中文界面里既像命令行残留，又会让当前视图名在标题行重复出现一次。
    """

    def __init__(self, master, label, selected=False, command=None, **kw):
        super().__init__(master, bg=theme.COLOR_BAR, **kw)
        self._label = label
        self._command = command
        self._selected = selected
        self.text = tk.Label(self, text=label, font=self._font(selected),
                             fg=self._fg(selected), bg=theme.COLOR_BAR, cursor="hand2")
        self.text.pack(side="top", padx=2)
        self.line = tk.Frame(self, height=2, bg=self._line(selected))
        self.line.pack(side="bottom", fill="x", pady=(3, 0))
        for w in (self, self.text):
            w.bind("<Button-1>", self._on_click)
            w.bind("<Enter>", lambda e: self.text.configure(fg=theme.COLOR_PRIMARY))
            w.bind("<Leave>", lambda e: self.text.configure(fg=self._fg(self._selected)))

    @staticmethod
    def _font(on):
        return (FONT_FAMILY, FONT_SIZE + 1, "bold" if on else "normal")

    @staticmethod
    def _fg(on):
        return theme.COLOR_PRIMARY if on else theme.COLOR_TEXT_MUTED

    @staticmethod
    def _line(on):
        return theme.COLOR_PRIMARY if on else theme.COLOR_BAR

    def set_selected(self, on):
        self._selected = on
        self.text.configure(font=self._font(on), fg=self._fg(on))
        self.line.configure(bg=self._line(on))

    def apply_theme(self):
        """换肤：按新 token 重算自身颜色（由 ui.theme_service 调用）。"""
        self.configure(bg=theme.COLOR_BAR)
        self.text.configure(bg=theme.COLOR_BAR, font=self._font(self._selected),
                            fg=self._fg(self._selected))
        self.line.configure(bg=self._line(self._selected))

    def _on_click(self, e):
        if self._command:
            self._command()


class TermLine(tk.Frame):
    """terminal 分隔线：细横线。"""

    def __init__(self, master, **kw):
        super().__init__(master, bg=theme.COLOR_BORDER, height=px(1), **kw)


class RelayEntry(tk.Entry):
    """统一输入框：扁平无凸起、聚焦主色描边、主题自适应。"""

    def __init__(self, master, **kw):
        super().__init__(master, relief="flat", bd=0, highlightthickness=px(1),
                         highlightbackground=theme.COLOR_BORDER_STRONG,
                         highlightcolor=theme.COLOR_PRIMARY,
                         bg=theme.COLOR_ENTRY_BG, fg=theme.COLOR_TEXT,
                         insertbackground=theme.COLOR_TEXT,
                         selectbackground=theme.COLOR_PRIMARY_SOFT,
                         selectforeground=theme.COLOR_PRIMARY,
                         font=(FONT_FAMILY, FONT_SIZE), **kw)
        self.bind("<FocusIn>", lambda e: self.configure(
            highlightbackground=theme.COLOR_PRIMARY, highlightcolor=theme.COLOR_PRIMARY))
        self.bind("<FocusOut>", lambda e: self.configure(
            highlightbackground=theme.COLOR_BORDER_STRONG, highlightcolor=theme.COLOR_BORDER_STRONG))

    def set_placeholder(self, text, muted=True):
        """浅色占位提示（真实内容置空时显示）。"""
        self._placeholder = text
        if not self.get():
            self._show_placeholder()
        self.bind("<FocusIn>", self._on_focus_in_ph, add="+")
        self.bind("<FocusOut>", self._on_focus_out_ph, add="+")

    def _show_placeholder(self):
        self.configure(fg=theme.COLOR_TEXT_FAINT)
        self.insert(0, self._placeholder)

    def _hide_placeholder(self):
        if self.get() == self._placeholder:
            self.delete(0, "end")
        self.configure(fg=theme.COLOR_TEXT)

    def _on_focus_in_ph(self, e):
        if self.get() == getattr(self, "_placeholder", None):
            self._hide_placeholder()

    def _on_focus_out_ph(self, e):
        if not self.get() and getattr(self, "_placeholder", None):
            self._show_placeholder()

    def apply_theme(self):
        self.configure(bg=theme.COLOR_ENTRY_BG, fg=theme.COLOR_TEXT,
                       insertbackground=theme.COLOR_TEXT,
                       highlightbackground=theme.COLOR_BORDER_STRONG,
                       highlightcolor=theme.COLOR_PRIMARY,
                       selectbackground=theme.COLOR_PRIMARY_SOFT,
                       selectforeground=theme.COLOR_PRIMARY)


class BrandMark(tk.Frame):
    """品牌字标：全应用唯一的品牌锚点。

    规范：窗口标题栏已承载「Relay」，应用内不再重复项目名，也不在标题行重复当前视图名
    （导航已经指明所在页面）。这里只保留一个小号 wordmark "relay"。
    """

    def __init__(self, master, view_name="", **kw):
        super().__init__(master, bg=theme.COLOR_BAR, **kw)
        self._mark = tk.Label(self, text="relay", bg=theme.COLOR_BAR, fg=theme.COLOR_PRIMARY,
                              font=(FONT_FAMILY, FONT_SCALE["title_s"], "bold"))
        self._mark.pack(side="left")

    def apply_theme(self):
        self.configure(bg=theme.COLOR_BAR)
        self._mark.configure(bg=theme.COLOR_BAR, fg=theme.COLOR_PRIMARY)

    def set_view(self, name: str):
        """保留接口：标题行不再展示视图名，避免与导航重复。"""


class LinkLabel(tk.Label):
    """可点击的外链文字：静默时是弱化文字，悬停变主色 + 手型光标。

    版权署名不是装饰，它是"这东西谁做的、去哪找"的唯一入口，
    所以必须在全应用只出现一次、并且真的能点开（不做死链）。
    """

    def __init__(self, master, text: str, url: str, bg: str | None = None,
                 size: int | None = None, **kw):
        self._url = url
        self._bg = bg or theme.COLOR_BAR
        super().__init__(master, text=text, bg=self._bg, fg=theme.COLOR_TEXT_FAINT,
                         font=(FONT_FAMILY, size or FONT_SIZE - 1), cursor="hand2", **kw)
        self.bind("<Enter>", lambda _e: self.configure(fg=theme.COLOR_PRIMARY))
        self.bind("<Leave>", lambda _e: self.configure(fg=theme.COLOR_TEXT_FAINT))
        self.bind("<Button-1>", lambda _e: self.open())

    def open(self):
        import webbrowser
        try:
            webbrowser.open(self._url)
        except Exception:
            pass


class SectionTitle(tk.Frame):
    """区块标题：主色竖条 + 中文标题 + 可选说明。

    替代此前散落的 "· status" / "· config" 英文小标题；
    所有面板标题统一走这个组件，字号/间距/颜色只在这里定义。
    """

    def __init__(self, master, title, hint=None, bg=None, **kw):
        bg = bg or theme.COLOR_CARD
        super().__init__(master, bg=bg, **kw)
        self._bar = tk.Frame(self, bg=theme.COLOR_PRIMARY, width=3, height=14)
        self._bar.pack(side="left")
        self._title = tk.Label(self, text=title, bg=bg, fg=theme.COLOR_TEXT,
                               font=(FONT_FAMILY, FONT_SCALE["title_s"], "bold"))
        self._title.pack(side="left", padx=(8, 0))
        self._hint = None
        if hint:
            self._hint = tk.Label(self, text=hint, bg=bg, fg=theme.COLOR_TEXT_FAINT,
                                  font=(FONT_FAMILY, FONT_SCALE["caption"]))
            self._hint.pack(side="left", padx=(10, 0))

    def apply_theme(self):
        bg = self.cget("bg")
        self._bar.configure(bg=theme.COLOR_PRIMARY)
        self._title.configure(bg=bg, fg=theme.COLOR_TEXT)
        if self._hint is not None:
            self._hint.configure(bg=bg, fg=theme.COLOR_TEXT_FAINT)


class DialogTitle(tk.Frame):
    """统一对话框标题：主色小标题 + 副题 + 分隔线。"""

    def __init__(self, master, title, subtitle=None, **kw):
        super().__init__(master, bg=theme.COLOR_BG, **kw)
        self._title = tk.Label(self, text=title, bg=theme.COLOR_BG, fg=theme.COLOR_PRIMARY,
                               font=(FONT_FAMILY, FONT_SCALE["title_s"], "bold"))
        self._title.pack(anchor="w")
        self._sub = None
        if subtitle:
            self._sub = tk.Label(self, text=subtitle, bg=theme.COLOR_BG,
                                 fg=theme.COLOR_TEXT_MUTED, font=(FONT_FAMILY, FONT_SCALE["caption"]))
            self._sub.pack(anchor="w", pady=(3, 0))
        TermLine(self).pack(fill="x", pady=(10, 0))

    def apply_theme(self):
        self.configure(bg=theme.COLOR_BG)
        self._title.configure(bg=theme.COLOR_BG, fg=theme.COLOR_PRIMARY)
        if self._sub is not None:
            self._sub.configure(bg=theme.COLOR_BG, fg=theme.COLOR_TEXT_MUTED)


# Treeview 的「行 tag」颜色是**实例级**配置，不归 ttk style 管：
# 换主题时 style 全刷了，行 tag 还是旧theme里的深色，于是浅色主题下出现
# 一条条黑底白字的斑马纹。所以这里给出一份「tag -> 语义色」的唯一映射，
# 建表时和换肤时都调同一个函数，不允许各处手写颜色。
TREE_TAG_ROLES = {
    "alt": {"background": "COLOR_ROW_ALT"},
    "odd": {"background": "COLOR_ROW_ALT"},
    "hover": {"background": "COLOR_ROW_HOVER"},
    "ok": {"foreground": "COLOR_GOOD"},
    "bad": {"foreground": "COLOR_BAD"},
    "warn": {"foreground": "COLOR_WARN"},
    "selected": {"background": "COLOR_PRIMARY_SOFT",
                 "foreground": "COLOR_PRIMARY"},
}


def apply_tree_tags(tree) -> None:
    """把行 tag 的颜色按当前主题重设一遍（建表后、每次换肤后都调）。"""
    for tag, opts in TREE_TAG_ROLES.items():
        conf = {}
        for opt, role in opts.items():
            val = getattr(theme, role, None)
            if val:
                conf[opt] = val
        if conf:
            try:
                tree.tag_configure(tag, **conf)
            except Exception:
                pass


# Text 的彩色 tag 同样是实例级的，换肤后不会自动跟着变（诊断日志会留着
# 旧主题的深色文字）。与 Treeview 一样，集中一份映射、建好和换肤都调它。
TEXT_TAG_ROLES = {
    "pass": {"foreground": "COLOR_PRIMARY"},
    "fail": {"foreground": "COLOR_BAD"},
    "warn": {"foreground": "COLOR_WARN"},
    "dim": {"foreground": "COLOR_TEXT_MUTED"},
    "h": {"foreground": "COLOR_TEXT"},
}


def apply_text_tags(widget) -> None:
    for tag, opts in TEXT_TAG_ROLES.items():
        conf = {}
        for opt, role in opts.items():
            val = getattr(theme, role, None)
            if val:
                conf[opt] = val
        if conf:
            try:
                widget.tag_configure(tag, **conf)
            except Exception:
                pass
    try:                                   # 粗体是结构，不是颜色，单独设一次
        widget.tag_configure("h", font=(FONT_FAMILY, FONT_SIZE, "bold"))
    except Exception:
        pass


def apply_style(root: tk.Tk):
    root.configure(bg=theme.COLOR_BG)
    s = ttk.Style(root)
    try:
        s.theme_use("clam")
    except Exception:
        pass

    f = (FONT_FAMILY, FONT_SIZE)
    # 表格行高按行高算：写死 32 在放大字号或高缩放下会把字上下切掉，
    # 而且树表的行是等高批绘的，一行被裁整张表都跟着难读。
    _row_h = max(32, tkfont.Font(font=f).metrics("linespace") + 14)

    # Frame
    s.configure("TFrame", background=theme.COLOR_BG)
    s.configure("Card.TFrame", background=theme.COLOR_CARD)
    s.configure("Bar.TFrame", background=theme.COLOR_BAR)

    # Label
    s.configure("TLabel", background=theme.COLOR_BG, foreground=theme.COLOR_TEXT, font=f)
    s.configure("Card.TLabel", background=theme.COLOR_CARD, foreground=theme.COLOR_TEXT, font=f)
    s.configure("Muted.TLabel", background=theme.COLOR_BG, foreground=theme.COLOR_TEXT_MUTED, font=f)
    s.configure("MutedCard.TLabel", background=theme.COLOR_CARD, foreground=theme.COLOR_TEXT_MUTED, font=f)
    s.configure("Faint.TLabel", background=theme.COLOR_BG, foreground=theme.COLOR_TEXT_FAINT, font=f)
    s.configure("Title.TLabel", background=theme.COLOR_BAR, foreground=theme.COLOR_TEXT,
                font=(FONT_FAMILY, FONT_SCALE["title_m"], "bold"))
    s.configure("Brand.TLabel", background=theme.COLOR_BAR, foreground=theme.COLOR_PRIMARY,
                font=(FONT_FAMILY, FONT_SCALE["title_m"], "bold"))
    s.configure("Ver.TLabel", background=theme.COLOR_BAR, foreground=theme.COLOR_TEXT_FAINT, font=f)
    s.configure("Status.TLabel", background=theme.COLOR_BAR, foreground=theme.COLOR_TEXT_MUTED, font=f)

    # Treeview：无边框，精致表头
    # 表格必须"看得见格子"：之前行底色和卡片完全同色（#171B21），
    # 又没有分隔线，整块就是一坨黑，行与行、列与列都分不清，更别说拖列宽。
    s.configure("Treeview",
                background=theme.COLOR_CARD, foreground=theme.COLOR_TEXT,
                fieldbackground=theme.COLOR_CARD,
                bordercolor=theme.COLOR_BORDER_STRONG, lightcolor=theme.COLOR_BORDER_STRONG,
                darkcolor=theme.COLOR_BORDER_STRONG,
                borderwidth=px(1), relief="solid",
                font=f, rowheight=_row_h)
    s.configure("Treeview.Heading",
                background=theme.COLOR_ROW_ALT, foreground=theme.COLOR_TEXT_MUTED,
                font=(FONT_FAMILY, FONT_SCALE["label"], "bold"),
                bordercolor=theme.COLOR_BORDER_STRONG, lightcolor=theme.COLOR_BORDER_STRONG,
                darkcolor=theme.COLOR_BORDER_STRONG,
                borderwidth=px(1), relief="raised", padding=(8, 7))
    s.map("Treeview.Heading",
          background=[("active", theme.COLOR_HOVER)])
    s.map("Treeview",
          background=[("selected", theme.COLOR_PRIMARY_SOFT)],
          foreground=[("selected", theme.COLOR_PRIMARY)])

    # 滚动条：全局唯一规格（12px、常显、握把比轨道亮一档、悬停变主色）。
    # 旧配置把握把和卡片设成同一个颜色，视觉上等于"没有滚动条"，数据量一上量
    # 用户就不知道还有多少内容、也不知道能不能滚。
    for orient, style_name in (("vertical", "Vertical.TScrollbar"),
                               ("horizontal", "Horizontal.TScrollbar")):
        s.configure(style_name,
                    background=theme.COLOR_SCROLL,
                    troughcolor=theme.COLOR_SCROLL_TRACK,
                    bordercolor=theme.COLOR_SCROLL_TRACK,
                    arrowcolor=theme.COLOR_TEXT_MUTED,
                    lightcolor=theme.COLOR_SCROLL, darkcolor=theme.COLOR_SCROLL,
                    gripcount=0, arrowsize=12, width=12)
        s.map(style_name,
              background=[("pressed", theme.COLOR_SCROLL_HOVER),
                          ("active", theme.COLOR_SCROLL_HOVER)],
              arrowcolor=[("pressed", theme.COLOR_TEXT), ("active", theme.COLOR_TEXT)])

    # Entry
    s.configure("TEntry",
                fieldbackground=theme.COLOR_ENTRY_BG, foreground=theme.COLOR_TEXT,
                borderwidth=0, relief="flat", padding=7)
    s.map("TEntry",
          bordercolor=[("focus", theme.COLOR_PRIMARY)])

    # Combobox
    # 下拉框：Windows 原生主题会画出一圈亮边和独立的小箭头按钮，放在暗色工具栏上
    # 像贴了四个白框。这里把描边压到「一条细线」，箭头缩小、颜色降到 muted，
    # 内部留白改成与输入框一致，整排控件读起来才是一条水平线。
    s.configure("TCombobox",
                fieldbackground=theme.COLOR_CARD, foreground=theme.COLOR_TEXT,
                background=theme.COLOR_CARD, borderwidth=0, relief="flat",
                bordercolor=theme.COLOR_BORDER_STRONG, lightcolor=theme.COLOR_CARD,
                darkcolor=theme.COLOR_CARD,
                arrowcolor=theme.COLOR_TEXT_MUTED, arrowsize=11,
                padding=(8, 5))
    s.map("TCombobox",
          fieldbackground=[("readonly", theme.COLOR_CARD)],
          selectbackground=[("readonly", theme.COLOR_PRIMARY_SOFT)],
          selectforeground=[("readonly", theme.COLOR_PRIMARY)])
    # 下拉列表样式
    s.configure("TCombobox.SListbox", background=theme.COLOR_CARD, foreground=theme.COLOR_TEXT,
                borderwidth=0, selectbackground=theme.COLOR_PRIMARY_SOFT,
                selectforeground=theme.COLOR_PRIMARY)

    # Checkbutton
    s.configure("TCheckbutton",
                background=theme.COLOR_CARD, foreground=theme.COLOR_TEXT, font=f)
    s.map("TCheckbutton", background=[("active", theme.COLOR_CARD)])

    # Progressbar：精致主色细条
    s.configure("Horizontal.TProgressbar",
                background=theme.COLOR_PRIMARY, troughcolor=theme.COLOR_BORDER_STRONG,
                borderwidth=0, thickness=px(4), lightcolor=theme.COLOR_PRIMARY,
                darkcolor=theme.COLOR_PRIMARY)


def bind_selection_tools(tree, pairs, empty_why="先在列表里选中一行",
                         empty_list_why="列表是空的，先添加一条") -> None:
    """把「对选中项操作」的按钮接上表格选中态。

    弹窗里的编辑 / 删除 / 上移 / 下移以前永远可点，没选中就弹一句
    「请先选中」，等于让用户先失败一次。这里统一成：没选中即置灰，
    悬停说明要先做什么；选中行数变化时立刻跟着变。
    """
    def sync(_event=None):
        try:
            has_row = bool(tree.get_children())
            count = len(tree.selection())
        except Exception:  # noqa: BLE001 - 表格销毁中，忽略
            return
        for btn, why in pairs:
            if btn is None:
                continue
            if count:
                btn.set_enabled(True)
            elif has_row:
                btn.set_enabled(False, why=why or empty_why)
            else:
                btn.set_enabled(False, why=empty_list_why)
    try:
        tree.bind("<<TreeviewSelect>>", sync, add="+")
        tree.bind("<ButtonRelease-1>", sync, add="+")
    except Exception:  # noqa: BLE001
        pass
    sync()


def set_progress_state(bar, state: str) -> None:
    """进度条用颜色说明阶段：进行中主色、完成成功色、出错危险色、闲置描边色。

    以前进度条只有一种颜色，跑完和报错都停在同一条紫线上，用户得读文字
    才知道发生了什么。
    """
    color = {
        "running": theme.COLOR_PRIMARY,
        "done": theme.COLOR_GOOD,
        "error": theme.COLOR_DANGER_STRONG,
        "idle": theme.COLOR_BORDER_STRONG,
    }.get(state, theme.COLOR_PRIMARY)
    name = f"Relay{state.title()}.Horizontal.TProgressbar"
    try:
        st = ttk.Style()
        st.configure(name, background=color, troughcolor=theme.COLOR_BORDER_STRONG,
                     borderwidth=0, thickness=px(4), lightcolor=color, darkcolor=color)
        bar.configure(style=name)
    except Exception:  # noqa: BLE001 - 样式失败不影响进度本身
        pass


def _round_rect(canvas, x1, y1, x2, y2, r, **kw):
    """在 canvas 上画圆角矩形。

    参数是左上角与右下角的绝对坐标（x1, y1, x2, y2），不是「起点 + 宽高」：
    原先第二个角按 `x + w` 算，右侧与下侧的描边正好落到画布外一像素，
    平时被填充色盖住看不出来，只有描边态（置灰）才露出来缺一条边。

    轮廓按四分之一圆逐点算出、``smooth=False``：交给 Tk 的平滑样条，
    直边会被当曲线重插值带出画布，只剩顶上一条线。
    """
    r = max(0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
    steps = 6
    pts = []
    corners = (
        (x2 - r, y1 + r, -90),        # 右上
        (x2 - r, y2 - r, 0),          # 右下
        (x1 + r, y2 - r, 90),         # 左下
        (x1 + r, y1 + r, 180),        # 左上
    )
    for cx, cy, start in corners:
        for i in range(steps + 1):
            a = math.radians(start + 90 * i / steps)
            pts.extend((cx + r * math.cos(a), cy + r * math.sin(a)))
    return canvas.create_polygon(pts, smooth=False, **kw)


def _token(name: str) -> str:
    """把状态源里的 token 名（如 primary_soft）解析成当前主题的色值。"""
    try:
        return getattr(theme, "COLOR_" + name.upper())
    except AttributeError:
        return ""


def _shade(hex_color: str, factor: float) -> str:
    """把颜色提亮/压暗一档（factor>0 提亮，<0 压暗）。按需算，不写死色值。"""
    h = (hex_color or "").strip().lstrip("#")
    if len(h) != 6:
        return hex_color
    try:
        r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return hex_color
    if factor >= 0:
        r, g, b = (int(v + (255 - v) * factor) for v in (r, g, b))
    else:
        r, g, b = (int(v * (1 + factor)) for v in (r, g, b))
    return f"#{r:02X}{g:02X}{b:02X}"


class _ButtonTip:
    """按钮的说明气泡：只为「为什么现在点不了」存在。

    不可点的按钮如果只是变灰，用户会反复试；把原因挂在悬停上，
    试一次就知道要先做什么，不必去翻帮助。
    """

    def __init__(self, widget, text, master=None):
        self._w = widget
        self._text = text
        self._master = master or widget
        self._win = None

    def show(self):
        if self._win is not None or not self._text:
            return
        try:
            x = self._w.winfo_rootx() + 10
            y = self._w.winfo_rooty() + self._w.winfo_height() + 6
            win = tk.Toplevel(self._master)
            win.wm_overrideredirect(True)
            win.attributes("-topmost", True)
            tk.Label(win, text=self._text, justify="left",
                     bg=theme.COLOR_CARD, fg=theme.COLOR_TEXT_MUTED,
                     font=(FONT_FAMILY, FONT_SIZE - 2),
                     padx=9, pady=6, bd=0,
                     highlightthickness=px(1),
                     highlightbackground=theme.COLOR_BORDER_STRONG).pack()
            win.wm_geometry(f"+{x}+{y}")
            self._win = win
        except Exception:  # noqa: BLE001 - 提示失败不影响主功能
            self._win = None

    def hide(self):
        if self._win is not None:
            try:
                self._win.destroy()
            except Exception:  # noqa: BLE001
                pass
            self._win = None


class RoundedButton(tk.Canvas):
    """圆角按钮，带完整的状态配色。

    设计约定（全应用一致，别处不要另写一套颜色）：

    - ``kind`` 说的是「这个动作是什么性质」，不是「好不好看」：
        primary  主线动作，一屏只有一个
        soft     次级动作（可执行，但不必强调）
        ghost    工具/导航（诊断、控制台、导入导出）
        danger   破坏性动作（删除、停止）
        recover  还原/回滚到安全状态（恢复、解除接管）
    - ``state`` 说的是「此刻能不能点」：
        normal / hover / press 三态各有颜色；disabled 直接换成
        「透明底 + 描边 + 灰字」，并给出 ``why``，悬停可见。
      点得动与点不动的区别，必须一眼看出来，而不是靠记忆。
    """

    KINDS = ("primary", "soft", "ghost", "danger", "recover")

    def __init__(self, master, text, command=None, kind="primary",
                 width=None, height=None, padx=14, why="", **kw):
        text = txt(text)
        bg = theme.COLOR_BG
        if master is not None:
            try:
                bg = master["bg"]
            except Exception:
                pass
        super().__init__(master, bg=bg, highlightthickness=0, bd=0, **kw)

        self.kind = kind if kind in self.KINDS else "primary"
        self._text = text
        self._command = command
        self._padx = padx
        self._height = height
        self._bg = bg
        self._enabled = True
        self._hover = False
        self._pressed = False
        self._why = why or ""
        self._tip = None

        font = (FONT_FAMILY, FONT_SIZE)
        tmp = tk.Label(self, text=text, font=font)
        tw = tmp.winfo_reqwidth()
        tmp.destroy()
        # 高度随字体行高算：固定 30 像素在 150% 缩放下会把字切掉一半，
        # 描边也会跟着挤到画布外面。行高加十二像素上下留白，且不低于 30。
        self._height = height or max(30, tkfont.Font(font=font).metrics("linespace") + 12)
        height = self._height
        self._width = width if width else tw + padx * 2
        self.configure(width=self._width, height=height, highlightthickness=0)

        self._r = px(7)
        self._font = font
        # 描边按 DPI 变粗，路径必须跟着往里缩，否则 150%/200% 下外半边被画布裁掉，
        # 看起来就是「边框少了一截」。内缩量 = 描边半宽向上取整。
        self._edge = max(1, int(round(px(1) / 2.0)) + 1)
        self._shape = _round_rect(self, self._edge, self._edge,
                                  self._width - self._edge - 1,
                                  height - self._edge - 1,
                                  self._r, fill=self._bg, outline="", width=0)
        self._label = self.create_text(self._width // 2, height // 2,
                                       text=text, fill=theme.COLOR_TEXT,
                                       font=font)
        self._render()

        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Configure>", lambda e: None)
        self.apply_theme()

    # ---------- 配色 ----------
    def _palette(self) -> dict:
        """按 assets/design/ui-states.json 的语义取色，这里不再写死每种按钮的色值。

        改按钮配色只改令牌源与状态源，桌面 / Web / Android 同时变；本文件只负责
        把 token 名解析成当前主题的颜色，并算出按下那一档。
        """
        spec = KIND_SPEC.get(self.kind) or KIND_SPEC["primary"]
        fill = _token(spec["fill"])
        hover = _token(spec["hover"]) or fill
        fg = _token(spec["fg"])
        # 按下比悬停再深一档；悬停与常态同色时（如还原）按常态压暗
        base = hover if hover.lower() != fill.lower() else fill
        press = _shade(base, -PRESS_MIX * 1.5 if base == fill else -PRESS_MIX)
        return {"fill": fill, "hover": hover, "press": press, "fg": fg}

    def _render(self):
        if not alive(self):
            return
        pal = self._palette()
        if not self._enabled:
            # 点不动怎么画，按按钮自己的形态决定，而不是一律套描边：
            # · 有底色的（主线/次级/还原/破坏）禁用时收成空心框 + 灰字，一眼看出「形状还在、按不动」；
            # · 工具类 ghost 本来就只有文字，禁用时也只降文字，不加框。
            # 以前一律加框，结果「能点的导入」没有框、「不能点的清理失效」有框，
            # 点得动的那一个反倒更像漏了边框的残件。
            ghost = self.kind == "ghost"
            self.itemconfigure(self._shape, fill=self._bg,
                               outline="" if ghost else
                               (_token(_DISABLED["border"]) or theme.COLOR_BORDER_STRONG),
                               width=0 if ghost else px(1))
            self.itemconfigure(self._label, fill=_token(_DISABLED["fg"])
                               or theme.COLOR_TEXT_FAINT)
            self.configure(cursor="arrow")
            return
        fill = pal["press"] if self._pressed else (pal["hover"] if self._hover else pal["fill"])
        self.itemconfigure(self._shape, fill=fill, outline="", width=0)
        self.itemconfigure(self._label, fill=pal["fg"])
        self.configure(cursor="hand2")

    # ---------- 交互 ----------
    def _on_enter(self, e):
        if not self._enabled:
            if self._why:
                self._tip = _ButtonTip(self, self._why)
                self._tip.show()
            return
        self._hover = True
        self._render()

    def _on_leave(self, e):
        self._hover = False
        self._pressed = False
        if self._tip is not None:
            self._tip.hide()
            self._tip = None
        self._render()

    def _on_press(self, e):
        if not self._enabled:
            return
        self._pressed = True
        self._render()

    def _on_release(self, e):
        if not self._enabled:
            return
        was = self._pressed
        self._pressed = False
        inside = 0 <= e.x <= self._width and 0 <= e.y <= self._height
        self._render()
        if was and inside and self._command:
            self._command()

    # ---------- 状态 ----------
    def set_text(self, text):
        if not alive(self):
            return
        self._text = txt(text)
        self.itemconfigure(self._label, text=self._text)

    def set_why(self, why: str):
        self._why = why or ""
        if self._enabled and self._tip is not None:
            self._tip.hide()
            self._tip = None

    def set_enabled(self, on, why=None):
        if not alive(self):
            return
        on = bool(on)
        if why is not None:
            self._why = why
        if on == self._enabled:
            if not on:
                self._render()      # 原因可能变了，描边与灰字保持一致
            return
        self._enabled = on
        if not on:
            self._hover = False
            self._pressed = False
            if self._tip is not None:
                self._tip.hide()
                self._tip = None
        self._render()

    def is_enabled(self) -> bool:
        return self._enabled

    def configure_state(self, state):
        """兼容 tk Button 的 state 接口。"""
        if state == "normal":
            self.set_enabled(True)
        elif state == "disabled":
            self.set_enabled(False)

    def rebuild(self, text, kind=None):
        """整体重绘（切换 kind 时底色与文字全量刷新，宽度不变）。"""
        if not alive(self):
            return
        if kind is not None and kind in self.KINDS:
            self.kind = kind
        self._text = txt(text)
        self.itemconfigure(self._label, text=self._text)
        self._render()

    # ---------- 换肤契约 ----------
    def _colors(self):
        """按当前 kind 返回 (底色, 悬停色, 文字色)。保留给外部断言与换肤。"""
        pal = self._palette()
        return pal["fill"], pal["hover"], pal["fg"]

    def apply_theme(self):
        if not alive(self):
            return
        try:
            self._bg = self.master["bg"]
        except Exception:
            self._bg = theme.COLOR_BG
        self.configure(bg=self._bg)
        self._render()


class StatusBar(tk.Frame):
    """底部状态栏：左区（运行态/上游）+ 右区（请求/节点），按像素省略。

    旧实现把 8 个分段用「·」串成一行、按"字符数"截断，窗口一窄就出现
    "失…"、"在打开 https://www.google.cor" 这种残句，不是显示不全，是没有排版。
    现在：右侧指标优先占位，左侧吃剩余宽度，每段按字体实际像素做省略，
    完整内容挂 tooltip，看不全也能查。
    """

    _ORDER = ("local", "upstream", "engine", "keepalive", "stats", "count")
    _SIDE = {"local": "left", "upstream": "left", "keepalive": "left",
             "engine": "left", "stats": "right", "count": "right"}
    _MAX_PX = {"local": 240, "upstream": 300, "keepalive": 320,
               "engine": 240, "stats": 240, "count": 190}

    def __init__(self, master):
        # 高度按状态字体的行高算，不写死 32：状态栏是定高容器，
        # 固定的像素高度在放大的字号或缩放下会把底下一行字裁掉。
        _h = max(32, tkfont.Font(family=FONT_FAMILY, size=FONT_SIZE).metrics("linespace") + 12)
        super().__init__(master, bg=theme.COLOR_BAR, height=_h)
        self.pack_propagate(False)
        self._texts = {}
        self._labels = {}
        self._seps = {}
        self._font = tkfont.Font(family=FONT_FAMILY, size=FONT_SIZE)
        self._dot = tk.Label(self, text="●", fg=theme.COLOR_TEXT_FAINT,
                             bg=theme.COLOR_BAR, font=(FONT_FAMILY, 8))
        self._dot.pack(side="left", padx=(14, 8))
        self._left = tk.Frame(self, bg=theme.COLOR_BAR)
        self._left.pack(side="left")
        self._right = tk.Frame(self, bg=theme.COLOR_BAR)
        self._right.pack(side="right", padx=(0, 14))
        self._tip = None
        self.bind("<Configure>", lambda _e: self._reflow())

    # ----- 对外 -----
    def set_dot(self, color: str):
        self._dot_color = color
        self._dot.configure(fg=color)

    def set(self, key: str, text: str):
        self._texts[key] = " ".join((text or "").split())
        box = self._left if self._SIDE.get(key, "left") == "left" else self._right
        if key not in self._labels:
            sep = tk.Label(box, text="·", fg=theme.COLOR_TEXT_FAINT, bg=theme.COLOR_BAR,
                           font=(FONT_FAMILY, FONT_SIZE))
            sep.pack(side="left", padx=8)
            lbl = tk.Label(box, text="", fg=theme.COLOR_TEXT_MUTED, bg=theme.COLOR_BAR,
                           font=(FONT_FAMILY, FONT_SIZE))
            lbl.pack(side="left")
            lbl.bind("<Enter>", lambda e, k=key: self._show_tip(k))
            lbl.bind("<Leave>", lambda e: self._hide_tip())
            self._seps[key] = sep
            self._labels[key] = lbl
        if key == "keepalive":
            # 一次性提示（"已恢复""正在打开…"）留一会儿就撤掉，
            # 否则底部会一直挂着过期的动作，看着像卡住了
            self._schedule_clear(key, self._texts[key])
        self._reflow()

    def _schedule_clear(self, key: str, text: str, delay: int = 9000):
        def _clear():
            if self._texts.get(key) == text:
                self._texts[key] = ""
                self._reflow()
        after_alive(self, delay, _clear)

    def apply_theme(self):
        self.configure(bg=theme.COLOR_BAR)
        self._dot.configure(bg=theme.COLOR_BAR)
        for frame in (self._left, self._right):
            frame.configure(bg=theme.COLOR_BAR)
        for lbl in self._labels.values():
            lbl.configure(bg=theme.COLOR_BAR, fg=theme.COLOR_TEXT_MUTED)
        for lbl in self._seps.values():
            lbl.configure(bg=theme.COLOR_BAR, fg=theme.COLOR_TEXT_FAINT)

    # ----- 排版 -----
    def _reflow(self):
        total = self.winfo_width()
        if total <= 1:
            try:
                total = self.winfo_toplevel().winfo_width()
            except Exception:
                total = 0
        if total <= 1:
            return
        right = [k for k in self._ORDER
                 if self._SIDE.get(k) == "right" and k in self._labels]
        left = [k for k in self._ORDER
                if self._SIDE.get(k) != "right" and k in self._labels]
        used_right = self._lay(right, int(total * 0.42))
        self._lay(left, max(140, total - used_right - 78))

    def _lay(self, keys, budget: int) -> int:
        if not keys:
            return 0
        share = max(90, int(budget / len(keys)) - 18)
        used = 0
        for key in keys:
            limit = min(share, self._MAX_PX.get(key, 220))
            text = self._elide(self._texts.get(key, ""), limit)
            self._labels[key].configure(text=text)
            used += self._font.measure(text) + 22
        return used

    def _elide(self, text: str, px: int) -> str:
        """按像素截断（不是按字符）：中文与英文混排时字符数完全不可靠。"""
        if not text:
            return ""
        if self._font.measure(text) <= px:
            return text
        low, high = 0, len(text)
        while low < high:
            mid = (low + high + 1) // 2
            if self._font.measure(text[:mid] + "…") <= px:
                low = mid
            else:
                high = mid - 1
        return text[:low] + "…"

    # ----- 完整内容 -----
    def _show_tip(self, key: str):
        full = self._texts.get(key, "")
        lbl = self._labels.get(key)
        if not full or lbl is None or lbl.cget("text") == full:
            return
        self._hide_tip()
        try:
            tip = tk.Toplevel(self)
            tip.wm_overrideredirect(True)
            tip.configure(bg=theme.COLOR_BORDER_STRONG)
            tk.Label(tip, text=full, bg=theme.COLOR_CARD, fg=theme.COLOR_TEXT,
                     font=(FONT_FAMILY, FONT_SCALE["caption"]), padx=8, pady=4).pack()
            x = lbl.winfo_rootx()
            y = lbl.winfo_rooty() - 26
            tip.wm_geometry(f"+{x}+{max(0, y)}")
            self._tip = tip
        except Exception:
            self._tip = None

    def _hide_tip(self):
        if self._tip is not None:
            try:
                self._tip.destroy()
            except Exception:
                pass
            self._tip = None


class Card(tk.Frame):
    """白色卡片 + 极淡边框。"""
    def __init__(self, master, **kw):
        super().__init__(master, bg=theme.COLOR_CARD, highlightbackground=theme.COLOR_BORDER_STRONG,
                         highlightthickness=px(1), bd=0, **kw)

    def apply_theme(self):
        self.configure(bg=theme.COLOR_CARD, highlightbackground=theme.COLOR_BORDER_STRONG)


class Select(tk.Frame):
    """统一下拉选择器：扁平底 + 单线描边 + 右侧小箭头，点开弹出菜单。

    为什么不用 ttk.Combobox：Windows 的 ttk 用原生主题绘制，会画出立体描边和
    一个独立的箭头按钮，配色还跟着系统走，放在暗色工具条上就是四个白框，
    和旁边的 RelayEntry 完全不是一个语言。tk 原生控件才能做到「和输入框同高、
    同描边、同留白」，这里就按 RelayEntry 的规格把它画出来，全应用只有这一种下拉。
    """

    def __init__(self, master, textvariable=None, values=None, width=10,
                 command=None, bg=None, **kw):
        self._bg = bg or theme.COLOR_BG
        super().__init__(master, bg=self._bg, highlightthickness=px(1),
                         highlightbackground=theme.COLOR_BORDER_STRONG,
                         highlightcolor=theme.COLOR_BORDER_STRONG, bd=0, **kw)
        self.var = textvariable or tk.StringVar()
        self._values = list(values or [])
        self._command = command
        self._width = width                       # 以字符为单位的宽度，与输入框对齐
        text = self.var.get() or (self._values[0] if self._values else "")
        self._value = tk.Label(self, text=text, bg=theme.COLOR_ENTRY_BG, fg=theme.COLOR_TEXT,
                               font=(FONT_FAMILY, FONT_SIZE), anchor="w",
                               padx=9, width=width)
        self._value.pack(side="left", fill="both", expand=True)
        self._chev = tk.Label(self, text="▾", bg=theme.COLOR_ENTRY_BG,
                              fg=theme.COLOR_TEXT_MUTED, font=(FONT_FAMILY, FONT_SIZE - 2),
                              padx=7)
        self._chev.pack(side="right", fill="y")
        for w in (self, self._value, self._chev):
            w.bind("<Button-1>", self._popup)
            w.bind("<Enter>", lambda _e: self._hover(True))
            w.bind("<Leave>", lambda _e: self._hover(False))
        self._menu = None

    # ---- 与 ttk.Combobox 保持同名的三个方法，调用方不用改写法 ----
    def get(self):
        return self.var.get()

    def set(self, value):
        self.var.set(value)
        self._value.configure(text=value)

    def cget(self, key):
        if key == "values":
            return tuple(self._values)
        return super().cget(key)

    def configure(self, **kw):                    # noqa: D401 - 兼容 configure(values=...)
        if "values" in kw:
            self._values = list(kw.pop("values"))
        if "textvariable" in kw:
            self.var = kw.pop("textvariable")
        if kw:
            super().configure(**kw)

    config = configure

    def _hover(self, on):
        color = theme.COLOR_PRIMARY if on else theme.COLOR_BORDER_STRONG
        self.configure(highlightbackground=color, highlightcolor=color)

    def _popup(self, _event=None):
        if self._menu is not None:
            try:
                self._menu.unpost()
            except Exception:
                pass
        if not self._values:
            return
        m = tk.Menu(self, tearoff=0, bg=theme.COLOR_CARD, fg=theme.COLOR_TEXT,
                    activebackground=theme.COLOR_PRIMARY_SOFT,
                    activeforeground=theme.COLOR_PRIMARY, bd=0,
                    font=(FONT_FAMILY, FONT_SIZE))
        for v in self._values:
            m.add_command(label=v, command=lambda val=v: self._choose(val))
        self._menu = m
        try:
            m.tk_popup(self.winfo_rootx(), self.winfo_rooty() + self.winfo_height())
        finally:
            m.grab_release()

    def _choose(self, value):
        self.set(value)
        if self._command is not None:
            self._command(value)
        try:
            self.event_generate("<<ComboboxSelected>>")
        except Exception:
            pass

    def apply_theme(self):
        self.configure(bg=self._bg, highlightbackground=theme.COLOR_BORDER_STRONG)
        for w in (self._value, self._chev):
            w.configure(bg=theme.COLOR_ENTRY_BG)
        self._value.configure(fg=theme.COLOR_TEXT, font=(FONT_FAMILY, FONT_SIZE))
        self._chev.configure(fg=theme.COLOR_TEXT_MUTED)
