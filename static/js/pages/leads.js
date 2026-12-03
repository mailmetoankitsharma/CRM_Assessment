/* Leads list: stage chips, filters, sortable table, right-hand rail, pagination, add lead, CSV export. */
CRM.register('leads', (() => {
  const LIMIT = 25;
  let ctx = null, section = null, seq = 0, timer = null, rms = {}, summary = null;
  let q = { page: 1, search: '', status: '', source: '', campaign: '', owner_id: '',
            date_from: '', date_to: '', followup: '', sort_by: 'created_at', order: 'desc' };

  const admin = () => ctx.user.role === 'admin';
  const pick = (sel) => section.querySelector(sel);
  const rows = () => pick('#rows');

  /* the filters the export endpoint understands too */
  function currentFilters() {
    return { search: q.search, status: q.status, source: q.source, campaign: q.campaign,
             owner_id: q.owner_id, date_from: q.date_from, date_to: q.date_to, followup: q.followup };
  }

  const activeCount = () => Object.keys(q).filter((k) => k !== 'page' && k !== 'sort_by' && k !== 'order' && q[k] !== '').length;

  function controls() {
    return '<div class="toolbar">' +
      '<div class="toolbar-search"><input id="fSearch" type="text" placeholder="Name, mobile, email, lead code" value="' + UI.esc(q.search) + '"></div>' +
      '<select id="fSource" class="toolbar-select">' + C.options(C.SOURCES, q.source, 'All sources') + '</select>' +
      '<select id="fFollowup" class="toolbar-select">' + C.options(['missed', 'today', 'upcoming'], q.followup, 'Any follow-up') + '</select>' +
      (admin() ? '<select id="fOwner" class="toolbar-select"></select>' : '') +
      '<input id="fCampaign" class="toolbar-select" type="text" placeholder="Campaign" value="' + UI.esc(q.campaign) + '">' +
      '<input id="fFrom" class="toolbar-select" type="date" value="' + UI.esc(q.date_from) + '" title="Created from">' +
      '<input id="fTo" class="toolbar-select" type="date" value="' + UI.esc(q.date_to) + '" title="Created to">' +
      '<button type="button" class="btn-sm" id="btnClear">Clear</button>' +
      '</div>';
  }

  function headHtml() {
    const th = (label, col) => {
      if (!col) return '<th>' + label + '</th>';
      const on = q.sort_by === col;
      return '<th data-sort="' + col + '"' + (on ? ' class="sorted"' : '') + '>' + label +
        '<span class="sort-icon">' + (on ? (q.order === 'asc' ? '\u25b2' : '\u25bc') : '\u25b5') + '</span></th>';
    };
    return '<tr>' + th('Lead', 'name') + th('Contact') + th('Source') + th('Status', 'status') +
      (admin() ? th('RM') : '') + th('Created', 'created_at') + th('Next follow-up') + '</tr>';
  }

  const timeOnly = (v) => {
    const d = UI.parseDate(v);
    return d ? d.toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit' }) : '-';
  };

  function rowHtml(l) {
    return '<tr data-id="' + l.id + '">' +
      '<td><span class="cell-main">' + UI.esc(l.name) + '</span>' +
      '<span class="cell-meta">' + UI.esc(l.lead_code) + '</span></td>' +
      '<td><span class="cell-cut">' + UI.esc(l.mobile) + '</span>' +
      '<span class="cell-meta cell-cut" title="' + UI.esc(l.email || '') + '">' + UI.esc(l.email || 'no email') + '</span></td>' +
      '<td><span class="cell-sub">' + UI.esc(l.source) + '</span>' +
      '<span class="cell-meta cell-cut" title="' + UI.esc(l.campaign || '') + '">' + UI.esc(l.campaign || '-') + '</span></td>' +
      '<td>' + UI.badge(l.status) + (l.lost_reason ? '<span class="cell-meta">' + UI.esc(l.lost_reason) + '</span>' : '') + '</td>' +
      (admin() ? '<td>' + UI.esc(rms[l.owner_id] || (l.owner_id ? 'RM #' + l.owner_id : 'Unassigned')) + '</td>' : '') +
      '<td><span class="cell-cut">' + UI.fmtDate(l.created_at) + '</span>' +
      '<span class="cell-meta">' + timeOnly(l.created_at) + '</span></td>' +
      '<td>' + (l.next_followup ? UI.fmtDateTime(l.next_followup) : '<span class="cell-meta">-</span>') + '</td>' +
      '</tr>';
  }

  function renderPager(data) {
    const pages = Math.max(1, Math.ceil(data.total / data.limit));
    pick('#pageInfo').innerHTML = 'Page <b>' + data.page + '</b> of ' + pages + ' &middot; ' +
      data.total + (data.total === 1 ? ' lead' : ' leads') +
      (activeCount() ? ' &middot; ' + activeCount() + ' filter' + (activeCount() === 1 ? '' : 's') + ' on' : '');
    pick('#btnPrev').disabled = data.page <= 1;
    pick('#btnNext').disabled = data.page >= pages;
  }

  function setCount(text) {
    const el = pick('#leadCount');
    if (el) el.textContent = text;
  }

  async function load() {
    const mine = ++seq;
    rows().innerHTML = '<tr><td class="cell-wide">Loading leads...</td></tr>';
    let data;
    try {
      data = await API.get('/leads', Object.assign(currentFilters(),
        { page: q.page, limit: LIMIT, sort_by: q.sort_by, order: q.order }));
    } catch (e) {
      if (!ctx.isActive() || mine !== seq) return;
      rows().innerHTML = '<tr><td class="cell-wide">' + UI.esc(e.message) + '</td></tr>';
      setCount('Error');
      pick('#pageInfo').textContent = 'Could not load this page';
      return;
    }
    if (!ctx.isActive() || mine !== seq) return;   /* a later request already answered */
    rows().innerHTML = data.items.length ? data.items.map(rowHtml).join('')
      : '<tr><td class="cell-wide">No leads match these filters. <button type="button" class="btn-sm" id="clearInline">Clear all filters</button></td></tr>';
    setCount(data.total + (data.total === 1 ? ' lead' : ' leads'));
    renderPager(data);
    UI.enter(rows().querySelectorAll('tr'), { y: 6, stagger: 0.012 });
  }

  function goPage(delta) {
    q.page = Math.max(1, q.page + delta);
    load();
  }

  /* name/value rows with no meter behind them */
  function lines(rows_) {
    if (!rows_.length) return '<div class="panel-note">Nothing to show yet.</div>';
    return '<div class="line-list">' + rows_.map((r) =>
      '<div class="line-row"><span class="line-name" title="' + UI.esc(r.name) + '">' + UI.esc(r.name) + '</span>' +
      '<span class="line-val">' + UI.esc(r.value) +
      (r.sub ? '<span class="lv-sub">' + UI.esc(r.sub) + '</span>' : '') + '</span></div>').join('') + '</div>';
  }

  function rail() {
    if (!summary) return '<div class="table-card panel"><div class="panel-note">Summary could not load.</div></div>';
    const stages = Object.keys(summary.by_status);
    const f = summary.followups;
    let html = '<div class="table-card panel"><div class="section-label">Pipeline<span class="label-badge">' +
      UI.fmtNum(summary.total_leads) + ' ' + (admin() ? 'leads' : 'mine') + '</span></div>' +
      lines(stages.map((s) => ({ name: s, value: UI.fmtNum(summary.by_status[s]) }))) + '</div>';
    if (admin()) {
      const src = summary.by_source || [];
      html += '<div class="table-card panel"><div class="section-label">By source<span class="label-badge">leads / conv</span></div>' +
        lines(src.map((r) => ({ name: r.name, value: r.leads, sub: UI.fmtPct(r.conversion_rate) }))) + '</div>';
    }
    html += '<div class="table-card panel"><div class="section-label">Follow-ups<span class="label-badge">' +
      UI.fmtNum(f.pending) + ' pending</span></div><div class="stat-grid">' +
      '<div class="stat"><div class="sl">Missed</div><div class="sv' + (f.missed ? ' bad' : '') + '">' + UI.fmtNum(f.missed) + '</div></div>' +
      '<div class="stat"><div class="sl">Today</div><div class="sv warn">' + UI.fmtNum(f.today) + '</div></div>' +
      '<div class="stat"><div class="sl">Upcoming</div><div class="sv good">' + UI.fmtNum(f.upcoming) + '</div></div>' +
      '</div><div class="panel-note">' + UI.fmtNum(summary.converted) + ' converted &middot; ' +
      UI.fmtPct(summary.conversion_rate) + ' conversion &middot; ' + UI.fmtMoney(summary.total_deal_value) + ' booked.</div></div>';
    return html;
  }

  function paintChips() {
    const box = pick('#chips');
    if (!box) return;
    const cell = (label, value) =>
      '<button type="button" class="chip' + (q.status === value ? ' on' : '') + '" data-status="' + UI.esc(value) + '"' +
      (summary ? ' title="Count across ' + (admin() ? 'all leads' : 'your leads') + ', other filters ignored"' : '') + '>' +
      label + '<b>' + UI.fmtNum(!summary ? '-' : (value ? (summary.by_status[value] || 0) : summary.total_leads)) + '</b></button>';
    box.innerHTML = cell('All stages', '') + C.STAGES.map((s) => cell(s, s)).join('');
  }

  function wire() {
    const filter = (id, key, debounced) => {
      const el = pick('#' + id);
      if (!el) return;
      el.addEventListener(debounced ? 'input' : 'change', () => {
        q[key] = el.value.trim();
        q.page = 1;
        clearTimeout(timer);
        if (debounced) timer = setTimeout(load, 300);
        else load();
      });
    };
    filter('fSearch', 'search', true);
    filter('fSource', 'source');
    filter('fFollowup', 'followup');
    filter('fOwner', 'owner_id');
    filter('fCampaign', 'campaign');
    filter('fFrom', 'date_from');
    filter('fTo', 'date_to');

    const clear = () => {
      q.page = 1; q.search = ''; q.status = ''; q.source = ''; q.campaign = '';
      q.owner_id = ''; q.date_from = ''; q.date_to = ''; q.followup = '';
      ['fSearch', 'fCampaign', 'fFrom', 'fTo'].forEach((id) => { const e = pick('#' + id); if (e) e.value = ''; });
      ['fSource', 'fFollowup', 'fOwner'].forEach((id) => { const e = pick('#' + id); if (e) e.value = ''; });
      paintChips();
      load();
    };
    pick('#btnClear').addEventListener('click', clear);

    pick('#chips').addEventListener('click', (e) => {
      const c = e.target.closest('[data-status]');
      if (!c) return;
      q.status = c.dataset.status;
      q.page = 1;
      paintChips();
      load();
    });

    pick('#head').addEventListener('click', (e) => {
      const th = e.target.closest('th[data-sort]');
      if (!th) return;
      const col = th.dataset.sort;
      if (q.sort_by === col) q.order = q.order === 'asc' ? 'desc' : 'asc';
      else { q.sort_by = col; q.order = col === 'created_at' ? 'desc' : 'asc'; }
      q.page = 1;
      pick('#head').innerHTML = headHtml();
      load();
    });

    rows().addEventListener('click', (e) => {
      if (e.target.id === 'clearInline') { clear(); return; }
      const tr = e.target.closest('tr[data-id]');
      if (tr) location.hash = '#/leads/' + tr.dataset.id;
    });

    pick('#btnPrev').addEventListener('click', () => goPage(-1));
    pick('#btnNext').addEventListener('click', () => goPage(1));

    const addBtn = pick('#btnAdd');
    if (addBtn) addBtn.addEventListener('click', () => { pick('#addModal').classList.add('open'); pick('#addForm [name="name"]').focus(); });
    const exportBtn = pick('#btnExport');
    if (exportBtn) exportBtn.addEventListener('click', async (e) => {
      const b = e.currentTarget;
      b.disabled = true;
      try { await API.download('/admin/leads/export', currentFilters(), 'leads.csv'); }
      catch (err) { UI.toast('error', 'Export failed', err.message); }
      finally { b.disabled = false; }
    });
    const form = pick('#addForm');
    if (form) {
      form.addEventListener('submit', async (e) => {
        e.preventDefault();
        const field = (n) => form.querySelector('[name="' + n + '"]').value.trim();
        const body = {
          name: field('name'),
          mobile: field('mobile'),
          email: field('email') || null,
          source: field('source'),
          campaign: field('campaign') || null,
        };
        await C.action(form.querySelector('#addSubmit'), () => API.post('/leads', body), async () => {
          pick('#addModal').classList.remove('open');
          form.reset();
          q.page = 1;
          await Promise.all([load(), refreshSummary()]);
        });
      });
      form.querySelector('#addCancel').addEventListener('click', () => { pick('#addModal').classList.remove('open'); form.reset(); });
      pick('#addModal').addEventListener('click', (e) => { if (e.target.id === 'addModal') { pick('#addModal').classList.remove('open'); form.reset(); } });
    }
  }

  async function refreshSummary() {
    try {
      summary = await API.get(admin() ? '/admin/dashboard' : '/dashboard');
    } catch (e) {
      summary = null;
      return;
    }
    if (!ctx.isActive()) return;
    paintChips();
    pick('#rail').innerHTML = rail();
  }

  return {
    async mount(root, c) {
      ctx = c;
      section = root;
      /* another page can pre-set filters (RM cards on Logs, RM bars on the dashboard) before jumping here */
      const hand = CRM.leadsFilter;
      if (hand) {
        CRM.leadsFilter = null;
        Object.keys(hand).forEach((k) => { if (k in q) q[k] = hand[k]; });
        q.page = 1;
      }
      const isAdmin = ctx.user.role === 'admin';
      root.innerHTML =
        '<div class="page-head"><div><div class="page-title">Leads</div>' +
        '<div class="page-sub"><span id="leadCount">loading</span> &middot; showing ' + LIMIT +
        ' per page &middot; ' + (isAdmin ? 'every lead in the system' : 'your own leads only') + '</div></div>' +
        (isAdmin ? '<div class="page-actions"><button type="button" class="btn-sm" id="btnAdd">+ Add lead</button></div>' : '') +
        '</div>' +
        '<div class="chips" id="chips"></div>' +
        controls() +
        '<div class="table-card panel"><div class="panel-body"><div class="table-wrap">' +
        '<table><thead id="head">' + headHtml() + '</thead><tbody id="rows" class="rows-click"></tbody></table>' +
        '</div><div class="download-bar"><span class="info" id="pageInfo">Loading...</span>' +
        '<span class="download-btns">' +
        '<button type="button" class="btn-sm" id="btnPrev">&larr;</button>' +
        '<button type="button" class="btn-sm" id="btnNext">&rarr;</button>' +
        (isAdmin ? '<button type="button" class="btn-download" id="btnExport">Export CSV</button>' : '') +
        '</span></div></div></div>' +
        '<div class="grid-3" id="rail"><div class="table-card panel"><div class="panel-note">Loading summary...</div></div></div>' +
        (isAdmin ?
          '<div class="modal-overlay" id="addModal"><form class="modal" id="addForm" novalidate>' +
          '<div class="modal-header"><h3>Add lead</h3><p>Manual entry by admin</p></div>' +
          '<div class="modal-grid">' +
          '<div class="modal-field"><label>Name</label><input name="name" type="text" maxlength="120" required></div>' +
          '<div class="modal-field"><label>Mobile</label><input name="mobile" type="text" maxlength="20" required></div>' +
          '<div class="modal-field"><label>Email</label><input name="email" type="email" maxlength="120"></div>' +
          '<div class="modal-field"><label>Source</label><select name="source">' + C.options(C.SOURCES, 'Manual') + '</select></div>' +
          '<div class="modal-field full"><label>Campaign</label><input name="campaign" type="text" maxlength="120"></div>' +
          '</div>' +
          '<div class="modal-footer"><button type="button" class="btn-modal-cancel" id="addCancel">Cancel</button>' +
          '<button type="submit" class="btn-modal-submit" id="addSubmit">Save lead</button></div>' +
          '</form></div>'
          : '');

      if (isAdmin) {
        try { rms = await C.rmNames(ctx.user); } catch (e) { rms = {}; }
        if (!ctx.isActive()) return;
        const owner = pick('#fOwner');
        owner.innerHTML = C.options([], q.owner_id, 'All RMs') +
          Object.keys(rms).map((id) => '<option value="' + UI.esc(id) + '"' + (id === q.owner_id ? ' selected' : '') + '>' + UI.esc(rms[id]) + '</option>').join('');
      }

      wire();
      paintChips();
      await Promise.all([load(), refreshSummary()]);
    },
    unmount() {
      clearTimeout(timer);
      seq++;                     /* drop any response that is still in flight */
      summary = null;
    },
  };
})());
