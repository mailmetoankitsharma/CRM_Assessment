/* API client. One place for the token, the request headers and the error handling. */
const API = (() => {
  const KEY = 'crm_session';
  const listeners = { status: [], logout: [] };
  let session = null;
  try { session = JSON.parse(sessionStorage.getItem(KEY)); } catch (e) { session = null; }

  function persist(next) {
    session = next;
    try {
      if (next) sessionStorage.setItem(KEY, JSON.stringify(next));
      else sessionStorage.removeItem(KEY);
    } catch (e) { /* storage unavailable: the session just lasts until reload */ }
  }

  function emit(name, value) { listeners[name].forEach((fn) => { try { fn(value); } catch (e) { /* ignore */ } }); }

  class ApiError extends Error {
    constructor(status, message, body) { super(message); this.status = status; this.body = body; }
  }

  /* FastAPI sends {detail: "text"} or, for 422, {detail: [{loc, msg}, ...]} */
  function errorText(body, fallback) {
    const none = fallback || 'Something went wrong';
    if (!body || body.detail === undefined || body.detail === null) return none;
    const d = body.detail;
    if (typeof d === 'string') return d;
    if (Array.isArray(d)) {
      return d.map((e) => {
        const field = Array.isArray(e.loc) ? e.loc.filter((p) => p !== 'body' && p !== 'query').join('.') : '';
        return (field ? field + ': ' : '') + (e.msg || 'invalid value');
      }).join('; ');
    }
    return none;
  }

  async function request(method, path, opts = {}) {
    const url = new URL(path, window.location.origin);
    Object.entries(opts.params || {}).forEach(([k, v]) => {
      if (v !== undefined && v !== null && String(v).trim() !== '') url.searchParams.set(k, v);
    });
    const headers = {};
    const useAuth = opts.auth !== false;
    if (session && useAuth) headers.Authorization = 'Bearer ' + session.token;
    let body;
    if (opts.form) {
      body = new URLSearchParams(opts.form);
    } else if (opts.body !== undefined) {
      headers['Content-Type'] = 'application/json';
      body = JSON.stringify(opts.body);
    }

    let res;
    try {
      res = await fetch(url.toString(), { method, headers, body });
    } catch (e) {
      emit('status', false);
      throw new ApiError(0, 'Cannot reach the server. Is it running?');
    }
    emit('status', true);

    let data = null;
    if ((res.headers.get('content-type') || '').includes('application/json')) {
      try { data = await res.json(); } catch (e) { data = null; }
    }
    if (!res.ok) {
      if (res.status === 401 && useAuth && session) { persist(null); emit('logout', 'expired'); }
      throw new ApiError(res.status, errorText(data, 'Request failed (' + res.status + ')'), data);
    }
    return data;
  }

  return {
    ApiError,
    errorText,
    get: (path, params) => request('GET', path, { params }),
    post: (path, body) => request('POST', path, { body }),
    patch: (path, body, params) => request('PATCH', path, { body, params }),
    del: (path) => request('DELETE', path),

    async login(email, password) {
      const t = await request('POST', '/auth/login', { form: { username: email, password }, auth: false });
      persist({ token: t.access_token, user: null });
      try {
        const user = await request('GET', '/auth/me');
        persist({ token: t.access_token, user });
        return user;
      } catch (e) {
        persist(null);
        throw e;
      }
    },
    async restore() {
      if (!session) return null;
      try {
        const user = await request('GET', '/auth/me');
        persist({ token: session.token, user });
        return user;
      } catch (e) {
        if (e.status === 401) { persist(null); return null; }
        return session ? session.user : null;   /* keep the login on network or server errors */
      }
    },
    logout() { persist(null); },
    forgot: (email) => request('POST', '/auth/forgot-password', { body: { email }, auth: false }),
    reset: (token, newPassword) => request('POST', '/auth/reset-password', { body: { token, new_password: newPassword }, auth: false }),

    async download(path, params, filename) {
      const url = new URL(path, window.location.origin);
      Object.entries(params || {}).forEach(([k, v]) => { if (v !== undefined && v !== null && v !== '') url.searchParams.set(k, v); });
      const res = await fetch(url, { headers: { Authorization: 'Bearer ' + session.token } });
      if (res.status === 401) { persist(null); emit('logout', 'expired'); }
      if (!res.ok) throw new ApiError(res.status, 'Download failed (' + res.status + ')');
      const link = document.createElement('a');
      link.href = URL.createObjectURL(await res.blob());
      link.download = filename;
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    },

    get user() { return session ? session.user : null; },
    get isAuthed() { return !!session; },
    on(name, fn) { listeners[name].push(fn); },
  };
})();
