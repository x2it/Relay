/* Relay Console · 前端（无构建、无依赖） */
'use strict';

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));

/* 界面状态记忆：与桌面 core/session.py 同一契约，改了就记住，不用再点保存。
   视图走地址栏 hash（可分享、可收藏）；筛选与排序存 localStorage。 */
const UI_KEY = 'relay-ui';
const UI_SORTS = ['score', 'latency', 'speed', 'proto', 'country'];

function loadUI() {
  try {
    const raw = JSON.parse(localStorage.getItem(UI_KEY) || 'null') || {};
    const f = (raw.filters && typeof raw.filters === 'object') ? raw.filters : {};
    const str = v => (typeof v === 'string' ? v : '');
    state.filters.q = str(f.q);
    state.filters.alive = str(f.alive);
    state.filters.proto = str(f.proto);
    state.filters.https = str(f.https);
    state.filters.cert = str(f.cert);
    state.filters.sort = UI_SORTS.includes(f.sort) ? f.sort : 'score';
  } catch (e) { /* 坏数据当作没存过，启动照旧 */ }
}

function saveUI() {
  try { localStorage.setItem(UI_KEY, JSON.stringify({ filters: state.filters })); } catch (e) {}
}

const state = {
  view: 'overview',
  nodes: { items: [], total: 0, offset: 0, limit: 100, locked: null },
  filters: { q: '', proto: '', alive: '', https: '', cert: '', sort: 'score' },
  selected: new Set(),
  formats: [],
  target: 'clash',
  preview: null,
  plugins: [],
  counts: {},
  pollTimer: null,
};

const VIEW_META = {
  overview: ['总览', '节点池健康度与快速开始'],
  nodes: ['节点', '筛选、锁定、批量验证与导出'],
  web: ['Web', '打不开的页面，经节点打开'],
  distribute: ['分发', '一键生成第三方客户端订阅'],
  import: ['导入', '自动识别任何客户端配置'],
  agent: ['Agent', 'MCP 接口与可验证节点包'],
  extensions: ['扩展', '按能力清单自动生成的面板'],
  plugins: ['插件', '热插拔：关掉即卸载'],
};

/* ---------------- 图标 ---------------- */
/* 全站唯一图标体系：assets/icons/*.svg → console/web/icons.svg（由 tools/gen_tokens.py 生成）。
   页面里用 <svg class="ico"><use href="#i-xxx"></use></svg>；
   JS 里用 icon('check') 生成同样的标记。禁止再出现字母缩写或 Unicode 符号当图标。 */
function icon(name, cls = '') {
  return `<svg class="ico ${cls}" aria-hidden="true"><use href="#i-${name}"></use></svg>`;
}

/* 客户端格式 → 图标名。同一份图标语义表，桌面/移动/APP 共用（docs/04 §3.2）。 */
const FMT_ICON = {
  clash: 'layers', surge: 'activity', surfboard: 'globe', quantumultx: 'compass',
  shadowrocket: 'send', v2ray: 'share', hiddify: 'shield', links: 'link',
};
/* 兼容旧图标名：新表里没有的映射到语义最接近的图标，绝不留空 */
const FMT_ICON_FALLBACK = 'file';

/* ---------------- 对话框 ---------------- */
/* 替代原生 prompt / confirm / alert。
   原生弹窗的问题：移动端是系统样式、与主题割裂；按钮文案固定成「确定/取消」，
   没法写清后果（docs/03 §9 要求确认按钮写清后果）；也无法统一图标与排版。 */
function dlg(opts) {
  const o = Object.assign({
    title: '', desc: '', icon: 'info', body: '',
    confirmText: '确定', cancelText: '取消', danger: false,
    showCancel: true, input: null, inputPlaceholder: '', onMount: null,
  }, opts);
  return new Promise(resolve => {
    const prev = document.activeElement;
    const backdrop = document.createElement('div');
    backdrop.className = 'dlg-backdrop';
    backdrop.setAttribute('role', 'presentation');

    const dlg = document.createElement('div');
    dlg.className = 'dlg';
    dlg.setAttribute('role', 'dialog');
    dlg.setAttribute('aria-modal', 'true');
    dlg.setAttribute('aria-label', o.title || '对话框');

    const head = document.createElement('div');
    head.className = 'dlg-head';
    head.innerHTML = `${icon(o.icon)}<div><div class="dlg-title">${esc(o.title)}</div>`
      + (o.desc ? `<p class="dlg-desc">${esc(o.desc)}</p>` : '') + '</div>';
    dlg.appendChild(head);

    let inputEl = null;
    if (o.body || o.input !== null) {
      const body = document.createElement('div');
      body.className = 'dlg-body';
      if (o.body) body.innerHTML = o.body;
      if (o.input !== null) {
        inputEl = document.createElement('input');
        inputEl.className = 'input';
        inputEl.type = 'text';
        inputEl.value = o.input || '';
        inputEl.placeholder = o.inputPlaceholder || '';
        inputEl.setAttribute('aria-label', o.title || '输入');
        body.appendChild(inputEl);
      }
      dlg.appendChild(body);
    }

    const foot = document.createElement('div');
    foot.className = 'dlg-foot';
    if (o.showCancel) {
      const cancel = document.createElement('button');
      cancel.className = 'btn ghost';
      cancel.type = 'button';
      cancel.textContent = o.cancelText;
      foot.appendChild(cancel);
    }
    const ok = document.createElement('button');
    ok.className = 'btn ' + (o.danger ? 'danger' : 'primary');
    ok.type = 'button';
    ok.textContent = o.confirmText;
    foot.appendChild(ok);
    dlg.appendChild(foot);

    backdrop.appendChild(dlg);
    document.body.appendChild(backdrop);

    let done = false;
    function close(val) {
      if (done) return;
      done = true;
      document.removeEventListener('keydown', onKey, true);
      backdrop.remove();
      if (prev && prev.focus) { try { prev.focus(); } catch (e) {} }
      resolve(val);
    }
    function onKey(e) {
      if (e.key === 'Escape') { e.stopPropagation(); close(o.showCancel ? null : false); }
      else if (e.key === 'Enter' && e.target.tagName !== 'TEXTAREA') {
        e.preventDefault(); e.stopPropagation();
        close(o.input !== null ? (inputEl.value.trim() || null) : true);
      }
    }
    document.addEventListener('keydown', onKey, true);
    backdrop.addEventListener('click', e => { if (e.target === backdrop) close(o.showCancel ? null : false); });
    foot.querySelector('.btn.ghost').onclick = () => close(null);
    ok.onclick = () => close(o.input !== null ? (inputEl.value.trim() || null) : true);

    if (o.onMount) o.onMount(dlg);
    if (inputEl) { inputEl.focus(); inputEl.select(); }
    else ok.focus();
  });
}

/* 危险操作的二次确认：按钮文案写清后果，不写「确定」（docs/03 §9） */
function confirmDanger(title, desc, confirmText) {
  return dlg({
    title, desc, icon: 'warning', danger: true,
    confirmText: confirmText || '删除', cancelText: '取消',
  }).then(v => v === true);
}

/* ---------------- 基础工具 ---------------- */
function esc(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}
function uiToken() {
  let t = '';
  try { t = sessionStorage.getItem('relay-token') || ''; } catch (e) {}
  return t;
}
/* 部署层（发布平台）的访问凭据，如 ?sharecode=XXX。
   平台网关已经用它校验过外部请求，Relay 侧也认这个凭据，
   所以从分享链接进来的人不必再手输一套口令（这是线上 401 的根因）。 */
function platformCredential() {
  let c = '';
  try { c = sessionStorage.getItem('relay-access') || ''; } catch (e) {}
  if (!c) {
    try {
      const u = new URL(location.href);
      c = u.searchParams.get('sharecode') || '';
      if (c) sessionStorage.setItem('relay-access', c);
    } catch (e) {}
  }
  return c;
}
/* 局域网访问链接里直接带了 ?token=xxx：接过来存进本标签页，再把地址栏还原干净，
   这样手机点链接就是登录态，不用弹窗猜口令。 */
function adoptTokenFromUrl() {
  const u = new URL(location.href);
  const t = u.searchParams.get('token');
  if (!t) return;
  try { sessionStorage.setItem('relay-token', t.trim()); } catch (e) {}
  u.searchParams.delete('token');
  const q = u.searchParams.toString();
  history.replaceState(null, '', u.pathname + (q ? '?' + q : '') + u.hash);
}
function withToken(path) {
  const parts = [];
  const t = uiToken();
  if (t) parts.push('token=' + encodeURIComponent(t));
  const c = platformCredential();
  if (c) parts.push('sharecode=' + encodeURIComponent(c));
  if (!parts.length) return path;
  return path + (path.includes('?') ? '&' : '?') + parts.join('&');
}
/* ---------------- 访问凭据门禁 ---------------- */
/* 手机从别的设备打开控制台时，接口会返回 401。以前的做法是弹 window.prompt，
   那是系统样式、按钮只能写「确定/取消」，而且用户根本不知道口令在哪。
   现在改成整页门禁：说清来由、给出口令位置、失败有原地提示。 */
let gatePromise = null;
function requestCredential() {
  if (gatePromise) return gatePromise;
  const gate = $('#gate');
  const form = $('#gateForm');
  const input = $('#gateInput');
  const err = $('#gateErr');
  if (!gate) return Promise.resolve(null);
  gate.hidden = false;
  err.textContent = '';
  input.value = '';
  setTimeout(() => input.focus(), 60);
  gatePromise = new Promise(resolve => {
    function finish(val) {
      gate.hidden = true;
      gatePromise = null;
      form.onsubmit = null;
      resolve(val);
    }
    form.onsubmit = async (e) => {
      e.preventDefault();
      const v = (input.value || '').trim();
      if (!v) { err.textContent = '请输入访问口令'; return; }
      const prev = uiToken();
      try { sessionStorage.setItem('relay-token', v); } catch (err2) {}
      // 立刻验一次：口令错了要在这里说，不能等到下一次请求才报错
      try {
        const res = await fetch(withToken('/ui/api/v1/health'), { headers: {} });
        if (res.status === 401) {
          try { sessionStorage.setItem('relay-token', prev); } catch (err3) {}
          err.textContent = '口令不对，请检查后重试';
          input.select();
          return;
        }
        finish(v);
      } catch (e) {
        try { sessionStorage.setItem('relay-token', prev); } catch (err4) {}
        err.textContent = '连不上控制台服务，请检查网络';
      }
    };
  });
  return gatePromise;
}

// 错误信封有两种：/ui/api/* 走 {error:"code", detail:"白话"}，
// /ui/api/v1/* 走 {error:{code,message,detail}}。后者以前只读 data.detail，
// 于是 409 的用户提示变成干巴巴的「HTTP 409」，机器码当成白话丢给用户。
function errorText(data, status) {
  if (data && data.error && typeof data.error === 'object') {
    const e = data.error;
    return [e.message, e.detail].filter(Boolean).join(' · ') || e.code || `HTTP ${status}`;
  }
  if (data && typeof data.detail === 'string' && data.detail.trim()) return data.detail;
  if (data && typeof data.message === 'string' && data.message.trim()) return data.message;
  if (data && typeof data.error === 'string') return data.detail || data.error;
  if (typeof data === 'string' && data.trim()) return data.trim().slice(0, 200);
  return `HTTP ${status}`;
}

async function api(path, opts = {}, retried = false) {
  const init = { method: opts.method || 'GET', headers: {} };
  if (opts.body !== undefined) {
    init.body = typeof opts.body === 'string' ? opts.body : JSON.stringify(opts.body);
    init.headers['Content-Type'] = opts.raw ? 'text/plain' : 'application/json';
  }
  const res = await fetch(withToken(path), init);
  let data = null;
  const ct = res.headers.get('content-type') || '';
  if (ct.includes('json')) data = await res.json();
  else data = await res.text();
  if (res.status === 401 && !retried) {
    // 云端部署时平台网关已经校验过 sharecode，Relay 不该再要第二套口令：
    // 带上门禁给的凭据重试一次，仍是 401 才提示用户。
    const t = await requestCredential();
    if (t) return api(path, opts, true);
  }
  if (!res.ok) {
    const err = new Error(errorText(data, res.status));
    err.status = res.status;
    err.data = data;
    throw err;
  }
  return data;
}
let toastSeq = 0;
function toast(msg, kind = '') {
  const el = document.createElement('div');
  el.className = 'toast ' + kind;
  el.innerHTML = `<span class="ic">${icon(kind === 'ok' ? 'check' : kind === 'bad' ? 'warning' : 'info')}</span><span>${esc(msg)}</span>`;
  $('#toasts').appendChild(el);
  const id = ++toastSeq;
  setTimeout(() => { if (el.parentNode) el.remove(); }, 3200);
  return id;
}
function debounce(fn, ms = 260) {
  let t;
  return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); };
}
async function copy(text) {
  try {
    await navigator.clipboard.writeText(text);
  } catch (e) {
    const ta = document.createElement('textarea');
    ta.value = text; ta.style.position = 'fixed'; ta.style.opacity = '0';
    document.body.appendChild(ta); ta.select();
    try { document.execCommand('copy'); } catch (_) {}
    ta.remove();
  }
  toast('已复制到剪贴板', 'ok');
}
const fmtMs = v => (v ? `${Math.round(v)} ms` : '—');
const fmtSpeed = v => (v ? `${(v / 128).toFixed(v > 1280 ? 0 : 1)} MB/s` : '—');
const latClass = v => (!v ? '' : v < 500 ? 'good' : v < 1500 ? 'warn' : 'bad');

/* ---------------- 路由 ---------------- */
function setView(name, push = true) {
  if (!VIEW_META[name]) name = 'overview';
  state.view = name;
  $$('.view').forEach(v => { v.hidden = v.id !== 'view-' + name; });
  $$('.nav-item').forEach(a => a.classList.toggle('active', a.dataset.view === name));
  const [title, sub] = VIEW_META[name];
  $('#pageTitle').textContent = title;
  $('#pageSub').textContent = sub;
  if (push && location.hash.slice(1) !== name) history.replaceState(null, '', '#' + name);
  if (name === 'nodes') loadNodes(true);
  if (name === 'distribute' && !state.formats.length) initDistribute();
  if (name === 'plugins') loadPlugins();
  if (name === 'import') { loadFeeds(); loadSources(); }
  if (name === 'distribute') loadShare();
  if (name === 'web') loadWeb();
  if (name === 'agent') loadAgent();
  if (name === 'extensions') loadExtensions();
  $('.scroll').scrollTop = 0;
  // 手机上导航是横向滚动的：切到某个视图后把当前项带回可视区中间，
  // 否则从「插件」切到「总览」时高亮项还停在屏幕外，看着像没切换。
  const nav = $('.nav');
  const active = $('.nav-item.active');
  if (nav && active && nav.scrollWidth > nav.clientWidth + 1) {
    const target = active.offsetLeft - (nav.clientWidth - active.offsetWidth) / 2;
    nav.scrollTo({ left: Math.max(0, target), behavior: 'smooth' });
  }
}

/* ---------------- 出口自检 ---------------- */
/* 判定口径在服务端 core/egress.py：200 + 有 <title 才算通过。
   前端只负责展示证据（状态码/字节/耗时/标题），不自己判「能用」。 */
async function runEgress() {
  const btn = $('#egressRun');
  const list = $('#egressList');
  btn.disabled = true;
  btn.textContent = '自检中…';
  list.innerHTML = '<div class="skel"></div>';
  try {
    const r = await api('/ui/api/v1/egress', { method: 'POST', body: {} });
    list.innerHTML = r.items.map(i => `
      <div class="egress-row ${i.ok ? 'ok' : 'bad'}">
        <span class="egress-mark">${icon(i.ok ? 'check' : 'dot-bad', 'sm')}</span>
        <span class="egress-site">${esc(i.site)}</span>
        <span class="egress-meta">${i.ok
          ? `${i.status} · ${fmtBytes(i.bytes)} · ${i.seconds}s · ${esc(i.title || '')}`
          : esc(i.error || `HTTP ${i.status || '—'}`)}</span>
      </div>`).join('') + `
      <div class="egress-verdict ${r.ok ? 'ok' : 'bad'}">
        ${esc(r.conclusion)}<span class="hint">通过 ${esc(r.passed)} · 耗时 ${r.elapsed}s</span>
      </div>`;
    toast(r.conclusion, r.ok ? 'ok' : 'bad');
  } catch (e) {
    list.innerHTML = `<div class="empty">${esc(e.message)}</div>`;
    toast(e.message, 'bad');
  } finally {
    btn.disabled = false;
    btn.textContent = '重新自检';
  }
}

function fmtBytes(n) {
  if (!n) return '0 B';
  if (n < 1024) return n + ' B';
  return (n / 1024).toFixed(1) + ' KB';
}

/* ---------------- 总览 ---------------- */
async function loadState() {
  const s = await api('/ui/api/state');
  state.counts = s.counts || {};
  const c = state.counts;
  $('#sTotal').textContent = c.total ?? '—';
  $('#sTotalFoot').textContent = c.total ? `${(c.by_proto && Object.keys(c.by_proto).length) || 0} 种协议` : '还没有节点';
  // 「可连通」与「能开 HTTPS」必须分开叫：两张卡以前都叫「可用」，
  // 同屏出现 36 与 29 两个数，用户没法知道差在哪。
  $('#sAlive').innerHTML = `${c.alive ?? '—'}<small>/ ${c.total ?? 0}</small>`;
  $('#sAliveFoot').textContent = c.alive_rate != null
    ? `连通率 ${c.alive_rate}%${c.http_only ? ` · 仅 HTTP ${c.http_only}` : ''}` : '';
  $('#sLat').innerHTML = c.avg_latency ? `${c.avg_latency}<small>ms</small>` : '—';
  $('#sLatFoot').textContent = c.alive ? '可连通节点平均延迟' : '先验证一批节点';
  $('#sHttps').innerHTML = `${c.https ?? '—'}<small>个</small>`;
  // 「可用」是内部口径：能对 www.google.com:443 建 CONNECT 隧道。
  // 用户两次追问过它是不是「能打开任意指定网页」，所以脚下的解释常驻，不再只在有数时才出现。
  $('#sHttpsFoot').textContent = c.https
    ? '隧道通且证书可信（以 Google 为例）' + (c.unsafe ? ` · 证书异常 ${c.unsafe}` : '')
    : c.total && c.untested < c.total ? '没有节点能开 HTTPS 站点' : '隧道通且证书可信才算可用';
  const snapBtn = $('#btnSnapshot');
  if (snapBtn) {
    snapBtn.hidden = !(c.snapshot_count > 0);
    snapBtn.textContent = c.snapshot_count ? `复用快照 (${c.snapshot_count})` : '复用快照';
  }

  const bars = $('#protoBars');
  const entries = Object.entries(c.by_proto || {});
  const max = Math.max(1, ...entries.map(e => e[1]));
  bars.innerHTML = entries.length ? entries.map(([k, v]) => `
    <div class="bar-row">
      <span class="bar-label">${esc(k)}</span>
      <span class="bar-track"><span class="bar-fill" style="width:${Math.max(4, (v / max) * 100)}%"></span></span>
      <span class="bar-num">${v}</span>
    </div>`).join('') : '<div class="empty">还没有数据，点右上角「快速开始」开始</div>';

  const top = s.top || [];
  $('#topList').innerHTML = top.length ? top.map((p, i) => `
    <div class="top-row" data-id="${p.id}">
      <span class="rank ${i === 0 ? 'top1' : ''}">${i + 1}</span>
      <div class="row-grow">
        <div class="top-name">${esc(p.ip)}:${p.port}</div>
        <div class="top-sub">${esc(p.protocol.toUpperCase())} · ${esc(p.country || '—')} · 评分 ${p.score}</div>
      </div>
      <span class="pill ${latClass(p.latency_ms)}"><i class="d"></i>${fmtMs(p.latency_ms)}</span>
    </div>`).join('') : '<div class="empty">没有可用节点</div>';

  const recent = (s.recent || []).slice().reverse();
  $('#recentList').innerHTML = recent.length ? recent.map(r => `
    <div class="recent-row">
      <div class="row-grow">
        <div class="top-name">${esc(r.host || '-')}</div>
        <div class="top-sub">${esc(r.method || 'GET')} · ${esc(r.via || 'proxy')}</div>
      </div>
      <span class="pill ${r.ok ? 'good' : 'bad'}">${r.ok ? 'OK' : 'FAIL'}</span>
    </div>`).join('') : '<div class="empty">还没有经过本地代理的请求</div>';

  renderTasks(s.tasks || [], s.starting);
  $('#statusDot').className = 'dot ' + (c.total ? 'ok' : '');
  $('#uptime').textContent = s.uptime != null ? 'uptime ' + formatUptime(s.uptime) : '';
  if (s.plugins) state.plugins = s.plugins;
}

function formatUptime(s) {
  if (s < 60) return s + 's';
  if (s < 3600) return Math.floor(s / 60) + 'm';
  return Math.floor(s / 3600) + 'h' + Math.floor((s % 3600) / 60) + 'm';
}

function renderTasks(active, _x) {
  const box = $('#taskList');
  api('/ui/api/tasks').then(d => {
    const items = (d.items || []).slice(0, 6);
    $('#taskHint').textContent = d.active.length ? `${d.active.length} 个进行中` : '最近执行';
    box.innerHTML = items.length ? items.map(t => `
      <div class="task-row">
        <span class="dot ${t.state === 'done' ? 'ok' : t.state === 'failed' ? 'bad' : ''}"></span>
        <div class="row-grow">
          <div class="top-name">${esc(t.name)}</div>
          <div class="top-sub">${esc(t.message || '')}</div>
        </div>
        <span class="badge ${t.state === 'done' ? 'ok' : t.state === 'failed' ? 'bad' : 'warn'}">
          ${t.state === 'running' ? `${t.progress}/${t.total || '?'}` : t.state === 'done' ? '完成' : '失败'}
        </span>
      </div>`).join('') : '<div class="empty">暂无任务</div>';
  }).catch(() => {});
  const chip = $('#taskChip');
  if (active.length) {
    chip.hidden = false;
    $('#taskText').textContent = `${active[0].name} ${active[0].progress}/${active[0].total || '?'}`;
    if (!state.pollTimer) state.pollTimer = setInterval(pollTasks, 1800);
  } else {
    chip.hidden = true;
    if (state.pollTimer) { clearInterval(state.pollTimer); state.pollTimer = null; }
  }
}

async function pollTasks() {
  try {
    const d = await api('/ui/api/tasks');
    if (!d.active.length) {
      renderTasks([], true);
      loadState();
      if (state.view === 'nodes') loadNodes(true);
      return;
    }
    $('#taskText').textContent = `${d.active[0].name} ${d.active[0].progress}/${d.active[0].total || '?'}`;
    $('#taskChip').hidden = false;
  } catch (e) { /* ignore */ }
}

/* ---------------- 节点 ---------------- */
function nodeQuery(extra = {}) {
  const p = new URLSearchParams();
  const f = state.filters;
  Object.entries({ ...f, limit: state.nodes.limit, offset: state.nodes.offset, ...extra })
    .forEach(([k, v]) => { if (v !== '' && v != null) p.set(k, v); });
  return '/ui/api/nodes?' + p.toString();
}

async function loadNodes(reset = false) {
  if (reset) state.nodes.offset = 0;
  const d = await api(nodeQuery());
  state.nodes.total = d.total;
  state.nodes.locked = d.locked;
  state.nodes.items = reset ? d.items : state.nodes.items.concat(d.items);
  renderNodes();
  syncFilteredButton();
}

/* 「重测当前列表」只在真的收窄了范围时可点：没有筛选时它和「全部重测」是同一件事，
   让用户点下去再被拒绝，是把无解的状态摆出来。 */
function syncFilteredButton() {
  const b = $('#btnFiltered');
  if (!b) return;
  const f = state.filters;
  const has = ['q', 'alive', 'proto', 'https', 'cert', 'country'].some(k => String(f[k] || '').trim());
  b.disabled = !has;
  b.title = has
    ? `只重测当前筛选命中的 ${state.nodes.total} 个节点，无视新鲜度`
    : '先在上方筛选出要重测的那一批';
}

function renderNodes() {
  const body = $('#nodeBody');
  const items = state.nodes.items;
  if (!items.length) {
    body.innerHTML = `<tr><td colspan="9"><div class="empty">没有匹配的节点${state.filters.q ? '，换个关键词试试' : '，先去抓取或导入一批'}</div></td></tr>`;
  } else {
    body.innerHTML = items.map(p => {
      const sel = state.selected.has(p.id);
      return `<tr data-id="${p.id}" class="${sel ? 'selected' : ''}">
        <td class="cb"><input type="checkbox" ${sel ? 'checked' : ''} aria-label="选择节点"></td>
        <td data-label="节点">
          <div class="node-addr">${esc(p.ip)}:${p.port}</div>
          <div class="node-sub">${p.last_check ? esc(p.last_check) : '未测速'}${p.source ? ' · ' + esc(p.source) : ''}</div>
        </td>
        <td data-label="协议"><span class="badge">${esc((p.protocol || '').toUpperCase())}</span></td>
        <td data-label="出口"><div class="cell-body">
          <span class="exit-line">
            ${p.exit_country_name ? esc(p.exit_country_name) : esc(p.country || '—')}
            ${p.geo_mismatch ? '<span class="badge warn" title="订阅标注与实测出口不一致">存疑</span>' : ''}
            ${p.exit_dup && p.exit_dup_count > 1 ? `<span class="badge" title="同一出口 IP 上挂了 ${p.exit_dup_count} 个节点">同出口×${p.exit_dup_count}</span>` : ''}
          </span>
          ${p.exit_ip ? `<div class="node-sub mono">${esc(p.exit_ip)}</div>` : ''}
        </div></td>
        <td class="num" data-label="延迟"><span class="pill ${latClass(p.latency_ms)}"><i class="d"></i>${fmtMs(p.latency_ms)}</span></td>
        <td class="num" data-label="速度">${fmtSpeed(p.speed_kbps)}</td>
        <td data-label="评分">
          <div class="score-bar">
            <span class="score-track"><span class="score-fill" style="width:${Math.max(2, p.score)}%"></span></span>
            <span class="score-num">${p.score}</span>
          </div>
        </td>
        <td data-label="状态">
          ${state.nodes.locked === p.id
            ? '<span class="badge ok">已锁定</span>'
            : p.verify_state === 'untested' ? '<span class="badge">未检测</span>'
            : p.cert === 'bad' ? '<span class="badge bad">证书异常</span>'
            : p.verify_state === 'failed' ? '<span class="badge bad">不可用</span>'
            : p.https_ok ? '<span class="badge ok">HTTPS</span>'
            : p.alive ? '<span class="badge warn">仅 HTTP</span>'
            : '<span class="badge bad">不可用</span>'}
        </td>
        <td class="num" data-label="操作">
          <button class="btn ghost sm" data-act="lock" data-id="${p.id}">${state.nodes.locked === p.id ? '解锁' : '锁定'}</button>
        </td>
      </tr>`;
    }).join('');
  }
  $('#tableInfo').textContent = `共 ${state.nodes.total} 个节点，已加载 ${items.length}`;
  $('#moreBtn').hidden = items.length >= state.nodes.total;
  updateBulk();
}

function updateBulk() {
  const n = state.selected.size;
  $('#bulkbar').hidden = n === 0;
  $('#bulkText').textContent = `已选 ${n} 个节点`;
  const all = state.nodes.items.length && state.nodes.items.every(p => state.selected.has(p.id));
  $('#checkAll').checked = !!all;
}

/* ---------------- 分发 ---------------- */
async function initDistribute() {
  try {
    const d = await api('/ui/api/sub/formats');
    state.formats = d.items || [];
    renderFormats();
    if (!state.target && state.formats.length) state.target = state.formats[0].id;
    selectFormat(state.target);
  } catch (e) {
    $('#formatGrid').innerHTML = '<div class="empty">订阅功能未启用</div>';
    $('#previewCode').textContent = '插件已停用，/api/sub/* 已卸载。到「插件」页重新开启即可。';
  }
}

function renderFormats() {
  $('#formatGrid').innerHTML = state.formats.map(f => `
    <button class="format-card ${f.id === state.target ? 'active' : ''}" data-target="${f.id}">
      <span class="format-ico">${icon(FMT_ICON[f.id] || FMT_ICON_FALLBACK, 'sm')}</span>
      <span>
        <span class="format-name">${esc(f.name)}</span>
        <span class="format-sub">${esc(f.capability.join(' · '))}</span>
      </span>
    </button>`).join('');
}

function subParams() {
  const p = { target: state.target };
  const top = parseInt($('#pTop').value || '0', 10);
  const lat = parseInt($('#pLat').value || '0', 10);
  if (top > 0) p.top = top;
  if (lat > 0) p.max_latency = lat;
  if ($('#pHttps').checked) p.https = 1;
  p.smart = $('#pSmart').checked ? 1 : 0;
  return p;
}

async function selectFormat(id) {
  state.target = id;
  $$('.format-card').forEach(c => c.classList.toggle('active', c.dataset.target === id));
  await refreshPreview();
}

const refreshPreview = debounce(async () => {
  const params = subParams();
  try {
    const d = await api('/ui/api/sub/preview', { method: 'POST', body: params });
    state.preview = d;
    $('#previewTitle').textContent = (state.formats.find(f => f.id === params.target) || {}).name || params.target;
    $('#previewMeta').textContent = `${d.content.split('\n').length} 行 · ${(new Blob([d.content]).size / 1024).toFixed(1)} KB`;
    $('#previewCode').textContent = d.content.length > 6000 ? d.content.slice(0, 6000) + '\n… 已截断预览，下载或复制可得完整内容' : d.content;
    $('#subUrl').value = d.url;
    $('#qrUrl').textContent = d.url;
    $('#previewNotes').innerHTML = (d.notes || []).map(n => `<div class="note-line">${esc(n)}</div>`).join('');
    loadQr();
  } catch (e) {
    $('#previewMeta').textContent = '生成失败';
    $('#previewCode').textContent = e.message;
  }
}, 220);

function loadQr() {
  const params = subParams();
  const qs = new URLSearchParams(params).toString();
  const box = $('#qrBox');
  box.innerHTML = '<span class="empty">生成中…</span>';
  // 先确认「手机到底能不能连上」再决定画不画码：地址是 127.0.0.1 时，
  // 画一个再漂亮的二维码手机也只会打不开，那不是能力，是假象。
  fetch(withToken('/ui/api/sub/url?' + qs)).then(r => r.json()).then(ep => {
    if (!ep.scan_ok) {
      box.innerHTML = '<span class="empty">手机暂时连不上<br>先点右侧「开启手机访问」</span>';
      return;
    }
    return fetch(withToken('/ui/api/sub/qr?' + qs)).then(r => {
      if (!r.ok) throw new Error('二维码不可用');
      return r.text();
    }).then(svg => { box.innerHTML = svg; });
  }).catch(err => {
    box.innerHTML = `<span class="empty">${esc(err.message)}</span>`;
  });
  loadQrState(params);
}

/* 二维码里写的是哪个地址、手机到底能不能连上，必须如实说 */
async function loadQrState(params) {
  const badge = $('#qrScanBadge');
  const hint = $('#qrScanHint');
  const btn = $('#btnLanShare');
  try {
    const ep = await api('/ui/api/sub/url?' + new URLSearchParams(params).toString());
    $('#qrUrl').textContent = ep.url;
    // 后端按「这个地址在对方环境里是否可达」判：public=公网域名（任意网络）、
    // lan=局域网地址（同一 Wi-Fi）、loopback=只有本机能用。
    const scope = ep.scope || 'lan';
    if (ep.scan_ok) {
      badge.textContent = scope === 'public' ? '公网可用' : '手机可扫';
      badge.className = 'badge ok';
      hint.textContent = scope === 'public'
        ? `公网地址 ${ep.host}，手机在任何网络下都能导入`
        : `地址用的是 ${ep.host}:${ep.port}，同一 Wi-Fi 下可直接导入`;
      btn.hidden = true;
    } else {
      badge.textContent = scope === 'public' ? '地址不可用' : '手机扫了连不上';
      badge.className = 'badge warn';
      hint.textContent = scope === 'public'
        ? (ep.reason || '当前订阅地址不可用')
        : `${ep.reason || '当前地址手机不可达'} · 点右侧按钮改成本机局域网地址`;
      btn.hidden = scope === 'public';
    }
  } catch (e) {
    badge.textContent = '状态未知';
    badge.className = 'badge warn';
    hint.textContent = e.message;
  }
}

async function toggleLanShare() {
  const btn = $('#btnLanShare');
  btn.disabled = true;
  btn.textContent = '开启中…';
  try {
    const d = await api('/ui/api/lan/share', { method: 'POST', body: { enable: true } });
    if (d.scan_ok) {
      toast(`已开启：手机访问 ${d.lan_ip}:${d.port}`, 'ok');
      if (d.ui_url) {
        await copy(d.ui_url);
        toast('手机端控制台链接已复制', 'ok');
      }
    }
    else toast(d.detail || '没取到局域网 IP，请检查网卡', 'bad');
    await refreshPreview();
  } catch (e) {
    toast(e.message, 'bad');
  } finally {
    btn.disabled = false;
    btn.textContent = '开启手机访问';
  }
}


/* ---------------- 来源管理：订阅源 + 公开源 ---------------- */
/* 交互约定：清单常驻，改动在清单正下方的内联表单里完成，不用浏览器弹窗。
   弹窗（prompt）看着省事，实际有两个硬伤：一是地址是脱敏的，编辑时拿不到原值，
   只能逼人重打；二是出错后要重新走一遍弹窗，填过的东西全丢。 */
const srcState = { feed: null, source: null };   // 正在编辑的条目；null 表示新增

function srcRow(o) {
  return `<div class="src-row${o.on ? '' : ' off'}${o.cls || ''}">
    <span class="dot${o.bad ? ' bad' : (o.on ? ' on' : '')}"></span>
    <span class="nm" title="${esc(o.name)}">${esc(o.name)}</span>
    <span class="meta" title="${esc(o.meta)}">${esc(o.meta)}</span>
    <span class="acts">${o.actions}</span>
  </div>`;
}

async function loadFeeds() {
  const box = $('#feedList');
  try {
    const d = await api('/ui/api/feeds');
    const items = d.feeds || [];
    if (!items.length) { box.innerHTML = '<div class="src-empty">还没有订阅，点右上角「添加」</div>'; return; }
    box.innerHTML = items.map(f => srcRow({
      on: f.enabled !== false,
      bad: !!f.error,
      name: f.name || '未命名订阅',
      cls: ' feed',                            /* 订阅行的说明允许换行，不拿省略号砍日期 */
      meta: [f.url || '', f.count ? `${f.count} 个节点` : '未刷新',
             f.usage || '',                       /* 服务端没给用量就是空串，不占位 */
             f.reset ? `流量${f.reset}` : '',      /* 到期与重置是两件事，分开写 */
             f.error || f.updated_at || ''].filter(Boolean).join(' · '),
      actions: `<button class="btn ghost sm" data-feed-toggle="${esc(f.id)}">${f.enabled === false ? '启用' : '停用'}</button>
                <button class="btn ghost sm" data-feed-edit="${esc(f.id)}">编辑</button>
                <button class="btn ghost sm" data-feed-del="${esc(f.id)}">删除</button>`,
    })).join('');
  } catch (e) {
    box.innerHTML = `<div class="src-empty">${esc(e.message)}</div>`;
  }
}

async function loadSources() {
  const box = $('#sourceList');
  try {
    const d = await api('/ui/api/sources');
    const items = d.items || [];
    box.innerHTML = items.length ? items.map(s => srcRow({
      on: s.enabled !== false,
      /* 结构异常与失败分开：一个是源通了但内容不该要，一个是拿不到 */
      bad: s.state === 'quarantined' || s.last_status === 'ERR' || s.last_status === 'SUSPECT',
      name: s.name || s.url,
      meta: [s.state_label || '', s.protocol, s.parser,
             s.last_count ? `${s.last_count} 条` : '未抓取',
             s.skipped || '', s.last_error || '']
        .filter(Boolean).join(' · '),
      actions: `<button class="btn ghost sm" data-src-toggle="${s.index}">${s.enabled ? '停用' : '启用'}</button>
                ${s.state === 'quarantined' || s.last_status === 'SUSPECT'
                  ? `<button class="btn ghost sm" data-src-reset="${s.index}">重试</button>` : ''}
                <button class="btn ghost sm" data-src-edit="${s.index}">编辑</button>
                <button class="btn ghost sm" data-src-del="${s.index}">删除</button>`,
    })).join('') : '<div class="src-empty">没有公开源，点右上角「添加」</div>';
  } catch (e) {
    box.innerHTML = `<div class="src-empty">${esc(e.message)}</div>`;
  }
}

/* 打开内联表单。item 为 null 是新增；编辑时地址是脱敏的，所以留空即「不改地址」。 */
function openSrcForm(kind, item) {
  const isFeed = kind === 'feed';
  const form = $(isFeed ? '#feedForm' : '#sourceForm');
  // 两个表单互斥：打开一个就收起另一个，免得同时挂两条半成品
  $(isFeed ? '#sourceForm' : '#feedForm').hidden = true;
  srcState[isFeed ? 'source' : 'feed'] = null;
  srcState[kind] = item || {};
  form.hidden = false;
  const url = form.querySelector('input[name=url]');
  const name = form.querySelector('input[name=name]');
  name.value = item ? (item.name || '') : '';
  url.value = '';
  url.placeholder = item ? '留空表示不改地址' : (isFeed
    ? 'https://…（Clash / V2Ray / sing-box 订阅链接）'
    : 'https://…（纯文本、JSON 或订阅地址）');
  const err = form.querySelector('.form-err');
  err.textContent = '';
  (item ? name : url).focus();
}

function closeSrcForm(kind) {
  const form = $(kind === 'feed' ? '#feedForm' : '#sourceForm');
  form.hidden = true;
  srcState[kind] = null;
}

async function submitSrcForm(kind) {
  const isFeed = kind === 'feed';
  const form = $(isFeed ? '#feedForm' : '#sourceForm');
  const err = form.querySelector('.form-err');
  const name = form.querySelector('input[name=name]').value.trim();
  const url = form.querySelector('input[name=url]').value.trim();
  const editing = srcState[kind];
  err.textContent = '';
  if (!editing && !url) { err.textContent = '先填地址'; return; }
  if (url && !/^https?:\/\//i.test(url)) { err.textContent = '地址要以 http:// 或 https:// 开头'; return; }
  try {
    if (isFeed) {
      if (editing) {
        const body = { id: editing.id };
        if (name) body.name = name;
        if (url) body.url = url;
        if (!body.name && !body.url) { err.textContent = '名称和地址都没改'; return; }
        await api('/ui/api/feeds', { method: 'PATCH', body });
        toast('已保存', 'ok');
      } else {
        await api('/ui/api/feeds', { method: 'POST', body: { url, name, refresh: true } });
        toast('已添加，正在刷新节点', 'ok');
      }
      closeSrcForm('feed');
      await loadFeeds();
    } else {
      const body = { name, url };
      if (editing) {
        body.index = editing.index;
        if (!url) delete body.url;          // 不改地址就别传，服务端沿用原值
      } else {
        body.parser = 'auto';
        body.protocol = 'http';
      }
      await api('/ui/api/sources', { method: editing ? 'PATCH' : 'POST', body });
      toast('已保存', 'ok');
      closeSrcForm('source');
      await loadSources();
    }
  } catch (e) {
    err.textContent = e.message;
  }
}

function bindSourceActions() {
  document.addEventListener('click', (e) => {
    const t = e.target.closest('button');
    if (!t || !t.dataset) return;
    const run = (fn) => { fn().catch(err => toast(err.message, 'bad')); };
    if (t.dataset.feedToggle) return run(async () => {
      await api('/ui/api/feeds/toggle', { method: 'POST', body: { id: t.dataset.feedToggle } });
      await loadFeeds();
    });
    if (t.dataset.feedEdit) return run(async () => {
      const d = await api('/ui/api/feeds');
      const f = (d.feeds || []).find(x => x.id === t.dataset.feedEdit);
      if (f) openSrcForm('feed', f);
    });
    if (t.dataset.feedDel) return run(async () => {
      if (!await confirmDanger('移除这条订阅', '由它导入的节点会一并从节点池里清掉，且无法恢复。', '移除订阅')) return;
      await api('/ui/api/feeds?id=' + encodeURIComponent(t.dataset.feedDel), { method: 'DELETE' });
      await loadFeeds();
    });
    if (t.dataset.srcToggle) return run(async () => {
      await api('/ui/api/sources/toggle', { method: 'POST', body: { index: Number(t.dataset.srcToggle) } });
      await loadSources();
    });
    if (t.dataset.srcReset) return run(async () => {
      await api('/ui/api/sources/reset', { method: 'POST', body: { index: Number(t.dataset.srcReset) } });
      toast('已恢复参与抓取', 'ok');
      await loadSources();
    });
    if (t.dataset.srcEdit) return run(async () => {
      const d = await api('/ui/api/sources');
      const s = (d.items || []).find(x => String(x.index) === t.dataset.srcEdit);
      if (s) openSrcForm('source', s);
    });
    if (t.dataset.srcDel) return run(async () => {
      if (!await confirmDanger('删除这条公开源', '删除后不再从该来源抓取节点，已有节点不受影响。', '删除来源')) return;
      await api('/ui/api/sources?index=' + t.dataset.srcDel, { method: 'DELETE' });
      await loadSources();
    });
    if (t.dataset.copy) {
      copy(t.dataset.copy);
      return;
    }
    if (t.dataset.cancelForm) {
      e.preventDefault();
      closeSrcForm(t.dataset.cancelForm);
    }
  });
  $('#shareToggle').onchange = async (e) => {
    try {
      await api('/ui/api/sub/share', { method: 'POST', body: { enabled: e.target.checked } });
      toast(e.target.checked ? '已开启对外供应' : '已关闭对外供应', 'ok');
      await loadShare();
    } catch (err) { toast(err.message, 'bad'); }
  };
  $('#btnShareRotate').onclick = async () => {
    if (!await confirmDanger('轮换供应钥匙', '已经发出去的旧链接会立刻失效，拿到旧链接的人将无法再订阅。', '换一把钥匙')) return;
    try {
      await api('/ui/api/sub/share', { method: 'POST', body: { rotate: true } });
      toast('已换钥匙', 'ok');
      await loadShare();
    } catch (err) { toast(err.message, 'bad'); }
  };
  $('#btnFeedAdd').onclick = () => openSrcForm('feed', null);
  $('#btnSourceAdd').onclick = () => openSrcForm('source', null);
  ['feed', 'source'].forEach(kind => {
    const form = $(kind === 'feed' ? '#feedForm' : '#sourceForm');
    form.addEventListener('submit', (e) => { e.preventDefault(); submitSrcForm(kind); });
  });
}



/* ---------------- 对外供应：把节点池当订阅给出去 ---------------- */
/* 与控制台口令分开的一把钥匙：链接外泄只换钥匙，不用改口令。
   没开或没钥匙时不摆一条「看起来能用」的地址，那是假能力。 */
async function loadShare() {
  const box = $('#shareBody');
  try {
    const d = await api('/ui/api/sub/share');
    $('#shareToggle').checked = !!d.enabled;
    $('#shareState').textContent = d.enabled ? '已开启' : '已关闭';
    if (!d.enabled) {
      box.innerHTML = '<div class="src-empty">关闭时任何人取不到订阅。打开后这里会出现可粘贴给别人的地址。</div>';
      return;
    }
    const st = d.stats || {};
    const rows = (d.urls || []).map(u => `
      <div class="src-row">
        <span class="nm">${esc(u.name)}</span>
        <span class="meta mono" title="${esc(u.url)}">${esc(u.url)}</span>
        <span class="acts"><button class="btn ghost sm" data-copy="${esc(u.url)}">复制</button></span>
      </div>`).join('');
    // 谁在取：把订阅转发给别人后，光看总次数不知道有谁在用。
    // 按客户端聚合的标签（Clash Verge / Shadowrocket / curl / Python 脚本…）
    // 让人一眼看出是谁在消耗这把钥匙。
    const clients = Object.entries(st.by_client || {})
      .sort((a, b) => (b[1]?.hits || 0) - (a[1]?.hits || 0));
    const clientRows = clients.length ? `
      <div class="share-clients">
        <div class="share-clients-title">谁在取（${clients.length}）</div>
        ${clients.map(([name, row]) => `
          <div class="kv"><span>${esc(name)}</span>
            <b>${row?.hits || 0} 次${row?.last_at ? ` · ${esc(row.last_at)}` : ''}</b></div>`).join('')}
      </div>` : '';
    box.innerHTML = rows + `
      <p class="share-foot">${d.reachable
        ? `地址用的是本机局域网 IP（${esc(d.host)}:${d.port}），同一网络里的设备可直接订阅`
        : '当前只监听本机，外部设备连不上，先在「设置」里开启局域网监听'}</p>
      <p class="share-foot">被取用 <b>${st.hits || 0}</b> 次${st.last_at ? `，最近 ${esc(st.last_at)}` : ''}${st.last_client ? `（${esc(st.last_client)}）` : ''}</p>
      ${clientRows}`;
  } catch (e) {
    box.innerHTML = `<div class="src-empty">${esc(e.message)}</div>`;
  }
}

/* ---------------- 导入 ---------------- */
async function detectImport() {
  const text = $('#importText').value;
  if (!text.trim()) {
    $('#detectBadge').textContent = '等待输入';
    $('#detectBadge').className = 'badge';
    $('#btnImport').disabled = true;
    $('#importResult').innerHTML = '<div class="empty">粘贴内容后自动识别，导入前会先告诉你新增多少、重复多少</div>';
    $('#importHint').textContent = '—';
    return;
  }
  try {
    const f = await api('/ui/api/import/detect', { method: 'POST', body: text, raw: true });
    $('#detectBadge').textContent = '识别为 ' + labelFormat(f.format);
    $('#detectBadge').className = 'badge ' + (f.format === 'unknown' || f.format === 'empty' ? 'warn' : 'ok');
  } catch (e) { /* ignore */ }
  await previewImport();
}

const previewImport = debounce(async () => {
  const text = $('#importText').value;
  if (!text.trim()) return;
  try {
    const d = await api('/ui/api/import', { method: 'POST', body: { text, apply: false } });
    const box = $('#importResult');
    $('#btnImport').disabled = d.count === 0;
    $('#importHint').textContent = `${d.count} 个可导入 · 新增 ${d.added} · 重复 ${d.dup}`;
    box.innerHTML = `
      <div class="result-head">
        <span class="badge ok">${esc(labelFormat(d.format))}</span>
        <span class="hint">${esc(d.notes && d.notes[0] || '')}</span>
      </div>
      <div class="result-stats">
        <div class="result-stat"><b>${d.count}</b><span>解析出的节点</span></div>
        <div class="result-stat"><b>${d.added}</b><span>将新增</span></div>
        <div class="result-stat"><b>${d.dup}</b><span>已存在</span></div>
      </div>
      ${d.skipped && d.skipped.length ? `<div class="note-line">已跳过：${esc(d.skipped.slice(0, 4).join('、'))}</div>` : ''}
      <div class="preview-list">${d.preview.map(p => `
        <div class="preview-item"><span>${esc(p.protocol.toUpperCase())}</span><span>${esc(p.ip)}:${p.port}</span><span class="dim">${esc(p.country || '')}</span></div>
      `).join('')}</div>`;
  } catch (e) {
    $('#importResult').innerHTML = `<div class="note-line">${esc(e.message)}</div>`;
  }
}, 320);

function labelFormat(f) {
  return ({
    clash: 'Clash / mihomo YAML', singbox: 'sing-box / Hiddify JSON', surge: 'Surge 配置',
    quanx: 'Quantumult X 配置', links: '分享链接列表', base64: 'base64 订阅',
    relayjson: 'Relay JSON', csv: 'CSV', plain: 'ip:port 列表',
    unknown: '未识别', empty: '空内容',
  }[f] || f);
}

/* ---------------- 插件 ---------------- */
async function loadPlugins() {
  try {
    const d = await api('/ui/api/plugins');
    state.plugins = d.items;
    $('#pluginList').innerHTML = d.items.map(p => `
      <div class="plugin-card ${p.enabled ? '' : 'off'}">
        <div class="plugin-top">
          <span class="plugin-name">${esc(p.name)}</span>
          <span class="badge ${p.state === 'loaded' ? 'ok' : p.state === 'waiting' ? 'warn' : 'bad'}">${esc(p.state)}</span>
          <label class="switch-row">
            <input type="checkbox" data-pid="${esc(p.id)}" ${p.enabled ? 'checked' : ''}>
            <i class="switch"></i>
          </label>
        </div>
        <div class="plugin-desc">${esc(p.description || '')}</div>
        <div class="plugin-tags">
          ${(p.inject || []).map(i => `<span class="tag">依赖 ${esc(i)}</span>`).join('')}
          ${(p.provides || []).map(i => `<span class="tag">提供 ${esc(i)}</span>`).join('')}
        </div>
      </div>`).join('');
  } catch (e) {
    $('#pluginList').innerHTML = `<div class="note-line">${esc(e.message)}</div>`;
  }
}

async function togglePlugin(pid, on) {
  try {
    const d = await api(`/ui/api/plugins/${pid}/toggle`, { method: 'POST', body: {} });
    console.debug('plugin toggle', pid, d.state);
    toast(`${on ? '已启用' : '已卸载'} ${pid}`, 'ok');
    await loadPlugins();
    if (state.view === 'distribute') initDistribute();
    loadState();
  } catch (e) {
    toast('切换失败：' + e.message, 'bad');
    await loadPlugins();
  }
}

/* ---------------- 抽屉 ---------------- */
async function openDrawer(id) {
  let p = state.nodes.items.find(x => x.id === id);
  if (!p) return;
  $('#drawerTitle').textContent = `${p.protocol.toUpperCase()} ${p.ip}:${p.port}`;
  $('#drawerBody').innerHTML = `
    <div class="kv"><span class="k">地址</span><span class="v">${esc(p.ip)}:${p.port}</span></div>
    <div class="kv"><span class="k">协议</span><span class="v">${esc(p.protocol)}</span></div>
    <div class="kv"><span class="k">订阅标注</span><span class="v">${esc(p.country || '—')}</span></div>
    <div class="kv"><span class="k">实测出口</span><span class="v">${p.exit_country_name ? esc(p.exit_country_name) : '未核验'}${p.geo_mismatch ? ' <span class="badge warn">地域存疑</span>' : ''}</span></div>
    <div class="kv"><span class="k">出口 IP</span><span class="v mono">${esc(p.exit_ip || '未核验')}</span></div>
    ${p.exit_org ? `<div class="kv"><span class="k">出口运营商</span><span class="v">${esc(p.exit_org)}</span></div>` : ''}
    ${p.exit_asn ? `<div class="kv"><span class="k">出口 ASN</span><span class="v mono">${esc(p.exit_asn)}</span></div>` : ''}
    ${p.exit_dup && p.exit_dup_count > 1 ? `<div class="kv"><span class="k">同出口节点</span><span class="v">${p.exit_dup_count} 个（同一出口 IP）</span></div>` : ''}
    <div class="kv"><span class="k">延迟</span><span class="v">${fmtMs(p.latency_ms)}</span></div>
    <div class="kv"><span class="k">速度</span><span class="v">${fmtSpeed(p.speed_kbps)}</span></div>
    <div class="kv"><span class="k">评分</span><span class="v">${p.score}</span></div>
    <div class="kv"><span class="k">HTTPS</span><span class="v">${p.https_ok ? '可用' : '不可用'}</span></div>
    <div class="kv"><span class="k">来源</span><span class="v">${esc(p.source || '—')}</span></div>
    <div class="kv"><span class="k">验证状态</span><span class="v">${p.verify_state === 'verified' ? '已验证可用' : p.verify_state === 'failed' ? '验证失败' : '未验证'}</span></div>
    <div class="kv"><span class="k">最近验证</span><span class="v">${esc(p.last_check || '未验证')}</span></div>
    <div style="display:flex;gap:8px;margin-top:6px">
      <button class="btn ghost sm" id="drawerLock">${state.nodes.locked === p.id ? '解锁' : '锁定'}</button>
      <button class="btn ghost sm" id="drawerCheck">验证</button>
      <button class="btn danger sm" id="drawerDel">删除</button>
    </div>`;
  $('#drawer').hidden = false;
  $('#drawerLock').onclick = async () => {
    await api('/ui/api/nodes/lock', { method: 'POST', body: { id: state.nodes.locked === p.id ? null : p.id } });
    toast(state.nodes.locked === p.id ? '已解锁' : '已锁定该节点', 'ok');
    $('#drawer').hidden = true;
    loadNodes(true);
  };
  $('#drawerCheck').onclick = async () => {
    await api('/ui/api/nodes/check', { method: 'POST', body: { scope: 'ids', ids: [p.id] } });
    toast('已提交验证', 'ok');
    renderTasks([{ name: '验证节点', progress: 0, total: 1 }], true);
  };
  $('#drawerDel').onclick = async () => {
    if (!await confirmDanger('删除这个节点', '该节点会从节点池中移除，且无法恢复。', '删除节点')) return;
    await api('/ui/api/nodes/delete', { method: 'POST', body: { ids: [p.id] } });
    $('#drawer').hidden = true;
    toast('已删除', 'ok');
    loadNodes(true);
    loadState();
  };
}

/* ---------------- 事件绑定 ---------------- */
function bind() {
  $$('.nav-item').forEach(a => a.addEventListener('click', e => {
    e.preventDefault();
    setView(a.dataset.view);
  }));
  window.addEventListener('hashchange', () => setView(location.hash.slice(1) || 'overview', false));

  // 主题
  const saved = localStorage.getItem('relay-theme');
  if (saved) document.documentElement.dataset.theme = saved;
  $('#themeBtn').onclick = () => {
    const cur = document.documentElement.dataset.theme;
    const next = cur === 'dark' ? 'light' : 'dark';
    document.documentElement.dataset.theme = next;
    localStorage.setItem('relay-theme', next);
  };
  $('#refreshBtn').onclick = () => { loadState(); if (state.view === 'nodes') loadNodes(true); toast('已刷新'); };
  const bs = $('#btnSnapshot');
  if (bs) bs.onclick = async () => {
    try {
      const r = await api('/ui/api/nodes/snapshot', { method: 'POST', body: {} });
      toast(`已复用 ${r.added} 个可用节点`, 'ok');
      loadState();
      if (state.view === 'nodes') loadNodes(true);
    } catch (e) { toast('暂无可用快照或已过期', 'bad'); }
  };
  const eg = $('#egressRun');
  if (eg) eg.onclick = () => runEgress().catch(() => {});

  // 快速开始
  $('#btnFlow').onclick = async () => {
    try {
      await api('/ui/api/fetch', { method: 'POST', body: {} });
      toast('已开始抓取节点', 'ok');
      pollTasks();
      // 抓完先抽样试测：几十秒定性，没戏就不让用户等几十分钟的全量验证
      setTimeout(async () => {
        try {
          const qs = await api('/ui/api/v1/quickscan', { method: 'POST', body: {} });
          toast(qs.label + '：' + qs.advice, qs.verdict === 'ok' ? 'ok' : 'bad');
          if (qs.verdict === 'ok' || qs.verdict === 'http_only') {
            await api('/ui/api/nodes/check', { method: 'POST', body: { scope: 'pending' } });
            toast('抽样试测通过，开始验证待测节点', 'ok');
            pollTasks();
          }
        } catch (e) { toast('抽样试测未执行：' + e.message, 'bad'); }
        loadState();
      }, 1200);
    } catch (e) {
      toast('启动失败：' + e.message, 'bad');
    }
  };
  const bq = $('#btnQuick');
  if (bq) bq.onclick = async () => {
    bq.disabled = true;
    toast('抽样试测中：按「快筛样本」抽一批开隧道，最多 60 秒', 'ok');
    try {
      const qs = await api('/ui/api/v1/quickscan', { method: 'POST', body: {} });
      toast(qs.label + '：' + qs.advice, qs.verdict === 'ok' ? 'ok' : 'bad');
    } catch (e) { toast('抽样试测失败：' + e.message, 'bad'); }
    finally { bq.disabled = false; loadState(); }
  };
  $('#btnCheck').onclick = async () => {
    try {
      await api('/ui/api/nodes/check', { method: 'POST', body: { scope: 'pending' } });
      toast('已提交验证', 'ok');
      pollTasks();
    } catch (e) { toast(e.message, 'bad'); }
  };
  // 重测当前列表：只测当前筛选命中的这一批。
  // 以前没有这个入口，筛选后想复测只能点「全部重测」，等于把范围放大回全池。
  const bf = $('#btnFiltered');
  if (bf) bf.onclick = async () => {
    const f = state.filters;
    const has = ['q', 'alive', 'proto', 'https', 'cert', 'country'].some(k => String(f[k] || '').trim());
    if (!has) { toast('当前没有筛选条件，用「全部重测」更直白', 'bad'); return; }
    bf.disabled = true;
    try {
      const r = await api('/ui/api/nodes/check', {
        method: 'POST',
        body: { scope: 'filtered', filters: { q: f.q, alive: f.alive, proto: f.proto, https: f.https, cert: f.cert, country: f.country } },
      });
      toast(`已提交重测当前列表 ${r.targets || 0} 个`, 'ok');
      pollTasks();
    } catch (e) { toast(e.message, 'bad'); }
    finally { bf.disabled = false; }
  };
  // 全部重测：不看新鲜度。桌面端同一个动作叫「全部重测」，一端一个词就对不上账。
  $('#btnRecheck').onclick = async () => {
    const b = $('#btnRecheck');
    b.disabled = true;
    try {
      await api('/ui/api/nodes/check', { method: 'POST', body: { scope: 'all' } });
      toast('已提交全部重测', 'ok');
      pollTasks();
    } catch (e) { toast(e.message, 'bad'); }
    finally { b.disabled = false; }
  };
  // 重验失败：只测「验过但不行」的节点。
  // 没有这个入口时，首验失败的节点会永久沉底——节点池其实波动很大
  // （服务器临时下线、订阅换了端口），它们往往早就好了。
  const brf = $('#btnRetryFailed');
  if (brf) brf.onclick = async () => {
    brf.disabled = true;
    try {
      const r = await api('/ui/api/nodes/check', { method: 'POST', body: { scope: 'failed' } });
      toast(`已提交重验 ${r.targets || 0} 个失败节点`, 'ok');
      pollTasks();
    } catch (e) { toast(e.message, 'bad'); }
    finally { brf.disabled = false; }
  };

  // 节点筛选
  const reload = () => { state.selected.clear(); saveUI(); loadNodes(true); };
  $('#searchInput').addEventListener('input', debounce(e => { state.filters.q = e.target.value.trim(); reload(); }, 260));
  $('#filters').addEventListener('click', e => {
    const chip = e.target.closest('.chip');
    if (!chip) return;
    // 两组筛选各自独立：状态一组、协议一组，互不干扰
    const group = chip.closest('.filter-group');
    if (group) $$('.chip', group).forEach(c => c.classList.remove('active'));
    else $$('#filters .chip').forEach(c => c.classList.remove('active'));
    chip.classList.add('active');
    const k = chip.dataset.k, v = chip.dataset.v;
    // 状态是一组互斥条件：选了「证书异常」就不该再叠加「可用」
    if (k === 'cert') { state.filters.cert = v; state.filters.alive = ''; }
    else if (k === 'alive') { state.filters.alive = v; state.filters.cert = ''; }
    reload();
  });
  $('#sortSelect').onchange = e => { state.filters.sort = e.target.value; reload(); };

  // 回填上次的筛选：只存不显等于没记住
  $('#searchInput').value = state.filters.q;
  $('#sortSelect').value = state.filters.sort;
  $$('#filters .chip').forEach(c => {
    c.classList.toggle('active',
      (c.dataset.k === 'alive' && state.filters.alive === c.dataset.v)
      || (c.dataset.k === 'cert' && state.filters.cert === c.dataset.v));
  });
  const ps = $('#protoSelect');
  if (ps) {
    ps.value = state.filters.proto || '';
    ps.onchange = e => { state.filters.proto = e.target.value; reload(); };
  }
  $('#moreBtn').onclick = () => { state.nodes.offset += state.nodes.limit; loadNodes(false); };

  $('#checkAll').onchange = e => {
    if (e.target.checked) state.nodes.items.forEach(p => state.selected.add(p.id));
    else state.selected.clear();
    renderNodes();
  };
  $('#nodeBody').addEventListener('change', e => {
    if (e.target.type !== 'checkbox') return;
    const tr = e.target.closest('tr');
    const id = tr.dataset.id;
    if (e.target.checked) state.selected.add(id); else state.selected.delete(id);
    tr.classList.toggle('selected', e.target.checked);
    updateBulk();
  });
  $('#nodeBody').addEventListener('click', async e => {
    const btn = e.target.closest('button[data-act="lock"]');
    if (btn) {
      const id = btn.dataset.id;
      const lock = state.nodes.locked !== id;
      await api('/ui/api/nodes/lock', { method: 'POST', body: { id: lock ? id : null } });
      toast(lock ? '已锁定' : '已解锁', 'ok');
      loadNodes(true);
      return;
    }
    if (e.target.closest('td.cb')) return;
    const tr = e.target.closest('tr[data-id]');
    if (tr) openDrawer(tr.dataset.id);
  });
  $('#bulkClear').onclick = () => { state.selected.clear(); renderNodes(); };
  $('#bulkDelete').onclick = async () => {
    if (!await confirmDanger(`删除选中的 ${state.selected.size} 个节点`, '这些节点会从节点池中移除，且无法恢复。', '删除这些节点')) return;
    const d = await api('/ui/api/nodes/delete', { method: 'POST', body: { ids: [...state.selected] } });
    toast(`已删除 ${d.removed} 个`, 'ok');
    state.selected.clear();
    loadNodes(true); loadState();
  };
  $('#bulkCheck').onclick = async () => {
    await api('/ui/api/nodes/check', { method: 'POST', body: { scope: 'ids', ids: [...state.selected] } });
    toast('已提交验证', 'ok'); pollTasks();
  };
  $('#bulkExport').onclick = () => {
    const ids = [...state.selected];
    const rows = state.nodes.items.filter(p => ids.includes(p.id))
      .map(p => `${p.protocol}://${p.ip}:${p.port}`).join('\n');
    copy(rows || '没有可导出的节点');
  };

  // 分发
  $('#formatGrid').addEventListener('click', e => {
    const card = e.target.closest('.format-card');
    if (card) selectFormat(card.dataset.target);
  });
  ['pTop', 'pLat'].forEach(id => $('#' + id).addEventListener('input', refreshPreview));
  ['pHttps', 'pSmart'].forEach(id => $('#' + id).addEventListener('change', refreshPreview));
  $('#btnCopyUrl').onclick = () => copy($('#subUrl').value);
  $('#btnLanShare').onclick = toggleLanShare;
  $('#btnCopyContent').onclick = () => state.preview ? copy(state.preview.content) : toast('还没有内容', 'bad');
  $('#btnDownload').onclick = () => {
    const params = new URLSearchParams(subParams()).toString();
    location.href = '/ui/api/export?' + params;
  };

  // 导入
  const importText = $('#importText');
  importText.addEventListener('input', debounce(() => { detectImport(); }, 350));
  importText.addEventListener('dragover', e => { e.preventDefault(); importText.classList.add('dragover'); });
  importText.addEventListener('dragleave', () => importText.classList.remove('dragover'));
  importText.addEventListener('drop', e => {
    e.preventDefault(); importText.classList.remove('dragover');
    const file = e.dataTransfer.files && e.dataTransfer.files[0];
    if (file) readFile(file);
    else if (e.dataTransfer.getData('text')) { importText.value = e.dataTransfer.getData('text'); detectImport(); }
  });
  $('#fileInput').onchange = e => { if (e.target.files[0]) readFile(e.target.files[0]); };
  $('#btnPaste').onclick = async () => {
    try {
      const t = await navigator.clipboard.readText();
      importText.value = t; detectImport();
    } catch (e) { toast('浏览器不允许读取剪贴板，请手动粘贴', 'bad'); }
  };
  const goInput = $('#goInput');
  if (goInput) {
    goInput.addEventListener('keydown', e => { if (e.key === 'Enter') openGo(false); });
    $('#btnGo').onclick = () => openGo(false);
    $('#btnGoRaw').onclick = () => openGo(true);
    $('#btnCopyPac').onclick = () => copy(state.pac || (location.origin + '/ui/pac'));
  }
  if ($('#btnCopyMcp')) $('#btnCopyMcp').onclick = () => copy(state.mcpConfig || '');
  if ($('#btnSkill')) $('#btnSkill').onclick = () => {
    // 下载带凭据的 Skill：文档里的地址要能在对方环境里直接用
    const url = withToken('/ui/api/skill');
    window.open(url, '_blank', 'noopener');
  };
  if ($('#btnBundle')) $('#btnBundle').onclick = exportBundle;
  if ($('#btnReloadCaps')) $('#btnReloadCaps').onclick = loadExtensions;
  if ($('#peerFile')) $('#peerFile').onchange = e => {
    const f = e.target.files[0];
    if (f) importBundle(f);
    e.target.value = '';
  };
  $('#btnClearImport').onclick = () => { importText.value = ''; detectImport(); };
  $('#btnImport').onclick = async () => {
    const text = importText.value.trim();
    if (!text) return;
    $('#btnImport').disabled = true;
    try {
      const d = await api('/ui/api/import', { method: 'POST', body: { text, apply: true } });
      toast(`导入完成：新增 ${d.added} 个，重复 ${d.dup} 个`, 'ok');
      importText.value = '';
      detectImport();
      loadState();
      setView('nodes');
    } catch (e) {
      toast('导入失败：' + e.message, 'bad');
      $('#btnImport').disabled = false;
    }
  };

  // 插件
  $('#pluginList').addEventListener('change', e => {
    if (e.target.type === 'checkbox' && e.target.dataset.pid) {
      togglePlugin(e.target.dataset.pid, e.target.checked);
    }
  });

  $('#drawerClose').onclick = () => { $('#drawer').hidden = true; };

  // 帮助：一个「?」打开面板，Esc 关闭；按 "?" 也能开。
  // 页面各处的解释性长句都收到了这里，主界面只留动作名。
  const helpSheet = $('#helpSheet');
  const openHelp = () => { if (helpSheet && !helpSheet.open) helpSheet.showModal(); };
  if ($('#helpBtn')) $('#helpBtn').onclick = openHelp;
  if ($('#helpClose')) $('#helpClose').onclick = () => helpSheet.close();
  helpSheet && (helpSheet.onclick = e => { if (e.target === helpSheet) helpSheet.close(); });

  document.addEventListener('keydown', e => {
    if (e.key === 'Escape') { $('#drawer').hidden = true; }
    const typing = ['INPUT', 'TEXTAREA', 'SELECT'].includes(document.activeElement.tagName);
    if (e.key === '?' && !typing && !e.metaKey && !e.ctrlKey) { e.preventDefault(); openHelp(); }
    if (e.key === '/' && document.activeElement.tagName !== 'INPUT' && document.activeElement.tagName !== 'TEXTAREA') {
      e.preventDefault();
      setView('nodes');
      setTimeout(() => $('#searchInput').focus(), 60);
    }
  });
}

function readFile(file) {
  const reader = new FileReader();
  reader.onload = () => { $('#importText').value = String(reader.result || ''); detectImport(); };
  reader.readAsText(file);
}


/* ---------------- Web 端 ---------------- */
const GO_KEY = 'relay.go.history';

function goHistory() {
  try { return JSON.parse(localStorage.getItem(GO_KEY) || '[]'); } catch (e) { return []; }
}
function pushHistory(url) {
  const list = [url, ...goHistory().filter(u => u !== url)].slice(0, 12);
  try { localStorage.setItem(GO_KEY, JSON.stringify(list)); } catch (e) {}
  renderHistory();
}
function renderHistory() {
  const list = goHistory();
  const box = $('#goHistory');
  if (!box) return;
  const clear = $('#goClear');
  if (clear) clear.hidden = !list.length;
  box.innerHTML = list.length ? list.map(u => `
    <div class="go-row">
      <a class="go-main" href="${esc(goLink(u))}" target="_blank" rel="noreferrer">
        <span class="go-host">${esc(u.replace(/^https?:\/\//, '').split('/')[0])}</span>
        <span class="go-url">${esc(u)}</span>
      </a>
      <button class="go-del" type="button" data-url="${esc(u)}"
              title="从记录里删掉这一条" aria-label="删除这条记录">
        <svg class="ico xs" aria-hidden="true"><use href="#i-close"></use></svg>
      </button>
    </div>`).join('') : '<div class="empty">还没有记录</div>';
  $$('.go-del').forEach(b => {
    b.onclick = () => { dropHistory(b.dataset.url); };
  });
}
function dropHistory(url) {
  const list = goHistory().filter(u => u !== url);
  try { localStorage.setItem(GO_KEY, JSON.stringify(list)); } catch (e) {}
  renderHistory();
}
function clearHistory() {
  try { localStorage.removeItem(GO_KEY); } catch (e) {}
  renderHistory();
}
function normalizeUrl(v) {
  v = (v || '').trim();
  if (!v) return '';
  if (!/^https?:\/\//i.test(v)) v = 'https://' + v;
  return v;
}
/* 目标地址放路径里，不用 query。
   发布平台网关会校验 query 里值为完整 URL 的参数：境外域名在网关侧
   被本地 DNS 解析成私网地址，请求在到达 Relay 之前就被 400 拦掉。
   路径不在校验范围内，所以指向自己的链接一律走这里。 */
function encTarget(u) {
  const bytes = new TextEncoder().encode(u);
  let bin = '';
  bytes.forEach(b => { bin += String.fromCharCode(b); });
  return btoa(bin).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}
function goLink(u, extra) {
  const qs = extra ? '?' + extra : '';
  return '/go/' + encTarget(u) + qs;
}
function openGo(textMode) {
  const url = normalizeUrl($('#goInput').value);
  if (!url) { toast('先填一个网址', 'bad'); return; }
  pushHistory(url);
  const suffix = textMode ? 'mode=text' : '';
  window.open(goLink(url, suffix), '_blank', 'noopener');
}
async function loadWeb() {
  renderHistory();
  const clr = $('#goClear');
  if (clr && !clr.dataset.wired) {
    clr.dataset.wired = '1';
    clr.onclick = () => {
      if (!goHistory().length) return;
      dlg({ title: '清除打开记录', desc: '只清本机浏览器里这份记录，不影响节点与订阅。',
            icon: 'trash', danger: true, confirmText: '清除记录' })
        .then(v => { if (v === true) clearHistory(); });
    };
  }
  try {
    const d = await api('/ui/api/webproxy/presets');
    const box = $('#presetChips');
    if (box) {
      box.innerHTML = (d.items || []).map(it =>
        `<button class="chip preset" data-url="${esc(it.url)}">${esc(it.name)}<em>${esc(it.tag)}</em></button>`).join('');
      $$('.chip.preset').forEach(b => b.onclick = () => {
        $('#goInput').value = b.dataset.url;
        openGo(false);
      });
    }
    const g = $('#goGateway');
    if (g) g.textContent = d.gateway ? `出口 ${d.gateway} · PAC ${d.pac}` : `独立模式（直连取数）· PAC ${d.pac}`;
    state.pac = d.pac;
  } catch (e) { toast('读取 Web 端能力失败：' + e.message, 'bad'); }
}

/* ---------------- Agent ---------------- */
const MCP_TOOL_DESC = {
  relay_fetch: '取一个打不开的 URL 的正文',
  relay_nodes: '列可用节点（含评分/延迟）',
  relay_status: '节点池健康状况',
  relay_subscription_export: '导出订阅地址',
};
async function loadAgent() {
  try {
    const d = await api('/ui/api/mcp/config');
    const text = JSON.stringify(d.config, null, 2);
    $('#mcpConfig').textContent = text;
    state.mcpConfig = text;
    // 同机 / 跨机器两个地址都摆出来：粘贴到别的 Agent 运行时要用带凭据的那个，
    // 只写死 127.0.0.1 的配置粘到别处必然连不上。
    const box = $('#mcpAddrs');
    if (box) {
      box.innerHTML = `
        <div class="addr-row"><span>同机使用</span><b>${esc(d.local_api || '—')}</b></div>
        <div class="addr-row"><span>跨机器使用</span><b>${esc(d.remote_api || '—')}</b></div>
        <p class="hint" style="margin-top:8px">跨机器地址已带访问凭据，换台电脑、换个 Agent 运行时照样能连。凭据失效后到「分发 → 对外供应」轮换钥匙，再回来重新复制一次。</p>`;
    }
    $('#mcpTools').innerHTML = (d.tools || []).map(t => `
      <div class="tool-card">
        <code>${esc(t)}</code>
        <span>${esc(MCP_TOOL_DESC[t] || '')}</span>
      </div>`).join('');
  } catch (e) { $('#mcpConfig').textContent = '读取失败：' + e.message; }
  try {
    const m = await api('/ui/api/v1/meta');
    state.meta = m;
    $('#identBox').innerHTML = `
      <div class="kv"><span>发布者</span><b>${esc(m.publisher)}</b></div>
      <div class="kv"><span>公钥指纹</span><b class="mono">${esc(m.fingerprint)}</b></div>
      <div class="kv"><span>出口</span><b class="mono">${esc(m.gateway || '独立模式')}</b></div>
      <div class="kv"><span>能力</span><b>${esc((m.capabilities || []).join(' · '))}</b></div>
      <div class="kv"><span>节点</span><b>${esc((m.counts || {}).total ?? '—')} 个</b></div>`;
  } catch (e) { /* 忽略 */ }
  try {
    const spec = await api('/ui/api/v1/openapi.json');
    const rows = Object.entries(spec.paths || {}).slice(0, 10).map(([p, ops]) => {
      const methods = Object.keys(ops).map(m => m.toUpperCase());
      const summary = (Object.values(ops)[0] || {}).summary || '';
      return `<div class="ep-row">
        <span class="ep-methods">${methods.map(m => `<i class="m m-${m.toLowerCase()}">${m}</i>`).join('')}</span>
        <code>${esc(p)}</code>
        <span class="ep-sum">${esc(summary)}</span>
      </div>`;
    }).join('');
    $('#endpointList').innerHTML = rows || '<div class="empty">没有接口</div>';
  } catch (e) { /* 忽略 */ }
}
async function exportBundle() {
  try {
    const d = await api('/ui/api/v1/federation/bundle?limit=500');
    const blob = new Blob([JSON.stringify(d, null, 2)], { type: 'application/json' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = `relay-bundle-${(d.hash || '').slice(0, 8)}.json`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 4000);
    toast(`已导出 ${d.count} 个节点，签名 ${d.sig.slice(0, 12)}…`, 'ok');
  } catch (e) { toast('导出失败：' + e.message, 'bad'); }
}
async function importBundle(file) {
  try {
    const text = await file.text();
    const bundle = JSON.parse(text);
    const res = await api('/ui/api/v1/federation/exchange', { method: 'POST', body: { bundle } });
    $('#peerOut').innerHTML = `
      <div class="kv"><span>验签</span><b class="ok">通过</b></div>
      <div class="kv"><span>发布者</span><b>${esc(res.publisher)} <span class="mono dim">${esc(res.fingerprint)}</span></b></div>
      <div class="kv"><span>新增 / 重复</span><b>${res.added} / ${res.dup}</b></div>
      <div class="kv"><span>合并后</span><b>${res.total} 个节点</b></div>`;
    toast(`已合并 ${res.added} 个节点`, 'ok');
    loadAgent();
  } catch (e) {
    $('#peerOut').innerHTML = `<div class="kv"><span>结果</span><b class="bad">${esc(e.message)}</b></div>`;
    toast('导入失败：' + e.message, 'bad');
  }
}

/* ---------------- 扩展：按清单渲染，不写死任何业务 ---------------- */
function renderBlock(b, data) {
  const src = b.source ? (data || {})[b.source] : data;
  if (b.type === 'stats') {
    const fields = b.fields || [];
    return `<div class="stat-grid">${fields.map(f => `
      <div class="stat">
        <div class="stat-label">${esc(f.label)}</div>
        ${(() => {
          let v = (src || {})[f.key];
          if (v === true) return '<div class="stat-value ok">运行中</div>';
          if (v === false) return '<div class="stat-value dim2">未运行</div>';
          if (v === null || v === undefined || v === '') return '<div class="stat-value dim2">—</div>';
          return `<div class="stat-value">${esc(v)}${f.suffix ? `<small>${esc(f.suffix)}</small>` : ''}</div>`;
        })()}
      </div>`).join('')}</div>`;
  }
  if (b.type === 'bars') {
    const rows = src || [];
    return `<div class="bars">${rows.map(r => `
      <div class="bar-row">
        <span class="bar-label">${esc(r.label)}</span>
        <span class="bar-track"><span class="bar-fill" style="width:${Math.max(4, r.pct || 0)}%"></span></span>
        <span class="bar-num">${esc(r.value)}</span>
      </div>`).join('') || '<div class="empty">没有数据</div>'}</div>`;
  }
  if (b.type === 'table') {
    const cols = b.columns || [];
    const rows = src || [];
    return `<div class="mini-table"><table>
      <thead><tr>${cols.map(c => `<th>${esc(c.label)}</th>`).join('')}</tr></thead>
      <tbody>${rows.map(r => `<tr>${cols.map(c => `<td>${esc(r[c.key] ?? '')}${c.suffix || ''}</td>`).join('')}</tr>`).join('')}</tbody>
    </table></div>`;
  }
  if (b.type === 'code') return `<pre class="code">${esc(b.text || src || '')}</pre>`;
  if (b.type === 'list') {
    return `<div class="kv-list">${(src || []).map(it => `
      <div class="kv"><span>${esc(it.title || '')}</span><b>${esc(it.value ?? '')}</b></div>`).join('')}</div>`;
  }
  return '';
}
async function loadExtensions() {
  try {
    const [caps, manifest] = await Promise.all([
      api('/ui/api/v1/capabilities'),
      api('/ui/api/v1/ui/manifest'),
    ]);
    $('#capList').innerHTML = (caps.items || []).map(c => `
      <div class="cap-row">
        <span class="tag kind-${esc(c.kind)}">${esc(c.kind)}</span>
        <code>${esc(c.id)}</code>
        <span class="cap-title">${esc(c.title)}</span>
        <span class="cap-desc">${esc(c.desc)}</span>
        <span class="cap-surfaces">${(c.surfaces || []).map(x => `<i>${esc(x)}</i>`).join('')}</span>
      </div>`).join('');
    const panels = manifest.panels || [];
    // 面板自带默认参数（manifest 的 args）：不带参调用会让「需要 url」这类能力
    // 直接 400，界面上只剩一张空白卡片。
    const results = await Promise.all(panels.map(p => {
      const qs = new URLSearchParams(p.args || {}).toString();
      return api(`/ui/api/v1/call/${encodeURIComponent(p.capability)}${qs ? '?' + qs : ''}`)
        .catch(() => null);
    }));
    $('#capPanels').innerHTML = panels.map((p, i) => `
      <div class="card">
        <div class="card-head"><h3>${esc(p.title)}</h3><span class="hint">${esc(p.desc || '')}</span>
          <div class="grow"></div><code class="dim">${esc(p.capability)}</code></div>
        ${(p.blocks || []).map(b => renderBlock(b, results[i] && results[i].data)).join('')}
      </div>`).join('') || '<div class="card"><div class="empty">没有可渲染的面板</div></div>';
  } catch (e) {
    $('#capList').innerHTML = `<div class="empty">读取能力清单失败：${esc(e.message)}</div>`;
  }
}

async function loadMeta() {
  // 服务入口按「你正在访问的这个地址 + 实际部署形态」显示：
  // 桌面端是本机代理端口；公网部署是公网域名（那里没有 127.0.0.1 端口，
  // 照旧显示 127.0.0.1 会让人以为地址填错了）。
  const ep = $('#endpoint');
  try {
    const m = await api('/ui/api/v1/meta');
    if (m && m.demo) $('#demoChip').hidden = false;
    if (m && m.version && $('#verChip')) $('#verChip').textContent = m.version;
    if (m && m.deployment) {
      document.body.dataset.mode = m.deployment;
      if (ep) {
        ep.textContent = location.host ||
          (m.deployment === 'cloud' ? '公网服务' : '127.0.0.1:8888');
        const box = ep.closest('.endpoint');
        if (box) box.title = m.deployment === 'cloud'
          ? '公网服务入口' : '本地代理入口';
      }
    }
    return m;
  } catch (e) {
    if (ep) ep.textContent = location.host || '—';
    return null;
  }
}

/* ---------------- 启动 ---------------- */
(function boot() {
  adoptTokenFromUrl();   // 必须在第一个请求之前：否则带 ?token 的链接仍会先吃一个 401
  loadUI();
  bind();
  bindSourceActions();   // 「添加订阅/添加公开源」按钮在这里绑内联表单
  setView(location.hash.slice(1) || 'overview', false);
  loadMeta();
  loadState().catch(e => toast('无法连接控制台服务：' + e.message, 'bad'));
  setInterval(() => { if (state.view === 'overview') loadState().catch(() => {}); }, 8000);
})();
