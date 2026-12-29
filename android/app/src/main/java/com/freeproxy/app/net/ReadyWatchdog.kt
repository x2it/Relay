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
    /**
     * 已锁定出口的 id：非 0 表示用户把出口钉死在这一座。
     *
     * 锁定在界面上是一个显式承诺（部分平台按 IP 做风控，出口一跳就掉登录态），
     * 所以维持只复测、不换节点；锁定的节点不可用时也只报告，不擅自切走。
     */
    private val lockedId: suspend () -> Long = { 0L },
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
            // 连上先验一次（只等隧道起来 3 秒），不要等一整个周期。
            // 免费池节点寿命常以分钟计，"可用"可能都是上一次的结论：
            // 用户看到的「隧道已连接、90ms」，实际内核 dial 节点 i/o timeout
            // （诊断日志里 `dial tcp 82.38.81.24:25070: i/o timeout` 就是这个）。
            // 以前第一次校验要等 30~60 秒，这段时间里浏览器全是白的。
            delay(6000)
            // 连续不达标次数：一次没验过不等于节点坏了。
            // 3.7.5 真机里「维持」每轮都判定不可用 → 立刻换节点 → 重连 → 重建 TUN，
            // 自己把自己拆成了「一直脱机」。现在要连续两次不达标才换，
            // 且两次换节点之间至少隔 45 秒。
            var fails = 0
            var lastSwitchAt = 0L
            while (isActive) {
                ensureActive()
                val cur = current()
                if (cur == null) {
                    if (lockedId() != 0L) {
                        // 锁着却没有当前节点：说明库里那一座已被删或数据重置。
                        // 不自动补一个顶上，否则用户以为还锁着原出口。
                        onMessage("维持：出口已锁定，但当前节点不在库里；请重新选中或解锁")
                        delay(interval)
                        continue
                    }
                    onMessage("维持：当前无选中节点，尝试补货")
                    restock(scope, bar, onSwitch, onMessage)
                } else {
                    val ok = finder.verifyStillReady(cur, bar)
                    if (ok) {
                        fails = 0
                        onMessage("维持：${cur.display()} 仍可访问 ${bar.site.label}")
                    } else {
                        fails++
                        val now = System.currentTimeMillis()
                        val cooling = now - lastSwitchAt < 45_000L
                        if (fails < 2) {
                            onMessage("维持：${cur.display()} 本轮未通过，下一轮复验（连续 $fails 次）")
                        } else if (lockedId() != 0L) {
                            // 锁定的出口不达标也不许替用户换：换出口等于换了 IP，
                            // 用户锁它的原因（风控、登录态）会被这次「好心」直接作废。
                            onMessage("维持：出口已锁定为 ${cur.display()}，本轮未通过；" +
                                "需要换节点请手动选中，或在节点页解锁")
                            fails = 0
                        } else if (cooling) {
                            onMessage("维持：${cur.display()} 连续 $fails 次未通过，45 秒内不重复换节点")
                        } else {
                            onMessage("维持：${cur.display()} 连续 $fails 次不可用，正在切换")
                            val next = finder.readyFromPool(bar, excludeId = cur.id).firstOrNull()
                            if (next != null) {
                                repo.setSelected(next.id)
                                onSwitch(next)
                                lastSwitchAt = now
                                fails = 0
                                onMessage("维持：已切到 ${next.display()}（${next.latencyMs ?: 0}ms）")
                            } else {
                                onMessage("维持：池中已无可用节点，开始补货")
                                restock(scope, bar, onSwitch, onMessage)
                                lastSwitchAt = now
                                fails = 0
                            }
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
