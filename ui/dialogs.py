# -*- coding: utf-8 -*-
"""设置对话框 & 源与订阅管理对话框。"""
import re
import threading
import tkinter as tk
from tkinter import ttk, messagebox

from config import (FONT_FAMILY, FONT_SIZE, PROTOCOL_LABELS,
                    theme, APP_NAME)
from core import detection as DETECTION
from core import fetcher
from core import store as core_store
from ui.style import (RoundedButton, RelayEntry, DialogTitle, Select, SectionTitle,
                      bind_selection_tools, after_alive, px)
from ui import theme_service

NL = chr(10)


def _entry(parent, **kw):
    return RelayEntry(parent, **kw)


def fit_window(win, width: int, height: int, pad: int = 72):
    """按内容算对话框实际需要多大，再夹到屏幕内。

    固定 geometry("520x520") 是「按钮被裁掉」这类问题的唯一根因：
    Windows 125% / 150% 缩放下，同样的字符串换行更多、行高更大，
    写在代码里的像素高度就不够了，最底下的「导入 / 取消」正好落在可视区之外。

    做法：先让 Tk 把内容排完（update_idletasks），取 reqwidth/reqheight 与设计值
    的较大者，再夹到屏幕的 90%，最后用结果设置窗口。内容比设计值大就长高，
    比设计值小就保持设计尺寸，不会变成一条窄缝。
    """
    win.update_idletasks()
    need_w = max(int(width), int(win.winfo_reqwidth()))
    need_h = max(int(height), int(win.winfo_reqheight()))
    sw = win.winfo_screenwidth() or 1920
    sh = win.winfo_screenheight() or 1080
    win.geometry(f"{min(need_w, sw - pad)}x{min(need_h, sh - pad)}")


class _PrefsDialog(tk.Toplevel):
    """配置域对话框基类：**一个对话框只承载一个功能域**。

    信息架构（一级页面 → 二级对话框，字段不跨域）：
        配置页 本地代理   → ListenDialog     监听地址 / 端口 / 访问 Token
        配置页 验证与选路 → RoutingDialog    延迟上限 / 速度下限 / 自动切换
        配置页 界面外观   → AppearanceDialog 主题
    历史上这些字段被塞进一个叫「设置」的弹窗里，于是"一级入口点进去看到的是
    另一套层级"。按域拆开后，二级标题与一级行同名，用户不会迷路。
    规范见 docs/03-视觉与文案.md。
    """

    TITLE = ""
    SUBTITLE = ""
    TIP = ""
    SIZE = "560x380"

    def __init__(self, master, settings: dict):
        super().__init__(master)
        self.title(self.TITLE)
        self.configure(bg=theme.COLOR_BG)
        self.settings = dict(settings)
        self.result = None
        self.resizable(False, False)
        self.transient(master)
        self.grab_set()

        body = tk.Frame(self, bg=theme.COLOR_BG, padx=24, pady=20)
        body.pack(fill="both", expand=True)
        DialogTitle(body, self.TITLE, self.SUBTITLE).pack(anchor="w", pady=(0, 14))

        grid_frame = tk.Frame(body, bg=theme.COLOR_BG)
        grid_frame.pack(fill="x")
        self._grid = grid_frame
        self._row_index = 1

        self._build(grid_frame, self.settings)

        tk.Label(grid_frame, text=self.TIP, bg=theme.COLOR_BG, fg=theme.COLOR_TEXT_FAINT,
                 font=(FONT_FAMILY, FONT_SIZE - 1), justify="left").grid(
            row=self._row_index, column=0, columnspan=2, sticky="w", pady=(14, 0))

        # 主操作为最右（Windows 习惯）：先 pack 的靠右，所以先保存后取消
        btns = tk.Frame(grid_frame, bg=theme.COLOR_BG)
        btns.grid(row=self._row_index + 1, column=0, columnspan=2, sticky="e", pady=(20, 0))
        RoundedButton(btns, "保存", command=self._save).pack(side="right")
        RoundedButton(btns, "取消", command=self._cancel, kind="ghost").pack(side="right", padx=(0, 8))

        w, _, h = self.SIZE.partition("x")
        fit_window(self, int(w), int(h or 380))
        self.geometry(f"+{master.winfo_rootx() + 80}+{master.winfo_rooty() + 80}")

    # ---------- 子类实现 ----------
    def _field(self, label_text, var, width=24):
        r = self._row_index
        tk.Label(self._grid, text=label_text, bg=theme.COLOR_BG, fg=theme.COLOR_TEXT_MUTED,
                 font=(FONT_FAMILY, FONT_SIZE)).grid(
            row=r, column=0, sticky="w", pady=7, padx=(0, 12))
        _entry(self._grid, textvariable=var, width=width).grid(row=r, column=1, sticky="w", pady=7)
        self._row_index += 1

    def _build(self, grid_frame, settings):
        raise NotImplementedError

    def _collect(self) -> dict:
        raise NotImplementedError

    def _save(self):
        try:
            data = self._collect()
        except ValueError as exc:
            messagebox.showerror("请检查输入", str(exc), parent=self)
            return
        self.result = data
        self.destroy()

    def _cancel(self):
        self.destroy()


class ListenDialog(_PrefsDialog):
    """本地代理：代理在哪听、谁能用。"""

    TITLE = "本地代理"
    SUBTITLE = "浏览器与终端把这台机器当代理时连接的地址"
    TIP = NL.join([
        "保存后立即重启监听；浏览器里已配置的代理需要刷新一次页面。",
        "访问 Token 留空表示只接受本机回环、不校验来源；填了之后请求需带",
        "Header：X-Relay-Token: <token>。HTTPS 站点走 CONNECT 隧道，TLS 端到端",
        "加密，本代理与出口都看不到明文。",
    ])
    SIZE = "580x408"

    def _build(self, g, s):
        self.host_var = tk.StringVar(value=s.get("local_host", "127.0.0.1"))
        self.port_var = tk.StringVar(value=str(s.get("local_port", 8888)))
        self.token_var = tk.StringVar(value=s.get("auth_token", ""))
        self._field("监听地址", self.host_var)
        self._field("监听端口", self.port_var)
        self._field("访问 Token", self.token_var, width=30)

    def _collect(self):
        try:
            port = int(self.port_var.get())
        except ValueError:
            raise ValueError("监听端口必须是 1-65535 的整数")
        if not (1 <= port <= 65535):
            raise ValueError("监听端口必须是 1-65535 的整数")
        return {
            "local_host": self.host_var.get().strip() or "127.0.0.1",
            "local_port": port,
            "auth_token": self.token_var.get().strip(),
        }


class RoutingDialog(_PrefsDialog):
    """验证与选路：测哪些、什么样的节点算合格、失效后换不换。"""

    TITLE = "验证与选路"
    SUBTITLE = "抓多少、测哪些、什么样的算合格、失效后换不换"
    TIP = NL.join([
        "抓取范围由「公开源」里逐条开关决定；这里管一次抓取的量与并发。",
        "同时抓取的源：一次并发请求几个源。免费源多数会超时，开太多反而互相抢占带宽。",
        "同时探测的节点：一次并发验证几个节点。上限 64 与安卓同一口径，候选少于设定值时按候选数探测。",
        "单源上限 / 本次总量：单个源最多留多少条、一轮最多留多少条，超出按来源顺序截断。",
        "检测范围：「只测待测」只测没测过或 10 分钟内没测过的；「全部重测」不看新鲜度，一条不留。",
        "快筛样本：抓完先抽这么多个试开隧道，填 0 就是不抽样、全部试一遍（更慢，结论更硬）。",
        "延迟上限与速度下限是准入门槛：超过上限或低于下限的节点不会被选为出口。",
        "改完对下一次抓取、检测与选路即生效，不需要重启代理。",
    ])
    SIZE = "600x700"

    ROLE_LABELS = {DETECTION.SCOPE_PENDING: DETECTION.LABELS[DETECTION.SCOPE_PENDING],
                   DETECTION.SCOPE_ALL: DETECTION.LABELS[DETECTION.SCOPE_ALL]}
    LABEL_ROLES = {v: k for k, v in ROLE_LABELS.items()}

    def _build(self, g, s):
        from core import ready as ready_mod
        self.probe_var = tk.StringVar(value=str(s.get("probe_workers") or 16))
        self._field(f"同时探测的节点 (1-{ready_mod.MAX_PROBE_WORKERS})", self.probe_var)
        self.workers_var = tk.StringVar(value=str(s.get("fetch_workers") or fetcher.FETCH_WORKERS))
        self.per_src_var = tk.StringVar(value=str(s.get("fetch_per_source") or fetcher.MAX_PER_SOURCE))
        self.total_var = tk.StringVar(value=str(s.get("fetch_total") or fetcher.MAX_FETCH_RESULTS))
        self._field("同时抓取的源 (1-32)", self.workers_var)
        self._field("单源上限 (条)", self.per_src_var)
        self._field("本次总量 (条)", self.total_var)

        scope_row = self._row_index
        tk.Label(g, text="检测范围", bg=theme.COLOR_BG, fg=theme.COLOR_TEXT_MUTED,
                 font=(FONT_FAMILY, FONT_SIZE)).grid(
            row=scope_row, column=0, sticky="w", pady=7, padx=(0, 12))
        cur = DETECTION.scope_of(s)
        self.scope_var = tk.StringVar(value=self.ROLE_LABELS[cur])
        Select(g, textvariable=self.scope_var,
               values=[self.ROLE_LABELS[DETECTION.SCOPE_PENDING],
                       self.ROLE_LABELS[DETECTION.SCOPE_ALL]], width=12).grid(
            row=scope_row, column=1, sticky="w", pady=7)
        self._row_index += 1
        self.sample_var = tk.StringVar(value=str(DETECTION.sample_of(s)))
        self._field("快筛样本 (个)", self.sample_var)
        self.max_lat_var = tk.StringVar(value=str(s.get("max_latency_ms", 3000)))
        self.min_spd_var = tk.StringVar(value=str(s.get("min_speed_kbps", 0)))
        self.auto_var = tk.IntVar(value=1 if s.get("auto_switch", True) else 0)
        self._field("延迟上限 (ms)", self.max_lat_var)
        self._field("速度下限 (KB/s)", self.min_spd_var)
        tk.Checkbutton(g, text="出口失效时自动切换", variable=self.auto_var,
                       bg=theme.COLOR_BG, fg=theme.COLOR_TEXT, font=(FONT_FAMILY, FONT_SIZE),
                       activebackground=theme.COLOR_BG, selectcolor=theme.COLOR_CARD,
                       bd=0, highlightthickness=0).grid(
            row=self._row_index, column=0, columnspan=2, sticky="w", pady=7)
        self._row_index += 1

    def _collect(self):
        from core import ready as ready_mod
        try:
            max_lat = int(self.max_lat_var.get())
            min_spd = float(self.min_spd_var.get())
            sample = int(self.sample_var.get())
            workers = int(self.workers_var.get())
            per_src = int(self.per_src_var.get())
            total = int(self.total_var.get())
        except ValueError:
            raise ValueError("延迟上限需为整数毫秒，速度下限与各抓取量需为数字")
        if max_lat <= 0 or min_spd < 0:
            raise ValueError("延迟上限需大于 0，速度下限不能为负")
        try:
            probe = int(self.probe_var.get())
        except ValueError:
            raise ValueError("同时探测的节点需为整数")
        if not (1 <= probe <= ready_mod.MAX_PROBE_WORKERS):
            raise ValueError(f"同时探测的节点需在 1-{ready_mod.MAX_PROBE_WORKERS} 之间")
        if not (1 <= workers <= 32):
            raise ValueError("同时抓取的源需在 1-32 之间")
        if not (1 <= per_src <= 20000):
            raise ValueError("单源上限需在 1-20000 条之间")
        if not (1 <= total <= 50000):
            raise ValueError("本次总量需在 1-50000 条之间")
        if per_src > total:
            raise ValueError("单源上限不能大于本次总量")
        if sample < 0 or sample > DETECTION.SAMPLE_MAX:
            raise ValueError(f"快筛样本需在 0（不限）到 {DETECTION.SAMPLE_MAX} 之间")
        scope = self.LABEL_ROLES.get(self.scope_var.get(), DETECTION.SCOPE_PENDING)
        return {
            "probe_workers": probe,
            "fetch_workers": workers,
            "fetch_per_source": per_src,
            "fetch_total": total,
            "check_scope": scope,
            "quick_sample": DETECTION.normalize_sample(sample),
            "max_latency_ms": max_lat,
            "min_speed_kbps": min_spd,
            "auto_switch": bool(self.auto_var.get()),
        }


class AppearanceDialog(_PrefsDialog):
    """界面外观：主题。"""

    TITLE = "界面外观"
    SUBTITLE = "配色方案，切换后立即应用到窗口、弹窗与状态栏"
    TIP = "选择会被记住，下次启动沿用。浅色适合白天与投屏，暗色适合长时间盯屏。"
    SIZE = "540x262"

    def _build(self, g, s):
        self.theme_var = tk.StringVar(value=s.get("theme", "dark"))
        row = self._row_index
        tk.Label(g, text="主题", bg=theme.COLOR_BG, fg=theme.COLOR_TEXT_MUTED,
                 font=(FONT_FAMILY, FONT_SIZE)).grid(
            row=row, column=0, sticky="w", pady=7, padx=(0, 12))
        theme_row = tk.Frame(g, bg=theme.COLOR_BG)
        theme_row.grid(row=row, column=1, sticky="w", pady=7)
        self._row_index += 1
        for val, lbl in (("dark", "暗色"), ("light", "浅色")):
            tk.Radiobutton(theme_row, text=lbl, variable=self.theme_var, value=val,
                           bg=theme.COLOR_BG, fg=theme.COLOR_TEXT,
                           activebackground=theme.COLOR_BG, selectcolor=theme.COLOR_CARD,
                           font=(FONT_FAMILY, FONT_SIZE), bd=0, highlightthickness=0,
                           command=lambda v=val: self._on_theme_change(v)).pack(
                side="left", padx=(0, 14))

    def _on_theme_change(self, val):
        """点主题立即整树换肤（theme_service 负责弹窗与主窗口同步）。"""
        root = self.master.winfo_toplevel() if hasattr(self.master, "winfo_toplevel") else self.master
        theme_service.apply(val, root)

    def _collect(self):
        return {"theme": self.theme_var.get()}


# 兼容旧名（早期脚本引用 SettingsDialog）：等价于本地代理域
SettingsDialog = ListenDialog


class SourcesDialog(tk.Toplevel):
    """公开源管理：镜像配置、抓取状态回显、增删改。

    列表首列为启用开关，双击任意行可编辑该公开源。
    """
    def __init__(self, master, sources):
        super().__init__(master)
        self.title("公开源管理")
        self.configure(bg=theme.COLOR_BG)
        self.result = None
        # 深拷贝并补 enabled 字段（默认启用）+ 状态字段
        self.sources = []
        for s in sources:
            d = dict(s)
            if "enabled" not in d:
                d["enabled"] = True
            d.setdefault("last_status", "N")
            d.setdefault("last_count", 0)
            d.setdefault("last_fetched_at", 0)
            d.setdefault("mirrors", [])
            d.setdefault("last_error", "")
            self.sources.append(d)
        self.transient(master)
        self.grab_set()

        body = tk.Frame(self, bg=theme.COLOR_BG, padx=20, pady=20)
        body.pack(fill="both", expand=True)

        DialogTitle(body, "公开源",
                    "点首列切换启用 · 双击行编辑 · 解析器 auto 自适应订阅与明文；"
                    "单源条数上限在「配置 · 验证与选路」里调，默认 500").pack(
            anchor="w", pady=(0, 12))

        cols = ("idx", "enabled", "name", "url", "parser", "proto", "status", "count")
        tree_wrap = tk.Frame(body, bg=theme.COLOR_CARD, highlightbackground=theme.COLOR_BORDER_STRONG,
                             highlightthickness=px(1))
        tree_wrap.pack(fill="both", expand=True)
        tree = ttk.Treeview(tree_wrap, columns=cols, show="headings", height=14)
        for c, h, w, a in [
            ("idx", "#", 38, "center"),
            ("enabled", "开关", 54, "center"),
            ("name", "名称", 170, "w"),
            ("url", "URL", 420, "w"),
            ("parser", "解析器", 88, "w"),
            ("proto", "协议", 68, "w"),
            ("status", "状态 / 失败原因", 150, "w"),
            ("count", "源内条数", 76, "e"),
        ]:
            if c == "enabled":
                tree.heading(c, text=h, command=lambda: self._toggle_all())
            else:
                tree.heading(c, text=h)
            tree.column(c, width=w, anchor=a, stretch=(c == "url"))
        tree.pack(side="left", fill="both", expand=True)
        vsb = ttk.Scrollbar(tree_wrap, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        self.tree = tree
        tree.bind("<Button-1>", self._on_tree_click)
        tree.bind("<Double-1>", self._on_double)

        form = tk.Frame(body, bg=theme.COLOR_BG)
        form.pack(fill="x", pady=(16, 0))
        # 第一行：输入控件（名称/URL/解析/协议）
        row1 = tk.Frame(form, bg=theme.COLOR_BG)
        row1.pack(fill="x")
        self.e_name = _entry(row1, width=14)
        self.e_url = _entry(row1, width=52)
        self.cb_parser = Select(row1, width=11, values=["plain", "auto", "html_table",
                                                       "geonode_json", "subscription"])
        self.cb_parser.set("plain")
        self.cb_proto = Select(row1, width=7,
                               values=["http", "https", "socks4", "socks5", "auto"])
        self.cb_proto.set("http")
        self.e_name.set_placeholder("名称")
        self.e_url.set_placeholder("https://...")
        tk.Label(row1, text="源  ", bg=theme.COLOR_BG, fg=theme.COLOR_TEXT_MUTED,
                 font=(FONT_FAMILY, FONT_SIZE)).pack(side="left")
        self.e_name.pack(side="left", padx=(0, 6))
        self.e_url.pack(side="left", padx=(0, 6), fill="x", expand=True)
        self.cb_parser.pack(side="left", padx=(0, 6))
        self.cb_proto.pack(side="left", padx=(0, 6))

        # 第二行：操作按钮（+添加 / 编辑选中 / 删除）
        row2 = tk.Frame(form, bg=theme.COLOR_BG)
        row2.pack(fill="x", pady=(10, 0))
        tk.Label(row2, text="操作", bg=theme.COLOR_BG, fg=theme.COLOR_TEXT_MUTED,
                 font=(FONT_FAMILY, FONT_SIZE)).pack(side="left")
        RoundedButton(row2, "+ 添加", command=self._add, kind="soft").pack(side="left", padx=6)
        btn_edit = RoundedButton(row2, "编辑选中", command=self._edit_selected, kind="soft")
        btn_edit.pack(side="left", padx=6)
        btn_del = RoundedButton(row2, "删除选中", command=self._del, kind="danger")
        btn_del.pack(side="left", padx=6)
        btn_test = RoundedButton(row2, "测试选中", command=self._test_selected, kind="soft")
        btn_test.pack(side="left", padx=6)
        RoundedButton(row2, "清理失效", command=self._clean_failed, kind="ghost").pack(side="left", padx=6)
        bind_selection_tools(tree, [(btn_edit, "先在列表里选中要编辑的源"),
                                    (btn_del, "先在列表里选中要删除的源"),
                                    (btn_test, "先在列表里选中要测试的源")])

        # 状态回显行
        status_row = tk.Frame(body, bg=theme.COLOR_BG)
        status_row.pack(fill="x", pady=(14, 0))
        self.status_lbl = tk.Label(status_row, text="状态：尚未抓取（主界面点「抓取节点」后回显每条结果）",
                                   bg=theme.COLOR_BG, fg=theme.COLOR_TEXT_FAINT,
                                   font=(FONT_FAMILY, FONT_SIZE - 1))
        self.status_lbl.pack(side="left")

        self._render()

        btns = tk.Frame(body, bg=theme.COLOR_BG)
        btns.pack(fill="x", pady=(16, 0))
        from config import DEFAULT_SOURCES
        RoundedButton(btns, f"恢复默认 {len(DEFAULT_SOURCES)} 内建源", command=self._reset, kind="ghost").pack(side="left")
        RoundedButton(btns, "取消", command=self._cancel, kind="ghost").pack(side="right", padx=(8, 0))
        RoundedButton(btns, "保存", command=self._save).pack(side="right")

        fit_window(self, 1120, 660)
        self.update_idletasks()
        self.geometry(f"+{master.winfo_rootx()+40}+{master.winfo_rooty()+40}")

    # ---- 状态辅助 ----
    def _status_meta(self, s):
        st = s.get("last_status", "N")
        if st == "OK":
            return "●", theme.COLOR_GOOD
        if st == "ERR":
            return "○", theme.COLOR_BAD
        if st == "SUSPECT":
            return "○", theme.COLOR_WARN
        return "-", theme.COLOR_TEXT_FAINT

    def _render(self):
        self.tree.delete(*self.tree.get_children())
        st = core_store.source_stats(self.sources)
        cap = self._per_source_cap()
        for i, s in enumerate(self.sources):
            chk = "●" if s.get("enabled", True) else "○"
            dot, color = self._status_meta(s)
            proto = s.get("protocol", "http")
            status = s.get("last_status", "N")
            if status == "ERR":
                status_txt = "○ 失败 · " + (s.get("last_error") or "原因未知")
            elif status == "SUSPECT":
                status_txt = "○ 结构异常 · " + (s.get("last_error") or "原因未知")
            elif status == "OK":
                status_txt = "● 正常"
                if s.get("last_skipped"):
                    status_txt += " · 剔除 " + str(s["last_skipped"])
            else:
                status_txt = "- 未测"
            n = int(s.get("last_count") or 0)
            count_txt = ""
            if status == "OK":
                count_txt = str(n)
                # 源内条数超过单源上限时给出「采用」数，解释池子为何比源小
                if 0 < cap < n:
                    count_txt = f"{n} 条 / 采用 {cap}"
            self.tree.insert("", "end", values=(
                i + 1, chk, s.get("name", ""),
                s.get("url", ""), s.get("parser", "plain"),
                PROTOCOL_LABELS.get(proto, proto),
                status_txt, count_txt,
            ))
        self.status_lbl.configure(
            text=f"状态：正常 {st['ok']} 源 · 失败 {st['err']} 源 · 未测 {st['untested']} 源"
                 f"（合计 {st['total']} 源，点「抓取节点」后回显）")

    def _per_source_cap(self) -> int:
        """单源上限取「配置 · 抓取」里用户设的值，取不到用出厂值。"""
        try:
            from core import store as _st
            cfg = _st.load_settings()
            return int(cfg.get("fetch_per_source") or 500)
        except Exception:
            return 500

    def _on_tree_click(self, event):
        region = self.tree.identify("region", event.x, event.y)
        if region != "cell":
            return
        col = self.tree.identify_column(event.x)
        if col != "#2":  # 第二列 enabled 开关
            return
        row = self.tree.identify_row(event.y)
        if not row:
            return
        idx = self.tree.index(row)
        if 0 <= idx < len(self.sources):
            self.sources[idx]["enabled"] = not self.sources[idx].get("enabled", True)
            self._render()

    def _on_double(self, event):
        self._edit_selected()

    def _toggle_all(self):
        all_on = all(s.get("enabled", True) for s in self.sources)
        for s in self.sources:
            s["enabled"] = not all_on
        self._render()

    def _selected_idx(self):
        sel = self.tree.selection()
        if not sel:
            return None
        return self.tree.index(sel[0])

    def _add(self):
        name = self.e_name.get().strip()
        url = self.e_url.get().strip()
        if not url:
            messagebox.showerror("错误", "URL 不能为空", parent=self)
            return
        s = {"name": name or url[:30], "url": url,
             "parser": self.cb_parser.get(), "protocol": self.cb_proto.get(),
             "enabled": True,
             "mirrors": [], "last_status": "N", "last_count": 0,
             "last_fetched_at": 0}
        self.sources.append(s)
        self._render()
        self._clear_form()

    def _edit_selected(self):
        idx = self._selected_idx()
        if idx is None or not (0 <= idx < len(self.sources)):
            messagebox.showinfo("提示", "请先选中要编辑的公开源（双击任意行也可编辑）", parent=self)
            return
        s = self.sources[idx]
        EditSourceDialog(self, s, on_save=self._render)

    def _del(self):
        idx = self._selected_idx()
        if idx is None or not (0 <= idx < len(self.sources)):
            return
        s = self.sources[idx]
        if core_store.is_default_source(s.get("url", "")):
            messagebox.showinfo(
                "内置源",
                "内置源不可删除（删掉下次启动会被内置清单补回来），\n"
                "改用它前面的开关停用即可。",
                parent=self,
            )
            return
        if messagebox.askyesno(
            "确认",
            f"删除「{s.get('name', '')}」？\n只移除这条源的登记，已经抓进池子的节点仍保留。",
            parent=self,
        ):
            self.sources.pop(idx)
            self._render()

    def _test_selected(self):
        """只抓选中的这一条源：真实请求、真实解析，结果回写该行。"""
        idx = self._selected_idx()
        if idx is None or not (0 <= idx < len(self.sources)):
            messagebox.showinfo("提示", "请先选中要测试的公开源", parent=self)
            return
        s = self.sources[idx]
        name = s.get("name", "")
        self.status_lbl.configure(text=f"测试中：{name}（最多等 {int((s.get('timeout') or 20000)/1000)} 秒）")

        def work():
            try:
                items = fetcher.fetch_source(s)
                line = (f"{name}：正常，{len(items)} 条" if items
                        else f"{name}：失败，{s.get('last_error') or '解析 0 条'}")
            except Exception:
                line = f"{name}：失败，{s.get('last_error') or '连不上'}"

            def done():
                self._render()
                self.status_lbl.configure(text=line)

            after_alive(self, 0, done)

        threading.Thread(target=work, daemon=True).start()

    def _clean_failed(self):
        """清理失效源：自定义源删除，内置源停用（内置删了会被补回来，那是假动作）。"""
        failed = [s for s in self.sources if s.get("last_status") == "ERR"]
        if not failed:
            messagebox.showinfo("提示", "没有处于「失败」状态的源", parent=self)
            return
        custom = [s for s in failed if not core_store.is_default_source(s.get("url", ""))]
        builtin = [s for s in failed if core_store.is_default_source(s.get("url", ""))]
        msg = f"删除 {len(custom)} 个自定义失效源，停用 {len(builtin)} 个内置失效源？"
        if not messagebox.askyesno("清理失效源", msg, parent=self):
            return
        custom_urls = {s.get("url") for s in custom}
        self.sources = [s for s in self.sources if s.get("url") not in custom_urls]
        for s in self.sources:
            if s.get("last_status") == "ERR" and core_store.is_default_source(s.get("url", "")):
                s["enabled"] = False
        self._render()
        messagebox.showinfo(
            "已清理",
            f"删除 {len(custom)} 个自定义失效源，停用 {len(builtin)} 个内置失效源",
            parent=self,
        )

    def _clear_form(self):
        self.e_name.delete(0, "end"); self.e_name.insert(0, "名称")
        self.e_url.delete(0, "end"); self.e_url.insert(0, "https://...")
        self.cb_parser.set("plain")
        self.cb_proto.set("http")

    def _reset(self):
        from config import DEFAULT_SOURCES
        self.sources = [dict(s, enabled=True) for s in DEFAULT_SOURCES]
        self._render()

    def _save(self):
        self.result = self.sources
        self.destroy()

    def _cancel(self):
        self.destroy()


class EditSourceDialog(tk.Toplevel):
    """编辑单个源：名称/URL/解析器/协议/分类/镜像/超时。"""
    def __init__(self, master, source: dict, on_save=None):
        super().__init__(master)
        self.title(f"编辑源 · {source.get('name', '')}")
        self.configure(bg=theme.COLOR_BG)
        self.on_save = on_save
        self.resizable(False, False)
        self.transient(master)
        self.grab_set()

        body = tk.Frame(self, bg=theme.COLOR_BG, padx=24, pady=22)
        body.pack(fill="both", expand=True)

        def row(label_text, r):
            tk.Label(body, text=label_text, bg=theme.COLOR_BG, fg=theme.COLOR_TEXT_MUTED,
                     font=(FONT_FAMILY, FONT_SIZE)).grid(
                row=r, column=0, sticky="w", pady=6, padx=(0, 12))

        row("名称", 0)
        self.e_name = _entry(body, width=44)
        self.e_name.insert(0, source.get("name", ""))
        self.e_name.grid(row=0, column=1, sticky="w", pady=6)

        row("URL", 1)
        self.e_url = _entry(body, width=60)
        self.e_url.insert(0, source.get("url", ""))
        self.e_url.grid(row=1, column=1, sticky="w", pady=6)

        row("解析器", 2)
        self.cb_parser = Select(body, width=11, values=["plain", "auto", "html_table",
                                                       "geonode_json", "subscription"])
        self.cb_parser.set(source.get("parser", "plain"))
        self.cb_parser.grid(row=2, column=1, sticky="w", pady=6)

        row("协议", 3)
        self.cb_proto = Select(body, width=7,
                               values=["http", "https", "socks4", "socks5", "auto"])
        self.cb_proto.set(source.get("protocol", "http"))
        self.cb_proto.grid(row=3, column=1, sticky="w", pady=6)

        row("超时(ms)", 4)
        self.e_timeout = _entry(body, width=10)
        self.e_timeout.insert(0, str(source.get("timeout", 20000)))
        self.e_timeout.grid(row=4, column=1, sticky="w", pady=6)

        row("镜像(每行一个)", 5)
        mir_wrap = tk.Frame(body, bg=theme.COLOR_CARD, highlightbackground=theme.COLOR_BORDER_STRONG,
                            highlightthickness=px(1))
        mir_wrap.grid(row=5, column=1, sticky="ew", pady=6)
        self.txt_mirrors = tk.Text(mir_wrap, height=4, bg=theme.COLOR_CARD, fg=theme.COLOR_TEXT,
                                   font=(FONT_FAMILY, FONT_SIZE), relief="flat",
                                   padx=8, pady=6)
        self.txt_mirrors.pack(side="left", fill="both", expand=True)
        self.txt_mirrors.insert("1.0", "\n".join(source.get("mirrors") or []))

        tip = ("GitHub 源可自动生成镜像（保存时若为空会按规则补 gh-proxy/ghfast）。\n"
               "auto / subscription 解析器会把 Clash YAML / Base64 / 分享链接解析为 SS / VMess / VLESS / Trojan 节点。")
        tk.Label(body, text=tip, bg=theme.COLOR_BG, fg=theme.COLOR_TEXT_FAINT,
                 font=(FONT_FAMILY, FONT_SIZE - 1), justify="left").grid(
            row=6, column=0, columnspan=2, sticky="w", pady=(14, 0))

        btns = tk.Frame(body, bg=theme.COLOR_BG)
        btns.grid(row=7, column=0, columnspan=2, sticky="e", pady=(20, 0))
        RoundedButton(btns, "取消", command=self.destroy, kind="ghost").pack(side="right", padx=(8, 0))
        RoundedButton(btns, "保存", command=self._save).pack(side="right")

        fit_window(self, 600, 520)
        self.update_idletasks()
        self.geometry(f"+{master.winfo_rootx()+80}+{master.winfo_rooty()+40}")

    def _save(self):
        mirrors = [m.strip() for m in self.txt_mirrors.get("1.0", "end").splitlines()
                   if m.strip()]
        # GitHub 源自动补镜像
        url = self.e_url.get().strip()
        if not mirrors and url.startswith("https://raw.githubusercontent.com/"):
            from config import _gh_mirrors
            mirrors = _gh_mirrors(url)
        self.source.update({
            "name": self.e_name.get().strip() or url[:30],
            "url": url, "parser": self.cb_parser.get(),
            "protocol": self.cb_proto.get(),
            "mirrors": mirrors, "timeout": int(self.e_timeout.get() or 20000),
        })
        if self.on_save:
            self.on_save()
        self.destroy()


class RulesDialog(tk.Toplevel):
    """智能分流规则管理：直连清单 / 代理清单。"""
    def __init__(self, master, direct_domains, proxy_domains):
        super().__init__(master)
        self.title("智能分流规则")
        self.configure(bg=theme.COLOR_BG)
        self.result = None
        self.direct = list(direct_domains or [])
        self.proxy = list(proxy_domains or [])
        self.transient(master)
        self.grab_set()

        body = tk.Frame(self, bg=theme.COLOR_BG, padx=20, pady=20)
        body.pack(fill="both", expand=True)

        tk.Label(body, text="智能分流规则", bg=theme.COLOR_BG, fg=theme.COLOR_TEXT,
                 font=(FONT_FAMILY, 13, "bold")).pack(anchor="w", pady=(0, 6))
        tk.Label(body, text="命中规则：域名等于该项，或以 .该项 结尾（如 baidu.com 命中 www.baidu.com）\n"
                            "优先级：强制代理 > 直连 > 默认走代理",
                 bg=theme.COLOR_BG, fg=theme.COLOR_TEXT_FAINT,
                 font=(FONT_FAMILY, FONT_SIZE - 1), justify="left").pack(anchor="w", pady=(0, 14))

        cols = tk.Frame(body, bg=theme.COLOR_BG)
        cols.pack(fill="both", expand=True)
        left = tk.Frame(cols, bg=theme.COLOR_BG)
        left.pack(side="left", fill="both", expand=True, padx=(0, 10))
        right = tk.Frame(cols, bg=theme.COLOR_BG)
        right.pack(side="left", fill="both", expand=True)

        self._build_list(left, "直连清单（国内直连，不走代理）",
                         self.direct, "direct")
        self._build_list(right, "强制代理清单（海外，必走代理）",
                         self.proxy, "proxy")

        btns = tk.Frame(body, bg=theme.COLOR_BG)
        btns.pack(fill="x", pady=(16, 0))
        RoundedButton(btns, "恢复默认", command=self._reset, kind="ghost").pack(side="left")
        RoundedButton(btns, "取消", command=self._cancel, kind="ghost").pack(side="right", padx=(8, 0))
        RoundedButton(btns, "保存", command=self._save).pack(side="right")

        fit_window(self, 720, 460)
        self.update_idletasks()
        self.geometry(f"+{master.winfo_rootx()+60}+{master.winfo_rooty()+60}")

    def _build_list(self, parent, title, items, key):
        tk.Label(parent, text=title, bg=theme.COLOR_BG, fg=theme.COLOR_TEXT_MUTED,
                 font=(FONT_FAMILY, FONT_SIZE, "bold")).pack(anchor="w", pady=(0, 6))
        wrap = tk.Frame(parent, bg=theme.COLOR_CARD, highlightbackground=theme.COLOR_BORDER_STRONG,
                        highlightthickness=px(1))
        wrap.pack(fill="both", expand=True)
        tree = ttk.Treeview(wrap, columns=("d",), show="headings", height=12)
        tree.heading("d", text="域名")
        tree.column("d", width=240, anchor="w")
        tree.pack(side="left", fill="both", expand=True)
        vsb = ttk.Scrollbar(wrap, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        for d in items:
            tree.insert("", "end", values=(d,))
        setattr(self, f"tree_{key}", tree)

        form = tk.Frame(parent, bg=theme.COLOR_BG)
        form.pack(fill="x", pady=(8, 0))
        e = _entry(form, width=22)
        e.insert(0, "example.com")
        e.pack(side="left", padx=(0, 6))
        RoundedButton(form, "+ 添加", command=lambda: self._add(key, e), kind="soft").pack(side="left", padx=(0, 6))
        RoundedButton(form, "删除", command=lambda: self._del(key), kind="danger").pack(side="left")

    def _add(self, key, entry):
        val = entry.get().strip().lower().lstrip(".")
        if not val:
            return
        tree = getattr(self, f"tree_{key}")
        lst = getattr(self, key)
        if val not in lst:
            lst.append(val)
            tree.insert("", "end", values=(val,))
        entry.delete(0, "end")
        entry.insert(0, "example.com")

    def _del(self, key):
        tree = getattr(self, f"tree_{key}")
        lst = getattr(self, key)
        for it in tree.selection():
            idx = tree.index(it)
            tree.delete(it)
            if 0 <= idx < len(lst):
                lst.pop(idx)

    def _reset(self):
        from config import DIRECT_DOMAINS_CN, PROXY_DOMAINS
        self.direct = list(DIRECT_DOMAINS_CN)
        self.proxy = list(PROXY_DOMAINS)
        for key in ("direct", "proxy"):
            tree = getattr(self, f"tree_{key}")
            tree.delete(*tree.get_children())
            for d in getattr(self, key):
                tree.insert("", "end", values=(d,))

    def _save(self):
        self.result = {"direct_domains": self.direct,
                       "proxy_domains": self.proxy}
        self.destroy()

    def _cancel(self):
        self.destroy()


class FeedEditDialog(tk.Toplevel):
    """改一条已登记订阅：名称 + 地址。

    地址是本机自己的凭据，编辑时按原文显示（列表里脱敏是为了截图/共享时不外泄）。
    """

    def __init__(self, master, feed):
        super().__init__(master)
        self.title("编辑订阅")
        self.configure(bg=theme.COLOR_BG)
        self.result = None
        self.transient(master)
        self.grab_set()

        body = tk.Frame(self, bg=theme.COLOR_BG, padx=22, pady=20)
        body.pack(fill="both", expand=True)
        DialogTitle(body, "· 编辑订阅", "改名不影响节点；改地址会重新解析，节点按新来源记账").pack(
            anchor="w", pady=(0, 12))

        tk.Label(body, text="名称", bg=theme.COLOR_BG, fg=theme.COLOR_TEXT_MUTED,
                 font=(FONT_FAMILY, FONT_SIZE)).pack(anchor="w")
        self.e_name = RelayEntry(body, width=52)
        self.e_name.insert(0, feed.get("name") or "")
        self.e_name.pack(fill="x", pady=(4, 12))

        tk.Label(body, text="订阅地址", bg=theme.COLOR_BG, fg=theme.COLOR_TEXT_MUTED,
                 font=(FONT_FAMILY, FONT_SIZE)).pack(anchor="w")
        self.e_url = RelayEntry(body, width=52)
        self.e_url.insert(0, feed.get("url") or "")
        self.e_url.pack(fill="x", pady=(4, 6))
        tk.Label(body, text="只支持 http:// 或 https://；改完点「刷新选中」才会拉到新内容",
                 bg=theme.COLOR_BG, fg=theme.COLOR_TEXT_FAINT,
                 font=(FONT_FAMILY, FONT_SIZE - 1)).pack(anchor="w")

        btns = tk.Frame(body, bg=theme.COLOR_BG)
        btns.pack(fill="x", pady=(16, 0))
        RoundedButton(btns, "取消", command=self.destroy, kind="ghost").pack(side="right", padx=(8, 0))
        RoundedButton(btns, "保存", command=self._save).pack(side="right")
        fit_window(self, 560, 300)
        self.update_idletasks()
        self.geometry(f"+{master.winfo_rootx()+80}+{master.winfo_rooty()+70}")

    def _save(self):
        url = self.e_url.get().strip()
        if not url.startswith(("http://", "https://")):
            messagebox.showerror("地址不对", "订阅地址需以 http:// 或 https:// 开头", parent=self)
            return
        self.result = {"name": self.e_name.get().strip(), "url": url}
        self.destroy()


class SubscriptionsDialog(tk.Toplevel):
    """订阅源：已登记的自备订阅清单（配置域，不是导入动作）。

    与首页「订阅导入」的分工是固定的：

        首页工具栏 · 订阅导入   动作：粘贴地址或内容，导一次
        配置 · 订阅源           配置：已登记订阅的刷新 / 停用 / 移除

    订阅地址里带 token，属凭据：列表只显示脱敏地址，真实地址只在刷新时用。
    """

    COLS = ("enabled", "name", "url", "count", "usage", "expire", "reset", "format", "updated", "status")

    def __init__(self, master, pull=None, on_applied=None):
        """pull(ids) 在线程里抓取并返回 (结果列表, 合并后的节点池)；
        on_applied(结果, 节点池) 在主线程被调用，用来刷新主界面。"""
        super().__init__(master)
        self.title("订阅源")
        self.configure(bg=theme.COLOR_BG)
        self.action = None
        self._pull = pull
        self._on_applied = on_applied
        self._busy = False
        self.resizable(True, True)
        self.transient(master)
        self.grab_set()

        body = tk.Frame(self, bg=theme.COLOR_BG, padx=20, pady=20)
        body.pack(fill="both", expand=True)

        DialogTitle(body, "· 订阅源",
                    "每一行是一条自备订阅 · 停用后不参与刷新与选路 · 地址脱敏显示").pack(
            anchor="w", pady=(0, 12))

        tree_wrap = tk.Frame(body, bg=theme.COLOR_CARD, highlightbackground=theme.COLOR_BORDER_STRONG,
                             highlightthickness=px(1))
        tree_wrap.pack(fill="both", expand=True)
        tree = ttk.Treeview(tree_wrap, columns=self.COLS, show="headings", height=12)
        for c, h, w, a in [
            ("enabled", "开关", 52, "center"),
            ("name", "名称", 130, "w"),
            ("url", "订阅地址", 200, "w"),
            ("count", "节点", 56, "e"),
            # 订阅服务端只在响应头里给用量（subscription-userinfo），拿不到就空着，
            # 不填 0/0 这种编出来的数字
            # 流量与到期各占一列：合成一句时列宽总差几十像素，被省略号砍掉的正是日期
            ("usage", "流量", 180, "w"),
            ("expire", "到期", 175, "w"),
            # 到期与重置是两个概念，各占一列：到期决定还能不能用，重置决定这一周期何时清零
            ("reset", "流量重置", 150, "w"),
            ("format", "格式", 90, "w"),
            ("updated", "上次刷新", 125, "w"),
            ("status", "状态", 175, "w"),
        ]:
            # 表头与单元格同锚点，否则表头居中、内容左对齐会看起来像两套列
            tree.heading(c, text=h, anchor=a)
            tree.column(c, width=w, minwidth=w, anchor=a,
                        stretch=(c in ("url", "status")))
        tree.pack(side="left", fill="both", expand=True)
        vsb = ttk.Scrollbar(tree_wrap, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        self.tree = tree

        btns = tk.Frame(body, bg=theme.COLOR_BG)
        btns.pack(fill="x", pady=(14, 0))
        btn_refresh_one = RoundedButton(btns, "刷新选中",
                                       command=lambda: self._refresh(only_selected=True),
                                       kind="soft")
        btn_refresh_one.pack(side="left", padx=(0, 6))
        RoundedButton(btns, "刷新全部", command=lambda: self._refresh(only_selected=False),
                      kind="soft").pack(side="left", padx=6)
        btn_edit = RoundedButton(btns, "编辑选中", command=self._edit, kind="soft")
        btn_edit.pack(side="left", padx=6)
        btn_toggle = RoundedButton(btns, "启用 / 停用", command=self._toggle, kind="ghost")
        btn_toggle.pack(side="left", padx=6)
        btn_remove = RoundedButton(btns, "删除选中", command=self._remove, kind="danger")
        btn_remove.pack(side="left", padx=6)
        RoundedButton(btns, "添加订阅…", command=self._add, kind="ghost").pack(side="right", padx=(8, 0))
        bind_selection_tools(tree, [(btn_refresh_one, "先在列表里选中要刷新的订阅"),
                                    (btn_edit, "先在列表里选中要编辑的订阅"),
                                    (btn_toggle, "先在列表里选中要启用或停用的订阅"),
                                    (btn_remove, "先在列表里选中要删除的订阅")])

        self.hint = tk.Label(body, text="", bg=theme.COLOR_BG, fg=theme.COLOR_TEXT_FAINT,
                             font=(FONT_FAMILY, FONT_SIZE - 1), anchor="w", justify="left")
        self.hint.pack(fill="x", pady=(12, 0))

        self._render()
        # 尺寸契约：窗口不小于表格的固有宽度，避免状态列被裁掉
        self.update_idletasks()
        w = max(1300, self.winfo_reqwidth())
        # 高度取控件自身固有高度（表格内部自带滚动条，行多不撑窗口）
        h = max(470, self.winfo_reqheight())
        self.minsize(w, h)
        self.geometry(f"{w}x{h}+{master.winfo_rootx()+60}+{master.winfo_rooty()+50}")

    # ---- 数据 ----
    def _feeds(self):
        from core import feeds as core_feeds
        return core_feeds.load()

    def _render(self):
        from core import feeds as core_feeds
        self.tree.delete(*self.tree.get_children())
        feeds = self._feeds()
        for f in feeds:
            err = f.get("error") or ""
            status = ("失败：" + err) if err else ("正常" if f.get("count") else "尚未刷新")
            if len(status) > 34:
                status = status[:33] + "…"
            self.tree.insert("", "end", iid=f.get("id"), values=(
                "●" if f.get("enabled", True) else "○",
                f.get("name") or "",
                core_feeds.mask_url(str(f.get("url") or "")),
                int(f.get("count") or 0),
                (core_feeds.userinfo_split(f.get("userinfo"))[0] or "-"),
                (core_feeds.userinfo_split(f.get("userinfo"))[1] or "-"),
                core_feeds.format_reset((f.get("meta") or {}).get("reset", "")) or "-",
                f.get("format") or "-",
                f.get("updated_at") or "-",
                status,
            ))
        if not feeds:
            self.hint.configure(
                text="还没有订阅。用「添加订阅…」登记一条，它的地址会一直留在这台机器上，随时可刷新。")
        else:
            self.hint.configure(text=f"共 {len(feeds)} 条订阅 · 订阅地址只存在本机，列表中已脱敏")

    def _selected(self):
        return list(self.tree.selection())

    # ---- 操作 ----
    def _add(self):
        self.action = "add"
        self.destroy()

    def _toggle(self):
        from core import feeds as core_feeds
        ids = self._selected()
        if not ids:
            self.hint.configure(text="先选中一行，再启用或停用")
            return
        for fid in ids:
            cur = [f for f in self._feeds() if f.get("id") == fid]
            if cur:
                core_feeds.set_enabled(fid, not cur[0].get("enabled", True))
        self._render()

    def _edit(self):
        """改名称或地址（机场换域名、token 重置时不必删了重加，启用状态不丢）。"""
        from core import feeds as core_feeds
        ids = self._selected()
        if not ids:
            self.hint.configure(text="先选中一行，再编辑")
            return
        if len(ids) > 1:
            self.hint.configure(text="编辑一次只处理一行")
            return
        fid = ids[0]
        cur = next((f for f in self._feeds() if f.get("id") == fid), None)
        if cur is None:
            self._render()
            return
        dlg = FeedEditDialog(self, cur)
        self.wait_window(dlg)
        if not dlg.result:
            return
        try:
            core_feeds.update(fid, name=dlg.result["name"], url=dlg.result["url"])
        except (ValueError, KeyError) as exc:
            self.hint.configure(text=f"没有保存：{exc}")
            return
        self._render()
        self.hint.configure(text="已保存 · 地址变了就点「刷新选中」重新拉一次")

    def _remove(self):
        from core import feeds as core_feeds
        ids = self._selected()
        if not ids:
            self.hint.configure(text="先选中一行，再移除")
            return
        if not messagebox.askyesno("移除订阅", "移除后这条订阅不再刷新，已导入的节点保留。\n继续？",
                                   parent=self):
            return
        for fid in ids:
            core_feeds.remove(fid)
        self._render()

    def _refresh(self, only_selected=True):
        if self._busy:
            return
        if self._pull is None:
            self.hint.configure(text="当前环境没有可用的订阅刷新通道")
            return
        ids = self._selected() if only_selected else []
        if only_selected and not ids:
            self.hint.configure(text="先选中要刷新的订阅，或用「刷新全部」")
            return
        self._busy = True
        self.hint.configure(text="刷新中，失败会如实记录在状态列…")

        def work():
            try:
                results, merged = self._pull(ids or None)
            except Exception as exc:                       # 不假装成功
                results, merged = [(None, f"{type(exc).__name__}: {exc}")], None
            after_alive(self, 0, lambda: self._after_pull(results, merged))

        threading.Thread(target=work, daemon=True).start()

    def _after_pull(self, results, merged):
        self._busy = False
        if self._on_applied is not None and merged is not None:
            self._on_applied(results, merged)
        ok = [r for r in results if not r.get("error")]
        bad = [r for r in results if r.get("error")]
        lines = [f"刷新 {len(results)} 条：成功 {len(ok)} · 失败 {len(bad)}"]
        for r in bad[:2]:
            lines.append(f"{r.get('name') or '未命名'}：{(r.get('error') or '')[:60]}")
        self._render()
        self.hint.configure(text="   ".join(lines))

    def _cancel(self):
        self.destroy()


class ShareDialog(tk.Toplevel):
    """对外供应：把本机节点池当订阅给出去。

    与「订阅源」是一件事的两端：那边是读别人的订阅，这边是让别人来读你。
    钥匙（`sub_key`）与控制台口令（`auth_token`）互不复用，发出去的链接泄露了，
    换钥匙即可，不必连口令一起改。
    """

    def __init__(self, master, settings: dict):
        super().__init__(master)
        self.title("分发")
        self.configure(bg=theme.COLOR_BG)
        self.settings = dict(settings)
        self.resizable(False, False)
        self.transient(master)
        self.grab_set()

        body = tk.Frame(self, bg=theme.COLOR_BG, padx=24, pady=20)
        body.pack(fill="both", expand=True)
        DialogTitle(body, "分发",
                    "把本机节点池当订阅，让同一网络里的设备取用").pack(anchor="w", pady=(0, 12))

        state_row = tk.Frame(body, bg=theme.COLOR_BG)
        state_row.pack(fill="x", pady=(0, 4))
        self.lbl_state = tk.Label(state_row, text="", bg=theme.COLOR_BG,
                                  fg=theme.COLOR_TEXT, font=(FONT_FAMILY, FONT_SIZE))
        self.lbl_state.pack(side="left")
        self.btn_toggle = RoundedButton(state_row, "开启", command=self._toggle)
        self.btn_toggle.pack(side="right")

        self.lbl_hint = tk.Label(body, text="", bg=theme.COLOR_BG, fg=theme.COLOR_TEXT_FAINT,
                                 font=(FONT_FAMILY, FONT_SIZE - 1), justify="left",
                                 wraplength=470)
        self.lbl_hint.pack(anchor="w", pady=(0, 12))

        # 地址：一行一个格式，右侧复制
        self.url_vars = {}
        for tid in ("clash", "v2ray", "links"):
            row = tk.Frame(body, bg=theme.COLOR_BG)
            row.pack(fill="x", pady=3)
            name = {"clash": "Clash / mihomo", "v2ray": "v2rayN / v2rayNG",
                    "links": "分享链接"}[tid]
            tk.Label(row, text=name, bg=theme.COLOR_BG, fg=theme.COLOR_TEXT_MUTED,
                     font=(FONT_FAMILY, FONT_SIZE), width=16, anchor="w").pack(side="left")
            var = tk.StringVar(value="—")
            RelayEntry(row, textvariable=var, width=38, state="readonly").pack(
                side="left", fill="x", expand=True)
            RoundedButton(row, "复制", kind="ghost",
                          command=lambda v=var: self._copy(v.get())).pack(side="right", padx=(6, 0))
            self.url_vars[tid] = var

        tk.Frame(body, height=px(1), bg=theme.COLOR_BORDER).pack(fill="x", pady=(14, 10))

        # 二维码：手机与电脑同一 Wi-Fi 时，扫一下就把订阅带过去，不用手输一长串地址。
        # 只在「已开启 + 用局域网地址」时才出图：地址不可达时出一个扫不动的码，
        # 比没有码更糟，用户会以为是码坏了。
        qr_row = tk.Frame(body, bg=theme.COLOR_BG)
        qr_row.pack(fill="x")
        self.qr_label = tk.Label(qr_row, bg=theme.COLOR_BG, bd=0, fg=theme.COLOR_TEXT_FAINT,
                                 font=(FONT_FAMILY, FONT_SIZE - 1), justify="center",
                                 width=14, height=7)
        self.qr_label.pack(side="left")
        qr_side = tk.Frame(qr_row, bg=theme.COLOR_BG)
        qr_side.pack(side="left", fill="both", expand=True, padx=(14, 0))
        tk.Label(qr_side, text="扫码取用", bg=theme.COLOR_BG, fg=theme.COLOR_TEXT,
                 font=(FONT_FAMILY, FONT_SIZE), anchor="w").pack(anchor="w")
        self.lbl_qr = tk.Label(qr_side, text="", bg=theme.COLOR_BG, fg=theme.COLOR_TEXT_FAINT,
                               font=(FONT_FAMILY, FONT_SIZE - 1), justify="left",
                               wraplength=330, anchor="w")
        self.lbl_qr.pack(anchor="w", pady=(4, 0))
        self._qr_photo = None

        tk.Frame(body, height=px(1), bg=theme.COLOR_BORDER).pack(fill="x", pady=(14, 10))

        self.lbl_stats = tk.Label(body, text="", bg=theme.COLOR_BG, fg=theme.COLOR_TEXT_FAINT,
                                  font=(FONT_FAMILY, FONT_SIZE - 1), justify="left",
                                  wraplength=470)
        self.lbl_stats.pack(anchor="w")

        btns = tk.Frame(body, bg=theme.COLOR_BG)
        btns.pack(fill="x", pady=(16, 0))
        RoundedButton(btns, "换一把钥匙", command=self._rotate, kind="soft").pack(side="left")
        RoundedButton(btns, "关闭", command=self.destroy, kind="ghost").pack(side="right")

        fit_window(self, 580, 640)
        self.update_idletasks()
        self.geometry(f"+{master.winfo_rootx() + 90}+{master.winfo_rooty() + 80}")
        self._refresh()

    # ---------- 数据 ----------
    def _key(self) -> str:
        from core import subserve
        return subserve.get_key() if subserve.enabled() else subserve.get_key_or_empty()

    def _refresh(self):
        from core import netinfo, subserve
        from core import subscription as core_sub

        on = subserve.enabled()
        self.lbl_state.configure(text="已开启 · 同一网络可订阅" if on else "已关闭 · 任何人取不到")
        self.btn_toggle.set_text("关闭" if on else "开启")

        port = int(self.settings.get("local_port") or self.settings.get("port") or 8888)
        bound = self.settings.get("local_host") or self.settings.get("host") or "127.0.0.1"
        host = netinfo.pick_host(bound, "")
        key = self._key() if on else ""
        for tid, var in self.url_vars.items():
            var.set(core_sub.subscription_url(host, port, tid, token=key) if on else "—")

        lan = netinfo.listens_lan(bound)
        self.lbl_hint.configure(text=(
            f"地址用的是局域网 IP（{host}:{port}），同一网络里的设备可直接粘贴取用。"
            if lan and not netinfo.is_loopback(host) else
            "当前只监听 127.0.0.1，外部设备连不上；先在「配置 · 本地代理」把监听改成 0.0.0.0，"
            "并填一个访问 Token（对外监听必须带 Token，本机仍免 Token）。"))

        st = subserve.stats()
        tail = f"被取用 {st.get('hits', 0)} 次"
        if st.get("last_at"):
            tail += f"，最近 {st['last_at']}"
        if st.get("last_client"):
            tail += f"（{st['last_client'][:40]}）"
        self.lbl_stats.configure(text=tail + "\n只记时间、客户端与格式，不记 IP。")
        self._render_qr(on, lan, host)


    def _render_qr(self, on: bool, lan: bool, host: str) -> None:
        """把「分享链接」那张码画出来；做不到就说清原因，不留空白也不画假码。"""
        link = self.url_vars["links"].get() if hasattr(self, "url_vars") else "—"
        if not on:
            self.qr_label.configure(image="", text="未开启")
            self.lbl_qr.configure(text="开启分发后，这里出现可以直接扫的码。")
            return
        if not lan or host in ("127.0.0.1", "localhost"):
            self.qr_label.configure(image="", text="仅本机")
            self.lbl_qr.configure(text="现在是 127.0.0.1，手机扫了也连不上；"
                                       "先在「配置 · 本地代理」把监听改成 0.0.0.0 并设访问 Token。")
            return
        if not link or link == "—":
            self.qr_label.configure(image="", text="")
            self.lbl_qr.configure(text="地址还没生成，稍后再看。")
            return
        try:
            import io
            import segno
            from PIL import Image, ImageTk
            buf = io.BytesIO()
            segno.make(link, error="m").save(buf, kind="png", scale=6, border=3,
                                             dark="black", light="white")
            buf.seek(0)
            img = Image.open(buf).convert("RGB")
            img = img.resize((176, 176), Image.NEAREST)
            self._qr_photo = ImageTk.PhotoImage(img)
            self.qr_label.configure(image=self._qr_photo, text="")
            self.lbl_qr.configure(text="Clash / v2rayNG / Hiddify 扫码即导入\n"
                                       f"码里就是左边「分享链接」那条地址：\n{link[:46]}…")
        except Exception as exc:      # 缺 segno / 图片渲染失败都不该让窗口炸掉
            self.qr_label.configure(image="", text="—")
            self.lbl_qr.configure(text=f"这台机器画不出二维码（{exc.__class__.__name__}）："
                                       "用上面的「复制」把地址发过去。")

    def _toggle(self):
        from core import subserve
        subserve.set_enabled(not subserve.enabled())
        if subserve.enabled():
            subserve.get_key()
        self._refresh()

    def _rotate(self):
        from core import subserve
        if not messagebox.askyesno("换一把钥匙", "换完已经发出去的旧链接会立刻失效。继续？",
                                   parent=self):
            return
        subserve.rotate()
        self._refresh()

    def _copy(self, text: str):
        if not text or text == "—":
            return
        self.clipboard_clear()
        self.clipboard_append(text)
        messagebox.showinfo("已复制", "地址已复制到剪贴板。", parent=self)


class SubscriptionDialog(tk.Toplevel):
    """订阅导入：支持订阅地址抓取，或直接粘贴分享链接 / Base64 订阅内容。"""
    def __init__(self, master, hotkey_label: str = ""):
        self._hotkey_label = hotkey_label
        super().__init__(master)
        self.title("订阅导入")
        self.configure(bg=theme.COLOR_BG)
        self.result = None
        self.resizable(False, False)
        self.transient(master)
        self.grab_set()

        body = tk.Frame(self, bg=theme.COLOR_BG, padx=24, pady=22)
        body.pack(fill="both", expand=True)

        tk.Label(body, text="订阅导入", bg=theme.COLOR_BG, fg=theme.COLOR_TEXT,
                 font=(FONT_FAMILY, 13, "bold")).pack(anchor="w", pady=(0, 4))
        tk.Label(body, text="Shadowsocks / VMess / VLESS / Trojan / Hysteria2 / TUIC",
                 bg=theme.COLOR_BG, fg=theme.COLOR_TEXT_MUTED,
                 font=(FONT_FAMILY, FONT_SIZE - 1)).pack(anchor="w")
        tk.Label(body, text="自动识别 Clash、sing-box、Surge、Quantumult X、Base64 与分享链接",
                 bg=theme.COLOR_BG, fg=theme.COLOR_TEXT_MUTED,
                 font=(FONT_FAMILY, FONT_SIZE - 1)).pack(anchor="w", pady=(0, 14))

        tk.Label(body, text="订阅地址（每行一个，也可直接把内容一起粘进来）",
                 bg=theme.COLOR_BG, fg=theme.COLOR_TEXT_MUTED,
                 font=(FONT_FAMILY, FONT_SIZE)).pack(anchor="w", pady=(0, 6))
        url_wrap = tk.Frame(body, bg=theme.COLOR_CARD, highlightbackground=theme.COLOR_BORDER_STRONG,
                            highlightthickness=px(1))
        url_wrap.pack(fill="x")
        self.txt_urls = tk.Text(url_wrap, height=4, bg=theme.COLOR_CARD, fg=theme.COLOR_TEXT,
                                font=(FONT_FAMILY, FONT_SIZE), relief="flat",
                                padx=10, pady=8, wrap="word")
        self.txt_urls.pack(fill="x")

        tk.Label(body, text="或直接粘贴分享链接 / Base64 订阅内容 / 配置文件正文",
                 bg=theme.COLOR_BG, fg=theme.COLOR_TEXT_MUTED,
                 font=(FONT_FAMILY, FONT_SIZE)).pack(anchor="w", pady=(14, 6))
        text_wrap = tk.Frame(body, bg=theme.COLOR_CARD, highlightbackground=theme.COLOR_BORDER_STRONG,
                             highlightthickness=px(1))
        text_wrap.pack(fill="both", expand=True)
        self.txt_nodes = tk.Text(text_wrap, height=8, bg=theme.COLOR_CARD, fg=theme.COLOR_TEXT,
                                 font=(FONT_FAMILY, FONT_SIZE), relief="flat",
                                 padx=10, pady=8, wrap="word")
        self.txt_nodes.pack(side="left", fill="both", expand=True)
        vsb = ttk.Scrollbar(text_wrap, orient="vertical", command=self.txt_nodes.yview)
        self.txt_nodes.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")

        btns = tk.Frame(body, bg=theme.COLOR_BG)
        btns.pack(fill="x", pady=(18, 0))
        RoundedButton(btns, "取消", command=self._cancel, kind="ghost").pack(side="right", padx=(8, 0))
        RoundedButton(btns, "导入", command=self._save).pack(side="right")

        fit_window(self, 520, 520)
        self.update_idletasks()
        self.geometry(f"+{master.winfo_rootx()+80}+{master.winfo_rooty()+60}")

    def _save(self):
        raw_lines = [u.strip() for u in self.txt_urls.get("1.0", "end").splitlines() if u.strip()]
        urls, spilled = [], []
        for line in raw_lines:
            # 地址框里混入正文是常见操作：认不出的行当作内容，不丢
            if re.match(r"^https?://\S+$", line):
                urls.append(line)
            else:
                spilled.append(line)
        text = "\n".join(spilled + [self.txt_nodes.get("1.0", "end").strip()]).strip()
        if not urls and not text:
            messagebox.showerror("错误", "请输入订阅地址或粘贴订阅内容", parent=self)
            return
        self.result = (urls, text)
        self.destroy()

    def _cancel(self):
        self.destroy()


# ---------- 快捷站点：快速开始里"打开"的那一栏，可增删改排序 ----------
class ShortcutDialog(tk.Toplevel):
    """快捷站点清单：菜单里出现什么、按什么顺序，都在这里定。

    交互只用「选中一行 → 右侧改 → 应用修改」，不玩拖拽：
    tkinter 的拖拽要自己算落点、还要处理鼠标丢失，收益远小于成本。
    排序给「上移 / 下移」，一步一位，和菜单顺序一一对应。
    """

    def __init__(self, master, sites):
        super().__init__(master)
        from core import shortcuts as core_shortcuts
        self._core = core_shortcuts
        self.title("快捷站点")
        self.configure(bg=theme.COLOR_BG)
        self.resizable(False, False)
        self.transient(master)
        self.grab_set()
        self.result = None
        self.sites = core_shortcuts.clean(sites)

        body = tk.Frame(self, bg=theme.COLOR_BG, padx=22, pady=18)
        body.pack(fill="both", expand=True)
        DialogTitle(body, "快捷站点",
                    "快速开始 ▾ 里「打开 …」的那一栏；顺序就是菜单顺序，最多 "
                    f"{core_shortcuts.MAX_SITES} 条").pack(anchor="w", pady=(0, 12))

        cols = ("idx", "label", "url")
        wrap = tk.Frame(body, bg=theme.COLOR_CARD, highlightbackground=theme.COLOR_BORDER_STRONG,
                        highlightthickness=px(1))
        wrap.pack(fill="both", expand=True)
        tree = ttk.Treeview(wrap, columns=cols, show="headings", height=7, selectmode="browse")
        for c, h, w, a in (("idx", "#", 40, "center"),
                           ("label", "菜单显示", 150, "w"),
                           ("url", "网址", 400, "w")):
            tree.heading(c, text=h)
            tree.column(c, width=w, anchor=a, stretch=(c == "url"))
        tree.pack(side="left", fill="both", expand=True)
        vsb = ttk.Scrollbar(wrap, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        self.tree = tree
        tree.bind("<<TreeviewSelect>>", lambda e: self._fill_form())
        tree.bind("<Double-1>", lambda e: self._fill_form())

        form = tk.Frame(body, bg=theme.COLOR_BG)
        form.pack(fill="x", pady=(14, 0))
        tk.Label(form, text="名称", bg=theme.COLOR_BG, fg=theme.COLOR_TEXT_MUTED,
                 font=(FONT_FAMILY, FONT_SIZE)).pack(side="left")
        self.e_label = _entry(form, width=14)
        self.e_label.set_placeholder("留空用域名")
        self.e_label.pack(side="left", padx=(8, 12))
        tk.Label(form, text="网址", bg=theme.COLOR_BG, fg=theme.COLOR_TEXT_MUTED,
                 font=(FONT_FAMILY, FONT_SIZE)).pack(side="left")
        self.e_url = _entry(form, width=40)
        self.e_url.set_placeholder("https://x.com/")
        self.e_url.pack(side="left", padx=(8, 0), fill="x", expand=True)

        ops = tk.Frame(body, bg=theme.COLOR_BG)
        ops.pack(fill="x", pady=(12, 0))
        RoundedButton(ops, "+ 添加", command=self._add, kind="soft").pack(side="left", padx=(0, 6))
        btn_apply = RoundedButton(ops, "应用修改", command=self._apply, kind="soft")
        btn_apply.pack(side="left", padx=6)
        btn_delete = RoundedButton(ops, "删除选中", command=self._delete, kind="danger")
        btn_delete.pack(side="left", padx=6)
        btn_up = RoundedButton(ops, "↑ 上移", command=lambda: self._move(-1), kind="ghost")
        btn_up.pack(side="left", padx=(18, 4))
        btn_down = RoundedButton(ops, "↓ 下移", command=lambda: self._move(1), kind="ghost")
        btn_down.pack(side="left", padx=4)
        bind_selection_tools(tree, [(btn_apply, "先选中一条再改：名称或网址"),
                                    (btn_delete, "先在列表里选中要删除的站点"),
                                    (btn_up, "先在列表里选中要上移的站点"),
                                    (btn_down, "先在列表里选中要下移的站点")],
                             empty_list_why="清单是空的，先点「+ 添加」")

        self.hint = tk.Label(body, text="", bg=theme.COLOR_BG, fg=theme.COLOR_TEXT_FAINT,
                             font=(FONT_FAMILY, FONT_SIZE - 1), anchor="w", justify="left")
        self.hint.pack(fill="x", pady=(10, 0))

        btns = tk.Frame(body, bg=theme.COLOR_BG)
        btns.pack(fill="x", pady=(14, 0))
        RoundedButton(btns, "恢复默认清单", command=self._reset, kind="ghost").pack(side="left")
        RoundedButton(btns, "取消", command=self.destroy, kind="ghost").pack(side="right", padx=(8, 0))
        RoundedButton(btns, "保存", command=self._save).pack(side="right")

        self._render()
        # 高度按内容算：标题 50 + 列表(7 行) 250 + 表单 40 + 操作 40 + 提示 30 + 底部 40。
        # 之前给 470，「保存 / 取消」整行落在可视区之外，等于存不了盘。
        fit_window(self, 700, 560)
        self.update_idletasks()
        self.geometry(f"+{master.winfo_rootx() + 120}+{master.winfo_rooty() + 90}")

    # ---- 渲染与状态 ----
    def _render(self, select=None):
        self.tree.delete(*self.tree.get_children())
        for i, site in enumerate(self.sites):
            self.tree.insert("", "end", values=(i + 1, site["label"], site["url"]))
        rows = self.tree.get_children()
        if not rows:
            self.hint.configure(text="清单是空的：快速开始里只剩「编辑快捷站点…」，加回来随时可以。")
            return
        idx = 0 if select is None else max(0, min(select, len(rows) - 1))
        self.tree.selection_set(rows[idx])
        self.tree.focus(rows[idx])
        self._fill_form()

    def _selected_idx(self):
        sel = self.tree.selection()
        return self.tree.index(sel[0]) if sel else None

    def _fill_form(self):
        idx = self._selected_idx()
        if idx is None or not (0 <= idx < len(self.sites)):
            return
        site = self.sites[idx]
        self.e_label.delete(0, "end")
        self.e_label.insert(0, site["label"])
        self.e_url.delete(0, "end")
        self.e_url.insert(0, site["url"])
        self.hint.configure(text=f"菜单里会显示成「打开 {site['label']}」 · {site['url']}")

    def _refresh_inputs(self):
        self.e_label.delete(0, "end")
        self.e_url.delete(0, "end")

    def _warn(self, msg):
        self.hint.configure(text=msg)

    # ---- 动作 ----
    def _add(self):
        try:
            self.sites = self._core.add(self.sites, self.e_label.get(), self.e_url.get())
        except ValueError as exc:
            self._warn(str(exc))
            return
        self._refresh_inputs()
        self._render(select=len(self.sites) - 1)

    def _apply(self):
        idx = self._selected_idx()
        if idx is None:
            self._warn("先在上面选一条，再改名称/网址")
            return
        try:
            self.sites = self._core.update(self.sites, idx, self.e_label.get(), self.e_url.get())
        except ValueError as exc:
            self._warn(str(exc))
            return
        self._render(select=idx)

    def _delete(self):
        idx = self._selected_idx()
        if idx is None:
            self._warn("先选一条再删除")
            return
        self.sites = self._core.remove(self.sites, idx)
        self._refresh_inputs()
        self._render(select=min(idx, max(0, len(self.sites) - 1)))

    def _move(self, delta):
        idx = self._selected_idx()
        if idx is None:
            self._warn("先选一条再调整顺序")
            return
        moved = self._core.move(self.sites, idx, delta)
        if moved == self.sites:
            self._warn("已经是第一个/最后一个了")
            return
        self.sites = moved
        self._render(select=idx + delta)

    def _reset(self):
        self.sites = self._core.defaults()
        self._refresh_inputs()
        self._render()

    def _save(self):
        self.result = self._core.clean(self.sites)
        self.destroy()


# ---------- 帮助对话框：用法说明（可滚动，终端风格） ----------
class StartupDialog(tk.Toplevel):
    """启动与键盘：开机自启 / 启动偏好 / 全局唤回键 / 窗口内快捷键。

    为什么没有「保存」按钮
    ----------------------
    这里每一项都要动系统状态：写当前用户的启动项、注册系统级热键、
    改窗口的任务栏样式。这些动作没法先攒着再提交，所以每一项都现场执行、
    当场把真实结果（成功或失败原因）写回这一行，界面不出现"看起来开了、
    其实没生效"的状态。

    数据来源
    --------
    启动项状态每次从注册表读（`core.autostart.status()`），热键状态来自
    `host.hotkey_state()`（注册成功才返回键名），这里不缓存、不猜测。
    """

    def __init__(self, master, host):
        super().__init__(master)
        self.host = host
        self.title("启动与键盘")
        self.configure(bg=theme.COLOR_BG)
        self.resizable(False, False)
        self.transient(master)
        self.result = None
        self._capturing = False

        body = tk.Frame(self, bg=theme.COLOR_BG, padx=24, pady=18)
        body.pack(fill="both", expand=True)
        DialogTitle(body, "启动与键盘",
                    "改完即生效；开机自启、任务栏与热键的安全边界都在行内写明").pack(
            anchor="w", pady=(0, 12))

        # ---------- 启动 ----------
        g1 = tk.Frame(body, bg=theme.COLOR_CARD, highlightbackground=theme.COLOR_BORDER_STRONG,
                      highlightthickness=px(1), padx=16, pady=12)
        g1.pack(fill="x")
        SectionTitle(g1, "启动").pack(anchor="w")
        self.auto_var = tk.IntVar(value=0)
        row1 = tk.Frame(g1, bg=theme.COLOR_CARD)
        row1.pack(fill="x", pady=(8, 0))
        tk.Checkbutton(row1, text="开机时自动启动 Relay", variable=self.auto_var,
                       bg=theme.COLOR_CARD, fg=theme.COLOR_TEXT, font=(FONT_FAMILY, FONT_SIZE),
                       activebackground=theme.COLOR_CARD, selectcolor=theme.COLOR_BG,
                       bd=0, highlightthickness=0,
                       command=self._on_autostart).pack(side="left")
        self.auto_state = tk.Label(row1, text="", bg=theme.COLOR_CARD, fg=theme.COLOR_TEXT_MUTED,
                                   font=(FONT_FAMILY, FONT_SIZE - 1))
        self.auto_state.pack(side="left", padx=(12, 0))
        self.auto_fix = RoundedButton(row1, "改指到当前程序", kind="ghost",
                                      command=self._on_autostart_repair)
        self.auto_detail = tk.Label(g1, text="", bg=theme.COLOR_CARD, fg=theme.COLOR_TEXT_FAINT,
                                    font=(FONT_FAMILY, FONT_SIZE - 1), anchor="w",
                                    justify="left", wraplength=px(430))
        self.auto_detail.pack(anchor="w", pady=(4, 0))

        # 勾选框只放短句，解释放到行下的灰字里并限宽换行：
        # 长句塞进 Checkbutton 不会换行，会把窗口撑宽、右端被裁掉。
        self.hidden_start_var = tk.IntVar(
            value=1 if self.host.settings.get("start_hidden") else 0)
        tk.Checkbutton(g1, text="启动时直接进通知区",
                       variable=self.hidden_start_var, bg=theme.COLOR_CARD,
                       fg=theme.COLOR_TEXT, font=(FONT_FAMILY, FONT_SIZE),
                       activebackground=theme.COLOR_CARD, selectcolor=theme.COLOR_BG,
                       bd=0, highlightthickness=0,
                       command=self._on_start_hidden).pack(anchor="w", pady=(10, 0))
        tk.Label(g1, text="不显示窗口，开机后安静待在通知区；唤回靠托盘图标或全局快捷键",
                 bg=theme.COLOR_CARD, fg=theme.COLOR_TEXT_FAINT,
                 font=(FONT_FAMILY, FONT_SIZE - 1), anchor="w", justify="left",
                 wraplength=px(470)).pack(anchor="w", padx=(px(20), 0))
        self.taskbar_var = tk.IntVar(
            value=0 if self.host.settings.get("hide_taskbar") else 1)
        tk.Checkbutton(g1, text="在任务栏显示按钮",
                       variable=self.taskbar_var, bg=theme.COLOR_CARD,
                       fg=theme.COLOR_TEXT, font=(FONT_FAMILY, FONT_SIZE),
                       activebackground=theme.COLOR_CARD, selectcolor=theme.COLOR_BG,
                       bd=0, highlightthickness=0,
                       command=self._on_taskbar).pack(anchor="w", pady=(8, 0))
        tk.Label(g1, text="关掉后任务栏与 Alt+Tab 都不出现 Relay；必须先有通知区图标，否则不生效",
                 bg=theme.COLOR_CARD, fg=theme.COLOR_TEXT_FAINT,
                 font=(FONT_FAMILY, FONT_SIZE - 1), anchor="w", justify="left",
                 wraplength=px(470)).pack(anchor="w", padx=(px(20), 0))
        tk.Label(g1, text="这几项只改本机这份程序怎么出现与唤回，不动系统代理开关与节点池",
                 bg=theme.COLOR_CARD, fg=theme.COLOR_TEXT_FAINT,
                 font=(FONT_FAMILY, FONT_SIZE - 1), anchor="w", justify="left",
                 wraplength=px(470)).pack(anchor="w", pady=(8, 0))

        # ---------- 键盘 ----------
        g2 = tk.Frame(body, bg=theme.COLOR_CARD, highlightbackground=theme.COLOR_BORDER_STRONG,
                      highlightthickness=px(1), padx=16, pady=12)
        g2.pack(fill="x", pady=(12, 0))
        SectionTitle(g2, "键盘").pack(anchor="w")
        row2 = tk.Frame(g2, bg=theme.COLOR_CARD)
        row2.pack(fill="x", pady=(8, 0))
        tk.Label(row2, text="全局唤回", bg=theme.COLOR_CARD, fg=theme.COLOR_TEXT_MUTED,
                 font=(FONT_FAMILY, FONT_SIZE), width=10, anchor="w").pack(side="left")
        self.hk_state = tk.Label(row2, text="", bg=theme.COLOR_CARD, fg=theme.COLOR_TEXT,
                                 font=(FONT_FAMILY, FONT_SIZE), anchor="w")
        self.hk_state.pack(side="left")
        RoundedButton(row2, "停用", kind="ghost",
                      command=self._on_hotkey_off).pack(side="right")
        self.hk_edit = RoundedButton(row2, "改键", kind="ghost", command=self._on_hotkey_edit)
        self.hk_edit.pack(side="right", padx=(0, 8))
        self.hk_detail = tk.Label(g2, text="", bg=theme.COLOR_CARD, fg=theme.COLOR_TEXT_FAINT,
                                  font=(FONT_FAMILY, FONT_SIZE - 1), anchor="w",
                                  justify="left", wraplength=px(430))
        self.hk_detail.pack(anchor="w", pady=(4, 0))

        row3 = tk.Frame(g2, bg=theme.COLOR_CARD)
        row3.pack(fill="x", pady=(10, 0))
        tk.Label(row3, text="窗口内快捷键", bg=theme.COLOR_CARD, fg=theme.COLOR_TEXT_MUTED,
                 font=(FONT_FAMILY, FONT_SIZE), width=10, anchor="w").pack(side="left")
        self._keys_sum = tk.Label(row3, text="", bg=theme.COLOR_CARD, fg=theme.COLOR_TEXT,
                                  font=(FONT_FAMILY, FONT_SIZE), anchor="w")
        self._keys_sum.pack(side="left")
        RoundedButton(row3, "打开一览", kind="ghost",
                      command=self._open_keymap).pack(side="right")

        self.hint = tk.Label(body, text="", bg=theme.COLOR_BG, fg=theme.COLOR_TEXT_MUTED,
                             font=(FONT_FAMILY, FONT_SIZE - 1), anchor="w",
                             justify="left", wraplength=px(520))
        self.hint.pack(fill="x", pady=(10, 0))

        btns = tk.Frame(body, bg=theme.COLOR_BG)
        btns.pack(fill="x", pady=(12, 0))
        RoundedButton(btns, "关闭", command=self.destroy).pack(side="right")

        self.bind("<KeyPress>", self._on_capture_key)
        self.bind("<Escape>", lambda _e: self._stop_capture())
        fit_window(self, 600, 440)
        self.geometry(f"+{master.winfo_rootx() + 70}+{master.winfo_rooty() + 60}")
        self.refresh()

    # ---------- 状态回显 ----------
    def refresh(self):
        from core import autostart
        st = autostart.status()
        state = st["state"]
        self.auto_var.set(1 if st["enabled"] else 0)
        text = {
            "on": "已开启 · 指向当前程序",
            "off": "未开启",
            "stale": "已开启 · 指向别的位置",
            "unsupported": "当前系统不支持",
        }.get(state, "未开启")
        self.auto_state.configure(text=text,
                                  fg=theme.COLOR_GOOD if state == "on" else
                                  (theme.COLOR_WARN if state == "stale" else theme.COLOR_TEXT_MUTED))
        detail = st["reason"]
        if state == "stale":
            detail += f"：{st['raw']}"
        elif state == "on":
            detail += f"：{st['expected']}"
        self.auto_detail.configure(text=detail)
        if state == "stale":
            self.auto_fix.pack(side="right")
        else:
            self.auto_fix.pack_forget()
        self._set_enabled(self.auto_state, st["state"] != "unsupported")

        hk_state, label, hk_detail = self.host.hotkey_state()
        self.hk_state.configure(
            text={"on": label, "off": "已关闭", "failed": f"{label} 未生效"}.get(hk_state, "已关闭"),
            fg=theme.COLOR_GOOD if hk_state == "on" else
            (theme.COLOR_WARN if hk_state == "failed" else theme.COLOR_TEXT_MUTED))
        self.hk_detail.configure(text=hk_detail)
        keys = self.host._keys if isinstance(getattr(self.host, "_keys", None), dict) else {}
        self._keys_sum.configure(text=f"{len(keys)} 项，F1 随时打开一览并可改键")

    @staticmethod
    def _set_enabled(widget, on: bool):
        """不可用的项只降文字，不摆一个点了没反应的按钮。"""
        widget.configure(fg=theme.COLOR_TEXT if on else theme.COLOR_TEXT_FAINT)

    def _say(self, text: str, ok: bool = True):
        self.hint.configure(text=text, fg=theme.COLOR_GOOD if ok else theme.COLOR_WARN)

    # ---------- 启动 ----------
    def _on_autostart(self):
        from core import autostart
        want = bool(self.auto_var.get())
        ok, msg = autostart.enable() if want else autostart.disable()
        self._say(msg, ok)
        self.refresh()
        if not ok:
            # 写失败就把勾选状态退回真实状态，别让界面比事实乐观
            self.auto_var.set(1 if autostart.status()["enabled"] else 0)

    def _on_autostart_repair(self):
        from core import autostart
        ok, msg = autostart.repair()
        self._say(msg, ok)
        self.refresh()

    def _on_start_hidden(self):
        ok, msg = self.host.set_start_hidden(bool(self.hidden_start_var.get()))
        self._say(msg, ok)

    def _on_taskbar(self):
        ok, msg = self.host.set_hide_taskbar(not bool(self.taskbar_var.get()))
        self._say(msg, ok)
        if not ok:
            self.taskbar_var.set(0 if self.host.settings.get("hide_taskbar") else 1)

    # ---------- 键盘 ----------
    def _on_hotkey_off(self):
        ok, msg = self.host.set_hotkey("")
        self._say(msg, ok)
        self.refresh()

    def _on_hotkey_edit(self):
        self._capturing = True
        self.hk_detail.configure(text="正在录键：按下新的组合键（Ctrl / Alt / Shift + 字母或 F1-F12），Esc 取消",
                                 fg=theme.COLOR_PRIMARY)
        self.focus_force()

    def _stop_capture(self):
        if not self._capturing:
            return
        self._capturing = False
        self.refresh()

    def _on_capture_key(self, event):
        if not self._capturing:
            return
        from ui import keymap as KM
        if event.keysym == "Escape":
            self._stop_capture()
            return "break"
        seq = KM.tk_sequence_from_event(event)
        if not seq:
            self.hk_detail.configure(text="这个键不能单独用：全局键必须带 Ctrl / Alt / Shift",
                                     fg=theme.COLOR_WARN)
            return "break"
        spec = KM.display(seq)
        ok, msg = self.host.set_hotkey(spec)
        self._capturing = False
        self._say(msg, ok)
        self.refresh()
        return "break"

    def _open_keymap(self):
        self.host._open_keymap()
        self.refresh()


class HelpDialog(tk.Toplevel):
    """本地代理用法 + 意义 + 自检清单 + 分流说明。"""

    SECTIONS = [
        ("一、它是什么",
         "Relay 的「本地代理」是你电脑本地起的一个 HTTP 代理端口，默认 127.0.0.1:8888。\n"
         "它本身不直接提供代理能力，而是充当 浏览器与节点池 之间的「智能调度中间层」。\n\n"
         "架构：\n"
         "  浏览器/系统（发请求到 127.0.0.1:8888）\n"
         "    ↓ 智能分流 · 自动切节点 · 协议翻译\n"
         "  节点池（抓取并验证的节点 / 加密订阅节点）\n"
         "    ↓\n"
         "  目标网站"),
        ("二、有什么意义（为什么不能直接把免费代理填浏览器）",
         "1. 自动切换：免费代理 5~10 分钟就挂，你不用手动一个个改，软件在后台自动换下一个。\n"
         "2. 协议统一：浏览器只认 HTTP/SOCKS5，加密协议（SS/VMess/VLESS/Trojan）浏览器根本不会用。\n"
         "   Relay 在内部把它们全翻译成 HTTP 代理接口给浏览器用。\n"
         "3. 智能分流：百度/淘宝走你家宽带（直连更快），Google/YouTube 走代理，本地路由器后台永远直连。\n"
         "4. 浏览器代理只设一次：永远 127.0.0.1:8888，换节点不用动浏览器设置。"),
        ("三、三步上手",
         "第 1 步  拿到节点：点「快速开始」抓取并验证（推荐新手直接按这个）\n"
         "第 2 步  启动本地代理：应用启动已自动监听 127.0.0.1:8888（状态栏绿灯即就绪）\n"
         "第 3 步  让浏览器走它，二选一：\n"
         "        省心：点顶栏「系统代理」，接管 Windows 系统代理，所有程序立即生效\n"
         "        精细：装 SwitchyOmega，新建情景模式 = HTTP / 127.0.0.1 / 8888"),
        ("四、顶栏「分流」三档的区别",
         "「智能」（默认推荐）国内直连 + 海外走代理 + 本机/局域网永远直连\n"
         "「全局」全部走代理（本机/局域网依然直连，避免访问不了本地）\n"
         "「直连」全直连，不经过任何节点"),
        ("五、日常小技巧",
         "· 某个节点特别快：节点表双击那一行（或右键「锁定」），先测这座节点\n"
         "  真能不能打开网站，能才切过去；不行会告诉你原因并退回原来的出口\n"
         "· 网速变慢：右键「解锁」，让它自动挑延迟最低的\n"
         "· 本地代理 / 系统代理：前者只开 127.0.0.1:8888 这个口，只有手动指向它的程序走；\n"
         "  后者改 Windows 系统代理，所有程序都走。关掉系统代理不影响本地端口\n"
         "· 「延迟」= 建 HTTPS 隧道的耗时（含 DNS 与握手），「速度」= 经该节点下载\n"
         "  256 KB 的实测速度。两个指标、两种测法，不互相换算\n"
         "· 「可用」列写「是」= 这座节点能对 www.google.com:443 建起 HTTPS 隧道；\n"
         "  「否」= 测过但打不开；「—」= 还没测过。某个具体网站能不能开看「诊断 · 出口自检」\n"
         "· 检测范围：「验证待测」只测 10 分钟内没测过的（省时间）；要一条不留地重测，\n"
         "  点它旁边的「全部重测」。默认用哪种、快筛抽多少个，在「配置 · 验证与选路」里改；\n"
         "  快筛样本填 0 = 不抽样，全部试一遍\n"
         "· 每天点一次「快速开始」刷新：免费节点失效率高\n"
         "· 点窗口右上角关闭不是退出（加速继续）：普通情况下窗口收进通知区，\
双击托盘图标{hotkey_tail}；系统里建不出托盘图标时自动退到任务栏，\
点任务栏一样回来。顶栏「退出」才是真退出\n"
         "· 两种落点都由程序自己判断，不会出现「点了关闭、窗口没了、还找不回来」\n"
         "· 关闭应用：系统代理会自动还原，进程崩溃也不会让你断网\n"
         "· 顶栏「退出」是完全退出：内核与后台线程一起停，不留进程、不占安装目录\n"
         "  升级前要删旧目录却提示「文件夹正在使用」，在旧版目录里跑一次\n"
         "  `Relay.exe --cleanup` 清掉残留内核，再删\n"
         "· 真的断网了：顶栏右上角「恢复」一键复原"),
        ("六、为什么不通？自检清单（对应界面「诊断」按钮，共 8 节）",
         "所有网站都打不开：先看「可用节点数」是不是 0（要先抓取并验证）\n"
         "                  再确认 8888 端口被 Relay 占着（诊断第 2/8 节）\n"
         "国外上不去国内能上：可用节点全挂了；或你锁的节点太慢（解锁后等自动切换）\n"
         "国内上不去国外能上：顶栏「分流」改成「智能」；或「配置」页把直连域名恢复默认\n"
         "localhost / 192.168.x.x 上不去：确认「分流」为「智能」，本机地址默认直连"),
    ]

    def __init__(self, master, hotkey_label: str = ""):
        self._hotkey_label = hotkey_label
        super().__init__(master)
        self.title(f"帮助 · {APP_NAME}")
        self.configure(bg=theme.COLOR_BG)
        self.resizable(False, False)
        self.transient(master)
        self.grab_set()

        body = tk.Frame(self, bg=theme.COLOR_BG, padx=24, pady=20)
        body.pack(fill="both", expand=True)

        DialogTitle(body, "帮助和用法",
                    "本地代理是怎么回事 · 三步上手 · 常见问题自检").pack(anchor="w", pady=(0, 10))

        # 内容区：终端风格只读文本，可滚动
        wrap = tk.Frame(body, bg=theme.COLOR_CARD, highlightthickness=px(1),
                        highlightbackground=theme.COLOR_BORDER_STRONG)
        wrap.pack(fill="both", expand=True)
        txt = tk.Text(wrap, bg=theme.COLOR_CARD, fg=theme.COLOR_TEXT,
                      font=(FONT_FAMILY, FONT_SIZE), wrap="word",
                      relief="flat", padx=14, pady=12, width=76, height=26,
                      insertbackground=theme.COLOR_CARD,
                      selectbackground=theme.COLOR_PRIMARY_SOFT,
                      selectforeground=theme.COLOR_TEXT, spacing3=6)
        vsb = ttk.Scrollbar(wrap, orient="vertical", command=txt.yview)
        txt.configure(yscrollcommand=vsb.set, state="disabled")
        txt.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        self._write(txt)

        btns = tk.Frame(body, bg=theme.COLOR_BG)
        btns.pack(fill="x", pady=(14, 0))
        RoundedButton(btns, "关闭", command=self.destroy).pack(side="right")
        tip = ("关窗 = 收进通知区继续加速；托盘没建出来就退到任务栏；顶栏「退出」才是真退出"
               + (f"；{self._hotkey_label} 随时唤回窗口" if self._hotkey_label else "")
               + "；F1 看快捷键。逐项排查点首页「诊断」")
        tk.Label(btns, text=tip, bg=theme.COLOR_BG, fg=theme.COLOR_TEXT_FAINT,
                 font=(FONT_FAMILY, FONT_SIZE - 1)).pack(side="left")

        fit_window(self, 640, 600)
        self.update_idletasks()
        self.geometry(f"+{master.winfo_rootx() + 60}+{master.winfo_rooty() + 40}")

    def _write(self, txt):
        """终端风格渲染：标题主色粗体，段落中性灰，[xx] 关键词主色。"""
        from ui import keymap as _KM
        tail = f"或按 {self._hotkey_label} 唤回" if self._hotkey_label else "唤回"
        sections = [(t, b.replace("{hotkey_tail}", tail)) for t, b in self.SECTIONS] + [(
            "六、键盘快捷键",
            "按下即生效，全部可在 F1 里改键：\n" + "\n".join(_KM.section_lines())
            + "\n改键规则：单个字母或数字必须配 Ctrl / Alt / Shift；F1-F12 可单独用。",
        )]
        txt.configure(state="normal")
        txt.tag_config("h", foreground=theme.COLOR_PRIMARY,
                       font=(FONT_FAMILY, FONT_SIZE + 1, "bold"))
        txt.tag_config("p", foreground=theme.COLOR_TEXT_MUTED,
                       font=(FONT_FAMILY, FONT_SIZE))
        txt.tag_config("k", foreground=theme.COLOR_PRIMARY)
        txt.tag_config("d", foreground=theme.COLOR_TEXT_FAINT)

        for i, (title, paragraph) in enumerate(sections):
            if i > 0:
                txt.insert("end", "\n")
            txt.insert("end", f"  {i + 1:02d}  ", "d")
            txt.insert("end", title, "h")
            txt.insert("end", "\n")
            self._insert_paragraph(txt, paragraph)
            txt.insert("end", "\n")
        txt.insert("end", "-" * 72 + "\n", "d")
        txt.insert("end", f"{APP_NAME} · 本地代理永远优先让 localhost / 192.168 / 10.x 直连", "p")
        txt.configure(state="disabled")

    def _insert_paragraph(self, txt, text):
        """逐段插入，[xxx] 识别为关键词用主色显示。"""
        import re
        pos = 0
        for m in re.finditer(r"\[([^\[\]]{1,12})\]", text):
            if m.start() > pos:
                txt.insert("end", text[pos:m.start()], "p")
            txt.insert("end", m.group(0), "k")
            pos = m.end()
        if pos < len(text):
            txt.insert("end", text[pos:], "p")


class KeymapDialog(tk.Toplevel):
    """快捷键一览与改键。

    表格来自 `ui.keymap.DEFAULTS`：动作名、当前键、说明都在同一行，
    点「改键」后按下新的组合即记录；冲突由 `keymap.with_override` 判，
    这里只负责把结果画出来，不自己另写一套校验。
    """

    def __init__(self, master, mapping: dict):
        from ui import keymap as KM
        super().__init__(master)
        self._KM = KM
        self.title("快捷键")
        self.configure(bg=theme.COLOR_BG)
        self.resizable(False, False)
        self.transient(master)
        self.grab_set()
        self.result = None
        self.mapping = dict(mapping or KM.resolve())
        self._capturing = ""
        self._vars = {}

        body = tk.Frame(self, bg=theme.COLOR_BG, padx=24, pady=18)
        body.pack(fill="both", expand=True)
        DialogTitle(body, "快捷键",
                    "点「改键」再按一次组合键；单个字母或数字必须带 Ctrl / Alt / Shift").pack(
            anchor="w", pady=(0, 12))

        grid = tk.Frame(body, bg=theme.COLOR_CARD, highlightbackground=theme.COLOR_BORDER_STRONG,
                        highlightthickness=px(1))
        grid.pack(fill="both", expand=True)
        for i, sc in enumerate(KM.DEFAULTS):
            row = tk.Frame(grid, bg=theme.COLOR_CARD)
            row.pack(fill="x", padx=14, pady=6)
            tk.Label(row, text=sc.label, bg=theme.COLOR_CARD, fg=theme.COLOR_TEXT,
                     font=(FONT_FAMILY, FONT_SIZE), width=18, anchor="w").pack(side="left")
            var = tk.StringVar(value=KM.display(self.mapping.get(sc.aid, sc.keys)))
            self._vars[sc.aid] = var
            tk.Label(row, textvariable=var, bg=theme.COLOR_CARD, fg=theme.COLOR_PRIMARY,
                     font=(FONT_FAMILY, FONT_SIZE), width=14, anchor="w").pack(side="left")
            RoundedButton(row, "改键", kind="ghost",
                          command=lambda a=sc.aid: self._capture(a)).pack(side="right")
            if sc.hint:
                tk.Label(row, text=sc.hint, bg=theme.COLOR_CARD, fg=theme.COLOR_TEXT_FAINT,
                         font=(FONT_FAMILY, FONT_SIZE - 1), anchor="w").pack(
                    side="left", padx=(10, 0))

        self.hint = tk.Label(body, text="", bg=theme.COLOR_BG, fg=theme.COLOR_TEXT_MUTED,
                             font=(FONT_FAMILY, FONT_SIZE - 1), anchor="w")
        self.hint.pack(fill="x", pady=(10, 0))

        btns = tk.Frame(body, bg=theme.COLOR_BG)
        btns.pack(fill="x", pady=(14, 0))
        RoundedButton(btns, "保存", command=self._save).pack(side="right")
        RoundedButton(btns, "取消", command=self.destroy, kind="ghost").pack(
            side="right", padx=(0, 8))
        RoundedButton(btns, "恢复默认", command=self._reset, kind="ghost").pack(side="left")

        self.bind("<KeyPress>", self._on_key)
        self.bind("<Escape>", lambda _e: self._stop_capture())
        fit_window(self, 640, 460)
        self.geometry(f"+{master.winfo_rootx() + 90}+{master.winfo_rooty() + 70}")

    def _capture(self, aid: str):
        self._capturing = aid
        label = next((s.label for s in self._KM.DEFAULTS if s.aid == aid), aid)
        self.hint.configure(text=f"正在为「{label}」录键：按下组合键，Esc 取消",
                            fg=theme.COLOR_PRIMARY)
        self.focus_force()

    def _stop_capture(self):
        if not self._capturing:
            return
        self._capturing = ""
        self.hint.configure(text="已取消", fg=theme.COLOR_TEXT_MUTED)

    def _on_key(self, event):
        if not self._capturing:
            return
        if event.keysym == "Escape":
            self._stop_capture()
            return "break"
        seq = self._KM.tk_sequence_from_event(event)
        if not seq:
            self.hint.configure(text="这个键不能单独使用：请配 Ctrl / Alt / Shift，或用 F1-F12",
                                fg=theme.COLOR_WARN)
            return "break"
        new_map, err = self._KM.with_override(self.mapping, self._capturing, seq)
        if err:
            self.hint.configure(text=err, fg=theme.COLOR_WARN)
            return "break"
        self.mapping = new_map
        self._vars[self._capturing].set(self._KM.display(seq))
        self.hint.configure(text=f"已记为 {self._KM.display(seq)}，点「保存」生效",
                            fg=theme.COLOR_GOOD)
        self._capturing = ""
        return "break"

    def _reset(self):
        self.mapping = self._KM.resolve(None)
        for aid, var in self._vars.items():
            var.set(self._KM.display(self.mapping[aid]))
        self.hint.configure(text="已恢复出厂组合", fg=theme.COLOR_TEXT_MUTED)

    def _save(self):
        bad = self._KM.conflicts(self.mapping)
        if bad:
            self.hint.configure(text="有组合重复，先改掉重复的那一项", fg=theme.COLOR_WARN)
            return
        self.result = dict(self.mapping)
        self.destroy()
