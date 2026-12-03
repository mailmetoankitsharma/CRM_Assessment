/* Dashboard: compact KPI strip, follow-up queue with names, and RM load (admin). */
CRM.register('dashboard', (() => {
  let ctx = null, section = null;
  const pick = (sel) => section.querySelector(sel);

  function kpi(label, value, sub, cls, fmt) {
    return '<div class="kpi' + (cls ? ' ' + cls : '') + '"><div class="kl">' + label + '</div>' +
      '<div class="kv' + (String(value).length > 8 ? ' sm' : '') + '" data-num="' + UI.esc(value) + '" data-fmt="' + (fmt || 'num') + '">0</div>' +
      (sub ? '<div class="ks">' + sub + '</div>' : '') + '</div>';
  }

  const whenShort = (v) => {
    const d = UI.parseDate(v);
    if (!d) return '-';
    return d.toLocaleDateString('en-IN', { day: '2-digit', month: 'short' }) + ' ' +
      d.toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit' });
  };

  function rmLoad(d) {
    const rows = d.by_rm || [];
    const max = Math.max(1, ...rows.map((r) => r.leads));
    return '<div class="table-card panel"><div class="section-label">RM load<span class="label-badge">leads / conv</span></div>' +
      (rows.length ? '<div class="bar-list">' + rows.map((r) =>
        '<div class="bar-row act" data-owner="' + r.rm_id + '" title="Open ' + UI.esc(r.rm_name) + '\'s leads">' +
        '<span class="bar-name">' + UI.esc(r.rm_name) + '</span>' +
        '<span class="bar-val">' + r.leads + ' / ' + UI.fmtPct(r.conversion_rate) + '</span>' +
        '<span class="bar-track"><span class="bar-fill' + (r.missed_followups > 0 ? ' warn' : ' good') +
        '" style="width:' + (max > 0 ? Math.max(2, Math.round(r.leads * 100 / max)) : 0) + '%"></span></span></div>').join('') + '</div>'
        : '<div class="panel-note">No leads assigned yet.</div>') + '</div>';
  }

  function followups(rem) {
    const row = (key, label, limit) => {
      const b = rem[key];
      const items = b.items.slice(0, limit);
      return '<div class="rem-row ' + key + '"><div class="rem-top"><span class="rem-count">' + UI.fmtNum(b.count) + '</span>' +
        '<span class="rem-name">' + label + '</span></div>' +
        (items.length ? items.map((l) =>
          '<button type="button" class="fu-row ' + key + '" data-lead="' + l.id + '">' +
          '<span class="fu-name">' + UI.esc(l.name) + '</span>' +
          '<span class="fu-code">' + UI.esc(l.lead_code) + '</span>' +
          '<span class="fu-when">' + whenShort(l.next_followup) + '</span></button>').join('') +
          (b.count > items.length ? '<div class="rem-more">+' + (b.count - items.length) + ' more in the leads list</div>' : '')
          : '<div class="rem-more">nothing here</div>') + '</div>';
    };
    return '<div class="table-card panel"><div class="section-label">Follow-up queue<span class="label-badge">' +
      UI.fmtNum(rem.missed.count + rem.today.count + rem.upcoming.count) + ' open</span></div>' +
      row('missed', 'Missed', 5) + row('today', 'Due today', 5) + row('upcoming', 'Upcoming', 5) + '</div>';
  }

  function fill(d, rem, isAdmin) {
    let html = '<div class="kpi-grid">' +
      kpi(isAdmin ? 'Total leads' : 'Assigned to me', d.total_leads, d.new + ' untouched', 'purple') +
      kpi('Stage: Assigned', d.assigned, '') +
      kpi('Contacted', d.contacted, '') +
      kpi('Interested', d.interested, '', 'warn') +
      kpi('Converted', d.converted, d.deals_closed + ' deals closed', 'good') +
      kpi('Lost', d.lost, '', 'bad') +
      kpi('Deal value', d.total_deal_value, '', 'good', 'money') +
      kpi('Conversion', d.conversion_rate, 'closed / total', 'good', 'pct') +
      kpi('Missed', d.followups.missed, d.followups.today + ' today · ' + d.followups.upcoming + ' upcoming', d.followups.missed ? 'bad' : '') +
      '</div>';

    html += isAdmin ? '<div class="cols">' + followups(rem) + rmLoad(d) + '</div>' : followups(rem);
    pick('#dashBody').innerHTML = html;

    pick('#dashBody').querySelectorAll('.kv').forEach((el) => {
      const raw = Number(el.dataset.num);
      if (el.dataset.fmt === 'money') el.textContent = UI.fmtMoney(raw);
      else if (el.dataset.fmt === 'pct') el.textContent = UI.fmtPct(raw);
      else UI.countUp(el, raw, UI.fmtNum, 0.6);
    });
    UI.enter(pick('#dashBody').querySelectorAll('.kpi, .table-card'), { y: 8, stagger: 0.025 });
    pick('#dashBody').addEventListener('click', (e) => {
      const lead = e.target.closest('[data-lead]');
      if (lead) { location.hash = '#/leads/' + lead.dataset.lead; return; }
      const rm = e.target.closest('[data-owner]');
      if (rm) {
        CRM.leadsFilter = { owner_id: String(rm.dataset.owner), followup: '', status: '' };
        location.hash = '#/leads';
      }
    });
    pick('#stamp').textContent = 'Updated ' + new Date().toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit' });
  }

  return {
    async mount(root, c) {
      ctx = c;
      section = root;
      const isAdmin = c.user.role === 'admin';
      root.innerHTML = '<div class="page-head"><div><div class="page-title">Dashboard</div>' +
        '<div class="page-sub">' + (isAdmin ? 'Every lead in the system' : 'Your own leads only') +
        ' &middot; <span id="stamp">loading</span> &middot; stages, sources and the full pipeline live on the Leads page</div></div></div>' +
        '<div id="dashBody"><div class="panel-note">Loading dashboard...</div></div>';
      try {
        const [d, rem] = await Promise.all([
          API.get(isAdmin ? '/admin/dashboard' : '/dashboard'),
          API.get('/reminders'),
        ]);
        if (!ctx.isActive()) return;
        fill(d, rem, isAdmin);
      } catch (e) {
        if (ctx.isActive()) pick('#dashBody').innerHTML = '<div class="exception-panel"><h4>Could not load the dashboard</h4><div>' + UI.esc(e.message) + '</div></div>';
      }
    },
    unmount() { section = null; },
  };
})());
