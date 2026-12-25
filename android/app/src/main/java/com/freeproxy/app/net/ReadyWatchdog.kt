package com.freeproxy.app.net

import com.freeproxy.app.data.ProxyRepository
import com.freeproxy.app.data.model.ProxyInfo
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * 维持（watchdog）：连接后持续保证「还能用」。
 *
 * 公开代理寿命短，与其不断全量搜寻，不如守住当前节点：
 *  - 周期用真实隧道复测当前节点是否仍达标；
 *  - 不达标 → 立刻切到库里下一个已达标节点（零探测，秒切）；
 *  - 池里没有达标节点 → 触发一次「够用即停」补货（探测到够数就停）。
 *
 * @param onSwitch  切换节点回调（由上层负责重连隧道）
 * @param onMessage 用户可见的维持日志
 */
class ReadyWatchdog(
    private val repo: ProxyRepository,
    private val finder: ReadyFinder,
) {
    private var job: Job? = null

    fun isRunning(): Boolean = job?.isActive == true

    fun stop() {
        job?.cancel()
        job = null
    }

    fun start(
        scope: CoroutineScope,
        barIn: ReadyBar,
        intervalSec: Int,
        current: () -> ProxyInfo?,
        onSwitch: (ProxyInfo) -> Unit,
        onMessage: (String) -> Unit,
    ) {
        stop()
        val bar = barIn.normalized()
        val interval = intervalSec.coerceIn(20, 3600) * 1000L
        job = scope.launch(Dispatchers.IO) {
            // 首次延迟一个周期：刚连上时不折腾
            delay(interval)
            while (isActive) {
                ensureActive()
                val cur = current()
                if (cur == null) {
                    onMessage("维持：当前无选中节点，尝试补货")
                    restock(scope, bar, onSwitch, onMessage)
                } else {
                    val ok = finder.verifyStillReady(cur, bar)
                    if (ok) {
                        onMessage("维持：${cur.display()} 仍可访问 ${bar.site.label}")
                    } else {
                        onMessage("维持：${cur.display()} 已不可用，正在切换")
                        val next = finder.readyFromPool(bar, excludeId = cur.id).firstOrNull()
                        if (next != null) {
                            repo.setSelected(next.id)
                            onSwitch(next)
                            onMessage("维持：已切到 ${next.display()}（${next.latencyMs ?: 0}ms）")
                        } else {
                            onMessage("维持：池中已无可用节点，开始补货")
                            restock(scope, bar, onSwitch, onMessage)
                        }
                    }
                }
                delay(interval)
            }
        }
    }

    private suspend fun restock(
        scope: CoroutineScope,
        bar: ReadyBar,
        onSwitch: (ProxyInfo) -> Unit,
        onMessage: (String) -> Unit,
    ) {
        val out = finder.findReady(bar, scope = scope)
        val best = out.best
        if (best != null) {
            withContext(Dispatchers.IO) { repo.setSelected(best.id) }
            onSwitch(best)
        }
        onMessage("维持：${out.message}")
    }
}
