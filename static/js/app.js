/* App shell: sign-in, loading screen, role-based tabs, routing. */
(() => {
  const LOADING_TEXT = 'PAGE LOADING';   /* shown on the loading screen after sign-in */
  const LOADING_MS = 2400;

  /* Tabs per role. The server enforces access; this only decides what to show. */
  const TABS = {
    admin: [
      { id: 'dashboard', label: 'Dashboard' },
      { id: 'leads', label: 'Leads' },
      { id: 'reports', label: 'Reports' },
      { id: 'logs', label: 'Logs' },
    ],
    rm: [
      { id: 'dashboard', label: 'Dashboard' },
      { id: 'leads', label: 'My Leads' },
    ],
  };

  const $ = (id) => document.getElementById(id);
  const esc = UI.esc;

  /* ---------- background shaders (copied from the reference design) ---------- */

  /* Login field: "Gunmetal + Subtle Indigo" from the palette preview, ported to this
     renderer's uniforms. Colours are the preview's six 0-1 triples, in order. */
  const FIELD_VS = `#version 300 es
in vec2 aPos;
void main(){ gl_Position = vec4(aPos, 0.0, 1.0); }`;

  const FIELD_FS = `#version 300 es
precision highp float;
uniform float uTime;
uniform vec2 uResolution;
uniform vec2 uMouse;
out vec4 fragColor;

const vec3 C_DARK    = vec3(0.03, 0.03, 0.04);
const vec3 C_DEEP    = vec3(0.06, 0.06, 0.08);
const vec3 C_INDIGO  = vec3(0.12, 0.12, 0.20);
const vec3 C_STEEL   = vec3(0.08, 0.08, 0.10);
const vec3 C_VIOLET  = vec3(0.15, 0.15, 0.25);
const vec3 C_SLATE   = vec3(0.10, 0.10, 0.18);

mat2 rot2(float a){ float s=sin(a), c=cos(a); return mat2(c,-s,s,c); }
float hash(vec2 p){ return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453); }
float noise(vec2 p){
  vec2 i = floor(p), f = fract(p);
  f = f * f * (3.0 - 2.0 * f);
  return mix(mix(hash(i), hash(i + vec2(1.0, 0.0)), f.x),
             mix(hash(i + vec2(0.0, 1.0)), hash(i + vec2(1.0, 1.0)), f.x), f.y);
}
float fbm(vec2 p){
  float v = 0.0, a = 0.5;
  for(int i = 0; i < 5; i++){ v += a * noise(p); p = rot2(0.42) * p * 2.1; a *= 0.5; }
  return v;
}

void main(){
  vec2 uv = gl_FragCoord.xy / uResolution;
  float aspect = uResolution.x / uResolution.y;
  vec2 p = (uv - 0.5) * vec2(aspect, 1.0) * 3.0;   // keeps the preview's scale on a wide window
  float t = uTime * 0.15;

  float n1 = fbm(p + vec2(t * 0.30, t * 0.20));
  float n2 = fbm(p * 1.5 - vec2(t * 0.20, t * 0.40) + n1 * 0.5);
  float n3 = fbm(p * 0.8 + vec2(t * 0.15, -t * 0.25) + n2 * 0.3);

  vec3 col = C_DARK;
  col = mix(col, C_DEEP,   smoothstep(0.20, 0.80, n1));
  col = mix(col, C_INDIGO, smoothstep(0.30, 0.70, n2) * 0.6);
  col = mix(col, C_STEEL,  smoothstep(0.25, 0.75, n3) * 0.5);
  col = mix(col, C_VIOLET, smoothstep(0.40, 0.90, fbm(p * 2.0 + t * 0.10)) * 0.3);
  col = mix(col, C_SLATE,  smoothstep(0.50, 0.85, fbm(p * 1.2 - t * 0.08)) * 0.25);

  float band = sin(uv.y * 6.0 + t * 2.0 + n1 * 3.0) * 0.5 + 0.5;
  col += C_VIOLET * band * 0.08;

  vec2 d = (uv - uMouse) * vec2(aspect, 1.0);
  col += C_INDIGO * smoothstep(0.55, 0.0, length(d)) * 0.22;

  col *= 1.1;
  vec2 vg = uv - 0.5;
  col *= 1.0 - dot(vg, vg) * 0.70;
  col += (hash(gl_FragCoord.xy + t) - 0.5) * 0.008;   // dither: a near-black ramp bands without it
  fragColor = vec4(col, 1.0);
}`;

  const Shaders = {
    login: null,
    dash: null,
    canvas(which) { return $(which === 'login' ? 'loginShaderBg' : 'dashboardShaderBg'); },
    start(which) {
      this.stop(which);
      if (typeof ShaderRenderer === 'undefined' || UI.reducedMotion()) return;
      const canvas = this.canvas(which);
      canvas.style.display = 'block';
      try {
        const r = new ShaderRenderer(canvas);
        if (!r.gl) { canvas.style.display = 'none'; return; }
        if (which === 'login') {
          r.init(FIELD_VS, FIELD_FS);
        } else {
          r.init(MESH_VS, MESH_FS);
          r.palette = UI.currentTheme() === 'light' ? 1.0 : 0.0;
        }
        this[which] = r;
        const loop = () => {
          if (Shaders[which] !== r) return;
          try { r.render(); } catch (e) { Shaders.stop(which); return; }
          requestAnimationFrame(loop);
        };
        loop();
      } catch (e) {
        canvas.style.display = 'none';
        this[which] = null;
      }
    },
    stop(which) {
      const r = this[which];
      this[which] = null;
      if (r && typeof r.destroy === 'function') { try { r.destroy(); } catch (e) { /* ignore */ } }
      const canvas = this.canvas(which);
      if (canvas) canvas.style.display = 'none';
    },
  };
  document.addEventListener('crm:theme', (e) => { if (Shaders.dash) Shaders.dash.palette = e.detail === 'light' ? 1.0 : 0.0; });

  /* ---------- small helpers ---------- */
  function setMsg(id, text) {
    const el = $(id);
    el.textContent = text || '';
    el.style.display = text ? 'block' : 'none';
  }
  function setBusy(id, busy, busyLabel) {
    const btn = $(id);
    if (!btn.dataset.label) btn.dataset.label = btn.textContent;
    btn.disabled = busy;
    btn.textContent = busy ? busyLabel : btn.dataset.label;
  }
  function showPane(id) {
    document.querySelectorAll('.auth-pane').forEach((p) => { p.hidden = p.id !== id; });
    ['loginError', 'forgotError', 'resetError'].forEach((m) => setMsg(m, ''));
    ['loginNotice', 'resetInfo'].forEach((m) => setMsg(m, ''));
    const first = $(id).querySelector('input');
    if (first) first.focus();
  }

  /* ---------- login footer: live clock and server health ---------- */
  function setHealth(ok) {
    $('loginHealth').textContent = ok ? 'System Online' : 'Server unreachable';
    $('loginDot').classList.toggle('offline', !ok);
  }
  async function checkHealth() {
    try {
      const r = await fetch('/health', { cache: 'no-store' });
      setHealth(r.ok);
    } catch (e) {
      setHealth(false);
    }
  }
  function startClock() {
    const tick = () => { $('loginClock').textContent = new Date().toLocaleTimeString(); };
    tick();
    setInterval(tick, 1000);
  }
  API.on('status', (ok) => {
    $('connDot').classList.toggle('offline', !ok);
    $('connText').textContent = ok ? 'Connected' : 'Offline';
  });

  /* ---------- loading screen (same effect as the reference, different text) ---------- */
  function showLoading() {
    $('transitionScreen').style.display = 'flex';
    const el = $('transitionText');
    el.innerHTML = '';
    el.setAttribute('aria-label', LOADING_TEXT);
    LOADING_TEXT.split('').forEach((char, i) => {
      const span = document.createElement('span');
      span.textContent = char === ' ' ? '\u00a0' : char;
      span.style.opacity = '0';
      span.style.transform = 'translateY(30px) scale(0.8)';
      span.style.display = 'inline-block';
      el.appendChild(span);
      if (typeof gsap !== 'undefined') {
        gsap.to(span, { opacity: 1, y: 0, scale: 1, duration: 0.5, delay: i * 0.06, ease: 'back.out(1.7)' });
      } else {
        span.style.animationDelay = (i * 0.08) + 's';
      }
    });
  }

  /* ---------- routing ---------- */
  function parseRoute() {
    const m = (location.hash || '').match(/^#\/([a-z-]+)(?:\/(\d+))?\/?$/);
    if (!m) return { valid: false, tab: 'dashboard', page: 'dashboard', id: null };
    if (m[1] === 'leads' && m[2]) return { valid: true, tab: 'leads', page: 'lead-detail', id: Number(m[2]) };
    return { valid: true, tab: m[1], page: m[1], id: null };
  }

  function placeholderPage(pageId, tabs) {
    const tab = tabs.find((t) => t.id === pageId);
    const label = tab ? tab.label : 'Lead';
    return {
      mount(root) {
        root.innerHTML = '<div class="empty-state"><div class="es-title">' + esc(label) + '</div>This page is added in the next build step.</div>';
      },
    };
  }

  function showPageError(section, err) {
    section.innerHTML = '<div class="exception-panel"><h4>Could not load this page</h4><div>' + esc((err && err.message) || err) + '</div></div>';
  }

  function render() {
    const user = API.user;
    if (!user) return;
    const tabs = TABS[user.role] || [];
    const route = parseRoute();
    if (!route.valid || !tabs.some((t) => t.id === route.tab)) {
      location.hash = '#/dashboard';          /* the hashchange event renders the dashboard */
      return;
    }
    document.querySelectorAll('#navTabs .nav-tab').forEach((b) => b.classList.toggle('active', b.dataset.page === route.tab));

    if (CRM.current && typeof CRM.current.unmount === 'function') { try { CRM.current.unmount(); } catch (e) { /* ignore */ } }
    const root = $('pageRoot');
    root.innerHTML = '';
    const section = document.createElement('section');
    section.className = 'page active';
    section.dataset.testid = 'page-' + route.page;
    root.appendChild(section);

    const page = CRM.pages[route.page] || placeholderPage(route.page, tabs);
    CRM.current = page;
    const ctx = { route, user, isActive: () => section.isConnected && CRM.current === page };
    Promise.resolve()
      .then(() => page.mount(section, ctx))
      .catch((err) => { if (ctx.isActive()) showPageError(section, err); });
  }
  window.addEventListener('hashchange', render);

  function buildTabs(role) {
    const nav = $('navTabs');
    nav.innerHTML = '';
    (TABS[role] || []).forEach((t) => {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'nav-tab';
      b.dataset.page = t.id;
      b.dataset.testid = 'tab-' + t.id;
      b.textContent = t.label;
      b.addEventListener('click', () => { location.hash = '#/' + t.id; });
      nav.appendChild(b);
    });
  }

  /* ---------- screens ---------- */
  function showLogin(message) {
    $('mainApp').style.display = 'none';
    $('transitionScreen').style.display = 'none';
    $('loginScreen').style.display = 'flex';
    showPane('loginForm');
    setMsg('loginError', message || '');
    $('password').value = '';
    Shaders.start('login');
  }

  function enterApp(user) {
    $('transitionScreen').style.display = 'none';
    $('loginScreen').style.display = 'none';
    $('mainApp').style.display = 'block';
    Shaders.start('dash');
    $('headerUser').textContent = user.name;
    $('headerRole').textContent = String(user.role).toUpperCase();
    buildTabs(user.role);
    UI.initTheme();
    if (!parseRoute().valid) location.hash = '#/dashboard';
    else render();
  }

  function startSession(user, withLoading) {
    $('loginScreen').style.display = 'none';
    Shaders.stop('login');
    if (!withLoading) { enterApp(user); return; }
    showLoading();
    setTimeout(() => { if (API.user) enterApp(API.user); }, LOADING_MS);
  }

  function logout(message) {
    API.logout();
    Shaders.stop('dash');
    $('pageRoot').innerHTML = '';
    CRM.current = null;
    if (location.hash) location.hash = '';
    showLogin(message);
  }
  API.on('logout', (reason) => logout(reason === 'expired' ? 'Your session expired. Please sign in again.' : ''));

  /* ---------- sign in / forgot / reset ---------- */
  let pendingEmail = '';

  $('loginForm').addEventListener('submit', async (e) => {
    e.preventDefault();
    setMsg('loginError', '');
    setMsg('loginNotice', '');
    const email = $('email').value.trim();
    const password = $('password').value;
    if (!email || !password) { setMsg('loginError', 'Enter your email and password'); return; }
    setBusy('loginBtn', true, 'SIGNING IN...');
    try {
      const user = await API.login(email, password);
      $('password').value = '';
      startSession(user, true);
    } catch (err) {
      setMsg('loginError', err.message);
    } finally {
      setBusy('loginBtn', false);
    }
  });

  $('showForgot').addEventListener('click', () => {
    showPane('forgotForm');
    $('forgotEmail').value = $('email').value.trim();
  });
  document.querySelectorAll('[data-back]').forEach((b) => b.addEventListener('click', () => showPane(b.dataset.back)));

  $('forgotForm').addEventListener('submit', async (e) => {
    e.preventDefault();
    setMsg('forgotError', '');
    const email = $('forgotEmail').value.trim();
    if (!email) { setMsg('forgotError', 'Enter your account email'); return; }
    setBusy('forgotBtn', true, 'SENDING...');
    try {
      const res = await API.forgot(email);
      pendingEmail = email;
      showPane('resetForm');
      $('resetToken').value = res.reset_token || '';
      $('newPassword').value = '';
      setMsg('resetInfo', res.message);
      $('resetHint').textContent = res.reset_token
        ? 'Demo mode: there is no email server, so the token was filled in for you.'
        : 'Paste the reset token you received.';
      ($('resetToken').value ? $('newPassword') : $('resetToken')).focus();
    } catch (err) {
      setMsg('forgotError', err.message);
    } finally {
      setBusy('forgotBtn', false);
    }
  });

  $('resetForm').addEventListener('submit', async (e) => {
    e.preventDefault();
    setMsg('resetError', '');
    const token = $('resetToken').value.trim();
    const password = $('newPassword').value;
    if (!token || !password) { setMsg('resetError', 'Enter the reset token and a new password'); return; }
    setBusy('resetBtn', true, 'SAVING...');
    try {
      await API.reset(token, password);
      showPane('loginForm');
      $('email').value = pendingEmail;
      $('password').value = '';
      setMsg('loginNotice', 'Password updated. Please sign in.');
      $('password').focus();
    } catch (err) {
      setMsg('resetError', err.message);
    } finally {
      setBusy('resetBtn', false);
    }
  });

  /* ---------- header buttons ---------- */
  $('themeBtn').addEventListener('click', UI.toggleTheme);
  $('logoutBtn').addEventListener('click', () => logout(''));

  /* ---------- start ---------- */
  (async function boot() {
    UI.initTheme();
    startClock();
    checkHealth();
    if (API.isAuthed) $('loginScreen').style.display = 'none';   /* no login flash while the saved session is checked */
    const user = await API.restore();
    if (user) startSession(user, false);
    else if ($('loginScreen').style.display !== 'flex') showLogin();
  })();
})();
