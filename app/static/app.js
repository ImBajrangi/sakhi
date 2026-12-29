// Aether Sandbox — Control Deck GUI (supports same-origin local AND published Cloudflare Pages + Bearer Auth!)
const TITLES = {
  deck: 'Command Deck',
  triggers: 'Self-Trigger Engine',
  files: 'Sandbox Files',
  memory: 'Memory Vault',
  settings: 'Audit & Settings',
};

const isRemoteHost = !['127.0.0.1', 'localhost'].includes(window.location.hostname);

const state = {
  tab: 'deck',
  cwd: '.',
  selectedFile: null,
  data: null,
  apiBase: localStorage.getItem('aether_api_base') || (isRemoteHost ? '' : ''),
  token: localStorage.getItem('aether_access_token') || '',
  es: null,
};

const $ = (id) => document.getElementById(id);

function showToast(msg, isErr = false) {
  const el = $('toast');
  el.textContent = msg;
  el.classList.toggle('err', isErr);
  el.classList.add('show');
  clearTimeout(showToast._t);
  showToast._t = setTimeout(() => el.classList.remove('show'), 2900);
}

async function withBusy(btn, fn) {
  if (!btn) return fn();
  const prevDisabled = btn.disabled;
  btn.disabled = true;
  btn.setAttribute('aria-busy', 'true');
  try {
    return await fn();
  } finally {
    btn.disabled = prevDisabled;
    btn.removeAttribute('aria-busy');
  }
}

function showAuthGate(errMsg = '') {
  if (state.es) { state.es.close(); state.es = null; }
  $('authApiBase').value = state.apiBase || (isRemoteHost ? '' : window.location.origin);
  $('authToken').value = '';
  const errEl = $('authErr');
  errEl.textContent = errMsg;
  errEl.hidden = !errMsg;
  $('authGate').hidden = false;
  $('btnLock').hidden = false;
}

function hideAuthGate() {
  $('authGate').hidden = true;
  if (state.token || isRemoteHost) $('btnLock').hidden = false;
}

function endpoint(path) {
  const base = (state.apiBase || '').replace(/\/+$/, '');
  return `${base}${path}`;
}

async function api(path, opts = {}) {
  const headers = { 'Content-Type': 'application/json', ...(opts.headers || {}) };
  if (state.token) headers.Authorization = `Bearer ${state.token}`;
  const res = await fetch(endpoint(path), { ...opts, headers });
  if (res.status === 401) {
    showAuthGate('Access token required or invalid. Enter your AGENT_ACCESS_TOKEN.');
    throw new Error('Unauthorized (401)');
  }
  let body = {};
  try { body = await res.json(); } catch {}
  if (!res.ok) throw new Error(body.detail || body.error || `HTTP ${res.status}`);
  return body;
}

function fmtTs(ts) {
  if (!ts) return '—';
  return new Date(ts * 1000).toLocaleString(undefined, { hour12: false, month: 'short', day: '2-digit', hour: '2-digit', minute: '2-digit' });
}

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

function switchTab(tab) {
  state.tab = tab;
  document.querySelectorAll('.nav-btn').forEach((b) => b.classList.toggle('active', b.dataset.tab === tab));
  document.querySelectorAll('.panel').forEach((p) => p.classList.toggle('active', p.id === `tab-${tab}`));
  $('pageTitle').textContent = TITLES[tab] || tab;
  if (tab === 'files') loadFiles(state.cwd).catch((e) => showToast(e.message, true));
}

function renderState(d) {
  state.data = d;
  const st = d.status || {};
  const activeProv = st.provider === 'openai_compat' && st.openai_compat_configured ? `Gemma · ${st.openai_compat_model || 'local'}` :
                     st.provider === 'gemini' && st.gemini_configured ? `Gemini · ${st.gemini_model}` :
                     st.provider === 'groq' && st.groq_configured ? `Groq · ${st.groq_model}` :
                     st.openai_compat_configured ? `Local · ${st.openai_compat_model || 'gemma3:4b'}` :
                     st.gemini_configured ? `Gemini · ${st.gemini_model}` :
                     st.groq_configured ? `Groq · ${st.groq_model}` :
                     'Offline Sandbox Mode';
  $('modeBadge').textContent = activeProv;
  $('workspacePath').textContent = `Workspace: ${st.workspace_root || '/workspace'}${st.auth_enabled ? ' · Auth ON' : ''}`;
  $('statRuns24').textContent = `${d.runs_last_24h || 0} / ${st.max_daily_runs || 60}`;
  const triggers = d.triggers || [];
  const enabledCount = triggers.filter((t) => t.enabled).length;
  $('navTriggerCount').textContent = String(triggers.length);
  $('statActiveTrg').textContent = `${enabledCount} / ${triggers.length}`;

  $('geminiKeyState').textContent = st.gemini_configured ? 'configured' : 'not set';
  $('geminiKeyState').className = `badge-mini ${st.gemini_configured ? 'badge-ok' : ''}`;
  $('groqKeyState').textContent = st.groq_configured ? 'configured' : 'not set';
  $('groqKeyState').className = `badge-mini ${st.groq_configured ? 'badge-ok' : ''}`;
  if (st.provider) $('setProvider').value = st.provider;
  if (st.gemini_model) $('setGeminiModel').value = st.gemini_model;
  if (st.groq_model) $('setGroqModel').value = st.groq_model;
  if (st.openai_compat_base_url) $('setCompatUrl').value = st.openai_compat_base_url;
  if (st.openai_compat_model) $('setCompatModel').value = st.openai_compat_model;

  renderRuns(d.runs || []);
  renderTriggers(triggers);
  renderMemories(d.memories || []);
  renderAudit(d.audit || []);
}

function renderRuns(runs) {
  const el = $('runsList');
  if (!runs.length) {
    el.innerHTML = `<div class="empty">No runs yet. Execute a goal above or fire a trigger to see live tool traces.</div>`;
    return;
  }
  el.innerHTML = runs.map((r) => {
    const ok = r.status === 'ok';
    const stepsHtml = (r.steps || []).map((s) => `
      <div class="trace-item"><strong>${esc(s.tool)}</strong>(${esc(JSON.stringify(s.args))})
→ ${esc(JSON.stringify(s.result).slice(0, 600))}</div>`).join('');
    return `
      <article class="item-card">
        <div class="item-head">
          <div>
            <span class="item-title">${esc(r.goal)}</span>
            <div class="muted">${esc(r.source)}${r.trigger_name ? ` · ${esc(r.trigger_name)}` : ''} · ${fmtTs(r.started_at)}</div>
          </div>
          <span class="badge-mini ${ok ? 'badge-ok' : 'badge-err'}">${esc(r.status)}</span>
        </div>
        <div>${esc(r.summary || '')}</div>
        ${stepsHtml ? `<div class="trace-list">${stepsHtml}</div>` : ''}
      </article>`;
  }).join('');
}

function renderTriggers(triggers) {
  const el = $('triggersList');
  if (!triggers.length) {
    el.innerHTML = `<div class="empty">No triggers yet. Create one above or tell Gemma to schedule a daily trigger.</div>`;
    return;
  }
  el.innerHTML = triggers.map((t) => {
    const on = Boolean(t.enabled);
    return `
      <article class="item-card">
        <div class="item-head">
          <div>
            <span class="item-title">${esc(t.name)}</span>
            <span class="badge-mini badge-accent">${esc(t.trigger_type)}: ${esc(t.spec)}</span>
            <span class="badge-mini">${esc(t.id)}</span>
            <div class="muted">Owner: ${esc(t.created_by)} · Runs: ${t.run_count} · Next: ${fmtTs(t.next_run_at)} · Last: ${esc(t.last_status || '—')}</div>
          </div>
          <div class="btn-group">
            <button class="btn btn-sm ${on ? 'btn-ok' : 'btn-ghost'}" data-act="toggle" data-id="${esc(t.id)}" type="button">${on ? 'Enabled' : 'Disabled'}</button>
            <button class="btn btn-sm btn-primary" data-act="fire" data-id="${esc(t.id)}" type="button">Fire Now</button>
            <button class="btn btn-sm btn-danger" data-act="delete" data-id="${esc(t.id)}" type="button">Delete</button>
          </div>
        </div>
        <div class="muted">${esc(t.goal_prompt)}</div>
      </article>`;
  }).join('');

  el.querySelectorAll('[data-act]').forEach((btn) => {
    btn.addEventListener('click', () => withBusy(btn, async () => {
      const id = btn.dataset.id;
      const act = btn.dataset.act;
      if (act === 'toggle') {
        await api(`/api/triggers/${id}/toggle`, { method: 'POST' });
        showToast(`Toggled trigger ${id}`);
      } else if (act === 'fire') {
        await api(`/api/triggers/${id}/fire`, { method: 'POST' });
        showToast(`Fired trigger ${id}`);
      } else if (act === 'delete') {
        await api(`/api/triggers/${id}`, { method: 'DELETE' });
        showToast(`Deleted trigger ${id}`);
      }
      await refreshState();
    }).catch((e) => showToast(e.message, true)));
  });
}

function renderMemories(mems) {
  const el = $('memList');
  if (!mems.length) {
    el.innerHTML = `<div class="empty">No memories stored yet.</div>`;
    return;
  }
  el.innerHTML = mems.map((m) => `
    <article class="item-card">
      <div class="item-head">
        <div>
          <span class="item-title">${esc(m.key)}</span>
          ${m.tags ? `<span class="badge-mini">${esc(m.tags)}</span>` : ''}
          <div class="muted">${fmtTs(m.updated_at)}</div>
        </div>
        <button class="btn btn-sm btn-danger" data-del-mem="${esc(m.key)}" type="button">Delete</button>
      </div>
      <div>${esc(m.value)}</div>
    </article>`).join('');

  el.querySelectorAll('[data-del-mem]').forEach((btn) => {
    btn.addEventListener('click', () => withBusy(btn, async () => {
      await api(`/api/memories/${encodeURIComponent(btn.dataset.delMem)}`, { method: 'DELETE' });
      showToast('Memory removed');
      await refreshState();
    }).catch((e) => showToast(e.message, true)));
  });
}

function renderAudit(rows) {
  const el = $('auditList');
  if (!rows.length) {
    el.innerHTML = `<div class="empty">No audit events recorded yet.</div>`;
    return;
  }
  el.innerHTML = rows.map((r) => `
    <div class="audit-row">
      <div class="audit-meta">
        <span><strong>${esc(r.action)}</strong> · ${esc(r.actor)}</span>
        <span class="${r.ok ? '' : 'badge-err'}">${fmtTs(r.ts)}</span>
      </div>
      <div class="muted">${esc(r.detail)}</div>
    </div>`).join('');
}

async function refreshState() {
  const d = await api('/api/state');
  hideAuthGate();
  renderState(d);
}

async function loadFiles(relPath = '.') {
  const d = await api(`/api/files?path=${encodeURIComponent(relPath)}`);
  state.cwd = d.path || '.';
  $('fileCwd').textContent = state.cwd === '.' ? '/' : `/${state.cwd}`;
  const el = $('filesList');
  if (!d.items.length) {
    el.innerHTML = `<div class="empty">Folder is empty.</div>`;
    return;
  }
  el.innerHTML = d.items.map((it) => `
    <button class="file-row ${state.selectedFile === it.path ? 'selected' : ''}" data-path="${esc(it.path)}" data-dir="${it.is_dir ? '1' : '0'}" type="button">
      <span>${it.is_dir ? '[DIR] ' : ''}${esc(it.name)}</span>
      <span class="muted">${it.is_dir ? 'open' : `${it.size} B`}</span>
    </button>`).join('');

  el.querySelectorAll('.file-row').forEach((row) => {
    row.addEventListener('click', () => withBusy(row, async () => {
      const p = row.dataset.path;
      if (row.dataset.dir === '1') {
        await loadFiles(p);
      } else {
        const f = await api(`/api/files/read?path=${encodeURIComponent(p)}`);
        state.selectedFile = f.path;
        $('editorPath').value = f.path;
        $('editorBody').value = f.content;
        $('btnDownloadFile').disabled = false;
        $('btnDeleteFile').disabled = false;
        await loadFiles(state.cwd);
      }
    }).catch((e) => showToast(e.message, true)));
  });
}

function connectSSE() {
  if (state.es) state.es.close();
  if (isRemoteHost && !state.apiBase) return;
  const qs = state.token ? `?token=${encodeURIComponent(state.token)}` : '';
  const es = new EventSource(endpoint(`/api/events${qs}`));
  state.es = es;
  es.onopen = () => { $('sseStatus').textContent = 'Connected'; $('sseStatus').className = 'dot-ok'; };
  es.onerror = () => { $('sseStatus').textContent = 'Reconnecting'; $('sseStatus').className = 'dot-err'; };
  es.addEventListener('state_changed', () => refreshState().catch(() => {}));
  es.addEventListener('run_completed', () => refreshState().catch(() => {}));
}

// Event bindings
document.querySelectorAll('.nav-btn').forEach((b) => b.addEventListener('click', () => switchTab(b.dataset.tab)));
document.querySelectorAll('[data-fill]').forEach((c) => c.addEventListener('click', () => {
  $('goalInput').value = c.dataset.fill;
  $('goalInput').focus();
}));

$('themeToggle').addEventListener('click', () => {
  const isDark = document.documentElement.classList.toggle('dark');
  $('themeToggle').textContent = isDark ? 'Switch to Light Mode' : 'Switch to Dark Mode';
  localStorage.setItem('aether_theme', isDark ? 'dark' : 'light');
});
if (localStorage.getItem('aether_theme') === 'light') {
  document.documentElement.classList.remove('dark');
  $('themeToggle').textContent = 'Switch to Dark Mode';
}

$('btnLock').addEventListener('click', () => {
  localStorage.removeItem('aether_access_token');
  state.token = '';
  showAuthGate('Session locked. Enter token to reconnect.');
});

$('authForm').addEventListener('submit', (e) => {
  e.preventDefault();
  withBusy($('btnConnectBackend'), async () => {
    const base = $('authApiBase').value.trim().replace(/\/+$/, '');
    const tok = $('authToken').value.trim();
    state.apiBase = base === window.location.origin ? '' : base;
    state.token = tok;
    const d = await api('/api/state');
    localStorage.setItem('aether_api_base', state.apiBase);
    localStorage.setItem('aether_access_token', state.token);
    hideAuthGate();
    renderState(d);
    connectSSE();
    showToast('Connected to Aether Sandbox!');
  }).catch((err) => {
    $('authErr').textContent = err.message;
    $('authErr').hidden = false;
  });
});

$('btnRefreshAll').addEventListener('click', () => withBusy($('btnRefreshAll'), async () => {
  await refreshState();
  if (state.tab === 'files') await loadFiles(state.cwd);
  showToast('Refreshed');
}).catch((e) => showToast(e.message, true)));

$('goalForm').addEventListener('submit', (e) => {
  e.preventDefault();
  const goal = $('goalInput').value.trim();
  if (!goal) return;
  withBusy($('btnRunGoal'), async () => {
    const res = await api('/api/run', { method: 'POST', body: JSON.stringify({ goal }) });
    showToast(res.ok ? 'Goal executed!' : 'Run reported error', !res.ok);
    await refreshState();
  }).catch((err) => showToast(err.message, true));
});

$('triggerForm').addEventListener('submit', (e) => {
  e.preventDefault();
  withBusy($('btnCreateTrigger'), async () => {
    await api('/api/triggers', {
      method: 'POST',
      body: JSON.stringify({
        name: $('trgName').value.trim(),
        trigger_type: $('trgType').value,
        spec: $('trgSpec').value.trim(),
        goal_prompt: $('trgGoal').value.trim(),
        enabled: $('trgEnabled').checked,
      }),
    });
    $('triggerForm').reset();
    $('trgEnabled').checked = true;
    showToast('Trigger created');
    await refreshState();
  }).catch((err) => showToast(err.message, true));
});

$('memForm').addEventListener('submit', (e) => {
  e.preventDefault();
  withBusy($('btnSaveMem'), async () => {
    await api('/api/memories', {
      method: 'POST',
      body: JSON.stringify({
        key: $('memKey').value.trim(),
        value: $('memVal').value.trim(),
        tags: $('memTags').value.trim(),
      }),
    });
    $('memForm').reset();
    showToast('Memory saved');
    await refreshState();
  }).catch((err) => showToast(err.message, true));
});

$('settingsForm').addEventListener('submit', (e) => {
  e.preventDefault();
  withBusy($('btnSaveSettings'), async () => {
    await api('/api/settings', {
      method: 'POST',
      body: JSON.stringify({
        llm_provider: $('setProvider').value,
        openai_compat_base_url: $('setCompatUrl').value,
        openai_compat_model: $('setCompatModel').value,
        gemini_api_key: $('setGeminiKey').value,
        gemini_model: $('setGeminiModel').value,
        groq_api_key: $('setGroqKey').value,
        groq_model: $('setGroqModel').value,
      }),
    });
    $('setGeminiKey').value = '';
    $('setGroqKey').value = '';
    showToast('Settings saved securely to .env');
    await refreshState();
  }).catch((err) => showToast(err.message, true));
});

$('btnFileUp').addEventListener('click', () => {
  if (state.cwd === '.' || !state.cwd.includes('/')) return loadFiles('.');
  const parent = state.cwd.split('/').slice(0, -1).join('/') || '.';
  loadFiles(parent).catch((e) => showToast(e.message, true));
});
$('btnNewFile').addEventListener('click', () => {
  state.selectedFile = null;
  $('editorPath').value = state.cwd === '.' ? 'notes/new_file.txt' : `${state.cwd}/new_file.txt`;
  $('editorBody').value = '';
  $('btnDownloadFile').disabled = true;
  $('btnDeleteFile').disabled = true;
  $('editorBody').focus();
});
$('btnSaveFile').addEventListener('click', () => withBusy($('btnSaveFile'), async () => {
  const path = $('editorPath').value.trim();
  if (!path) throw new Error('Enter a relative file path first.');
  await api('/api/files/write', { method: 'POST', body: JSON.stringify({ path, content: $('editorBody').value }) });
  state.selectedFile = path;
  $('btnDownloadFile').disabled = false;
  $('btnDeleteFile').disabled = false;
  showToast(`Saved ${path}`);
  await loadFiles(state.cwd);
}).catch((e) => showToast(e.message, true)));
$('btnDeleteFile').addEventListener('click', () => withBusy($('btnDeleteFile'), async () => {
  if (!state.selectedFile) return;
  await api(`/api/files?path=${encodeURIComponent(state.selectedFile)}`, { method: 'DELETE' });
  showToast(`Deleted ${state.selectedFile}`);
  state.selectedFile = null;
  $('editorPath').value = '';
  $('editorBody').value = '';
  $('btnDownloadFile').disabled = true;
  $('btnDeleteFile').disabled = true;
  await loadFiles(state.cwd);
}).catch((e) => showToast(e.message, true)));
$('btnDownloadFile').addEventListener('click', () => {
  if (!state.selectedFile) return;
  const qs = state.token ? `&token=${encodeURIComponent(state.token)}` : '';
  window.open(endpoint(`/api/files/download?path=${encodeURIComponent(state.selectedFile)}${qs}`), '_blank', 'noopener');
});

// Boot: if hosted remotely with no backend URL yet, show connect card cleanly; else try loading!
if (isRemoteHost && (!state.apiBase || !state.token)) {
  showAuthGate();
} else {
  refreshState().then(() => connectSSE()).catch(() => {});
}
