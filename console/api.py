# -*- coding: utf-8 -*-
"""Console 服务层：HTTP 路由、节点池服务、后台任务服务。

这一层只做"能力"和"协议"，不做界面。界面在 console/web 下，通过 /api/* 调用。
所有能力都注册在插件内核（core.kernel）上，因此可以被单独卸载：

    卸载 subscription 插件 → /api/sub/* 全部 404，依赖它的前端卡片自动提示不可用
"""
from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import threading
import time
import uuid
from typing import Any, Callable, Dict, List, Optional, Tuple

from config import APP_VERSION as VERSION
from core.kernel import Kernel

HERE = os.path.dirname(os.path.abspath(__file__))


def _resolve_web_dir() -> str:
    """冻结（PyInstaller）后 __file__ 指向不存在的 .py，静态页必须走 _MEIPASS。"""
    import sys
    candidates = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(os.path.join(meipass, "console", "web"))
    if getattr(sys, "frozen", False):
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        candidates.append(os.path.join(exe_dir, "console", "web"))
        candidates.append(os.path.join(exe_dir, "_internal", "console", "web"))
    candidates.append(os.path.join(HERE, "web"))
    for path in candidates:
        if os.path.isfile(os.path.join(path, "index.html")):
            return path
    return candidates[-1]


WEB_DIR = _resolve_web_dir()


# ---------------------------------------------------------------- 响应



class Response:
    def __init__(self, body: bytes = b"", status: int = 200,
                 content_type: str = "application/json; charset=utf-8",
                 headers: Optional[List[Tuple[str, str]]] = None):
        self.body = body
        self.status = status
        self.content_type = content_type
        self.headers = headers or []

    def _cache_control(self) -> str:
        for k, v in self.headers:
            if k.lower() == "cache-control":
                return v
        return "no-store"

    def send(self, sock) -> None:
        head = (f"HTTP/1.1 {self.status} {_reason(self.status)}\r\n"
                f"Content-Type: {self.content_type}\r\n"
                f"Content-Length: {len(self.body)}\r\n"
                "Connection: close\r\n"
                f"X-Relay-Version: {VERSION}\r\n"
                "Cache-Control: %s\r\n" % self._cache_control())
        for k, v in self.headers:
            head += f"{k}: {v}\r\n"
        try:
            sock.sendall(head.encode("latin-1", "ignore") + b"\r\n" + self.body)
        except Exception:
            pass


class StreamResponse(Response):
    """边算边发。用于 SSE / 大文件导出，避免把结果攒在内存里。"""

    def __init__(self, chunks, content_type: str = "text/event-stream; charset=utf-8",
                 status: int = 200, headers: Optional[List[Tuple[str, str]]] = None):
        super().__init__(b"", status, content_type, headers)
        self.chunks = chunks

    def send(self, sock) -> None:
        head = (f"HTTP/1.1 {self.status} {_reason(self.status)}\r\n"
                f"Content-Type: {self.content_type}\r\n"
                "Transfer-Encoding: chunked\r\n"
                "Cache-Control: no-store\r\n"
                "X-Accel-Buffering: no\r\n"
                "Connection: close\r\n"
                f"X-Relay-Version: {VERSION}\r\n")
        for k, v in self.headers:
            head += f"{k}: {v}\r\n"
        try:
            sock.sendall(head.encode("latin-1", "ignore") + b"\r\n")
            for chunk in self.chunks:
                data = chunk.encode("utf-8") if isinstance(chunk, str) else chunk
                if not data:
                    continue
                sock.sendall(f"{len(data):x}\r\n".encode() + data + b"\r\n")
            sock.sendall(b"0\r\n\r\n")
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass


def _not_found_page(path: str) -> "Response":
    """找不到的路径给人话，而不是一行 `404 not found` 白页。

    这行白页以前会被误读成「Relay 出 bug 了」：带旧前缀的链接（/ui/go 这类
    多套一层目录的书签）只是路径不对，功能本身是好的。这里说清路径、给回
    控制台与打开 Web 端两件事，用户自己就能判断是链接过期还是真没这个页面。
    """
    from html import escape as _esc
    shown = _esc(path or "/")
    html = (
        "<!doctype html><html lang=zh-CN><head><meta charset=utf-8>"
        "<meta name=viewport content='width=device-width,initial-scale=1'>"
        "<title>没有这个页面 · Relay</title><style>"
        "body{margin:0;min-height:100vh;display:grid;place-items:center;padding:22px;"
        "background:#0C0E12;color:#EDEFF2;font:14px/1.7 -apple-system,Segoe UI,Roboto,"
        "'PingFang SC','Microsoft YaHei',sans-serif}"
        ".card{max-width:520px;padding:26px 28px;border:1px solid rgba(255,255,255,.1);"
        "border-radius:16px;background:rgba(255,255,255,.03)}"
        "h1{font-size:16px;margin:0 0 10px}"
        "code{color:#a596ff;word-break:break-all}"
        "p{margin:8px 0;color:#b9bfd0}a{color:#8ab4ff;text-decoration:none}"
        ".row{margin-top:16px;display:flex;gap:16px}"
        "@media (prefers-color-scheme:light){body{background:#F5F6F8;color:#1B1E24}"
        ".card{background:#fff;border-color:rgba(0,0,0,.08)}p{color:#5A6068}}"
        "</style></head><body><div class=card><h1>没有这个页面</h1>"
        f"<p><code>{shown}</code></p>"
        "<p>地址里多一层目录、书签过期，或者这个接口只在别的入口提供，都会是这一页。"
        "功能本身没坏：回控制台看一眼，或从 Web 页重新填网址打开。</p>"
        "<div class=row><a href='/ui/'>回控制台</a><a href='/ui/#web'>打开 Web 端</a></div>"
        "</div></body></html>"
    )
    return Response(html.encode("utf-8"), 404, "text/html; charset=utf-8",
                    [("Cache-Control", "no-store")])


def _reason(code: int) -> str:
    return {200: "OK", 201: "Created", 204: "No Content", 400: "Bad Request",
            401: "Unauthorized", 403: "Forbidden", 404: "Not Found",
            409: "Conflict", 500: "Internal Server Error"}.get(code, "OK")


def error_res(code: str, message: str, detail: str = "", status: int = 400) -> Response:
    """v1 统一错误信封：{error:{code,message,detail}}。

    注意第三个位置是 detail（给人看的补充），状态码必须用 `status=` 传。
    这两者都是「一串数字长相」的东西，历史上真被传错成一堆 400，
    响应里还多出一个 `"detail": 409`，所以这里直接挡死。
    """
    if isinstance(detail, int):
        raise TypeError("error_res: 状态码请用 status= 传，第三个位置是 detail")
    body = {"error": {"code": code, "message": message}}
    if detail:
        body["error"]["detail"] = detail
    return json_res(body, status)


def etag_for(payload: bytes) -> str:
    import hashlib
    return 'W/"%s"' % hashlib.sha1(payload).hexdigest()[:16]


def json_res(obj: Any, status: int = 200,
             headers: Optional[List[Tuple[str, str]]] = None) -> Response:
    """JSON 响应。

    headers 可选：用于跨校验用的附加头（例如 X-Relay-Result，
    让调用方能独立核对「这次到底取到了没」，不必只看 HTTP 码）。
    """
    return Response(json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8"),
                    status, "application/json; charset=utf-8", headers)


def text_res(body: str, status: int = 200,
             content_type: str = "text/plain; charset=utf-8",
             headers: Optional[List[Tuple[str, str]]] = None) -> Response:
    return Response(body.encode("utf-8"), status, content_type, headers)


# ---------------------------------------------------------------- 路由

class Router:
    """极简路由：支持 /a/:id/b 形式的路径参数。"""

    def __init__(self):
        self._routes: List[Tuple[str, str, Callable]] = []
        self._lock = threading.RLock()

    def add(self, method: str, pattern: str, handler: Callable) -> Callable[[], None]:
        entry = (method.upper(), pattern, handler)
        with self._lock:
            self._routes.append(entry)

        def remove():
            with self._lock:
                if entry in self._routes:
                    self._routes.remove(entry)
        return remove

    def get(self, pattern: str) -> Callable[[Callable], Callable]:
        def deco(fn):
            self.add("GET", pattern, fn)
            return fn
        return deco

    def post(self, pattern: str) -> Callable[[Callable], Callable]:
        def deco(fn):
            self.add("POST", pattern, fn)
            return fn
        return deco

    def delete(self, pattern: str) -> Callable[[Callable], Callable]:
        def deco(fn):
            self.add("DELETE", pattern, fn)
            return fn
        return deco

    def match(self, method: str, path: str) -> Optional[Tuple[Callable, Dict[str, str]]]:
        method = method.upper()
        with self._lock:
            routes = list(self._routes)
        for m, pattern, handler in routes:
            if m != method and not (m == "GET" and method == "HEAD"):
                continue
            params = _match_pattern(pattern, path)
            if params is not None:
                return handler, params
        return None

    def paths(self, method: Optional[str] = None) -> List[str]:
        with self._lock:
            return sorted(p for m, p, _ in self._routes if method is None or m == method)


def _match_pattern(pattern: str, path: str) -> Optional[Dict[str, str]]:
    if ":" not in pattern:
        return {} if pattern.rstrip("/") == path.rstrip("/") else None
    p_parts = pattern.strip("/").split("/")
    a_parts = path.strip("/").split("/")
    if len(p_parts) != len(a_parts):
        return None
    params: Dict[str, str] = {}
    for pat, actual in zip(p_parts, a_parts):
        if pat.startswith(":"):
            params[pat[1:]] = actual
        elif pat != actual:
            return None
    return params


# ---------------------------------------------------------------- 节点池服务

def node_id(p: Dict) -> str:
    key = f"{p.get('ip')}:{p.get('port')}:{p.get('protocol')}:{json.dumps(p.get('config') or {}, sort_keys=True, ensure_ascii=False)}"
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]


def node_score(p: Dict) -> float:
    """0~100 的综合分。与订阅导出排序同源，但归一化成可展示的分数。"""
    if not p.get("alive"):
        return 0.0
    lat = p.get("latency_ms") or 0
    lat_score = 100.0 if lat <= 0 else max(0.0, min(100.0, 100.0 - (lat - 100) / 19.0))
    spd = p.get("speed_kbps") or 0.0
    spd_score = min(100.0, spd / 5.0) if spd else 0.0
    score = lat_score * 0.6 + spd_score * 0.25 + (20 if p.get("https_ok") else 0) * 0.75
    return round(min(100.0, score), 1)


def _save_proxies_with_snapshot(items):
    """落盘节点池时同步刷新可用节点快照，供下次快速开始 / Web 直接复用。"""
    from core import store
    store.save_proxies(items)
    store.save_snapshot(items)


class Pool:
    """节点池门面：任何界面/插件都通过它读写，避免直接摸 list。"""

    def __init__(self, getter: Callable[[], List[Dict]],
                 setter: Optional[Callable[[List[Dict]], None]] = None,
                 saver: Optional[Callable[[List[Dict]], None]] = None,
                 on_change: Optional[Callable[[], None]] = None):
        self._get = getter
        self._set = setter
        self._save = saver
        self._on_change = on_change
        self._lock = threading.RLock()
        self._locked_id: Optional[str] = None

    # ---- 读 ----
    def all(self) -> List[Dict]:
        try:
            return list(self._get() or [])
        except Exception:
            return []

    def find(self, nid: str) -> Optional[Dict]:
        for p in self.all():
            if node_id(p) == nid:
                return p
        return None

    def locked(self) -> Optional[str]:
        return self._locked_id

    def lock(self, nid: Optional[str]) -> bool:
        if nid and not self.find(nid):
            return False
        self._locked_id = nid or None
        return True

    # ---- 写 ----
    def save(self) -> None:
        with self._lock:
            if self._save:
                try:
                    self._save(self.all())
                except Exception:
                    pass
        if self._on_change:
            try:
                self._on_change()
            except Exception:
                pass

    def add(self, nodes: List[Dict]) -> Tuple[int, int]:
        from core.importer import merge_dedup
        with self._lock:
            merged, added, dup = merge_dedup(self.all(), nodes)
            if added:
                self._replace(merged)
        if added:
            self.save()
        return added, dup

    def replace_all(self, nodes: List[Dict]) -> None:
        """整体替换（联邦合并、批量清理等场景），并落盘。"""
        with self._lock:
            self._replace(list(nodes))
            if self._save:
                try:
                    self._save(list(nodes))
                except Exception:
                    pass

    def _replace(self, nodes: List[Dict]) -> None:
        if self._set:
            self._set(nodes)
            return
        old = self.all()
        old[:] = nodes

    def delete(self, ids: List[str]) -> int:
        idset = set(ids)
        with self._lock:
            keep = [p for p in self.all() if node_id(p) not in idset]
            removed = len(self.all()) - len(keep)
            self._replace(keep)
        if removed:
            self.save()
        return removed

    # ---- 统计 ----
    def stats(self) -> Dict[str, Any]:
        nodes = self.all()
        total = len(nodes)
        # 统计口径只认 core.store.tally：以前这里自己写了一份 sum(https_ok)，
        # 于是「证书被换掉」的节点计进了「能开 HTTPS」，用户点开浏览器就是一屏告警。
        # 桌面、安卓、Web、CLI 四端必须同一份口径，界面只做展示。
        from core import store as _store
        counts = _store.tally(nodes)
        alive = [p for p in nodes if p.get("alive")]
        measured = [p for p in alive if p.get("latency_ms")]
        by_proto: Dict[str, int] = {}
        by_country: Dict[str, int] = {}
        for p in nodes:
            by_proto[p.get("protocol", "?")] = by_proto.get(p.get("protocol", "?"), 0) + 1
            c = p.get("country") or "--"
            by_country[c] = by_country.get(c, 0) + 1
        ret = {
            "total": total,
            "alive": len(alive),
            # https 是对外沿用的字段名，值等于「可用」（HTTPS 隧道通 + 证书可信）
            "https": counts["usable"],
            "usable": counts["usable"],
            "http_only": counts["http_only"],
            "unsafe": counts["unsafe"],
            "unknown": counts["unknown"],
            "untested": len([p for p in nodes if not p.get("last_check")]),
            "alive_rate": round(len(alive) / total * 100, 1) if total else 0.0,
            "avg_latency": int(sum(p.get("latency_ms") or 0 for p in measured) / len(measured))
            if measured else 0,
            "by_proto": dict(sorted(by_proto.items(), key=lambda kv: -kv[1])),
            "by_country": dict(sorted(by_country.items(), key=lambda kv: -kv[1])[:12]),
            "locked": bool(self._locked_id),
        }
        try:
            from core import store as _store
            snap = _store.snapshot_info()
            ret["snapshot_count"] = snap["count"]
            ret["snapshot_at"] = snap["saved_at"]
        except Exception:
            ret["snapshot_count"] = 0
            ret["snapshot_at"] = 0
        return ret


# ---------------------------------------------------------------- 任务服务

class Tasks:
    """后台任务（抓取/验证/批量测活）的状态机，前端轮询。"""

    MAX_ACTIVE = 4          # 同时跑的大任务（抓取/验证）上限
    KEEP = 40               # 历史任务保留条数

    def __init__(self):
        self._items: Dict[str, Dict] = {}
        self._lock = threading.RLock()
        self._slots = threading.BoundedSemaphore(self.MAX_ACTIVE)
        self.refused = 0

    def submit(self, name: str, fn: Callable[[Dict], Any], meta: Optional[Dict] = None) -> Dict:
        tid = uuid.uuid4().hex[:10]
        task = {"id": tid, "name": name, "state": "running", "progress": 0, "total": 0,
                "message": "已启动", "log": [], "started": time.time(), "finished": 0,
                "meta": meta or {}}
        if not self._slots.acquire(blocking=False):
            # 已有 4 个大任务在跑：明确拒绝，不让线程和 CPU 被拖爆
            self.refused += 1
            task.update(state="rejected", message=f"已有 {self.MAX_ACTIVE} 个任务在跑，请等它们结束",
                        finished=time.time())
            with self._lock:
                self._items[tid] = task
                self._prune()
            return task
        with self._lock:
            self._items[tid] = task
            self._prune()

        def run():
            try:
                result = fn(task)
                with self._lock:
                    task["state"] = "done"
                    task["progress"] = task["total"] or task["progress"]
                    task["message"] = task.get("message") or "完成"
                    task["result"] = result
            except Exception as e:
                with self._lock:
                    task["state"] = "failed"
                    task["message"] = f"{type(e).__name__}: {e}"
            finally:
                with self._lock:
                    task["finished"] = time.time()
                self._slots.release()

        threading.Thread(target=run, name=f"task-{name}", daemon=True).start()
        return task

    def _prune(self) -> None:
        """只保留最近的 KEEP 条，避免长跑进程内存无界增长。"""
        if len(self._items) <= self.KEEP:
            return
        finished = sorted((t for t in self._items.values() if t["state"] != "running"),
                          key=lambda t: t.get("finished") or 0)
        for t in finished[: max(0, len(self._items) - self.KEEP)]:
            self._items.pop(t["id"], None)

    def stats(self) -> Dict[str, Any]:
        with self._lock:
            states: Dict[str, int] = {}
            for t in self._items.values():
                states[t["state"]] = states.get(t["state"], 0) + 1
        return {"running": states.get("running", 0), "max_active": self.MAX_ACTIVE,
                "refused": self.refused, "kept": len(self._items), "by_state": states}

    def update(self, tid: str, **kw) -> None:
        with self._lock:
            t = self._items.get(tid)
            if not t:
                return
            t.update(kw)

    def log(self, tid: str, line: str) -> None:
        with self._lock:
            t = self._items.get(tid)
            if t:
                t["log"].append(f"{time.strftime('%H:%M:%S')} {line}")
                t["log"] = t["log"][-60:]

    def get(self, tid: str) -> Optional[Dict]:
        with self._lock:
            t = self._items.get(tid)
            return dict(t) if t else None

    def list(self, limit: int = 8) -> List[Dict]:
        with self._lock:
            items = sorted(self._items.values(), key=lambda t: -t["started"])
        return [{k: v for k, v in t.items() if k != "result"} for t in items[:limit]]

    def active(self) -> List[Dict]:
        with self._lock:
            return [{"id": t["id"], "name": t["name"], "progress": t["progress"],
                     "total": t["total"], "message": t["message"]}
                    for t in self._items.values() if t["state"] == "running"]


# ---------------------------------------------------------------- Console 应用

def _is_loopback(peer: Optional[str]) -> bool:
    """请求是否来自本机。取不到来源就按「不是本机」处理，宁可多要一次口令。"""
    if not peer:
        return False
    p = str(peer).strip("[]")
    return p in ("127.0.0.1", "::1", "localhost") or p.startswith("127.")


# ---------------------------------------------------------------- 凭据分层
#
# 三类凭据，职责必须分清。混在一起就会出现「以为撤销了其实没撤销」：
#
#   sharecode —— 平台网关的门票。网关自己校验，Relay 只做二次确认。
#                它**不是**只读票：网关放行之后 Relay 也放行整个控制台
#                （控制台 UI 就是靠它进的）。要把它降级成只读，
#                把设置里的 sharecode_scope 设成 read。
#   sub_key   —— 对外供应钥匙。只管「对外供应」这件事（取数 / MCP / 订阅 /
#                出口体检），**不能碰管理操作**。可轮换，轮换后旧链接立即失效。
#   token     —— 控制台口令。管理面（删节点 / 改设置 / 导入 / 触发验证 /
#                轮换供应钥匙）只有它能过。可轮换。
#
# 作用域：supply（对外供应面）/ admin（管理面）
SCOPE_SUPPLY = "supply"
SCOPE_ADMIN = "admin"

# 对外供应面：读数据、拿内容。供应钥匙与只读分享码都能用。
_SUPPLY_EXACT = {
    "/api/agent/fetch",
    "/api/capabilities",
    "/api/skill",
    "/api/mcp/config",
    "/api/openapi.json",
    "/api/health",
    "/api/v1/meta",
    "/api/v1/capabilities",
    "/api/v1/health",
    "/api/v1/openapi.json",
    "/api/webproxy/presets",
    "/api/nodes",
    "/api/state",
    "/api/v1/federation/bundle",
    "/api/v1/federation/peers",
}
_SUPPLY_PREFIX = (
    "/api/v1/call/",
    "/mcp",
    "/go",
    "/sub",
    "/api/sub/formats",
    "/api/sub/share",
    "/api/sub/preview",
    "/api/sub/url",
    "/api/sub/qr",
)
# 管理面：改状态、删东西、动设置。供应钥匙一律拒绝。
_ADMIN_EXACT = {
    "/api/nodes/check",
    "/api/nodes/delete",
    "/api/nodes/lock",
    "/api/nodes/snapshot",
    "/api/import",
    "/api/import/detect",
    "/api/fetch",
    "/api/settings",
    "/api/plugins",
    "/api/lan/share",
    "/api/engine",
    "/api/sources",
}


def path_scope(path: str, method: str = "GET") -> str:
    """这个接口属于「对外供应面」还是「管理面」。"""
    p = (path or "").rstrip("/") or "/"
    m = (method or "GET").upper()
    if p in _ADMIN_EXACT:
        return SCOPE_ADMIN
    if p in _SUPPLY_EXACT:
        return SCOPE_SUPPLY
    for pre in _SUPPLY_PREFIX:
        if p.startswith(pre):
            # 订阅的读接口是供应面；开启/关闭分享是管理面。
            # 只读访客也要能拿到「自己的订阅地址」，所以 GET 放行；
            # 钥匙明文与开关留在管理面（见 _share_payload 的 admin 判断）。
            if p.startswith("/api/sub/share"):
                return SCOPE_SUPPLY if m in ("GET", "HEAD") else SCOPE_ADMIN
            if p.startswith("/api/sub/preview") and m not in ("GET", "HEAD"):
                return SCOPE_SUPPLY
            return SCOPE_SUPPLY
    return SCOPE_ADMIN


def _platform_credential() -> str:
    """部署层（发布平台）的访问凭据值。

    云端部署时，平台网关已经用 ?sharecode=... 校验过外部请求；
    Relay 若再要一套 token，就是双重鉴权，用户从分享链接进来第一件事
    却是被要求输一个他根本不知道在哪的口令（这正是线上 401 的由来）。
    网关校验过的凭据，Relay 直接认，不再重复设卡。
    """
    raw = os.environ.get("RELAY_PUBLIC_ACCESS_QUERY", "").strip().lstrip("?&")
    if not raw:
        return ""
    for part in raw.split("&"):
        if "=" in part:
            _, _, val = part.partition("=")
            if val.strip():
                return val.strip()
    return ""


class ConsoleApp:
    """把内核 + 内置服务 + 插件 + 静态资源组装成一个可直接 serve 的应用。"""

    def __init__(self, pool: Optional[Pool] = None, settings: Optional[Dict] = None,
                 fetcher: Optional[Callable] = None, checker: Optional[Callable] = None,
                 sources: Optional[Callable[[], List[Dict]]] = None,
                 on_pool_change: Optional[Callable[[], None]] = None):
        self.kernel = Kernel()
        self.router: Router = self.kernel.root.set_service("router", Router())
        self.tasks: Tasks = self.kernel.root.set_service("tasks", Tasks())
        self.pool: Pool = self.kernel.root.set_service("pool", pool or Pool(lambda: []))
        self.kernel.root.set_service("app", self)
        self.settings: Dict = dict(settings or {})
        self.hooks = {"fetch": fetcher, "check": checker, "sources": sources}
        self.on_pool_change = on_pool_change
        self.started_at = time.time()
        # 上一次鉴权失败的原因："" / invalid（凭据不对）/ scope（权限不够）/
        # missing（没给凭据）。用来区分 401 与 403。
        self._auth_denial = ""
        self._plugins: List[Any] = []
        self._manifests: Dict[str, Dict] = {}

    # ---- 插件装载 ----
    def use(self, manifest) -> Any:
        handle = self.kernel.mount(manifest)
        self._manifests[handle.id] = dict(manifest)
        self._plugins.append(handle)
        return handle

    def load_builtin_plugins(self) -> None:
        from console.plugins import BUILTIN_PLUGINS
        for manifest in BUILTIN_PLUGINS:
            try:
                self.use(manifest)
            except Exception as e:  # 单个插件坏掉不影响整体
                pid = manifest.get("id") if isinstance(manifest, dict) else "?"
                print(f"[console] 插件 {pid} 装载失败: {e}")

    # ---- 插件管理（热插拔）----
    def plugin_infos(self) -> List[Dict]:
        out = []
        for h in self.kernel.plugins():
            info = h.info()
            info["enabled"] = h.state in ("loaded", "waiting")
            out.append(info)
        return out

    def toggle_plugin(self, pid: str) -> Dict:
        handle = self.kernel.get_plugin(pid)
        if handle is None:
            manifest = self._manifests.get(pid)
            if not manifest:  # 卸载后 kernel 里已无句柄，靠清单重新挂载
                return {"ok": False, "detail": f"没有插件 {pid}"}
            h = self.kernel.mount(manifest)
            self._manifests.setdefault(pid, dict(manifest))
            return {"ok": True, "enabled": h.state != "unmounted", "state": h.state}
        self.kernel.unmount(pid)
        return {"ok": True, "enabled": False, "state": "unmounted"}

    # ---- 请求分发 ----
    def _auth_scope(self, query: Dict[str, List[str]], headers: Dict[str, str],
                    peer: Optional[str], path: str = "", method: str = "GET"
                    ) -> Optional[str]:
        """校验凭据并返回作用域（None = 放行）。

        三条规则，缺一不可：

        1. **显式给出的凭据必须有效**。带了 ?token= 却给错了，就该被拒——
           以前「先到先得」的比对逻辑会让一把正确凭据把一把错误凭据盖过去，
           于是「带错误 token 也 200」，调用方以为鉴权是开着的。
           注意：通用的 Authorization 头不算「显式给出」——
           发布平台网关会往请求里注入它自己的 authorization，
           把它当用户凭据会让所有请求都被判成「给了错口令」。

        2. **作用域**。供应钥匙（sub_key）只管对外供应；管理操作要控制台口令。
           平台凭据（sharecode）默认等于控制台访问；把设置里的
           sharecode_scope 改成 read，它就降级成真正的只读分享码。

        3. **本机兜底**。127.0.0.1 只有这台机器上的人能连，不必再要口令。
        """
        import hmac

        token = str(self.settings.get("token") or "")
        sub_key = str((self.settings or {}).get("sub_key") or "")
        plat = _platform_credential()
        self._auth_denial = ""      # 每次判定都从零开始，别把上次的结论带过来

        # ---- 收集显式给出的凭据 ----
        q = {k: (v[0] if isinstance(v, (list, tuple)) else v) or ""
             for k, v in (query or {}).items()}
        token_cands = [q.get("token", ""), str(headers.get("x-relay-token") or "").strip()]
        sub_cands = [q.get("sub_key", ""), str(headers.get("x-relay-sub-key") or "").strip()]
        plat_cands = [q.get("sharecode", ""),
                      str(headers.get("x-wb-share-code") or "").strip()]

        def _match(cands, want: str) -> bool:
            if not want:
                return False
            for c in cands:
                if c and hmac.compare_digest(str(c), want):
                    return True
            return False

        token_ok = _match(token_cands, token)
        sub_ok = _match(sub_cands, sub_key)
        # ?token= 这一个参数历史上既被当口令、也被当供应钥匙用过（MCP 配置就是
        # 这么发的），两种都认，但认哪一种决定作用域：口令=管理，供应钥匙=供应。
        token_is_sub = (not token_ok) and bool(sub_key) and _match(token_cands, sub_key)
        plat_ok = bool(plat) and _match(plat_cands, plat)
        # Authorization: Bearer 也算口令（软凭据：给了但不对，不单独拒）
        bearer = str(headers.get("authorization") or "").removeprefix("Bearer ").strip()
        if bearer and token and hmac.compare_digest(bearer, token):
            token_ok = True
        elif bearer and sub_key and hmac.compare_digest(bearer, sub_key):
            sub_ok = True

        # ---- 规则 1：显式给出但无效的凭据 = 直接拒绝 ----
        # 「带错误 token 也 200」就是这么来的：以前逐个独立比对，
        # 一把正确凭据把一把错误凭据盖过去了。调用方以为鉴权是开着的。
        # 注意：通用的 Authorization 头不算「显式给出」——
        # 发布平台网关会往请求里注入它自己的 authorization。
        for cands, want, label in ((token_cands, token, "token"),
                                   (sub_cands, sub_key, "sub_key")):
            if not want:
                continue
            for c in cands:
                if not c:
                    continue
                if label == "token" and sub_key and hmac.compare_digest(str(c), sub_key):
                    continue          # ?token=<供应钥匙>：认，但只给供应作用域
                if not hmac.compare_digest(str(c), want):
                    # 给了凭据但不对 → 403（Forbidden：有身份，没通过）
                    # 而不是 401（Unauthorized：根本没给身份）。
                    # 这个区分对调用方有用：401 = 该补凭据，403 = 该换凭据。
                    self._auth_denial = "invalid"
                    return None

        need = path_scope(path, method)
        if token_ok:
            self._auth_denial = ""
            return SCOPE_ADMIN
        if sub_ok or token_is_sub:
            # 供应钥匙只能用在对外供应面
            if need != SCOPE_SUPPLY:
                self._auth_denial = "scope"
                return None
            self._auth_denial = ""
            return SCOPE_SUPPLY
        if plat_ok:
            # 平台凭据默认等于控制台访问；read 模式下降级成只读分享码
            # 默认只读：sharecode 会被放进对外分享的链接里，谁拿到链接谁就有它。
            # 把「部署门票」当控制台口令用，等于把写权限发给每个拿到链接的人。
            scope = str((self.settings or {}).get("sharecode_scope") or "read").lower()
            if scope == "read":
                if need != SCOPE_SUPPLY:
                    self._auth_denial = "scope"
                    return None
                self._auth_denial = ""
                return SCOPE_SUPPLY
            self._auth_denial = ""
            return SCOPE_ADMIN
        if not token and not sub_key and not plat:
            self._auth_denial = ""
            return SCOPE_ADMIN      # 没配口令 = 不设卡（单机构建）
        if _is_loopback(peer):
            self._auth_denial = ""
            return SCOPE_ADMIN
        self._auth_denial = "missing"
        return None

    def _auth_ok(self, query: Dict[str, List[str]], headers: Dict[str, str],
                 peer: Optional[str] = None, path: str = "",
                 method: str = "GET") -> bool:
        """配了 token 就校验；没配 token 只允许本机访问（见 server.serve 的绑定约束）。"""
        return self._auth_scope(query, headers, peer, path, method) is not None

    def handle(self, method: str, path: str, query: Dict[str, List[str]],
               body: bytes = b"", headers: Optional[Dict[str, str]] = None,
               peer: Optional[str] = None) -> Response:
        headers = headers or {}
        # 尾斜杠归一：/ui 必须 301 到 /ui/。
        # 否则页面里的相对资源（favicon.svg、icons.svg）会按 / 目录解析成
        # /favicon.svg → 404，表现为「Web 端 logo 破图、标签页没图标」。
        if path in ("/ui", "/console"):
            return Response(b"", 301, "text/plain; charset=utf-8",
                            [("Location", path + "/")])
        # 浏览器默认会自己来要 /favicon.ico，缺了它标签页就是空白占位
        if path == "/favicon.ico":
            try:
                with open(os.path.join(WEB_DIR, "favicon.svg"), "rb") as f:
                    return Response(f.read(), 200, "image/svg+xml")
            except OSError:
                return Response(b"", 404, "text/plain; charset=utf-8")
        # 统一挂载前缀：无论经桌面 local_proxy 还是独立 console 启动，
        # 前端一律使用 /ui/...，此处剥离前缀后路由到同一份静态资源与能力接口。
        while path.startswith("/ui/"):
            path = path[3:] or "/"
        if path.startswith("/api/") and not self._auth_ok(query, headers, peer, path, method):
            # 给了凭据但不对 / 权限不够 → 403；根本没给 → 401。
            # 调用方据此知道该「换凭据」还是「补凭据」。
            if self._auth_denial == "scope":
                # 供应钥匙只读：面板与 MCP 配置里发出去的就是它，写操作必须换成
                # 控制台口令。这里必须说清是哪把钥匙、该换什么，否则调用方只看到
                # 「403 权限不足」，会以为链接本身坏了。
                return json_res({"error": "forbidden", "scope": "read-only",
                                 "detail": "这把钥匙只能取数与查看，不能写",
                                 "hint": "写操作用 ?token= 或 Authorization: Bearer <控制台口令>；"
                                         "?sub_key= 与 ?sharecode= 都不具备写权限"}, 403)
            if self._auth_denial == "invalid":
                return json_res({"error": "forbidden",
                                 "detail": "凭据无效",
                                 "hint": "换一把有效凭据：?token= / Authorization: Bearer <控制台口令>，"
                                         "或 ?sub_key=（只读）"}, 403)
            return json_res({"error": "unauthorized",
                             "hint": "带上 ?token= 或 Authorization: Bearer <token>"}, 401)
        # MCP 是给外部 Agent 用的接口面，同样要过凭据：
        # 之前只有 /api/ 受保护，/mcp 裸奔（里面的工具调用倒是会失败，
        # 但那表现为「调用报错」而不是「没权限」，容易让人以为是工具坏了）。
        if (path == "/mcp" or path.startswith("/mcp/")) \
                and not self._auth_ok(query, headers, peer, path, method):
            if self._auth_denial in ("invalid", "scope"):
                return json_res({"error": "forbidden",
                                 "hint": "带上 ?sharecode= / ?sub_key= 或 Authorization 头"}, 403)
            return json_res({"error": "unauthorized",
                             "hint": "带上 ?sharecode= / ?sub_key= 或 Authorization 头"}, 401)
        hit = self.router.match(method, path)
        if hit is None and path.startswith("/api/"):
            return json_res({"error": "not_found", "path": path}, 404)
        if hit is not None:
            handler, params = hit
            ctx = {
                "app": self, "method": method, "path": path, "params": params, "peer": peer,
                # 值可能是列表（HTTP 解析出来的），也可能是裸字符串（直接调用）；
                # 裸字符串必须整体保留，按 v[0] 取会只剩第一个字符。
                "query": {k: (v[0] if isinstance(v, (list, tuple)) else v) or ""
                          for k, v in (query or {}).items()},
                "body": body, "headers": headers,
            }
            try:
                return handler(ctx)
            except Exception as e:
                import traceback
                traceback.print_exc()
                return json_res({"error": "internal", "detail": f"{type(e).__name__}: {e}"}, 500)
        return self.serve_static(path)

    # ---- 静态资源 ----
    def serve_static(self, path: str) -> Response:
        rel = path.lstrip("/")
        if not rel or rel.endswith("/"):
            rel = "index.html"
        if rel in ("index.html", "app.js", "style.css"):
            pass
        full = os.path.normpath(os.path.join(WEB_DIR, rel))
        # 用 commonpath 而不是 startswith：'/a/web' 与 '/a/webX' 前缀相同但不同目录
        try:
            inside = os.path.commonpath([os.path.abspath(full),
                                        os.path.abspath(WEB_DIR)]) == os.path.abspath(WEB_DIR)
        except ValueError:
            inside = False
        if not inside or not os.path.isfile(full):
            return _not_found_page(path)
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        with open(full, "rb") as f:
            data = f.read()
        return Response(data, 200, ctype,
                        [("Cache-Control", "no-cache")])

    # ---- 生命周期 ----
    def dispose(self) -> None:
        self.kernel.dispose()

    def uptime(self) -> int:
        return int(time.time() - self.started_at)


def build_default_app(demo: bool = False, proxy_server=None,
                      hooks: Optional[Dict[str, Any]] = None) -> ConsoleApp:
    """按当前运行环境组装一个 ConsoleApp（桌面端/独立调试都用它）。

    proxy_server: 桌面端已启动的 LocalProxyServer，用于读取订阅地址与最近请求。
    hooks: {"fetch"(sources,on_progress), "sources"(), "check"(proxies,on_done)}
           独立调试模式不传，抓取/验证接口会返回 409 并说明原因。
    """
    from core import store

    if demo:
        nodes = _demo_nodes()
        pool = Pool(lambda: nodes,
                    setter=lambda xs: nodes.__setitem__(slice(None), xs),
                    saver=lambda xs: None)
        app = ConsoleApp(pool=pool, settings={"port": 8888, "token": "", "smart": True})
        app.demo = True                 # 演示数据必须自报家门，前端要挂"演示数据"标识
    else:
        try:
            from core import migrations
            migrations.ensure()
        except Exception:
            pass
        proxies = store.load_proxies()
        _st = store.load_settings()
        # 两套键名历史上并存：store 用 auth_token/local_port，控制台用 token/port。
        # 统一在这里对齐，否则"设了口令但接口不校验"或"没口令却按有口令校验"。
        _st.setdefault("token", _st.get("auth_token") or "")
        _st.setdefault("port", _st.get("local_port") or 8888)
        app = ConsoleApp(
            pool=Pool(lambda: proxies,
                      setter=lambda xs: proxies.__setitem__(slice(None), xs),
                      saver=_save_proxies_with_snapshot),
            settings=_st,
            sources=store.load_sources,
        )
    app.demo = bool(demo)
    app.hooks = dict(hooks or {})
    app.proxy_server = proxy_server
    if proxy_server is not None and not demo:
        # 重启即恢复：上次锁定的节点、最快节点策略、隐私模式全部沿用
        from core import state as runtime_state
        app.restored = runtime_state.apply(proxy_server.rotator, app.pool.all())
        proxy_server.set_privacy_mode(runtime_state.get_privacy())
    app.load_builtin_plugins()
    return app


def _demo_nodes() -> List[Dict]:
    """演示数据：用于截图与集成测试，靠固定种子保证稳定。"""
    import random
    rnd = random.Random(20261221)
    protos = ["ss", "vmess", "vless", "trojan", "http", "socks5"]
    countries = ["CN", "JP", "SG", "US", "KR", "DE", "GB", "FR"]
    nodes = []
    for i in range(48):
        proto = protos[i % len(protos)]
        alive = rnd.random() > 0.22
        lat = rnd.randint(60, 1400) if alive else 0
        cfg: Dict[str, Any] = {}
        if proto == "ss":
            cfg = {"method": "aes-256-gcm", "password": f"pw{i}"}
        elif proto in ("vmess", "vless"):
            cfg = {"id": f"00000000-0000-0000-0000-{i:012d}",
                   "tls": True, "net": "ws" if i % 3 else "tcp",
                   "sni": "cdn.example.com", "path": "/ray", "host": "cdn.example.com"}
            if proto == "vless" and i % 5 == 0:
                cfg.update({"reality": True, "public_key": "PUBKEY", "short_id": "ab12"})
        elif proto == "trojan":
            cfg = {"password": f"tp{i}", "sni": "t.example.com"}
        nodes.append({
            "ip": f"10.{i % 7}.{i % 13}.{i % 200 + 1}", "port": 8000 + i,
            "protocol": proto, "country": countries[i % len(countries)],
            "source": "demo", "anonymity": "elite", "config": cfg,
            "alive": alive, "https_ok": alive and rnd.random() > 0.25,
            "latency_ms": lat,
            "speed_kbps": round(rnd.uniform(5, 900), 1) if alive else 0.0,
            "last_check": "2026-12-21 22:%02d:%02d" % (i % 60, (i * 7) % 60) if alive else "",
        })
    return nodes
