/* Header alert bell: unread count, latest notifications, jump to the lead. */
(() => {
  let owner = null, last = 0, open = false;
  const box = () => document.getElementById('headerExtras');
  async function refresh() {
    const uid = owner;
    try {
      const d = await API.get('/notifications', { limit: 10 });
      if (!API.user || API.user.id !== uid) return;
      box().querySelector('#bellBtn').textContent = 'Alerts (' + d.unread + ')';
      box().querySelector('#bellList').innerHTML = d.items.map((n) =>
        '<button type="button" data-id="' + n.id + '" data-lead="' + n.lead_id + '"' + (n.is_read ? '' : ' class="unread"') + '>' +
        UI.esc(n.message) + '</button>').join('') || '<div>No notifications</div>';
    } catch (e) { /* try again on the next cycle */ }
  }
  setInterval(() => {
    const user = API.user;
    if (!user) { owner = null; open = false; box().innerHTML = ''; return; }
    if (owner !== user.id) {
      owner = user.id; last = 0; open = false;
      box().innerHTML = '<button type="button" class="theme-btn" id="bellBtn">Alerts</button><div id="bellList" hidden></div>';
    }
    if (Date.now() - last >= 30000) { last = Date.now(); refresh(); }
  }, 1000);
  document.addEventListener('click', async (e) => {
    if (!API.user || !box().contains(e.target)) return;
    if (e.target.id === 'bellBtn') { open = !open; box().querySelector('#bellList').hidden = !open; return; }
    const item = e.target.closest('[data-id]');
    if (!item) return;
    try { await API.patch('/notifications/' + item.dataset.id + '/read'); } catch (err) { UI.toast('error', 'Failed', err.message); }
    open = false; box().querySelector('#bellList').hidden = true;
    location.hash = '#/leads/' + item.dataset.lead;
    refresh();
  });
})();
