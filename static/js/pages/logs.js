/* Logs (admin): the RMs and their switches, audit trail, intake API calls and failed integrations. */
CRM.register('logs', (() => {
  const AUDIT_LIMIT = 20;
  let ctx = null, section = null, page = 1, total = 0, seq = 0, rms = [], stats = {};

  const pick = (sel) => section.querySelector(sel);
  const short = (v, n) => {
    const s = String(v === null || v === undefined ? '-' : v);
    return s.length > n ? s.slice(0, n) + '...' : s;
  };
  const when = (v) => {
    const d = UI.parseDate(v);
    if (!d) return '-';
    return d.toLocaleDateString('en-IN', { day: '2-digit', month: 'short' }) + ' ' +
      d.toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
  };
  const initials = (name) => String(name || '?').split(/\s+/).filter(Boolean).slice(0, 2)
    .map((w) => w[0]).join('').toUpperCase() || '?';

  /* ---------- relationship managers ---------- */
  function rmSummary() {
    const s = (key) => rms.reduce((n, r) => n + Number((stats[String(r.id)] || {})[key] || 0), 0);
    const on = rms.filter((r) => r.auto_assign).length;
    const leads = s('leads'), conv = s('converted');
    const item = (k, v) => '<span class="ru"><b>' + v + '</b> ' + k + '</span>';
    return '<div class="rm-summary">' +
      item('RMs', rms.length) + item('receiving new leads', on) + item('leads held', UI.fmtNum(leads)) +
      item('converted', UI.fmtNum(conv) + (leads ? ' / ' + Math.round(conv * 10000 / leads) / 100 + '%' : '')) +
      item('booked', UI.fmtMoney(s('deal_value'))) + item('missed follow-ups', UI.fmtNum(s('missed_followups'))) +
      item('never contacted', UI.fmtNum(s('not_contacted'))) + '</div>';
  }

  function rmCard(r) {
    const p = stats[String(r.id)] || {};
    const leads = Number(p.leads || 0), conv = Number(p.converted || 0);
    const open = leads - conv - Number(p.lost || 0);
    const missed = Number(p.missed_followups || 0), cold = Number(p.not_contacted || 0);
    const avg = p.avg_minutes_to_contact === null || p.avg_minutes_to_contact === undefined ? null : Number(p.avg_minutes_to_contact);
    const stat = (label, value, cls) => '<div class="stat"><div class="sl">' + label + '</div>' +
      '<div class="sv' + (cls ? ' ' + cls : '') + '">' + value + '</div></div>';
    return '<div class="rm-card"><div class="rm-head">' +
      '<div class="avatar">' + UI.esc(initials(r.name)) + '</div>' +
      '<div class="rm-id"><div class="rm-name">' + UI.esc(r.name) + '</div>' +
      '<div class="rm-mail" title="' + UI.esc(r.email) + '">' + UI.esc(r.email) + '</div></div>' +
      '<button type="button" class="rm-toggle' + (r.auto_assign ? ' on' : '') + '" data-toggle="' + r.id + '" ' +
      'title="' + (r.auto_assign ? 'Receiving new leads' : 'Not receiving new leads') + '">' +
      (r.auto_assign ? 'ON' : 'OFF') + '</button></div>' +
      '<div class="stat-grid">' + stat('Leads', UI.fmtNum(leads)) + stat('Converted', UI.fmtNum(conv), 'good') +
      stat('Deal value', UI.fmtMoney(p.deal_value), 'warn') + '</div>' +
      '<div class="stat-grid">' + stat('Missed', UI.fmtNum(missed), missed ? 'bad' : '') +
      stat('No contact', UI.fmtNum(cold), cold ? 'warn' : '') +
      stat('Conv. rate', UI.fmtPct(p.conversion_rate)) + '</div>' +
      '<div class="panel-note">' + UI.fmtNum(open) + ' still open &middot; ' +
      (avg === null ? 'no contact timing yet' : UI.fmtNum(Math.round(avg)) + ' min avg to first contact') + '.</div>' +
      '<div class="action-row">' +
      '<button type="button" class="btn-sm" data-leads="' + r.id + '">View leads</button>' +
      (missed ? '<button type="button" class="btn-sm" data-missed="' + r.id + '">Missed follow-ups</button>' : '') +
      '</div></div>';
  }

  async function toggle(id, button) {
    const next = button.classList.contains('on') ? 'false' : 'true';
    await C.action(button, async () => {
      const res = await API.patch('/admin/rms/' + id + '/auto-assign', undefined, { enabled: next });
      if (!ctx.isActive()) return;
      button.classList.toggle('on', res.auto_assign);
      button.textContent = res.auto_assign ? 'ON' : 'OFF';
      button.title = res.auto_assign ? 'Receiving new leads' : 'Not receiving new leads';
    });
  }

  async function loadRms() {
    const box = pick('#rmBox');
    box.innerHTML = '<div class="panel-note">Loading RMs...</div>';
    try {
      const [people, perf] = await Promise.all([API.get('/admin/rms'), API.get('/admin/reports/rm-performance')]);
      if (!ctx.isActive()) return;
      rms = people;
      stats = Object.fromEntries(perf.map((p) => [String(p.rm_id), p]));
    } catch (e) {
      if (ctx.isActive()) box.innerHTML = '<div class="exception-panel"><h4>Could not load the team</h4><div>' + UI.esc(e.message) + '</div></div>';
      return;
    }
    if (!rms.length) {
      pick('#rmCount').textContent = '0 RMs';
      box.innerHTML = '<div class="empty-state"><div class="es-title">No RMs seeded</div>' +
        'Create the RM users in the database, then reload this page.</div>';
      return;
    }
    box.innerHTML = rmSummary() + '<div class="rm-grid">' + rms.map(rmCard).join('') + '</div>';
    pick('#rmCount').textContent = rms.length + ' RM' + (rms.length === 1 ? '' : 's') + ' · ' +
      rms.filter((r) => r.auto_assign).length + ' receiving new leads';
    UI.enter(box.querySelectorAll('.rm-card'), { y: 8, stagger: 0.03 });
  }

  /* ---------- tables ---------- */
  function auditRow(h) {
    return '<tr><td>' + when(h.created_at) + '</td><td>' + UI.esc(h.lead_code || '-') + '</td>' +
      '<td><span class="cell-cut">' + UI.esc(h.user_name) + '</span></td>' +
      '<td><span class="badge badge-executed">' + UI.esc(h.action) + '</span></td>' +
      '<td>' + UI.esc(h.field || '-') + '</td>' +
      '<td title="' + UI.esc(h.old_value === null || h.old_value === undefined ? '' : h.old_value) + '">' + UI.esc(short(h.old_value, 28)) + '</td>' +
      '<td title="' + UI.esc(h.new_value === null || h.new_value === undefined ? '' : h.new_value) + '">' + UI.esc(short(h.new_value, 28)) + '</td></tr>';
  }

  const STATUS_CLASS = { 200: 'badge-active', 201: 'badge-active', 400: 'badge-near-expiry', 401: 'badge-rejected', 403: 'badge-rejected', 404: 'badge-rejected', 422: 'badge-rejected' };
  function apiRow(r) {
    return '<tr><td>' + when(r.created_at) + '</td><td>' + UI.esc(r.method) + '</td>' +
      '<td><span class="cell-cut" title="' + UI.esc(r.endpoint) + '">' + UI.esc(r.endpoint) + '</span></td>' +
      '<td><span class="badge ' + (STATUS_CLASS[r.status_code] || 'badge-pending') + '">' + UI.esc(r.status_code) + '</span></td>' +
      '<td>' + UI.esc(r.ip || '-') + '</td></tr>';
  }

  function failRow(r) {
    return '<tr><td>' + when(r.created_at) + '</td><td><span class="badge badge-rejected">' + UI.esc(r.channel) + '</span></td>' +
      '<td title="' + UI.esc(r.payload || '') + '"><span class="cell-cut">' + UI.esc(short(r.payload, 40)) + '</span></td>' +
      '<td title="' + UI.esc(r.error || '') + '"><span class="cell-cut">' + UI.esc(short(r.error, 40)) + '</span></td></tr>';
  }

  async function loadAudit() {
    const mine = ++seq;
    pick('#auditBody').innerHTML = '<tr><td colspan="7">Loading...</td></tr>';
    let data;
    try { data = await API.get('/admin/audit-log', { page, limit: AUDIT_LIMIT }); }
    catch (e) {
      if (ctx.isActive() && mine === seq) pick('#auditBody').innerHTML = '<tr><td colspan="7">' + UI.esc(e.message) + '</td></tr>';
      return;
    }
    if (!ctx.isActive() || mine !== seq) return;
    total = data.total;
    pick('#auditBody').innerHTML = data.items.length ? data.items.map(auditRow).join('')
      : '<tr><td class="cell-wide" colspan="7">Nothing has changed yet.</td></tr>';
    const pages = Math.max(1, Math.ceil(total / AUDIT_LIMIT));
    pick('#auditPager').innerHTML =
      '<button type="button" class="btn-sm" data-ap="prev"' + (data.page <= 1 ? ' disabled' : '') + '>&larr;</button>' +
      '<span class="toolbar-info">Page ' + data.page + ' of ' + pages + ' &middot; ' + total + ' recorded changes</span>' +
      '<button type="button" class="btn-sm" data-ap="next"' + (data.page >= pages ? ' disabled' : '') + '>&rarr;</button>';
    pick('#count-auditBody').textContent = total + ' changes';
  }

  async function loadSide(path, tbody, cols, rowFn, empty) {
    const body = pick('#' + tbody);
    try {
      const rows = await API.get(path, { limit: 50 });
      if (!ctx.isActive()) return;
      body.innerHTML = rows.length ? rows.map(rowFn).join('') : '<tr><td class="cell-wide" colspan="' + cols + '">' + empty + '</td></tr>';
      pick('#count-' + tbody).textContent = rows.length + ' row' + (rows.length === 1 ? '' : 's');
    } catch (e) {
      if (ctx.isActive()) body.innerHTML = '<tr><td colspan="' + cols + '">' + UI.esc(e.message) + '</td></tr>';
    }
  }

  function card(title, tbody, head, footer) {
    return '<div class="table-card panel"><div class="panel-body">' +
      '<div class="section-label">' + title + '<span class="label-badge" id="count-' + tbody + '">--</span></div>' +
      '<div class="table-wrap"><table><thead><tr>' + head + '</tr></thead>' +
      '<tbody id="' + tbody + '"></tbody></table></div>' + (footer || '') + '</div></div>';
  }

  async function load() {
    const stamp = pick('#logStamp');
    if (stamp) stamp.textContent = 'loading';
    await Promise.all([
      loadRms(),
      loadAudit(),
      loadSide('/admin/api-logs', 'apiBody', 5, apiRow, 'No API calls logged yet.'),
      loadSide('/admin/failed-integrations', 'failBody', 4, failRow, 'No failed webhooks.'),
    ]);
    if (ctx.isActive() && stamp) {
      stamp.textContent = total + ' audit rows · updated ' +
        new Date().toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit' });
    }
  }

  return {
    async mount(root, c) {
      ctx = c;
      section = root;
      page = 1;
      total = 0;
      root.innerHTML =
        '<div class="page-head"><div><div class="page-title">Logs</div>' +
        '<div class="page-sub">Append-only history: who changed what, every intake call, every rejected webhook &middot; ' +
        '<span id="logStamp">loading</span></div></div></div>' +
        '<div class="section-label">Relationship managers<span class="label-badge" id="rmCount">--</span></div>' +
        '<div id="rmBox"></div>' +
        card('Audit trail', 'auditBody',
          '<th>When</th><th>Lead</th><th>By</th><th>Action</th><th>Field</th><th>Old value</th><th>New value</th>',
          '<div class="download-bar"><span id="auditPager" class="pager inline"></span>' +
          '<span class="download-btns"><button type="button" class="btn-sm" id="btnRefresh">Reload</button></span></div>') +
        card('Intake API calls', 'apiBody',
          '<th>When</th><th>Method</th><th>Endpoint</th><th>Status</th><th>IP</th>') +
        card('Failed integrations', 'failBody',
          '<th>When</th><th>Channel</th><th>Payload</th><th>Error</th>');

      pick('#rmBox').addEventListener('click', (e) => {
        const b = e.target.closest('[data-toggle]');
        if (b && !b.disabled) { toggle(b.dataset.toggle, b); return; }
        const l = e.target.closest('[data-leads],[data-missed]');
        if (!l) return;
        CRM.leadsFilter = l.dataset.missed
          ? { owner_id: String(l.dataset.missed), followup: 'missed', status: '', page: 1 }
          : { owner_id: String(l.dataset.leads), followup: '', status: '', page: 1 };
        location.hash = '#/leads';
      });
      pick('#auditPager').addEventListener('click', (e) => {
        const b = e.target.closest('[data-ap]');
        if (!b || b.disabled) return;
        page = Math.max(1, page + (b.dataset.ap === 'next' ? 1 : -1));
        loadAudit();
      });
      pick('#btnRefresh').addEventListener('click', load);
      await load();
    },
    unmount() { seq++; section = null; rms = []; stats = {}; },
  };
})());
