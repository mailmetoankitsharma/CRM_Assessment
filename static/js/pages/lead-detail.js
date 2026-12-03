/* Lead detail: facts, stage change, follow-up, activities and audit history. */
CRM.register('lead-detail', (() => {
  const ACT_LIMIT = 10;
  let ctx = null, section = null, lead = null, actPage = 1, actTotal = 0, rms = {};

  const pick = (sel) => section.querySelector(sel);
  const admin = () => ctx.user.role === 'admin';
  const closed = () => lead && (lead.status === 'Converted' || lead.status === 'Lost');
  const rmName = (id) => rms[id] || (id ? 'RM #' + id : 'Unassigned');
  const canAct = () => admin() || !closed();

  function contactGap() {
    const a = UI.parseDate(lead.created_at), b = UI.parseDate(lead.contacted_at);
    if (!a || !b) return '-';
    const mins = (b - a) / 60000;
    return mins < 60 ? Math.round(mins) + ' min' : (mins / 60).toFixed(1) + ' hr';
  }

  function facts() {
    const cell = (k, v) => '<div class="field"><div class="fk">' + k + '</div><div class="fv">' + v + '</div></div>';
    return '<div class="table-card panel"><div class="panel-body"><div class="section-label">Lead details' +
      '<span class="label-badge">' + UI.esc(lead.source) + '</span></div><div class="field-grid">' +
      cell('Mobile', UI.esc(lead.mobile)) +
      cell('Email', UI.esc(lead.email || '-')) +
      cell('Source', UI.esc(lead.source)) +
      cell('Campaign', UI.esc(lead.campaign || '-')) +
      cell('Owner', admin() ? UI.esc(rmName(lead.owner_id)) : 'You') +
      cell('Created', UI.fmtDateTime(lead.created_at)) +
      cell('Contacted', lead.contacted_at ? UI.fmtDateTime(lead.contacted_at) : 'Not contacted') +
      cell('Time to contact', contactGap()) +
      cell('Deal value', lead.deal_value ? UI.fmtMoney(lead.deal_value) : '-') +
      cell('Converted on', lead.converted_at ? UI.fmtDateTime(lead.converted_at) : '-') +
      cell('Lost reason', UI.esc(lead.lost_reason || '-')) +
      cell('Next follow-up', lead.next_followup ? UI.fmtDateTime(lead.next_followup) : '-') +
      '</div></div></div>';
  }

  /* ---------- status ---------- */
  function statusPanel() {
    const stages = C.STAGES.filter((s) => s !== 'New Lead');
    const locked = !canAct();
    return '<div class="table-card panel"><div class="panel-body">' +
      '<div class="section-label">Change stage</div>' +
      '<div class="action-row">' +
      '<select id="stStage" class="toolbar-select"' + (locked ? ' disabled' : '') + '>' +
      C.options(stages, '', 'Choose stage') + '</select>' +
      '<select id="stLost" class="toolbar-select" hidden>' + C.options(C.LOST, '', 'Lost reason') + '</select>' +
      '<input id="stValue" class="toolbar-select" type="number" min="1" step="0.01" placeholder="Deal value" style="max-width:150px" hidden>' +
      '<button type="button" class="btn-execute" id="stSave"' + (locked ? ' disabled' : '') + '>Save stage</button>' +
      '</div>' +
      '<div class="panel-note">Current stage: ' + UI.esc(lead.status) +
      (closed() && !admin() ? ' &middot; only an admin can change a closed lead.' : '.') + '</div>' +
      '</div></div>';
  }

  async function saveStatus() {
    const status = pick('#stStage').value;
    if (!status) { UI.toast('warning', 'Pick a stage first'); return; }
    const body = { status };
    if (status === 'Lost') body.lost_reason = pick('#stLost').value;
    if (status === 'Converted') body.deal_value = Number(pick('#stValue').value);
    await C.action(pick('#stSave'), () => API.patch('/leads/' + lead.id + '/status', body), reload);
  }

  /* ---------- follow-up ---------- */
  function followupPanel() {
    const locked = !canAct();
    const min = new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 16);
    return '<div class="table-card panel"><div class="panel-body">' +
      '<div class="section-label">Follow-up reminder</div>' +
      '<div class="action-row">' +
      '<input id="fuWhen" class="toolbar-select" type="datetime-local" min="' + min + '"' + (locked ? ' disabled' : '') + '>' +
      '<button type="button" class="btn-sm" id="fuSave"' + (locked ? ' disabled' : '') + '>Set follow-up</button>' +
      '<button type="button" class="btn-sm" id="fuClear"' + (locked || !lead.next_followup ? ' disabled' : '') + '>Clear</button>' +
      '</div>' +
      '<div class="panel-note">Current: ' + (lead.next_followup ? UI.fmtDateTime(lead.next_followup) : 'none') +
      ' &middot; must be in the future.</div>' +
      '</div></div>';
  }

  async function setFollowup(nullOut) {
    const value = nullOut ? null : C.toIso(pick('#fuWhen').value);
    if (!nullOut && !value) { UI.toast('warning', 'Pick a date and time'); return; }
    await C.action(pick(nullOut ? '#fuClear' : '#fuSave'),
      () => API.patch('/leads/' + lead.id + '/followup', { next_followup: value }), reload);
  }

  /* ---------- activities ---------- */
  function activityPanel() {
    return '<div class="table-card panel"><div class="panel-body">' +
      '<div class="section-label">Activity log</div>' +
      '<div class="action-row">' +
      '<select id="acType" class="toolbar-select">' + C.options(['note', 'call', 'meeting'], 'note') + '</select>' +
      '<input id="acText" class="toolbar-select grow" type="text" maxlength="2000" placeholder="What happened?">' +
      '<button type="button" class="btn-sm" id="acAdd">Add</button>' +
      '</div>' +
      '<div id="acList" class="mini-list"></div>' +
      '<div class="pager" id="acPager"></div>' +
      '</div></div>';
  }

  async function loadActivities() {
    let data;
    try {
      data = await API.get('/leads/' + lead.id + '/activities', { page: actPage, limit: ACT_LIMIT });
    } catch (e) {
      if (!ctx.isActive()) return;
      pick('#acList').innerHTML = '<div class="panel-note">' + UI.esc(e.message) + '</div>';
      return;
    }
    if (!ctx.isActive()) return;
    actTotal = data.total;
    pick('#acList').innerHTML = data.items.length ? data.items.map((a) =>
      '<div class="mini-item"><span class="badge badge-sent">' + UI.esc(a.type) + '</span>' +
      '<div class="mi-body"><div>' + UI.esc(a.text) + '</div>' +
      '<div class="mi-meta">' + UI.esc(a.user_name || 'Unknown') + ' &middot; ' + UI.fmtDateTime(a.created_at) + '</div></div></div>')
      .join('') : '<div class="panel-note">No activity yet.</div>';
    renderActPager();
  }

  function renderActPager() {
    const pages = Math.max(1, Math.ceil(actTotal / ACT_LIMIT));
    pick('#acPager').innerHTML = actTotal > ACT_LIMIT
      ? '<button type="button" class="btn-sm" data-ap="prev"' + (actPage <= 1 ? ' disabled' : '') + '>&larr;</button>' +
        '<span class="toolbar-info">' + actPage + ' / ' + pages + ' of ' + actTotal + '</span>' +
        '<button type="button" class="btn-sm" data-ap="next"' + (actPage >= pages ? ' disabled' : '') + '>&rarr;</button>'
      : '';
  }

  async function addActivity() {
    const text = pick('#acText').value.trim();
    if (!text) { UI.toast('warning', 'Write something first'); return; }
    const type = pick('#acType').value;
    await C.action(pick('#acAdd'), async () => {
      await API.post('/leads/' + lead.id + '/activities', { type, text });
      pick('#acText').value = '';
      actPage = 1;
      await loadActivities();
    });
  }

  /* ---------- history ---------- */
  function historyCell(h) {
    const show = (v) => {
      if (v === null || v === undefined || v === '') return '-';
      if (h.field === 'owner_id') return UI.esc(rmName(Number(v)));
      return UI.esc(v);
    };
    return '<tr><td>' + UI.fmtDateTime(h.created_at) + '</td><td>' + UI.esc(h.user_name) + '</td>' +
      '<td>' + UI.esc(h.action) + '</td><td>' + UI.esc(h.field || '-') + '</td>' +
      '<td>' + show(h.old_value) + '</td><td>' + show(h.new_value) + '</td></tr>';
  }

  async function loadHistory() {
    let rows;
    try { rows = await API.get('/leads/' + lead.id + '/history'); }
    catch (e) {
      if (!ctx.isActive()) return;
      pick('#histBody').innerHTML = '<tr><td colspan="6">' + UI.esc(e.message) + '</td></tr>';
      return;
    }
    if (!ctx.isActive()) return;
    pick('#histBody').innerHTML = rows.length ? rows.map(historyCell).join('')
      : '<tr><td colspan="6">No changes recorded yet.</td></tr>';
  }

  /* ---------- admin tools ---------- */
  function adminPanel() {
    return '<div class="table-card panel"><div class="panel-body">' +
      '<div class="section-label">Admin</div>' +
      '<div class="field-grid">' +
      '<div class="field"><div class="fk">Name</div><input class="toolbar-select" id="edName" type="text" maxlength="120" value="' + UI.esc(lead.name) + '"></div>' +
      '<div class="field"><div class="fk">Mobile</div><input class="toolbar-select" id="edMobile" type="text" maxlength="20" value="' + UI.esc(lead.mobile) + '"></div>' +
      '<div class="field"><div class="fk">Email</div><input class="toolbar-select" id="edEmail" type="email" maxlength="120" value="' + UI.esc(lead.email || '') + '"></div>' +
      '<div class="field"><div class="fk">Source</div><select class="toolbar-select" id="edSource">' + C.options(C.SOURCES, lead.source) + '</select></div>' +
      '<div class="field"><div class="fk">Campaign</div><input class="toolbar-select" id="edCampaign" type="text" maxlength="120" value="' + UI.esc(lead.campaign || '') + '"></div>' +
      '</div>' +
      '<div class="action-row"><button type="button" class="btn-sm" id="edSave">Save details</button></div>' +
      '<div class="action-row">' +
      '<select id="asOwner" class="toolbar-select"></select>' +
      '<button type="button" class="btn-sm" id="asSave">Assign</button>' +
      '<button type="button" class="btn-sm danger" id="dlLead">Delete lead</button>' +
      '</div>' +
      '</div></div>';
  }

  async function saveDetails() {
    const get = (id) => pick('#' + id).value.trim();
    const body = { name: get('edName'), mobile: get('edMobile'), email: get('edEmail') || null,
                   source: get('edSource'), campaign: get('edCampaign') || null };
    await C.action(pick('#edSave'), () => API.patch('/leads/' + lead.id, body), reload);
  }

  async function assign() {
    const id = Number(pick('#asOwner').value);
    if (!id) { UI.toast('warning', 'Pick an RM'); return; }
    await C.action(pick('#asSave'), () => API.patch('/leads/' + lead.id + '/assign', { owner_id: id }), reload);
  }

  async function removeLead() {
    if (!window.confirm('Delete ' + lead.lead_code + ' (' + lead.name + ')? This cannot be undone.')) return;
    const b = pick('#dlLead');
    b.disabled = true;
    try {
      await API.del('/leads/' + lead.id);
      UI.toast('success', 'Lead deleted');
      location.hash = '#/leads';
    } catch (e) {
      UI.toast('error', 'Failed', e.message);
      b.disabled = false;
    }
  }

  function historyPanel() {
    return '<div class="table-card panel"><div class="panel-body">' +
      '<div class="section-label">Audit history<span class="label-badge">every change</span></div>' +
      '<div class="table-wrap hist">' +
      '<table><thead><tr><th>When</th><th>By</th><th>Action</th><th>Field</th><th>Old</th><th>New</th></tr></thead>' +
      '<tbody id="histBody"><tr><td colspan="6">Loading...</td></tr></tbody></table>' +
      '</div></div></div>';
  }

  /* ---------- shell ---------- */
  function layout() {
    return '<div class="page-head"><div><div class="page-title" id="ldTitle">Lead</div>' +
      '<div class="page-sub" id="ldMeta">loading</div></div>' +
      '<div class="page-actions"><span id="ldBadge"></span>' +
      '<button type="button" class="btn-sm" id="back">&larr; All leads</button></div></div>' +
      '<div id="ldBody"><div class="panel-note">Loading lead...</div></div>';
  }

  function paint() {
    pick('#ldTitle').textContent = lead.name;
    pick('#ldMeta').textContent = lead.lead_code + ' · ' + lead.source + ' · created ' + UI.fmtDateTime(lead.created_at);
    pick('#ldBadge').innerHTML = UI.badge(lead.status);
    pick('#ldBody').innerHTML =
      '<div class="cols"><div>' + facts() + '</div><div>' + statusPanel() + followupPanel() + '</div></div>' +
      '<div class="cols-even">' + activityPanel() + historyPanel() + '</div>' +
      (admin() ? adminPanel() : '');
    wireBody();
  }

  function wireBody() {
    pick('#stStage').addEventListener('change', (e) => {
      pick('#stLost').hidden = e.target.value !== 'Lost';
      pick('#stValue').hidden = e.target.value !== 'Converted';
    });
    pick('#stSave').addEventListener('click', saveStatus);
    pick('#fuSave').addEventListener('click', () => setFollowup(false));
    pick('#fuClear').addEventListener('click', () => setFollowup(true));
    pick('#acAdd').addEventListener('click', addActivity);
    pick('#acText').addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); addActivity(); } });
    pick('#acPager').addEventListener('click', (e) => {
      const b = e.target.closest('[data-ap]');
      if (!b || b.disabled) return;
      actPage = Math.max(1, actPage + (b.dataset.ap === 'next' ? 1 : -1));
      loadActivities();
    });
    if (admin()) {
      const sel = pick('#asOwner');
      sel.innerHTML = '<option value="">Choose RM</option>' +
        Object.keys(rms).map((id) => '<option value="' + UI.esc(id) + '"' + (String(lead.owner_id) === id ? ' selected' : '') + '>' + UI.esc(rms[id]) + '</option>').join('');
      pick('#edSave').addEventListener('click', saveDetails);
      pick('#asSave').addEventListener('click', assign);
      pick('#dlLead').addEventListener('click', removeLead);
    }
  }

  async function reload() {
    try {
      const fresh = await API.get('/leads/' + lead.id);
      if (!ctx.isActive()) return;
      lead = fresh;
      actPage = 1;
      paint();
      await Promise.all([loadActivities(), loadHistory()]);
    } catch (e) {
      if (ctx.isActive()) UI.toast('error', 'Reload failed', e.message);
    }
  }

  async function open() {
    try {
      lead = await API.get('/leads/' + ctx.route.id);
    } catch (e) {
      if (!ctx.isActive()) return;
      pick('#ldBody').innerHTML = '<div class="exception-panel"><h4>Could not open this lead</h4><div>' +
        UI.esc(e.message) + '</div></div>';
      return;
    }
    if (!ctx.isActive()) return;
    if (admin()) {
      try { rms = await C.rmNames(ctx.user); } catch (e) { rms = {}; }
      if (!ctx.isActive()) return;
    }
    paint();
    await Promise.all([loadActivities(), loadHistory()]);
  }

  return {
    async mount(root, c) {
      ctx = c;
      section = root;
      lead = null;
      actPage = 1;
      root.innerHTML = layout();
      pick('#back').addEventListener('click', () => { location.hash = '#/leads'; });
      await open();
    },
    unmount() { lead = null; rms = {}; },
  };
})());
