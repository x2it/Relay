"""安卓内存与日志路径守卫。

三条都来自真机反馈：堆在 256 MB 上限时崩溃，用户看到的第一条永远是 OOM。
所以要钉住的是「不要在已经出事的时候再做一次大分配」：
  1) 崩溃日志与运行日志只能尾读，不许 readText() 整份读进内存；
  2) 崩溃处理器在堆贴底时只写一行摘要，不许再拼堆栈；
  3) 节点卡的文字按节点缓存，不许在组合函数里每帧跑正则与拼接。
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANDROID = ROOT / "android" / "app" / "src" / "main" / "java" / "com" / "freeproxy" / "app"


def read(rel: str) -> str:
    return (ANDROID / rel).read_text(encoding="utf-8")


def test_logs_never_read_whole_file_in_memory():
    for rel in ("AppLog.kt", "FreeProxyApp.kt"):
        src = read(rel)
        assert "readText().takeLast" not in src, f"{rel} 又把整份日志读进内存了"
        assert "readLines().takeLast" not in src, f"{rel} 又在崩溃路径上整份 readLines"
        assert "TailFile." in src, f"{rel} 应改走 TailFile 尾读"


def test_crash_handler_stays_alloc_free_when_heap_is_tight():
    src = read("FreeProxyApp.kt")
    assert "tight" in src, "崩溃处理器缺少「堆贴底时只写摘要」的分支"
    # 摘要分支必须在 StringBuilder 之前 return，否则堆栈仍会拼起来
    assert src.index("if (tight)") < src.index("val sb = StringBuilder()")


def test_node_row_text_is_cached_not_recomputed():
    screen = read("ui/screens/ProxyListScreen.kt")
    row = screen[screen.index("private fun ProxyRow("):]
    row = row[: row.index("@Composable") if "@Composable" in row else len(row)]
    assert "ProxyRowText.of(p, failLimit, siteLabel)" in row, "节点行没有缓存文本"
    for bad in ("p.displayTitle()", "p.displayTags()", "p.speedText()", "FailText.of(p.failReason)"):
        assert bad not in row, f"节点行仍在组合期直接调用 {bad}"


def test_unused_icon_pack_is_not_bundled():
    gradle = (ROOT / "android" / "app" / "build.gradle.kts").read_text(encoding="utf-8")
    src_all = "\n".join(p.read_text(encoding="utf-8", errors="ignore") for p in ANDROID.rglob("*.kt"))
    if "material-icons-extended" in gradle:
        assert "androidx.compose.material.icons" in src_all, "没有被使用却仍打包 material-icons-extended"


def test_log_dialog_never_lays_out_one_giant_text():
    """日志页必须逐行放进 LazyColumn。

    旧实现把几万到几十万字符塞进一个 Text：Compose 要做整段文字布局，
    打开日志页本身就是一次足以 OOM 的分配（真机表现为「点日志/下拉就闪退」）。
    """
    src = read("ui/screens/CrashLogDialog.kt")
    assert "LazyColumn(" in src, "日志内容没有按行走 LazyColumn"
    assert "import androidx.compose.foundation.verticalScroll" not in src, "日志页又回到整段滚动的大 Text"
    assert "items(lines)" in src


def test_card_never_names_a_site_that_was_not_probed():
    """站点名只能来自 reachedSites()。

    事故：Android 从没探测过 youtube.com，卡片却把 validYoutube 列当 YouTube 显示，
    于是「只选了 Google」的用户看到「可达 Google · YouTube」。
    """
    row = read("ui/ProxyRowText.kt")
    assert '"YouTube"' not in row, "卡片又出现硬编码的站点名"
    assert "p.reachedSites()" in row, "站点名必须走 reachedSites()"
    model = read("data/model/ProxyInfo.kt")
    assert "fun reachedSites()" in model
    repo = read("data/ProxyRepository.kt")
    assert 'if (r.okL3) add("google")' in repo, "站点键只能在探测成功时写入"


def test_crash_log_does_not_repeat_the_same_crash():
    src = read("FreeProxyApp.kt")
    assert "tailNow.contains(type)" in src and "tailNow.contains(head)" in src, "崩溃日志缺少同签名去重"


def test_stepper_reads_latest_value_and_supports_hold():
    """按住连加必须读最新的值，否则「按了数字不动」。"""
    src = read("ui/screens/SettingsScreen.kt")
    assert "rememberUpdatedState(value)" in src
    assert "detectTapGestures" in src
    assert "withTimeoutOrNull(90L)" in src


def test_scope_cancel_bug_never_returns():
    """子协程的取消不许连坐整个 viewModelScope。

    事故：验证内部的 withTimeout 超时抛 TimeoutCancellationException，
    旧代码「凡是 CancellationException 就往外抛」，把 viewModelScope 一起取消；
    之后每个按钮都点了没反应，只能杀进程。真机反馈正是「下拉和检测当前列表没反应，大退才正常」。
    """
    vm = read("ui/ProxyListViewModel.kt")
    assert "if (t is CancellationException) throw t" not in vm
    assert "!currentCoroutineContext().isActive" in vm, "取消要区分「自己超时」与「外层被取消」"


def test_refused_action_always_answers():
    """拒绝执行必须给出可见回执，静默 return 会被当成按钮坏了。"""
    vm = read("ui/ProxyListViewModel.kt")
    pull = vm[vm.index("fun refreshFromPull(): Boolean {"):]
    pull = pull[: pull.index("fun testCurrentFiltered")]
    assert "scanNotice.value" in pull, "下拉被拒没有回执"
    task = vm[vm.index("private fun launchTask"):]
    task = task[: task.index("fun cancelScan")]
    assert "scanNotice.value" in task, "任务被拒没有回执"


def test_card_reports_only_the_judge_site():
    """卡面只报当前判定站点。设置里是单选，卡面列一串站点就是两套标准。"""
    row = read("ui/ProxyRowText.kt")
    assert "siteLabel" in row
    assert 'add(Mark("可达 ${sites.joinToString(" · ")}", Good))' not in row, "卡面又把所有站点罗列出来了"
    assert "可达 ${hit}" in row or "可达 $hit" in row
