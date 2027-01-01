# -*- coding: utf-8 -*-
"""probe：抓取 / 验证 / 任务状态。耗时的活都丢到后台线程，前端轮询 /api/tasks。"""
from __future__ import annotations

import json

from console.api import json_res, node_id
from core import detection, store


def apply(ctx, config):
    router = ctx.require("router")
    pool = ctx.require("pool")
    tasks = ctx.require("tasks")
    app = ctx.require("app")

    def _hooks(name):
        return (app.hooks or {}).get(name)

    def fetch(c):
        fetcher, sources = _hooks("fetch"), _hooks("sources")
        if not fetcher or not sources:
            return json_res({"error": "unavailable",
                             "detail": "当前运行模式未接入抓取能力（独立调试模式）"}, 409)

        def job(task):
            def on_progress(done, total, name, count, ok):
                tasks.update(task["id"], progress=done, total=total,
                             message=f"{name} · {count} 个" if ok else f"{name} · 失败")
                # 任务日志是文字流，不做符号装饰：成功写「完成」，失败写「失败」。
                tasks.log(task["id"], f"{'完成' if ok else '失败'} · {name} · {count} 个")
            items = fetcher(sources(), on_progress=on_progress)
            added, dup = pool.add(items)
            tasks.update(task["id"], message=f"新增 {added} 个节点")
            return {"fetched": len(items), "added": added, "dup": dup}

        return json_res({"task": tasks.submit("抓取代理", job)})

    def check(c):
        # 参数校验放在能力检查之前：test_url 写错是调用方自己的问题，
        # 应当立刻拿到明确的 bad_test_url，而不是被「当前模式没有验证能力」
        # 这个与参数无关的 409 盖住。
        data = json.loads(c["body"] or b"{}")
        scope = data.get("scope") or "pending"
        force = bool(data.get("force"))
        ids = set(data.get("ids") or [])
        # 业务相关的探针 URL：例如 OKX 生产只把 okx.com 走代理，
        # 就可以传 test_url=https://www.okx.com/api/v5/public/time 重筛节点池，
        # 让 alive 口径与真实业务一致（通用 Google 204 可通不代表 OKX 可通）。
        test_url = str(data.get("test_url") or "").strip()
        if test_url and not test_url.lower().startswith(("http://", "https://")):
            return json_res({"error": "bad_test_url",
                             "detail": "test_url 必须是 http:// 或 https:// 开头"},
                            400)
        checker = _hooks("check")
        if not checker:
            return json_res({"error": "unavailable",
                             "detail": "当前运行模式未接入验证能力（独立调试模式）"}, 409)
        nodes = pool.all()
        if scope == "ids" and ids:
            targets = [p for p in nodes if node_id(p) in ids]
        elif scope in ("all", "force"):
            targets = list(nodes)
        elif scope == "alive":
            targets = [p for p in nodes if p.get("alive")]
        elif scope == "filtered":
            # 「重测当前列表」：只测当前筛选命中的那一批，判据与节点表同一份实现
            from core.nodefilter import active, filter_items
            f = data.get("filters") or {}
            if not active(f):
                return json_res({"error": "no_filter",
                                 "detail": "当前没有筛选条件，重测当前列表等同于全部重测，请用「全部重测」"},
                                400)
            targets = filter_items(nodes, f.get("q", ""), f.get("proto", ""),
                                   f.get("alive", ""), f.get("https", ""),
                                   f.get("country", ""), f.get("cert", ""))
        elif scope == "failed":
            # 只重验「验过但不行」的：这些节点首验失败后会被永久沉底，
            # 节点池波动（服务器临时下线、订阅换了端口）时它们其实已经好了，
            # 却没有入口把它们捞回来重测。
            targets = [p for p in nodes
                       if store.verify_state(p) == store.VERIFY_FAILED]
        else:
            # 「未测」按可用性有效期判（默认 10 分钟），不是「从来没有 last_check」：
            # 半小时前测过的节点浏览器现在可能早就打不开了。
            targets = detection.pending(nodes)
            if not targets and not force:
                # 待测为空 ≠ 没活干：把「验过但不行」的节点拉出来重验。
                # 以前这里直接 400「没有需要验证的节点」——新节点首验失败
                # 就永久沉底，用户既没有入口重验，也无从知道还能重试。
                failed = [p for p in nodes
                          if store.verify_state(p) == store.VERIFY_FAILED]
                if failed:
                    targets = failed
                    scope = "failed"
        if not targets:
            return json_res({"error": "empty", "detail": "没有需要验证的节点",
                             "scope": scope, "total": len(nodes)}, 400)

        def job(task):
            def on_done(p, done, total):
                if done % 5 == 0 or done == total:
                    tasks.update(task["id"], progress=done, total=total,
                                 message=f"{done}/{total} · 可用 "
                                         f"{sum(1 for x in targets[:done] if x.get('alive'))}")
            if test_url:
                try:
                    result, cancelled = checker(targets, on_done=on_done,
                                                test_url=test_url)
                except TypeError:
                    # 桌面端/旧 hook 只接受 (proxies, on_done)
                    result, cancelled = checker(targets, on_done=on_done)
            else:
                result, cancelled = checker(targets, on_done=on_done)
            alive = sum(1 for p in result if p.get("alive"))
            pool.save()
            tasks.update(task["id"], message=f"可用 {alive} / {len(result)}")
            return {"checked": len(result), "alive": alive, "cancelled": cancelled,
                    "scope": scope}

        return json_res({"task": tasks.submit("验证节点", job,
                                              meta={"total": len(targets)}),
                         "scope": scope, "targets": len(targets)})

    def task_list(c):
        return json_res({"items": tasks.list(), "active": tasks.active()})

    def task_get(c):
        t = tasks.get(c["params"]["id"])
        return json_res(t) if t else json_res({"error": "not_found"}, 404)

    ctx.effect(lambda: router.add("POST", "/api/fetch", fetch), lambda off: off())
    ctx.effect(lambda: router.add("POST", "/api/nodes/check", check), lambda off: off())
    ctx.effect(lambda: router.add("GET", "/api/tasks", task_list), lambda off: off())
    ctx.effect(lambda: router.add("GET", "/api/tasks/:id", task_get), lambda off: off())


PLUGIN = {
    "id": "probe",
    "name": "抓取与验证",
    "version": "1.0.0",
    "description": "批量抓取公开源并验证节点，进度实时可查",
    "inject": ["router", "pool", "tasks", "app"],
    "provides": ["probe"],
    "apply": apply,
}
