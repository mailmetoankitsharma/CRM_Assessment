/* Shared UI helpers used by every page. */
const UI = (() => {
  const THEME_KEY = 'crm_theme';

  /* ---------- safety: every value that comes from the server goes through esc() ---------- */
  const ESC = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
  const esc = (v) => String(v === null || v === undefined ? '' : v).replace(/[&<>"']/g, (c) => ESC[c]);

  /* ---------- formatting ---------- */
  const fmtNum = (n) => Number(n || 0).toLocaleString('en-IN');
  const fmtMoney = (n) => '\u20b9' + Number(n || 0).toLocaleString('en-IN', { maximumFractionDigits: 2 });
  const fmtPct = (n) => Number(n || 0).toFixed(2) + '%';

  /* The API sends UTC timestamps without a "Z", so read them as UTC and show local time. */
  function parseDate(value) {
    if (!value) return null;
    const s = String(value);
    return new Date(/[zZ]$|[+-]\d\d:\d\d$/.test(s) ? s : s + 'Z');
  }
  function fmtDate(value) {
    const d = parseDate(value);
    return d ? d.toLocaleDateString('en-IN', { day: '2-digit', month: 'short', year: 'numeric' }) : '-';
  }
  function fmtDateTime(value) {
    const d = parseDate(value);
    return d ? d.toLocaleString('en-IN', { day: '2-digit', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' }) : '-';
  }

  /* ---------- lead stage -> badge colour (classes come from the reference theme) ---------- */
  const STAGE_CLASS = {
    'New Lead': 'badge-pending',
    'Assigned': 'badge-sent',
    'Contact Attempted': 'badge-partial',
    'Contacted': 'badge-acked',
    'Interested': 'badge-executed',
    'Follow-up Required': 'badge-near-expiry',
    'Negotiation/Documentation': 'badge-executed',
    'Converted': 'badge-active',
    'Lost': 'badge-rejected',
  };
  const badge = (status) => '<span class="badge ' + (STAGE_CLASS[status] || 'badge-pending') + '">' + esc(status) + '</span>';

  /* ---------- toasts ---------- */
  function toast(type, title, detail) {
    const stack = document.getElementById('toastStack');
    if (!stack) return;
    const icons = { success: '\u2713', warning: '!', error: '\u2715', info: 'i' };
    const item = document.createElement('div');
    item.className = 'toast-item';
    item.setAttribute('role', type === 'error' ? 'alert' : 'status');

    const icon = document.createElement('div');
    icon.className = 'ti-icon ' + type;
    icon.textContent = icons[type] || 'i';
    const body = document.createElement('div');
    body.className = 'ti-body';
    const t = document.createElement('div');
    t.className = 'ti-title';
    t.textContent = title || '';
    body.appendChild(t);
    if (detail) {
      const d = document.createElement('div');
      d.className = 'ti-detail';
      d.textContent = detail;
      body.appendChild(d);
    }
    const close = document.createElement('button');
    close.className = 'ti-close';
    close.type = 'button';
    close.setAttribute('aria-label', 'Close');
    close.textContent = '\u00d7';

    const remove = () => {
      if (!item.isConnected || item.classList.contains('removing')) return;
      item.classList.add('removing');
      setTimeout(() => item.remove(), 300);
    };
    close.addEventListener('click', remove);
    item.append(icon, body, close);
    stack.appendChild(item);
    setTimeout(remove, 4500);
  }

  /* ---------- theme (dark / light) ---------- */
  function currentTheme() { return document.documentElement.getAttribute('data-theme') === 'light' ? 'light' : 'dark'; }
  function applyTheme(theme) {
    document.documentElement.setAttribute('data-theme', theme);
    try { localStorage.setItem(THEME_KEY, theme); } catch (e) { /* ignore */ }
    const btn = document.getElementById('themeBtn');
    if (btn) btn.textContent = theme === 'light' ? 'Light' : 'Dark';
    document.dispatchEvent(new CustomEvent('crm:theme', { detail: theme }));
  }
  function toggleTheme() { applyTheme(currentTheme() === 'dark' ? 'light' : 'dark'); }
  function initTheme() {
    const btn = document.getElementById('themeBtn');
    if (btn) btn.textContent = currentTheme() === 'light' ? 'Light' : 'Dark';
  }

  /* ---------- motion (GSAP when it loaded, plain values when it did not) ---------- */
  const reducedMotion = () => !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
  const canAnimate = () => typeof window.gsap !== 'undefined' && !reducedMotion();

  function countUp(el, target, format, duration) {
    if (!el) return;
    const fmt = format || fmtNum;
    if (!canAnimate()) { el.textContent = fmt(target); return; }
    const state = { v: 0 };
    window.gsap.to(state, {
      v: Number(target) || 0,
      duration: duration || 0.6,
      ease: 'power1.out',
      onUpdate: () => { el.textContent = fmt(state.v); },
      onComplete: () => { el.textContent = fmt(target); },
    });
  }
  function enter(nodes, opts) {
    const list = nodes && nodes.length !== undefined ? Array.from(nodes) : (nodes ? [nodes] : []);
    if (!list.length || !canAnimate()) return;
    const o = opts || {};
    window.gsap.from(list, { opacity: 0, y: o.y === undefined ? 12 : o.y, duration: o.duration || 0.35, stagger: o.stagger === undefined ? 0.04 : o.stagger, ease: 'power2.out', clearProps: 'all' });
  }

  return { esc, fmtNum, fmtMoney, fmtPct, parseDate, fmtDate, fmtDateTime, badge, toast, applyTheme, toggleTheme, initTheme, currentTheme, countUp, enter, reducedMotion };
})();

/* Page registry: each page script calls CRM.register('<page id>', { mount(root, ctx), unmount() }). */
const CRM = {
  pages: {},
  current: null,
  register(id, page) { this.pages[id] = page; },
};
