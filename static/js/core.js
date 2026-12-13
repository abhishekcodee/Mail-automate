/* Core helpers: API client, toasts, confirm dialogs, formatting. */
'use strict';

const CSRF = document.querySelector('meta[name="csrf-token"]').content;
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

function esc(value) {
  return String(value ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

/* ------------------------------------------------------------------ API */
let pendingRequests = 0;
function loader(on) {
  pendingRequests += on ? 1 : -1;
  $('#globalLoader').classList.toggle('on', pendingRequests > 0);
}

async function api(method, url, data, { silent = false, raw = false } = {}) {
  const opts = { method, headers: { 'X-CSRF-Token': CSRF, 'Accept': 'application/json' }, credentials: 'same-origin' };
  if (data instanceof FormData) {
    opts.body = data;
  } else if (data !== undefined) {
    opts.headers['Content-Type'] = 'application/json';
    opts.body = JSON.stringify(data);
  }
  if (!silent) loader(true);
  try {
    const res = await fetch(url, opts);
    if (res.status === 401) {
      window.location.href = '/login?next=' + encodeURIComponent('/' + location.hash);
      throw new Error('Session expired');
    }
    if (raw) return res;
    let body = {};
    try { body = await res.json(); } catch (_) { /* non-JSON */ }
    if (!res.ok) {
      const err = new Error(body.error || `Request failed (${res.status})`);
      err.status = res.status;
      throw err;
    }
    return body;
  } catch (err) {
    if (err instanceof TypeError) err.message = 'Cannot reach the server. Is the application still running?';
    throw err;
  } finally {
    if (!silent) loader(false);
  }
}
const GET = (url, opts) => api('GET', url, undefined, opts);
const POST = (url, data, opts) => api('POST', url, data ?? {}, opts);
const PUT = (url, data, opts) => api('PUT', url, data ?? {}, opts);
const DEL = (url, opts) => api('DELETE', url, undefined, opts);

/* Run an async action with a spinner on the button and toast on error. */
async function withButton(btn, fn) {
  if (btn && btn.disabled) return;
  const html = btn ? btn.innerHTML : '';
  if (btn) {
    btn.disabled = true;
    btn.innerHTML = '<span class="spinner-border"></span>' + (btn.textContent.trim() ? ' Working…' : '');
  }
  try {
    return await fn();
  } catch (err) {
    toast(err.message, 'error');
  } finally {
    if (btn) { btn.disabled = false; btn.innerHTML = html; }
  }
}

/* --------------------------------------------------------------- toasts */
function toast(message, type = 'success', delay) {
  const icons = { success: 'check-circle-fill', error: 'x-circle-fill', info: 'info-circle-fill', warning: 'exclamation-triangle-fill' };
  const el = document.createElement('div');
  el.className = `toast t-${type}`;
  el.setAttribute('role', 'alert');
  el.innerHTML = `<div class="toast-body"><i class="bi bi-${icons[type] || icons.info} t-icon"></i>
    <div class="flex-grow-1">${esc(message)}</div><button type="button" class="btn-close btn-close-sm" data-bs-dismiss="toast"></button></div>`;
  $('#toasts').appendChild(el);
  const t = new bootstrap.Toast(el, { delay: delay || (type === 'error' ? 8000 : 4000) });
  el.addEventListener('hidden.bs.toast', () => el.remove());
  t.show();
}

/* --------------------------------------------------------------- confirm */
function confirmDialog({ title, text, ok = 'Confirm', tone = 'primary', icon = 'question-lg' }) {
  return new Promise(resolve => {
    const modalEl = $('#confirmModal');
    const modal = bootstrap.Modal.getOrCreateInstance(modalEl);
    const tones = { danger: 'tone-red', warning: 'tone-amber', success: 'tone-green', primary: 'tone-indigo' };
    $('#confirmIcon').className = `confirm-icon ${tones[tone] || tones.primary}`;
    $('#confirmIcon').innerHTML = `<i class="bi bi-${icon}"></i>`;
    $('#confirmTitle').textContent = title;
    $('#confirmText').innerHTML = text;
    const okBtn = $('#confirmOk');
    okBtn.className = `btn btn-${tone === 'danger' ? 'danger' : tone === 'warning' ? 'warning' : tone === 'success' ? 'success' : 'primary'}`;
    okBtn.textContent = ok;
    let result = false;
    const onOk = () => { result = true; modal.hide(); };
    okBtn.addEventListener('click', onOk, { once: true });
    modalEl.addEventListener('hidden.bs.modal', () => { okBtn.removeEventListener('click', onOk); resolve(result); }, { once: true });
    modal.show();
  });
}

/* ----------------------------------------------------------------- theme */
const Theme = {
  current() { return document.documentElement.getAttribute('data-bs-theme') === 'dark' ? 'dark' : 'light'; },
  stored() { try { return localStorage.getItem('theme'); } catch (_) { return null; } },
  set(theme, persist = true) {
    document.documentElement.setAttribute('data-bs-theme', theme);
    if (persist) { try { localStorage.setItem('theme', theme); } catch (_) { /* private mode */ } }
    this.render();
    document.dispatchEvent(new CustomEvent('themechange', { detail: theme }));
  },
  toggle() { this.set(this.current() === 'dark' ? 'light' : 'dark'); },
  render() {
    const btn = document.getElementById('themeToggle');
    if (!btn) return;
    const dark = this.current() === 'dark';
    const label = dark ? 'Switch to light mode' : 'Switch to dark mode';
    btn.innerHTML = `<i class="bi bi-${dark ? 'sun' : 'moon-stars'}"></i>`;
    btn.title = label;
    btn.setAttribute('aria-label', label);
    btn.setAttribute('aria-pressed', String(dark));
  },
  init() {
    this.render();
    const btn = document.getElementById('themeToggle');
    if (btn) btn.addEventListener('click', () => this.toggle());
    // Follow the OS setting until the user picks a theme explicitly.
    const mq = window.matchMedia('(prefers-color-scheme: dark)');
    mq.addEventListener('change', e => { if (!this.stored()) this.set(e.matches ? 'dark' : 'light', false); });
  },
  chartColors() {
    return this.current() === 'dark'
      ? { text: '#94a3b8', grid: '#1e293b', sent: '#818cf8', failed: '#f87171' }
      : { text: '#64748b', grid: '#eef2f7', sent: '#6366f1', failed: '#f87171' };
  },
};

/* ------------------------------------------------------------ formatting */
const nf = new Intl.NumberFormat();
const num = n => nf.format(Number(n || 0));

function parseDate(v) {
  if (!v) return null;
  const d = new Date(String(v).replace(' ', 'T'));
  return isNaN(d) ? null : d;
}
function fmtDate(v, withTime = true) {
  const d = parseDate(v);
  if (!d) return '—';
  return d.toLocaleString(undefined, withTime
    ? { year: 'numeric', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }
    : { year: 'numeric', month: 'short', day: 'numeric' });
}
function timeAgo(v) {
  const d = parseDate(v);
  if (!d) return '—';
  const s = Math.round((Date.now() - d.getTime()) / 1000);
  if (s < 0) return 'in ' + duration(-s);
  if (s < 45) return 'just now';
  if (s < 3600) return Math.round(s / 60) + ' min ago';
  if (s < 86400) return Math.round(s / 3600) + ' h ago';
  if (s < 86400 * 7) return Math.round(s / 86400) + ' d ago';
  return fmtDate(v, false);
}
function duration(seconds) {
  seconds = Math.max(0, Math.round(seconds));
  if (seconds < 60) return `${seconds}s`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ${seconds % 60}s`;
  const h = Math.floor(seconds / 3600);
  return `${h}h ${Math.floor((seconds % 3600) / 60)}m`;
}
function untilText(v) {
  const d = parseDate(v);
  if (!d) return '';
  const s = (d.getTime() - Date.now()) / 1000;
  return s <= 0 ? 'any moment' : 'in ' + duration(s);
}
function badge(status, label) {
  return `<span class="badge-status s-${esc(status)}">${esc(label || status)}</span>`;
}
function emptyState(icon, title, text, action = '') {
  return `<div class="empty-state"><div class="icon"><i class="bi bi-${icon}"></i></div><h3>${esc(title)}</h3>
    <p class="mb-3">${text}</p>${action}</div>`;
}
function loadingRows(cols, rows = 4) {
  return Array.from({ length: rows }, () =>
    `<tr>${Array.from({ length: cols }, () => '<td><div class="skeleton"></div></td>').join('')}</tr>`).join('');
}
function debounce(fn, ms = 300) {
  let t;
  return (...args) => { clearTimeout(t); t = setTimeout(() => fn(...args), ms); };
}
function qs(params) {
  const p = new URLSearchParams();
  Object.entries(params).forEach(([k, v]) => { if (v !== '' && v !== null && v !== undefined) p.set(k, v); });
  return p.toString();
}
function pager(el, { page, per_page, total }, onPage) {
  const pages = Math.max(1, Math.ceil(total / per_page));
  const from = total ? (page - 1) * per_page + 1 : 0;
  const to = Math.min(page * per_page, total);
  el.innerHTML = `<div>Showing <strong>${num(from)}–${num(to)}</strong> of <strong>${num(total)}</strong></div>
    <div class="d-flex gap-1 align-items-center">
      <button class="btn btn-sm btn-light" data-p="${page - 1}" ${page <= 1 ? 'disabled' : ''}><i class="bi bi-chevron-left"></i></button>
      <span class="px-2">Page ${page} of ${pages}</span>
      <button class="btn btn-sm btn-light" data-p="${page + 1}" ${page >= pages ? 'disabled' : ''}><i class="bi bi-chevron-right"></i></button>
    </div>`;
  $$('[data-p]', el).forEach(b => b.addEventListener('click', () => onPage(Number(b.dataset.p))));
}
function formData(form) {
  const out = {};
  $$('input, select, textarea', form).forEach(el => {
    if (!el.name) return;
    if (el.type === 'checkbox') out[el.name] = el.checked;
    else out[el.name] = el.value;
  });
  return out;
}
function fillForm(form, data) {
  $$('input, select, textarea', form).forEach(el => {
    if (!el.name || !(el.name in data)) return;
    if (el.type === 'checkbox') el.checked = !!Number(data[el.name]) || data[el.name] === true;
    else el.value = data[el.name] ?? '';
  });
}
function download(url) {
  const a = document.createElement('a');
  a.href = url;
  a.rel = 'noopener';
  document.body.appendChild(a);
  a.click();
  a.remove();
}
function progressStack(p) {
  const base = p.queued || 1;
  const w = n => (n * 100 / base).toFixed(2) + '%';
  return `<div class="progress-stack" title="${num(p.sent)} sent · ${num(p.failed)} failed · ${num(p.suppressed)} suppressed · ${num(p.pending)} pending">
    <div class="ps-sent" style="width:${w(p.sent)}"></div><div class="ps-failed" style="width:${w(p.failed)}"></div>
    <div class="ps-supp" style="width:${w(p.suppressed)}"></div></div>`;
}
