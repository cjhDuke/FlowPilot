(() => {
  'use strict';

  const SESSION = '/api/session';
  const originalFetch = window.fetch.bind(window);
  const etags = new Map();
  const cleanups = [];
  let stopped = false;
  let shared = false;
  let authenticated = false;
  let latestWorkflow = '';
  let lastProjects = '';
  let noticeTimer = 0;
  document.documentElement.classList.add('collab-gated');

  const apiPath = (input) => {
    try { return new URL(typeof input === 'string' ? input : input.url, location.href).pathname; }
    catch { return ''; }
  };
  const workflowPath = (path) => /^\/api\/projects\/[^/]+\/workflow\/?$/.test(path);
  const jsonBody = async (response) => {
    try { return await response.clone().json(); } catch { return null; }
  };
  const rememberETag = (path, response) => {
    if (workflowPath(path)) {
      const tag = response.headers.get('ETag');
      if (tag) etags.set(path, tag);
    }
  };

  function requireLogin(message = '登录已过期，请重新登录共享空间。') {
    if (!shared || !authenticated) return;
    authenticated = false;
    document.documentElement.classList.add('collab-gated');
    document.querySelector('.collab-user-pill')?.remove();
    const error = mountGate().querySelector('.collab-error');
    if (error) error.textContent = message;
  }

  window.fetch = async function(input, init) {
    const path = apiPath(input);
    const method = String((init && init.method) || (input instanceof Request && input.method) || 'GET').toUpperCase();
    if (path === SESSION || !path.startsWith('/api/')) return originalFetch(input, init);
    if (!workflowPath(path)) {
      const response = await originalFetch(input, init);
      if (response.status === 401) requireLogin();
      return response;
    }

    if (method === 'GET') {
      if (authenticated) latestWorkflow = path;
      const response = await originalFetch(input, init);
      if (response.status === 401) requireLogin();
      rememberETag(path, response);
      return response;
    }
    if (method !== 'PUT') return originalFetch(input, init);

    let tag = etags.get(path);
    if (!tag) {
      try {
        const current = await originalFetch(path, { method: 'GET' });
        rememberETag(path, current);
        tag = etags.get(path);
      } catch { /* Let the original PUT report its own network error. */ }
    }
    const headers = new Headers((init && init.headers) || (input instanceof Request ? input.headers : undefined));
    if (tag && !headers.has('If-Match')) headers.set('If-Match', tag);
    const response = await originalFetch(input, { ...(init || {}), headers });
    if (response.status === 401) requireLogin();
    rememberETag(path, response);
    if (response.status === 412) {
      const detail = await jsonBody(response);
      showNotice(detail && detail.detail ? String(detail.detail) : '保存冲突：请先导出未保存内容，再手动重新加载。', true);
    }
    return response;
  };

  function showNotice(message, persistent = false) {
    let box = document.getElementById('collab-notice');
    if (!box) {
      box = document.createElement('aside');
      box.id = 'collab-notice';
      box.className = 'collab-notice';
      box.setAttribute('role', 'status');
      document.body.appendChild(box);
    }
    box.innerHTML = `<span class="collab-notice__dot" aria-hidden="true"></span><span class="collab-notice__text"></span><button type="button" class="collab-notice__close" aria-label="关闭提示">×</button>`;
    box.querySelector('.collab-notice__text').textContent = message;
    box.querySelector('button').onclick = () => box.remove();
    box.classList.add('is-visible');
    clearTimeout(noticeTimer);
    if (!persistent) noticeTimer = setTimeout(() => box.remove(), 9000);
  }

  function mountGate() {
    document.documentElement.classList.add('collab-gated');
    let gate = document.getElementById('collab-gate');
    if (gate) return gate;
    gate = document.createElement('main');
    gate.id = 'collab-gate';
    gate.className = 'collab-gate';
    gate.innerHTML = `
      <section class="collab-card" aria-labelledby="collab-title">
        <div class="collab-brand"><span class="collab-brand__mark">F</span><span>FlowPilot</span></div>
        <div class="collab-kicker">SHARED WORKSPACE</div>
        <h1 id="collab-title">一起推进每个工作流</h1>
        <p class="collab-subtitle">登录共享空间，继续协作。</p>
        <div class="collab-tabs" role="tablist" aria-label="账户操作">
          <button type="button" class="is-active" data-mode="login" role="tab" aria-selected="true">登录</button>
          <button type="button" data-mode="register" role="tab" aria-selected="false">注册</button>
        </div>
        <form class="collab-form" autocomplete="on">
          <label>账号昵称<input name="username" type="text" autocomplete="username" minlength="2" maxlength="32" required placeholder="输入注册时使用的昵称"></label>
          <label>密码<input name="password" type="password" autocomplete="current-password" minlength="12" maxlength="128" required placeholder="至少 12 个字符"></label>
          <label class="collab-invite" hidden>邀请码<input name="invite_code" type="password" autocomplete="off" placeholder="输入邀请码"></label>
          <p class="collab-error" role="alert" aria-live="polite"></p>
          <button class="collab-submit" type="submit">登录共享空间</button>
        </form>
        <p class="collab-footnote">使用你选择的昵称加入协作空间</p>
      </section>`;
    document.body.appendChild(gate);
    const form = gate.querySelector('form');
    const tabs = [...gate.querySelectorAll('[data-mode]')];
    let mode = 'login';
    const setMode = (next) => {
      mode = next;
      tabs.forEach((tab) => {
        const active = tab.dataset.mode === mode;
        tab.classList.toggle('is-active', active);
        tab.setAttribute('aria-selected', String(active));
      });
      gate.querySelector('.collab-invite').hidden = mode !== 'register';
      form.elements.password.autocomplete = mode === 'login' ? 'current-password' : 'new-password';
      form.elements.username.placeholder = mode === 'login' ? '输入注册时使用的昵称' : '选择一个协作昵称';
      form.elements.password.placeholder = mode === 'login' ? '输入登录密码' : '至少 12 个字符';
      gate.querySelector('.collab-submit').textContent = mode === 'login' ? '登录共享空间' : '创建账户并加入';
      gate.querySelector('.collab-error').textContent = '';
    };
    const tabHandlers = tabs.map((tab) => {
      const handler = () => setMode(tab.dataset.mode);
      tab.addEventListener('click', handler);
      return [tab, handler];
    });
    const onSubmit = async (event) => {
      event.preventDefault();
      const submit = gate.querySelector('.collab-submit');
      const error = gate.querySelector('.collab-error');
      const data = new FormData(form);
      const payload = { mode, username: String(data.get('username') || '').trim(), password: String(data.get('password') || '') };
      if (mode === 'register') payload.invite_code = String(data.get('invite_code') || '');
      submit.disabled = true;
      submit.textContent = '正在连接…';
      error.textContent = '';
      try {
        const response = await originalFetch(SESSION, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload), credentials: 'same-origin' });
        const result = await jsonBody(response);
        const detail = result && (result.detail || result.message);
        const reason = typeof detail === 'string' ? detail : Array.isArray(detail) ? detail.map((item) => item.msg || '').filter(Boolean).join(' ') : '';
        if (!response.ok) throw new Error(reason || '操作未成功，请检查信息后重试。');
        form.reset();
        location.reload();
      } catch (err) {
        error.textContent = err instanceof TypeError ? '连接失败，请检查网络后重试。' : (err.message || '连接失败，请重试。');
      } finally {
        submit.disabled = false;
        submit.textContent = mode === 'login' ? '登录共享空间' : '创建账户并加入';
      }
    };
    form.addEventListener('submit', onSubmit);
    cleanups.push(() => {
      tabHandlers.forEach(([tab, handler]) => tab.removeEventListener('click', handler));
      form.removeEventListener('submit', onSubmit);
    });
    return gate;
  }

  function startPolling() {
    const poll = async () => {
      if (stopped || !authenticated) return;
      if (latestWorkflow) {
        try {
          const response = await originalFetch(latestWorkflow, { method: 'GET', credentials: 'same-origin' });
          if (response.status === 401) { requireLogin(); return; }
          const next = response.headers.get('ETag');
          const previous = etags.get(latestWorkflow);
          if (next) {
            if (previous && next !== previous) showNotice('其他协作者保存了此工作流。请先导出未保存内容，再手动重新加载。');
            etags.set(latestWorkflow, next);
          }
        } catch { showNotice('无法检查工作流更新，请检查网络连接后重试。'); }
      }
      try {
        const response = await originalFetch('/api/projects', { method: 'GET', credentials: 'same-origin' });
        if (response.status === 401) { requireLogin(); return; }
        if (!response.ok) throw new Error('projects');
        const body = await response.json();
        const serialized = JSON.stringify(body);
        if (lastProjects && serialized !== lastProjects) showNotice('共享项目列表已变化。请先导出未保存内容，再手动重新加载。');
        lastProjects = serialized;
      } catch { showNotice('无法检查共享项目变化，请检查网络连接后重试。'); }
    };
    const timer = setInterval(poll, 5000);
    cleanups.push(() => clearInterval(timer));
    poll();
  }

  async function boot() {
    try {
      const response = await originalFetch(SESSION, { method: 'GET', credentials: 'same-origin' });
      if (!response.ok) throw new Error('session');
      const session = await response.json();
      shared = Boolean(session.required);
      if (!shared) {
        document.documentElement.classList.remove('collab-gated');
        return;
      }
      if (!session.authenticated) {
        const gate = mountGate();
        if (!session.registration_open) gate.querySelector('[data-mode="register"]').remove();
        return;
      }
      authenticated = true;
      document.documentElement.classList.remove('collab-gated');
      const pill = document.createElement('div');
      pill.className = 'collab-user-pill';
      pill.innerHTML = '<span class="collab-user-pill__online"></span><span class="collab-user-pill__name"></span><button type="button">登出</button>';
      pill.querySelector('.collab-user-pill__name').textContent = session.username || '协作者';
      pill.querySelector('button').addEventListener('click', async () => {
        try { const out = await originalFetch(SESSION, { method: 'DELETE', credentials: 'same-origin' }); if (!out.ok) throw new Error(); location.reload(); }
        catch { showNotice('登出失败，请检查网络后重试。', true); }
      });
      document.body.appendChild(pill);
      cleanups.push(() => pill.remove());
      startPolling();
    } catch {
      shared = true;
      mountGate();
      const error = document.querySelector('.collab-error');
      if (error) error.textContent = '无法连接服务检查共享登录状态，请稍后重试。';
      let retry = document.getElementById('collab-retry');
      if (!retry) {
        retry = document.createElement('button');
        retry.id = 'collab-retry'; retry.type = 'button'; retry.className = 'collab-retry'; retry.textContent = '重试连接';
        retry.onclick = () => location.reload();
        document.querySelector('.collab-card').appendChild(retry);
      }
    }
  }

  window.addEventListener('pagehide', () => {
    if (stopped) return;
    stopped = true;
    cleanups.splice(0).forEach((cleanup) => cleanup());
  }, { once: true });
  boot();
})();

