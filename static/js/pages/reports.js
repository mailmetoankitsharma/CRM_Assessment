/* Reports (admin): theme-aware charts plus the matching table for each of the five reports. */
CRM.register('reports', (() => {
  let ctx = null, section = null, data = null, redraw = null;
  const charts = [];

  const pick = (sel) => section.querySelector(sel);
  const cssVar = (name, fallback) => {
    const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
    return v || fallback;
  };

  /* ---------- colour maths: everything is derived from the live theme, never hard-coded ---------- */
  function toRgb(color) {
    let m = /^#([0-9a-f]{3})$/i.exec(color);
    if (m) { const s = m[1]; return [parseInt(s[0] + s[0], 16), parseInt(s[1] + s[1], 16), parseInt(s[2] + s[2], 16)]; }
    m = /^#([0-9a-f]{6})$/i.exec(color);
    if (m) { const s = m[1]; return [parseInt(s.slice(0, 2), 16), parseInt(s.slice(2, 4), 16), parseInt(s.slice(4, 6), 16)]; }
    m = /^rgba?\(([^)]+)\)$/i.exec(color);
    if (m) return m[1].split(/[\s,/]+/).filter(Boolean).slice(0, 3).map(Number);
    return null;
  }
  function alpha(color, a) {
    if (Array.isArray(color)) return color.map((c) => alpha(c, a));
    const c = toRgb(color);
    return c ? 'rgba(' + c[0] + ',' + c[1] + ',' + c[2] + ',' + a + ')' : color;
  }
  function mix(from, to, t) {
    const a = toRgb(from), b = toRgb(to);
    if (!a || !b) return t < 0.5 ? from : to;
    return 'rgb(' + a.map((v, i) => Math.round(v + (b[i] - v) * t)).join(',') + ')';
  }
  function theme() {
    return {
      blue: cssVar('--accent-blue', '#5487ff'),
      purple: cssVar('--accent-purple', '#a98df5'),
      good: cssVar('--success', '#16a34a'),
      bad: cssVar('--danger', '#dc2626'),
      ink: cssVar('--text-primary', '#e7e8e8'),
      soft: cssVar('--text-secondary', '#8f8f90'),
      faint: cssVar('--text-tertiary', '#838485'),
      grid: cssVar('--border-subtle', 'rgba(255,255,255,0.06)'),
      surface: cssVar('--bg-secondary', '#1c1d1e'),
      edge: cssVar('--border-default', '#4c4d4e'),
      sans: cssVar('--font-sans', 'sans-serif'),
      mono: cssVar('--font-mono', 'monospace'),
    };
  }

  function destroyCharts() {
    while (charts.length) { try { charts.pop().destroy(); } catch (e) { /* already gone */ } }
  }

  /* kind: 'bar' | 'line' | 'hbar'. sets: [{ label, values, color }] (color may be an array for per-bar) */
  function chart(canvas, kind, labels, sets) {
    if (!canvas || typeof Chart === 'undefined') return;
    const t = theme();
    const horiz = kind === 'hbar';
    const type = horiz ? 'bar' : kind;
    const line = type === 'line';
    const cat = { color: t.soft, font: { size: 10.5, family: t.sans }, autoSkip: true, maxRotation: 0 };
    const val = { color: t.faint, font: { size: 10, family: t.mono }, precision: 0 };

    charts.push(new Chart(canvas, {
      type,
      data: {
        labels,
        datasets: sets.map((s) => ({
          label: s.label,
          data: s.values,
          borderColor: s.color,
          backgroundColor: line ? alpha(s.color, 0.18) : alpha(s.color, 0.85),
          hoverBackgroundColor: line ? alpha(s.color, 0.28) : alpha(s.color, 1),
          pointBackgroundColor: s.color,
          pointBorderColor: t.surface,
          pointBorderWidth: 2,
          pointRadius: labels.length > 26 ? 0 : 3,
          pointHoverRadius: 6,
          borderWidth: line ? 2.5 : 1,
          borderSkipped: false,
          borderRadius: line ? 0 : 5,
          maxBarThickness: horiz ? 18 : 30,
          categoryPercentage: 0.72,
          barPercentage: 0.86,
          tension: 0.35,
          fill: line,
        })),
      },
      options: {
        indexAxis: horiz ? 'y' : 'x',
        responsive: true,
        maintainAspectRatio: false,
        animation: UI.reducedMotion() ? false : { duration: 520 },
        layout: { padding: { top: 4, right: 6 } },
        interaction: { mode: 'index', intersect: false },
        plugins: {
          legend: {
            display: sets.length > 1,
            position: 'top',
            align: 'end',
            labels: { color: t.soft, usePointStyle: true, pointStyle: 'circle', boxWidth: 7, boxHeight: 7, padding: 12, font: { size: 11, family: t.sans } },
          },
          tooltip: {
            backgroundColor: t.surface,
            titleColor: t.ink,
            bodyColor: t.ink,
            borderColor: t.edge,
            borderWidth: 1,
            padding: 10,
            cornerRadius: 7,
            usePointStyle: true,
            boxPadding: 4,
            titleFont: { size: 11, family: t.sans },
            bodyFont: { size: 11, family: t.mono },
          },
        },
        scales: {
          x: horiz ? { beginAtZero: true, ticks: val, grid: { color: alpha(t.grid, 0.9), drawTicks: false }, border: { display: false } }
                   : { ticks: cat, grid: { display: false }, border: { color: t.grid } },
          y: horiz ? { ticks: { ...cat, autoSkip: false }, grid: { display: false }, border: { color: t.grid } }
                   : { beginAtZero: true, ticks: val, grid: { color: alpha(t.grid, 0.9), drawTicks: false }, border: { display: false } },
        },
      },
    }));
  }

  const num = (v) => UI.fmtNum(v);
  const pct = (v) => UI.fmtPct(v);
  const rupee = (v) => UI.fmtMoney(v);
  const txt = (v) => UI.esc(v === null || v === undefined || v === '' ? '-' : v);

  function tableCols(cols, rows) {
    return '<div class="table-wrap hist"><table><thead><tr>' + cols.map((c) => '<th>' + c.h + '</th>').join('') + '</tr></thead><tbody>' +
      (rows.length ? rows.map((r) => '<tr>' + cols.map((c) => '<td>' + c.v(r) + '</td>').join('') + '</tr>').join('')
        : '<tr><td colspan="' + cols.length + '">No data yet.</td></tr>') +
      '</tbody></table></div>';
  }

  function card(title, badge, anchor, rows, cols, opts) {
    const o = opts || {};
    return '<div class="table-card panel"><div class="panel-body">' +
      '<div class="section-label">' + title + '<span class="label-badge">' + badge + '</span>' + (o.extra || '') + '</div>' +
      '<div class="chart-box' + (o.tall ? ' tall' : '') + '">' +
      (rows.length ? '' : '<div class="chart-empty">Nothing to plot yet.</div>') +
      '<canvas id="chart-' + anchor + '"></canvas></div>' +
      tableCols(cols, rows) + '</div></div>';
  }

  const sum = (rows, key) => rows.reduce((n, r) => n + Number(r[key] || 0), 0);

  function kpi(label, value, sub, cls, fmt) {
    return '<div class="kpi' + (cls ? ' ' + cls : '') + '"><div class="kl">' + label + '</div>' +
      '<div class="kv' + (String(value).length > 8 ? ' sm' : '') + '" data-num="' + UI.esc(value) + '" data-fmt="' + (fmt || 'num') + '">0</div>' +
      (sub ? '<div class="ks">' + sub + '</div>' : '') + '</div>';
  }

  function rollup() {
    const leads = sum(data.rm, 'leads'), conv = sum(data.rm, 'converted'), lost = sum(data.rm, 'lost');
    return '<div class="kpi-grid">' +
      kpi('Leads', leads, data.rm.length + ' RMs', 'purple') +
      kpi('Converted', conv, lost + ' lost', 'good') +
      kpi('Open', leads - conv - lost, 'not closed yet', 'warn') +
      kpi('Deal value', sum(data.rm, 'deal_value'), '', 'good', 'money') +
      kpi('Conversion', leads ? Math.round(conv * 10000 / leads) / 100 : 0, 'converted / leads', 'good', 'pct') +
      '</div>';
  }

  function groupCols() {
    return [{ h: 'Name', v: (r) => txt(r.name) }, { h: 'Leads', v: (r) => num(r.leads) },
            { h: 'Converted', v: (r) => num(r.converted) }, { h: 'Lost', v: (r) => num(r.lost) },
            { h: 'Deal value', v: (r) => rupee(r.deal_value) }, { h: 'Conversion', v: (r) => pct(r.conversion_rate) }];
  }

  function paint() {
    const t = theme();
    let html = rollup();
    html += '<div class="cols-even">' +
      card('Source performance', data.sources.length + ' sources', 'sources', data.sources, groupCols(), {}) +
      card('Campaign performance', data.campaigns.length + ' campaigns', 'campaigns', data.campaigns, groupCols(), {}) +
      '</div>';
    html += card('RM performance', 'leads / won / lost', 'rm', data.rm, [
      { h: 'RM', v: (r) => txt(r.rm_name) }, { h: 'Leads', v: (r) => num(r.leads) },
      { h: 'Converted', v: (r) => num(r.converted) }, { h: 'Lost', v: (r) => num(r.lost) },
      { h: 'Deal value', v: (r) => rupee(r.deal_value) }, { h: 'Conversion', v: (r) => pct(r.conversion_rate) },
      { h: 'Missed follow-ups', v: (r) => num(r.missed_followups) }, { h: 'Not contacted', v: (r) => num(r.not_contacted) },
      { h: 'Avg min to contact', v: (r) => (r.avg_minutes_to_contact === null ? '-' : num(r.avg_minutes_to_contact)) },
    ], {});

    const ramp = data.funnel.map((r, i) => mix(t.blue, t.purple, data.funnel.length > 1 ? i / (data.funnel.length - 1) : 0));
    html += '<div class="cols-even">' +
      card('Sales funnel', data.funnel.length + ' stages', 'funnel', data.funnel,
        [{ h: 'Stage', v: (r) => txt(r.stage) }, { h: 'Leads', v: (r) => num(r.count) }], { tall: true }) +
      card('Lead intake over time', data.timeline.length + ' periods', 'timeline', data.timeline,
        [{ h: 'Period', v: (r) => txt(r.period) }, { h: 'Leads', v: (r) => num(r.leads) }, { h: 'Converted', v: (r) => num(r.converted) }],
        { extra: '<select id="tlGroup" class="toolbar-select" title="Group by">' + C.options(['day', 'week', 'month'], data.group) + '</select>' }) +
      '</div>';

    destroyCharts();
    pick('#repBody').innerHTML = html;

    pick('#repBody').querySelectorAll('.kv').forEach((el) => {
      const raw = Number(el.dataset.num);
      if (el.dataset.fmt === 'money') el.textContent = UI.fmtMoney(raw);
      else if (el.dataset.fmt === 'pct') el.textContent = UI.fmtPct(raw);
      else UI.countUp(el, raw, UI.fmtNum, 0.6);
    });

    chart(pick('#chart-sources'), 'bar', data.sources.map((r) => r.name),
      [{ label: 'Leads', values: data.sources.map((r) => r.leads), color: t.blue },
       { label: 'Converted', values: data.sources.map((r) => r.converted), color: t.good }]);
    chart(pick('#chart-campaigns'), 'bar', data.campaigns.map((r) => r.name),
      [{ label: 'Leads', values: data.campaigns.map((r) => r.leads), color: t.purple },
       { label: 'Converted', values: data.campaigns.map((r) => r.converted), color: t.good }]);
    chart(pick('#chart-rm'), 'bar', data.rm.map((r) => r.rm_name),
      [{ label: 'Leads', values: data.rm.map((r) => r.leads), color: t.blue },
       { label: 'Converted', values: data.rm.map((r) => r.converted), color: t.good },
       { label: 'Lost', values: data.rm.map((r) => r.lost), color: t.bad }]);
    chart(pick('#chart-funnel'), 'hbar', data.funnel.map((r) => r.stage),
      [{ label: 'Leads at stage', values: data.funnel.map((r) => r.count), color: ramp }]);
    chart(pick('#chart-timeline'), 'line', data.timeline.map((r) => r.period),
      [{ label: 'Leads', values: data.timeline.map((r) => r.leads), color: t.blue },
       { label: 'Converted', values: data.timeline.map((r) => r.converted), color: t.good }]);

    if (typeof Chart === 'undefined') pick('#repBody').insertAdjacentHTML('afterbegin',
      '<div class="panel-note">Charts need the Chart.js CDN and could not load. The tables below are exact.</div>');

    pick('#repStamp').textContent = sum(data.rm, 'leads') + ' leads · refreshed ' +
      new Date().toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit' });
    UI.enter(pick('#repBody').querySelectorAll('.kpi, .table-card'), { y: 8, stagger: 0.02 });

    const sel = pick('#tlGroup');
    sel.addEventListener('change', async () => {
      try {
        const rows = await API.get('/admin/reports/timeline', { group: sel.value });
        if (!ctx.isActive()) return;
        data.timeline = rows;
        data.group = sel.value;
        paint();
      } catch (e) { UI.toast('error', 'Failed', e.message); }
    });
  }

  async function load() {
    pick('#repBody').innerHTML = '<div class="panel-note">Loading reports...</div>';
    try {
      const [sources, campaigns, rm, funnel, timeline] = await Promise.all([
        API.get('/admin/reports/sources'),
        API.get('/admin/reports/campaigns'),
        API.get('/admin/reports/rm-performance'),
        API.get('/admin/reports/funnel'),
        API.get('/admin/reports/timeline', { group: (data && data.group) || 'day' }),
      ]);
      if (!ctx.isActive()) return;
      data = { sources, campaigns, rm, funnel, timeline, group: (data && data.group) || 'day' };
      paint();
    } catch (e) {
      if (ctx.isActive()) pick('#repBody').innerHTML = '<div class="exception-panel"><h4>Could not load reports</h4><div>' + UI.esc(e.message) + '</div></div>';
    }
  }

  return {
    async mount(root, c) {
      ctx = c;
      section = root;
      destroyCharts();                       /* logout never calls unmount */
      root.innerHTML = '<div class="page-head"><div><div class="page-title">Reports</div>' +
        '<div class="page-sub">Every figure recomputed from live lead rows &middot; <span id="repStamp">loading</span></div></div></div>' +
        '<div id="repBody"></div>';
      redraw = () => { if (ctx.isActive() && data) paint(); };   /* theme changes chart colours */
      document.addEventListener('crm:theme', redraw);
      await load();
    },
    unmount() {
      if (redraw) { document.removeEventListener('crm:theme', redraw); redraw = null; }
      destroyCharts();
      data = null;
    },
  };
})());
