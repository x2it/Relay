# -*- coding: utf-8 -*-
"""按钮「此刻能不能点」的判定表。

界面里最容易失去信任的地方不是颜色好不好看，而是按钮永远一个色：
没有节点时「导出」照样亮着，点下去弹一句「没有代理可导出」；刚点完
「恢复」，「恢复」还是醒目的红块。用户只能靠记忆试错。

这里把「动作 + 现场计数」算成 (能不能点, 为什么不能点)，主窗口只负责
把结果刷到按钮上：能点的按性质配色，不能点的转成灰底描边并挂出原因。
纯函数，不碰 Tk，测试可直接跑。
"""

ACTIONS = ("fetch", "check", "recheck", "oneshot", "toggle",
           "export", "clear_dead", "delete", "sys_proxy", "recover",
           "console")


def _why_pool_empty(data: dict) -> str:
    if data.get("fetching"):
        return "正在抓取节点，等这一轮结束"
    return "节点池是空的，先「抓取节点」或「订阅导入」"


def action_states(*, busy: bool = False, fetching: bool = False,
                  checking: bool = False, total: int = 0, pending: int = 0,
                  dead: int = 0, selected: int = 0,
                  server_running: bool = False,
                  system_proxy_on: bool = False) -> dict:
    """返回 {动作: (enabled, why)}。why 在可点时为空串。"""
    out = {}

    # 抓取：忙时不重复触发
    if busy or fetching:
        out["fetch"] = (False, "正在抓取节点，等这一轮结束" if fetching else "正在检测节点，先等这一轮结束")
    else:
        out["fetch"] = (True, "")

    # 验证待测：没有待测就不该亮着让人点
    if checking:
        out["check"] = (True, "")            # 检测中它变「停止检测」，始终可点
    elif busy or fetching:
        out["check"] = (False, "正在抓取节点，结束会自动给出可用数")
    elif not total:
        out["check"] = (False, _why_pool_empty({"fetching": fetching}))
    elif not pending:
        out["check"] = (False, f"全部 {total:,} 条刚测过，要重测点「全部重测」")
    else:
        out["check"] = (True, "")

    # 全部重测：池子空则无意义
    if checking:
        out["recheck"] = (False, "正在检测，等这一轮结束")
    elif not total:
        out["recheck"] = (False, _why_pool_empty({"fetching": fetching}))
    else:
        out["recheck"] = (True, "")

    # 快速开始：它自己会判断复用还是先验证，只要不在忙、池子有东西
    if busy or fetching:
        out["oneshot"] = (False, "正在抓取节点，等这一轮结束")
    elif not total:
        out["oneshot"] = (False, "节点池是空的，先「抓取节点」")
    else:
        out["oneshot"] = (True, "")

    # 本地代理：在跑就能停；没跑就得先有可用出口
    if server_running:
        out["toggle"] = (True, "")
    elif busy or fetching or checking:
        out["toggle"] = (False, "正在处理节点，结束后再启动本地代理")
    elif not total:
        out["toggle"] = (False, _why_pool_empty({"fetching": fetching}))
    else:
        out["toggle"] = (True, "")

    # 导出：导出的是池子（或当前筛选），空池没有可导的东西
    out["export"] = (True, "") if total else (False, "节点池是空的，没有可导出的内容")

    # 清理失效：没有判死节点就无事可做
    if dead > 0:
        out["clear_dead"] = (True, "")
    else:
        out["clear_dead"] = (False, "没有已判失效的节点，暂时不需要清理")

    # 删除选中：没选中就没有对象
    if selected > 0:
        out["delete"] = (True, "")
    else:
        out["delete"] = (False, "先在列表里选中要删的节点")

    # 系统代理开关的前提是本地代理在监听
    if server_running:
        out["sys_proxy"] = (True, "")
    else:
        out["sys_proxy"] = (False, "先启动本地代理，系统代理才有指向的端口")

    # 控制台：挂在本地代理同一端口上，端口没人听就没有可打开的东西
    if server_running:
        out["console"] = (True, "")
    else:
        out["console"] = (False, "先启动本地代理，控制台挂在同一个端口上")

    # 恢复：只有真的被改过（接管了系统代理 / 本地代理在跑）才需要还原
    if system_proxy_on:
        out["recover"] = (True, "")
    elif server_running:
        out["recover"] = (True, "")
    else:
        out["recover"] = (False, "当前是直连，系统代理没被接管，没有需要还原的设置")

    return out
