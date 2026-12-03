/* Values and small helpers shared by every page. */
const C = {
  SOURCES: ['Meta Ads', 'Google Ads', 'Website', 'Landing Page', 'Social Media', 'Manual'],
  STAGES: ['New Lead', 'Assigned', 'Contact Attempted', 'Contacted', 'Interested', 'Follow-up Required', 'Negotiation/Documentation', 'Converted', 'Lost'],
  LOST: ['Not Interested', 'No Response', 'Investment Deferred', 'Competitor Selected', 'Not Eligible', 'Other'],
  options(list, selected, blank) {
    return (blank ? '<option value="">' + UI.esc(blank) + '</option>' : '') +
      list.map((v) => '<option' + (v === selected ? ' selected' : '') + '>' + UI.esc(v) + '</option>').join('');
  },
  async rmNames(user) {
    if (user.role !== 'admin') return {};
    const rms = await API.get('/admin/rms');
    return Object.fromEntries(rms.map((r) => [r.id, r.name]));
  },
  /* value of <input type="datetime-local"> to what the server expects */
  toIso(local) { return local ? new Date(local).toISOString() : null; },
  /* run a button action once, show errors, then refresh */
  async action(button, fn, done) {
    button.disabled = true;
    try { await fn(); UI.toast('success', 'Saved'); if (done) await done(); }
    catch (e) { UI.toast('error', 'Failed', e.message); }
    finally { button.disabled = false; }
  },
};
