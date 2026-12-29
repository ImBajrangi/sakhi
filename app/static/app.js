// Sakhi Personal AI — ChatGPT + Kimi Hybrid Workspace (Vanilla ES Module, zero external CDN!)
import { escHtml, highlightCode, renderMarkdown, extractArtifacts } from './markdown.js';

const HOME_CARDS = {
  featured: [
    { icon: 'chat', title: 'Workspace Health Brief', desc: 'Inspect sandbox files and return a clean Markdown status table.', prompt: 'List all files in the sandbox workspace and format a concise Markdown status table with path, type, and notes. Save a copy to logs/status.md.' },
    { icon: 'task', title: 'Schedule Daily Check', desc: 'Create an autonomous 09:00 trigger using Sakhi’s tool engine.', prompt: 'Create a daily trigger at 09:00 named Morning Check that lists workspace files and writes logs/daily_status.txt.' },
    { icon: 'doc', title: 'Draft Production Doc', desc: 'Author structured Markdown documentation directly in the Docs pane.', prompt: 'Draft a clean Markdown production checklist for Yuga-Setu 3D previs (grayscale block mode, motion guide color keys, WebCodecs MP4 export) and save it to notes/previs_checklist.md.' },
    { icon: 'code', title: 'Write Python Utility', desc: 'Generate syntax-highlighted code with one-click copy & Doc preview.', prompt: 'Write a small Python script in a fenced code block that validates sequential verse numbers 1..N and reports any skipped or duplicate numbers.' },
    { icon: 'mem', title: 'Save Project Memory', desc: 'Store durable facts that Sakhi recalls across future conversations.', prompt: 'Remember key active_project with value Yuga-Setu 3D Cinema and tags cinema,blender,previs.' },
    { icon: 'bolt', title: 'Audit Active Triggers', desc: 'List every enabled or disabled automation rule in SQLite.', prompt: 'List all configured triggers and format them in a clean Markdown table showing name, type, schedule, owner, and enabled state.' },
  ],
  tasks: [
    { icon: 'task', title: 'Morning Workspace Check', desc: 'Daily 09:00 autonomous check.', prompt: 'Create a daily trigger at 09:00 named Morning Check that lists workspace files and saves logs/daily_status.txt.' },
    { icon: 'bolt', title: 'Inspect Trigger Status', desc: 'See enabled vs paused triggers.', prompt: 'List all configured triggers and tell me which ones are enabled or disabled.' },
  ],
  docs: [
    { icon: 'doc', title: 'Create Release Notes', desc: 'Formatted Markdown changelog.', prompt: 'Write a concise Markdown release-notes template with Summary, Changes, Verification, and Risks sections. Save it to notes/release_template.md.' },
    { icon: 'doc', title: 'Yuga-Setu Previs Guide', desc: 'Cutroom-style grayscale workflow.', prompt: 'Create notes/previs_guide.md explaining why bare-bones grayscale 3D blocks beat realistic previs for AI video generation.' },
  ],
  code: [
    { icon: 'code', title: 'Sequence Integrity Checker', desc: 'Python AST/JSON validator.', prompt: 'Write a clean Python function to verify that a JSON array of verses has contiguous numbers 1..N without skips, including an example test block.' },
    { icon: 'code', title: 'Cloudflare Worker Cache Check', desc: 'Shell snippet for live verification.', prompt: 'Give me a bash snippet using curl to verify HTTP status, Content-Type, and cache headers across 3 URLs.' },
  ],
};

const ICONS = {
  chat: '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15a2 2 0 0 1-2 2H8l-4 4V5a2 2 0 0 1 2-2h13a2 2 0 0 1 2 2z"/></svg>',
  task: '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M9 11l3 3L22 4"/><path d="M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11"/></svg>',
  doc: '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6M8 13h8M8 17h5"/></svg>',
  code: '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="m16 18 6-6-6-6M8 6l-6 6 6 6"/></svg>',
  mem: '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3l7 4v10l-7 4-7-4V7z"/></svg>',
  bolt: '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M13 2 3 14h9l-1 8 10-12h-9l1-8z"/></svg>',
};

const isRemoteHost = !['127.0.0.1', 'localhost'].includes(window.location.hostname);

const state = {
  view: 'chat',
  homeCat: 'featured',
  taskFilter: 'all',
  docMode: 'preview',
  splitOpen: false,
  splitPane: 'artifact',
  artifact: null, // { title, lang, content, isFile, path }
  activeTrace: [],
  cwd: '.',
  selectedFile: null,
  activeThreadId: null,
  activeThreadTitle: 'Sakhi',
  messages: [],
  threads: [],
  tasks: [],
  triggers: [],
  memories: [],
  audit: [],
  status: {},
  apiBase: localStorage.getItem('aether_api_base') || '',
  token: localStorage.getItem('aether_access_token') || '',
  language: localStorage.getItem('sakhi_lang') || 'auto',
  es: null,
  sending: false,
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
  const prev = btn.disabled;
  btn.disabled = true;
  btn.setAttribute('aria-busy', 'true');
  try {
    return await fn();
  } finally {
    btn.disabled = prev;
    btn.removeAttribute('aria-busy');
  }
}

function fmtTs(ts) {
  if (!ts) return '—';
  return new Date(ts * 1000).toLocaleString(undefined, { hour12: false, month: 'short', day: '2-digit', hour: '2-digit', minute: '2-digit' });
}

function fmtTimeOnly(ts) {
  if (!ts) return '';
  return new Date(ts * 1000).toLocaleTimeString(undefined, { hour12: false, hour: '2-digit', minute: '2-digit' });
}

function dayBucket(ts) {
  const d = new Date(ts * 1000);
  const now = new Date();
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const yest = today - 86400000;
  if (d.getTime() >= today) return 'Today';
  if (d.getTime() >= yest) return 'Yesterday';
  return 'Earlier';
}

function endpoint(path) {
  const base = (state.apiBase || '').replace(/\/+$/, '');
  return `${base}${path}`;
}

function showAuthGate(errMsg = '') {
  if (state.es) { state.es.close(); state.es = null; }
  $('authApiBase').value = state.apiBase || (isRemoteHost ? '' : window.location.origin);
  $('authToken').value = '';
  $('authErr').textContent = errMsg;
  $('authErr').hidden = !errMsg;
  $('authGate').hidden = false;
}

function hideAuthGate() {
  $('authGate').hidden = true;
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

function activeModelLabel(st = state.status) {
  if (st.provider === 'openai_compat' && st.openai_compat_configured) return st.openai_compat_model || 'gemma3:4b';
  if (st.provider === 'gemini' && st.gemini_configured) return st.gemini_model || 'gemini-2.5-flash';
  if (st.provider === 'groq' && st.groq_configured) return st.groq_model || 'llama-3.3-70b';
  if (st.openai_compat_configured) return st.openai_compat_model || 'gemma3:4b';
  if (st.gemini_configured) return st.gemini_model || 'gemini-2.5-flash';
  if (st.groq_configured) return st.groq_model || 'llama-3.3-70b';
  return 'Offline Sandbox';
}

/* ---------- Navigation & Split Drawer ---------- */
function switchView(view) {
  state.view = view;
  document.querySelectorAll('.rail-btn[data-view]').forEach((b) => b.classList.toggle('active', b.dataset.view === view));
  document.querySelectorAll('.view').forEach((v) => v.classList.toggle('active', v.id === `view-${view}`));
  if (view === 'docs') loadFiles(state.cwd, 'docs').catch((e) => showToast(e.message, true));
  if (view === 'vm') loadVmStatus().catch((e) => showToast(e.message, true));
  updateHeaderTitle();
}

function updateHeaderTitle() {
  const labels = { tasks: 'Tasks & Triggers', docs: 'Docs & Files', vm: 'Virtual System', memory: 'Memory Vault', settings: 'Settings & Audit' };
  $('activeTitle').textContent = state.view === 'chat' ? state.activeThreadTitle : (labels[state.view] || 'Sakhi');
}

function setSplit(open, pane = state.splitPane) {
  state.splitOpen = open;
  state.splitPane = pane;
  $('splitDrawer').hidden = !open;
  $('stageGrid').classList.toggle('split-open', open);
  $('btnToggleSplit').classList.toggle('active', open);
  document.querySelectorAll('.seg-btn[data-spane]').forEach((b) => b.classList.toggle('active', b.dataset.spane === pane));
  if (open) renderSplitPane();
}

function openArtifact({ title, lang = 'markdown', content = '', path = '' }) {
  state.artifact = { title, lang, content, path };
  setSplit(true, 'artifact');
}

function renderSplitPane() {
  const body = $('splitPaneContent');
  if (state.splitPane === 'artifact') {
    if (!state.artifact) {
      body.innerHTML = `<div class="empty">Click <strong>Open in Doc</strong> on any code block, Markdown reply, or workspace file to preview it here side-by-side.</div>`;
      return;
    }
    const art = state.artifact;
    const rendered = art.lang === 'markdown' || art.lang === 'md' || art.lang === 'txt'
      ? `<div class="md-body">${renderMarkdown(art.content)}</div>`
      : `<div class="code-block"><div class="code-head"><span>${escHtml(art.lang)}</span><button class="code-btn" type="button" id="splitCopyBtn">Copy</button></div><pre><code>${highlightCode(art.content, art.lang)}</code></pre></div>`;
    body.innerHTML = `
      <div class="split-head">
        <div>
          <h3>${escHtml(art.title)}</h3>
          ${art.path ? `<span class="muted">${escHtml(art.path)}</span>` : ''}
        </div>
        <div class="btn-group">
          <button class="btn btn-ghost btn-sm" id="splitSaveWorkspace" type="button"><span class="btn-label">Save to Docs</span></button>
          <button class="btn btn-ghost btn-sm" id="splitCopyAll" type="button">Copy</button>
        </div>
      </div>
      ${rendered}`;
    wireCodeButtons(body);
    if ($('splitCopyAll')) $('splitCopyAll').onclick = () => copyText(art.content);
    if ($('splitCopyBtn')) $('splitCopyBtn').onclick = () => copyText(art.content);
    if ($('splitSaveWorkspace')) {
      $('splitSaveWorkspace').onclick = () => withBusy($('splitSaveWorkspace'), async () => {
        const defaultExt = art.lang === 'python' ? 'py' : art.lang === 'javascript' ? 'js' : art.lang === 'json' ? 'json' : 'md';
        const targetPath = art.path || `notes/artifact_${Date.now().toString(36)}.${defaultExt}`;
        await api('/api/files/write', { method: 'POST', body: JSON.stringify({ path: targetPath, content: art.content }) });
        art.path = targetPath;
        showToast(`Saved to ${targetPath}`);
        renderSplitPane();
      }).catch((e) => showToast(e.message, true));
    }
    return;
  }

  if (state.splitPane === 'trace') {
    if (!state.activeTrace.length) {
      body.innerHTML = `<div class="empty">No tool calls yet for this view. Send a task in Chat to inspect live tool inputs, stdout, and results.</div>`;
      return;
    }
    body.innerHTML = state.activeTrace.map((s) => `
      <div class="card">
        <div class="split-head mb-sm">
          <span class="badge-mini badge-accent">${escHtml(s.tool)}</span>
          <span class="badge-mini ${s.result?.ok === false ? 'badge-err' : 'badge-ok'}">${s.result?.ok === false ? 'error' : 'ok'}</span>
        </div>
        <div class="muted mb-sm">Arguments</div>
        <div class="tool-step-line">${escHtml(JSON.stringify(s.args, null, 2))}</div>
        <div class="muted" style="margin:8px 0 4px;">Result</div>
        <div class="tool-step-line">${escHtml(JSON.stringify(s.result, null, 2).slice(0, 2200))}</div>
      </div>`).join('');
    return;
  }

  // Quick Files tab
  body.innerHTML = `<div class="split-head"><span class="muted">Workspace: /${state.cwd === '.' ? '' : escHtml(state.cwd)}</span><button class="btn btn-ghost btn-sm" id="splitFileUp" type="button">Up</button></div><div id="splitFilesList" class="file-list"><div class="muted">Loading files…</div></div>`;
  $('splitFileUp').onclick = () => {
    const parent = state.cwd === '.' || !state.cwd.includes('/') ? '.' : state.cwd.split('/').slice(0, -1).join('/') || '.';
    loadFiles(parent, 'split').catch((e) => showToast(e.message, true));
  };
  loadFiles(state.cwd, 'split').catch((e) => showToast(e.message, true));
}

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    showToast('Copied to clipboard');
  } catch {
    showToast('Copy failed — select text manually', true);
  }
}

function wireCodeButtons(root) {
  root.querySelectorAll('.code-block').forEach((blk) => {
    const raw = decodeURIComponent(blk.dataset.raw || '');
    const lang = blk.dataset.lang || 'text';
    blk.querySelectorAll('[data-code-act]').forEach((btn) => {
      btn.onclick = () => {
        if (btn.dataset.codeAct === 'copy') {
          copyText(raw).then(() => {
            btn.textContent = 'Copied';
            setTimeout(() => { btn.textContent = 'Copy'; }, 1400);
          });
        } else if (btn.dataset.codeAct === 'doc') {
          openArtifact({ title: `Code (${lang})`, lang, content: raw });
        }
      };
    });
  });
}

/* ---------- Home Cards & Chat Rendering ---------- */
function renderHomeCards() {
  const list = HOME_CARDS[state.homeCat] || HOME_CARDS.featured;
  $('homeCards').innerHTML = list.map((c, idx) => `
    <button class="home-card" type="button" data-home-idx="${idx}">
      <div class="home-card-icon">${ICONS[c.icon] || ICONS.chat}</div>
      <div>
        <div class="home-card-title">${escHtml(c.title)}</div>
        <div class="home-card-desc">${escHtml(c.desc)}</div>
      </div>
    </button>`).join('');
  $('homeCards').querySelectorAll('[data-home-idx]').forEach((btn) => {
    btn.onclick = () => {
      const card = list[Number(btn.dataset.homeIdx)];
      if (!card) return;
      $('chatInput').value = card.prompt;
      autoResizeInput();
      sendChatMessage();
    };
  });
}

function renderMessages() {
  const hasMsgs = state.messages.length > 0;
  $('chatHome').hidden = hasMsgs;
  $('messagesList').hidden = !hasMsgs;
  if (!hasMsgs) return;

  const listEl = $('messagesList');
  listEl.innerHTML = state.messages.map((m, idx) => {
    if (m.role === 'user') {
      return `
        <div class="msg-row user">
          <div class="msg-user-bubble">${escHtml(m.content)}</div>
          <div class="msg-avatar" aria-hidden="true">U</div>
        </div>`;
    }
    const meta = m.meta || {};
    const steps = Array.isArray(meta.steps) ? meta.steps : [];
    const pending = Boolean(m._pending);
    const toolSummary = steps.length
      ? `<div class="tool-accordion">
           <button class="tool-toggle" type="button" data-tool-toggle="${idx}">
             <span>${steps.every((s) => s.result?.ok !== false) ? '✓' : '⚠'} Executed ${steps.length} sandbox tool${steps.length > 1 ? 's' : ''}${meta.mode ? ` · ${escHtml(meta.mode)}` : ''}</span>
             <span>Details ⌄</span>
           </button>
           <div class="tool-steps" id="tool-steps-${idx}" hidden>
             ${steps.map((s) => `<div class="tool-step-line"><strong>${escHtml(s.tool)}</strong>(${escHtml(JSON.stringify(s.args))})\n→ ${escHtml(JSON.stringify(s.result).slice(0, 600))}</div>`).join('')}
           </div>
         </div>`
      : '';
    const artifacts = pending ? [] : extractArtifacts(m.content);
    const artHtml = artifacts.length ? `
      <div class="stack-sm">
        ${artifacts.slice(0, 2).map((a, ai) => `
          <button class="artifact-chip" type="button" data-msg-art="${idx}:${ai}">
            <span><strong>${escHtml(a.title)}</strong> <span class="muted">· open in side panel</span></span>
            <span class="badge-mini badge-accent">${escHtml(a.lang)}</span>
          </button>`).join('')}
      </div>` : '';
    const bodyHtml = pending
      ? `<p class="muted">Thinking &amp; running tools inside isolated sandbox…</p>`
      : `<div class="md-body">${renderMarkdown(m.content)}</div>`;

    return `
      <div class="msg-row assistant">
        <div class="msg-avatar" aria-hidden="true">S</div>
        <article class="msg-ai-card ${pending ? 'pending' : ''}">
          ${toolSummary}
          ${bodyHtml}
          ${artHtml}
          ${pending ? '' : `
          <div class="msg-actions">
            <button class="msg-act" type="button" data-msg-act="copy" data-idx="${idx}">Copy Markdown</button>
            <button class="msg-act" type="button" data-msg-act="doc" data-idx="${idx}">Open as Doc</button>
            ${steps.length ? `<button class="msg-act" type="button" data-msg-act="trace" data-idx="${idx}">Inspect Trace</button>` : ''}
            <button class="msg-act" type="button" data-msg-act="retry" data-idx="${idx}">Run again</button>
          </div>`}
        </article>
      </div>`;
  }).join('');

  wireCodeButtons(listEl);

  listEl.querySelectorAll('[data-tool-toggle]').forEach((btn) => {
    btn.onclick = () => {
      const target = $(`tool-steps-${btn.dataset.toolToggle}`);
      if (target) target.hidden = !target.hidden;
    };
  });
  listEl.querySelectorAll('[data-msg-art]').forEach((btn) => {
    btn.onclick = () => {
      const [mi, ai] = btn.dataset.msgArt.split(':').map(Number);
      const arts = extractArtifacts(state.messages[mi]?.content || '');
      if (arts[ai]) openArtifact(arts[ai]);
    };
  });
  listEl.querySelectorAll('[data-msg-act]').forEach((btn) => {
    btn.onclick = () => {
      const idx = Number(btn.dataset.idx);
      const msg = state.messages[idx];
      if (!msg) return;
      const act = btn.dataset.msgAct;
      if (act === 'copy') copyText(msg.content);
      else if (act === 'doc') openArtifact({ title: state.activeThreadTitle || 'Assistant Reply', lang: 'markdown', content: msg.content });
      else if (act === 'trace') { state.activeTrace = msg.meta?.steps || []; setSplit(true, 'trace'); }
      else if (act === 'retry') {
        const prevUser = [...state.messages.slice(0, idx)].reverse().find((x) => x.role === 'user');
        if (prevUser) { $('chatInput').value = prevUser.content; autoResizeInput(); sendChatMessage(); }
      }
    };
  });

  const sc = $('chatScroll');
  sc.scrollTop = sc.scrollHeight;
}

function autoResizeInput() {
  const el = $('chatInput');
  el.style.height = 'auto';
  el.style.height = `${Math.min(el.scrollHeight, 180)}px`;
}

function startNewChat() {
  state.activeThreadId = null;
  state.activeThreadTitle = 'Sakhi';
  state.messages = [];
  state.activeTrace = [];
  switchView('chat');
  renderMessages();
  $('chatInput').focus();
}

async function openThread(threadId) {
  const d = await api(`/api/threads/${encodeURIComponent(threadId)}/messages`);
  state.activeThreadId = d.thread.id;
  state.activeThreadTitle = d.thread.title || 'Chat';
  state.messages = d.messages || [];
  const lastAi = [...state.messages].reverse().find((m) => m.role === 'assistant' && m.meta?.steps?.length);
  state.activeTrace = lastAi?.meta?.steps || [];
  $('historyOverlay').hidden = true;
  switchView('chat');
  renderMessages();
}

async function sendChatMessage() {
  const text = $('chatInput').value.trim();
  if (!text || state.sending) return;
  state.sending = true;
  $('chatInput').value = '';
  autoResizeInput();
  if (state.view !== 'chat') switchView('chat');

  state.messages.push({ role: 'user', content: text, created_at: Date.now() / 1000 });
  const pendingMsg = { role: 'assistant', content: '', _pending: true, meta: {} };
  state.messages.push(pendingMsg);
  renderMessages();

  await withBusy($('btnSendChat'), async () => {
    try {
      const res = await api('/api/chat', {
        method: 'POST',
        body: JSON.stringify({ thread_id: state.activeThreadId, message: text, language: state.language || 'auto' }),
      });
      state.activeThreadId = res.thread.id;
      state.activeThreadTitle = res.thread.title;
      const idx = state.messages.indexOf(pendingMsg);
      if (idx >= 0) state.messages[idx] = res.assistant_message;
      const steps = res.assistant_message?.meta?.steps || [];
      if (steps.length) state.activeTrace = steps;
      updateHeaderTitle();
      renderMessages();
      if (state.splitOpen && state.splitPane === 'trace') renderSplitPane();
      if (!res.ok) showToast('Run reported an error — check Trace', true);
      refreshState().catch(() => {});
    } catch (err) {
      const idx = state.messages.indexOf(pendingMsg);
      if (idx >= 0) {
        state.messages[idx] = { role: 'assistant', content: `**Error:** ${err.message}`, meta: { ok: false } };
      }
      renderMessages();
      showToast(err.message, true);
    } finally {
      state.sending = false;
    }
  });
}

/* ---------- History Overlay ---------- */
function renderHistory(query = '') {
  const q = query.trim().toLowerCase();
  const rows = state.threads.filter((t) => !q || (t.title || '').toLowerCase().includes(q) || (t.preview || '').toLowerCase().includes(q));
  $('historyCount').textContent = `${rows.length} session${rows.length === 1 ? '' : 's'}`;
  if (!rows.length) {
    $('historyGroups').innerHTML = `<div class="empty">No matching conversations yet.</div>`;
    return;
  }
  const buckets = { Pinned: [], Today: [], Yesterday: [], Earlier: [] };
  rows.forEach((t) => {
    if (t.pinned) buckets.Pinned.push(t);
    else buckets[dayBucket(t.updated_at || t.created_at)].push(t);
  });
  $('historyGroups').innerHTML = Object.entries(buckets)
    .filter(([, arr]) => arr.length)
    .map(([label, arr]) => `
      <div class="history-group-label">${label}</div>
      ${arr.map((t) => `
        <div class="history-item" data-open-thr="${escHtml(t.id)}" role="button" tabindex="0">
          <div class="history-item-meta">
            <span class="history-item-title">${escHtml(t.title)}</span>
            <span class="history-item-preview">${escHtml(t.preview || 'Empty conversation')}</span>
          </div>
          <div class="btn-group">
            <span class="muted">${fmtTimeOnly(t.updated_at)}</span>
            <button class="icon-btn-sm" type="button" data-pin-thr="${escHtml(t.id)}" data-pinned="${t.pinned ? 1 : 0}" title="${t.pinned ? 'Unpin' : 'Pin'}">${t.pinned ? '★' : '☆'}</button>
            <button class="icon-btn-sm" type="button" data-del-thr="${escHtml(t.id)}" title="Delete">✕</button>
          </div>
        </div>`).join('')}`).join('');

  $('historyGroups').querySelectorAll('[data-open-thr]').forEach((row) => {
    row.onclick = (e) => {
      if (e.target.closest('button')) return;
      openThread(row.dataset.openThr).catch((err) => showToast(err.message, true));
    };
  });
  $('historyGroups').querySelectorAll('[data-pin-thr]').forEach((btn) => {
    btn.onclick = (e) => {
      e.stopPropagation();
      withBusy(btn, async () => {
        const nextPin = btn.dataset.pinned !== '1';
        await api(`/api/threads/${btn.dataset.pinThr}`, { method: 'PATCH', body: JSON.stringify({ pinned: nextPin }) });
        await refreshState();
        renderHistory($('historySearch').value);
      }).catch((err) => showToast(err.message, true));
    };
  });
  $('historyGroups').querySelectorAll('[data-del-thr]').forEach((btn) => {
    btn.onclick = (e) => {
      e.stopPropagation();
      withBusy(btn, async () => {
        const id = btn.dataset.delThr;
        await api(`/api/threads/${id}`, { method: 'DELETE' });
        if (state.activeThreadId === id) startNewChat();
        await refreshState();
        renderHistory($('historySearch').value);
      }).catch((err) => showToast(err.message, true));
    };
  });
}

/* ---------- Tasks & Triggers ---------- */
function renderTasks() {
  const f = state.taskFilter;
  const rows = state.tasks.filter((t) => f === 'all' || t.status === f);
  const openCount = state.tasks.filter((t) => t.status !== 'done').length;
  $('navTaskBadge').textContent = String(openCount);
  $('navTaskBadge').hidden = openCount === 0;

  if (!rows.length) {
    $('tasksList').innerHTML = `<div class="empty">No tasks in this view. Add one above or click the checkbox icon in the Chat composer.</div>`;
    return;
  }
  $('tasksList').innerHTML = rows.map((t) => {
    const done = t.status === 'done';
    const prioClass = t.priority === 'high' ? 'badge-err' : t.priority === 'low' ? '' : 'badge-accent';
    return `
      <article class="item-card">
        <div class="item-head">
          <div class="task-row">
            <button class="task-check ${done ? 'done' : ''}" type="button" data-task-toggle="${escHtml(t.id)}" data-done="${done ? 1 : 0}" aria-label="Toggle task complete">${done ? '✓' : ''}</button>
            <div style="min-width:0;">
              <div class="task-title ${done ? 'done' : ''}">${escHtml(t.title)}</div>
              <div class="btn-group" style="margin-top:4px;">
                <span class="badge-mini ${prioClass}">${escHtml(t.priority)}</span>
                ${t.due_date ? `<span class="badge-mini">Due ${escHtml(t.due_date)}</span>` : ''}
                ${t.notes ? `<span class="muted">${escHtml(t.notes.slice(0, 90))}</span>` : ''}
              </div>
            </div>
          </div>
          <div class="btn-group">
            <button class="btn btn-sm btn-ghost" type="button" data-task-run="${escHtml(t.id)}">Run with Sakhi</button>
            <button class="btn btn-sm btn-danger" type="button" data-task-del="${escHtml(t.id)}">Delete</button>
          </div>
        </div>
      </article>`;
  }).join('');

  $('tasksList').querySelectorAll('[data-task-toggle]').forEach((btn) => {
    btn.onclick = () => withBusy(btn, async () => {
      const next = btn.dataset.done === '1' ? 'todo' : 'done';
      await api(`/api/tasks/${btn.dataset.taskToggle}`, { method: 'PATCH', body: JSON.stringify({ status: next }) });
      await refreshState();
    }).catch((e) => showToast(e.message, true));
  });
  $('tasksList').querySelectorAll('[data-task-run]').forEach((btn) => {
    btn.onclick = () => {
      const task = state.tasks.find((x) => x.id === btn.dataset.taskRun);
      if (!task) return;
      switchView('chat');
      $('chatInput').value = `Help me execute this task and summarize the result in Markdown: ${task.title}${task.notes ? `\nNotes: ${task.notes}` : ''}`;
      autoResizeInput();
      sendChatMessage();
    };
  });
  $('tasksList').querySelectorAll('[data-task-del]').forEach((btn) => {
    btn.onclick = () => withBusy(btn, async () => {
      await api(`/api/tasks/${btn.dataset.taskDel}`, { method: 'DELETE' });
      showToast('Task deleted');
      await refreshState();
    }).catch((e) => showToast(e.message, true));
  });
}

function renderTriggers() {
  const trgs = state.triggers;
  const onCount = trgs.filter((t) => t.enabled).length;
  $('statActiveTrg').textContent = `${onCount} / ${trgs.length}`;
  if (!trgs.length) {
    $('triggersList').innerHTML = `<div class="empty">No triggers configured yet.</div>`;
    return;
  }
  $('triggersList').innerHTML = trgs.map((t) => {
    const on = Boolean(t.enabled);
    return `
      <article class="item-card">
        <div class="item-head">
          <div style="min-width:0;">
            <span class="task-title">${escHtml(t.name)}</span>
            <span class="badge-mini badge-accent">${escHtml(t.trigger_type)}: ${escHtml(t.spec)}</span>
            <span class="badge-mini">${escHtml(t.id)}</span>
            <div class="muted">Owner: ${escHtml(t.created_by)} · Runs: ${t.run_count} · Next: ${fmtTs(t.next_run_at)} · Last: ${escHtml(t.last_status || '—')}</div>
          </div>
          <div class="btn-group">
            <button class="btn btn-sm ${on ? 'btn-ok' : 'btn-ghost'}" data-trg-act="toggle" data-id="${escHtml(t.id)}" type="button">${on ? 'Enabled' : 'Disabled'}</button>
            <button class="btn btn-sm btn-primary" data-trg-act="fire" data-id="${escHtml(t.id)}" type="button">Fire Now</button>
            <button class="btn btn-sm btn-danger" data-trg-act="delete" data-id="${escHtml(t.id)}" type="button">Delete</button>
          </div>
        </div>
        <div class="muted">${escHtml(t.goal_prompt)}</div>
      </article>`;
  }).join('');

  $('triggersList').querySelectorAll('[data-trg-act]').forEach((btn) => {
    btn.onclick = () => withBusy(btn, async () => {
      const id = btn.dataset.id;
      const act = btn.dataset.trgAct;
      if (act === 'toggle') await api(`/api/triggers/${id}/toggle`, { method: 'POST' });
      else if (act === 'fire') await api(`/api/triggers/${id}/fire`, { method: 'POST' });
      else if (act === 'delete') await api(`/api/triggers/${id}`, { method: 'DELETE' });
      showToast(`Trigger ${act}d`);
      await refreshState();
    }).catch((e) => showToast(e.message, true));
  });
}

/* ---------- Docs / Files ---------- */
function guessLang(path = '') {
  const ext = path.split('.').pop().toLowerCase();
  return ({ md: 'markdown', txt: 'txt', py: 'python', js: 'javascript', ts: 'typescript', json: 'json', sh: 'bash', html: 'html', css: 'css', sql: 'sql', yml: 'yaml', yaml: 'yaml' }[ext]) || 'txt';
}

function updateDocPreview() {
  const path = $('editorPath').value.trim();
  const content = $('editorBody').value;
  const lang = guessLang(path);
  if (!content.trim()) {
    $('docPreview').innerHTML = `<p class="muted">Empty document — switch to <strong>Edit</strong> to add content.</p>`;
    return;
  }
  $('docPreview').innerHTML = lang === 'markdown' || lang === 'txt'
    ? renderMarkdown(content)
    : `<div class="code-block"><div class="code-head"><span>${escHtml(lang)}</span></div><pre><code>${highlightCode(content, lang)}</code></pre></div>`;
  wireCodeButtons($('docPreview'));
}

function setDocMode(mode) {
  state.docMode = mode;
  document.querySelectorAll('[data-docmode]').forEach((b) => b.classList.toggle('active', b.dataset.docmode === mode));
  $('docPreview').hidden = mode !== 'preview';
  $('editorBody').hidden = mode !== 'edit';
  if (mode === 'preview') updateDocPreview();
}

async function loadFiles(relPath = '.', target = 'docs') {
  const d = await api(`/api/files?path=${encodeURIComponent(relPath)}`);
  state.cwd = d.path || '.';
  if ($('fileCwd')) $('fileCwd').textContent = state.cwd === '.' ? '/' : `/${state.cwd}`;
  const container = target === 'split' ? $('splitFilesList') : $('filesList');
  if (!container) return;
  if (!d.items.length) {
    container.innerHTML = `<div class="empty">Folder is empty.</div>`;
    return;
  }
  const dirSvg = '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" style="flex-shrink:0;vertical-align:-2px;"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/></svg>';
  const fileSvg = '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" style="flex-shrink:0;vertical-align:-2px;"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6"/></svg>';
  container.innerHTML = d.items.map((it) => `
    <button class="file-row ${state.selectedFile === it.path ? 'selected' : ''}" data-path="${escHtml(it.path)}" data-dir="${it.is_dir ? '1' : '0'}" type="button">
      <span style="display:inline-flex;align-items:center;gap:7px;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${it.is_dir ? dirSvg : fileSvg}<span>${escHtml(it.name)}</span></span>
      <span class="muted">${it.is_dir ? 'open' : `${it.size} B`}</span>
    </button>`).join('');

  container.querySelectorAll('.file-row').forEach((row) => {
    row.onclick = () => withBusy(row, async () => {
      const p = row.dataset.path;
      if (row.dataset.dir === '1') {
        await loadFiles(p, target);
      } else {
        const f = await api(`/api/files/read?path=${encodeURIComponent(p)}`);
        state.selectedFile = f.path;
        $('editorPath').value = f.path;
        $('editorBody').value = f.content;
        $('btnDownloadFile').disabled = false;
        $('btnDeleteFile').disabled = false;
        $('btnAskAboutDoc').disabled = false;
        updateDocPreview();
        if (target === 'split') {
          openArtifact({ title: f.path.split('/').pop(), lang: guessLang(f.path), content: f.content, path: f.path });
        } else {
          await loadFiles(state.cwd, 'docs');
        }
      }
    }).catch((e) => showToast(e.message, true));
  });
}

/* ---------- Memory, Audit & State ---------- */
function renderMemories() {
  const el = $('memList');
  if (!state.memories.length) {
    el.innerHTML = `<div class="empty">No memories saved yet.</div>`;
    return;
  }
  el.innerHTML = state.memories.map((m) => `
    <article class="item-card">
      <div class="item-head">
        <div>
          <span class="task-title">${escHtml(m.key)}</span>
          ${m.tags ? `<span class="badge-mini badge-accent">${escHtml(m.tags)}</span>` : ''}
          <div class="muted">${fmtTs(m.updated_at)}</div>
        </div>
        <button class="btn btn-sm btn-danger" data-del-mem="${escHtml(m.key)}" type="button">Delete</button>
      </div>
      <div>${escHtml(m.value)}</div>
    </article>`).join('');
  el.querySelectorAll('[data-del-mem]').forEach((btn) => {
    btn.onclick = () => withBusy(btn, async () => {
      await api(`/api/memories/${encodeURIComponent(btn.dataset.delMem)}`, { method: 'DELETE' });
      showToast('Memory removed');
      await refreshState();
    }).catch((e) => showToast(e.message, true));
  });
}

function renderAudit() {
  const el = $('auditList');
  if (!state.audit.length) {
    el.innerHTML = `<div class="empty">No audit events yet.</div>`;
    return;
  }
  el.innerHTML = state.audit.map((r) => `
    <div class="audit-row">
      <div class="audit-meta">
        <span><strong>${escHtml(r.action)}</strong> · ${escHtml(r.actor)}</span>
        <span class="${r.ok ? '' : 'badge-err'}">${fmtTs(r.ts)}</span>
      </div>
      <div class="muted">${escHtml(r.detail)}</div>
    </div>`).join('');
}

function applyState(d) {
  state.status = d.status || {};
  state.triggers = d.triggers || [];
  state.memories = d.memories || [];
  state.audit = d.audit || [];
  state.threads = d.threads || [];
  state.tasks = d.tasks || [];

  const model = activeModelLabel(state.status);
  $('modeBadge').textContent = model;
  $('composerModelText').textContent = model;
  $('workspacePath').textContent = `Workspace: ${state.status.workspace_root || '/workspace'}${state.status.auth_enabled ? ' · Auth ON' : ''}`;
  $('statRuns24').textContent = `${d.runs_last_24h || 0} / ${state.status.max_daily_runs || 60}`;

  $('geminiKeyState').textContent = state.status.gemini_configured ? 'configured' : 'not set';
  $('geminiKeyState').className = `badge-mini ${state.status.gemini_configured ? 'badge-ok' : ''}`;
  $('groqKeyState').textContent = state.status.groq_configured ? 'configured' : 'not set';
  $('groqKeyState').className = `badge-mini ${state.status.groq_configured ? 'badge-ok' : ''}`;
  if (state.status.provider) $('setProvider').value = state.status.provider;
  if (state.status.language) {
    $('setLanguage').value = state.status.language;
    if (!localStorage.getItem('sakhi_lang')) { state.language = state.status.language; $('langSelect').value = state.language; }
  }
  if (state.status.gemini_model) $('setGeminiModel').value = state.status.gemini_model;
  if (state.status.groq_model) $('setGroqModel').value = state.status.groq_model;
  if (state.status.openai_compat_base_url) $('setCompatUrl').value = state.status.openai_compat_base_url;
  if (state.status.openai_compat_model) $('setCompatModel').value = state.status.openai_compat_model;
  if (state.status.vm_exec_url) $('setVmUrl').value = state.status.vm_exec_url;
  $('vmKeyState').textContent = state.status.vm_exec_configured ? 'connected' : 'optional';
  $('vmKeyState').className = `badge-mini ${state.status.vm_exec_configured ? 'badge-ok' : ''}`;

  renderTasks();
  renderTriggers();
  renderMemories();
  renderAudit();
  if (!$('historyOverlay').hidden) renderHistory($('historySearch').value);
}

async function refreshState() {
  const d = await api('/api/state');
  hideAuthGate();
  applyState(d);
}

function connectSSE() {
  if (state.es) state.es.close();
  if (isRemoteHost && !state.apiBase) return;
  const qs = state.token ? `?token=${encodeURIComponent(state.token)}` : '';
  const es = new EventSource(endpoint(`/api/events${qs}`));
  state.es = es;
  es.onopen = () => {
    $('sseDot').classList.remove('err');
    $('sseStatus').textContent = 'Live stream connected';
    $('sseStatus').className = 'dot-ok muted';
  };
  es.onerror = () => {
    $('sseDot').classList.add('err');
    $('sseStatus').textContent = 'Reconnecting…';
    $('sseStatus').className = 'dot-err muted';
  };
  es.addEventListener('state_changed', () => refreshState().catch(() => {}));
  es.addEventListener('run_completed', () => refreshState().catch(() => {}));
}

/* ---------- Event Bindings ---------- */
document.querySelectorAll('.rail-btn[data-view]').forEach((b) => {
  b.addEventListener('click', () => switchView(b.dataset.view));
});
$('btnBrandHome').onclick = startNewChat;
$('btnHeaderNew').onclick = startNewChat;
$('btnHistoryNewChat').onclick = () => { $('historyOverlay').hidden = true; startNewChat(); };
$('btnOpenHistory').onclick = () => {
  $('historyOverlay').hidden = false;
  renderHistory($('historySearch').value);
  $('historySearch').focus();
};
$('btnCloseHistory').onclick = () => { $('historyOverlay').hidden = true; };
$('historySearch').oninput = (e) => renderHistory(e.target.value);
$('historyOverlay').onclick = (e) => { if (e.target === $('historyOverlay')) $('historyOverlay').hidden = true; };

document.addEventListener('keydown', (e) => {
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
    e.preventDefault();
    $('historyOverlay').hidden = false;
    renderHistory($('historySearch').value);
    $('historySearch').focus();
  } else if (e.key === 'Escape') {
    $('historyOverlay').hidden = true;
    $('renameModal').hidden = true;
  }
});

// Theme toggle (defaults to Dark, persisted cleanly)
$('themeToggle').onclick = () => {
  const isDark = document.documentElement.classList.toggle('dark');
  localStorage.setItem('aether_theme', isDark ? 'dark' : 'light');
};
if (localStorage.getItem('aether_theme') === 'light') {
  document.documentElement.classList.remove('dark');
}

$('btnLock').onclick = () => {
  localStorage.removeItem('aether_access_token');
  state.token = '';
  showAuthGate('Session locked. Enter token to reconnect.');
};

$('authForm').onsubmit = (e) => {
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
    applyState(d);
    connectSSE();
    showToast('Connected to Sakhi');
  }).catch((err) => {
    $('authErr').textContent = err.message;
    $('authErr').hidden = false;
  });
};

$('btnRefreshAll').onclick = () => withBusy($('btnRefreshAll'), async () => {
  await refreshState();
  if (state.view === 'docs') await loadFiles(state.cwd, 'docs');
  showToast('Synced');
}).catch((e) => showToast(e.message, true));

$('btnToggleSplit').onclick = () => setSplit(!state.splitOpen);
$('btnCloseSplit').onclick = () => setSplit(false);
document.querySelectorAll('.seg-btn[data-spane]').forEach((b) => {
  b.onclick = () => setSplit(true, b.dataset.spane);
});

$('btnModelIndicator').onclick = () => switchView('settings');
$('btnQuickTasks').onclick = () => switchView('tasks');
$('btnQuickFiles').onclick = () => setSplit(true, 'files');

document.querySelectorAll('.home-tab').forEach((tab) => {
  tab.onclick = () => {
    state.homeCat = tab.dataset.cat;
    document.querySelectorAll('.home-tab').forEach((t) => t.classList.toggle('active', t === tab));
    renderHomeCards();
  };
});

$('chatInput').addEventListener('input', autoResizeInput);
$('chatInput').addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault();
    sendChatMessage();
  }
});
$('chatForm').onsubmit = (e) => { e.preventDefault(); sendChatMessage(); };

$('btnAddAsTask').onclick = () => withBusy($('btnAddAsTask'), async () => {
  const txt = $('chatInput').value.trim();
  if (!txt) { switchView('tasks'); $('taskTitle').focus(); return; }
  await api('/api/tasks', { method: 'POST', body: JSON.stringify({ title: txt.slice(0, 140), notes: txt.length > 140 ? txt : '' }) });
  $('chatInput').value = '';
  autoResizeInput();
  showToast('Saved to Tasks');
  await refreshState();
}).catch((e) => showToast(e.message, true));

// Rename Thread Modal
$('btnThreadTitle').onclick = () => {
  if (state.view !== 'chat') return;
  if (!state.activeThreadId) { $('btnOpenHistory').click(); return; }
  $('renameInput').value = state.activeThreadTitle;
  $('renameModal').hidden = false;
  $('renameInput').focus();
};
$('btnCancelRename').onclick = () => { $('renameModal').hidden = true; };
$('renameForm').onsubmit = (e) => {
  e.preventDefault();
  if (!state.activeThreadId) return;
  withBusy($('btnSaveRename'), async () => {
    const title = $('renameInput').value.trim();
    const res = await api(`/api/threads/${state.activeThreadId}`, { method: 'PATCH', body: JSON.stringify({ title }) });
    state.activeThreadTitle = res.thread.title;
    updateHeaderTitle();
    $('renameModal').hidden = true;
    await refreshState();
    showToast('Renamed');
  }).catch((err) => showToast(err.message, true));
};

// Tasks & Triggers Forms
document.querySelectorAll('[data-tfilter]').forEach((btn) => {
  btn.onclick = () => {
    state.taskFilter = btn.dataset.tfilter;
    document.querySelectorAll('[data-tfilter]').forEach((b) => b.classList.toggle('active', b === btn));
    renderTasks();
  };
});

$('taskForm').onsubmit = (e) => {
  e.preventDefault();
  withBusy($('btnCreateTask'), async () => {
    await api('/api/tasks', {
      method: 'POST',
      body: JSON.stringify({
        title: $('taskTitle').value.trim(),
        priority: $('taskPriority').value,
        due_date: $('taskDue').value,
      }),
    });
    $('taskForm').reset();
    showToast('Task added');
    await refreshState();
  }).catch((err) => showToast(err.message, true));
};

$('triggerForm').onsubmit = (e) => {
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
};

// Docs View
document.querySelectorAll('[data-docmode]').forEach((b) => { b.onclick = () => setDocMode(b.dataset.docmode); });
$('btnDocsUp').onclick = () => {
  const parent = state.cwd === '.' || !state.cwd.includes('/') ? '.' : state.cwd.split('/').slice(0, -1).join('/') || '.';
  loadFiles(parent, 'docs').catch((e) => showToast(e.message, true));
};
$('btnDocsNew').onclick = () => {
  state.selectedFile = null;
  $('editorPath').value = state.cwd === '.' ? 'notes/new_doc.md' : `${state.cwd}/new_doc.md`;
  $('editorBody').value = '';
  $('btnDownloadFile').disabled = true;
  $('btnDeleteFile').disabled = true;
  $('btnAskAboutDoc').disabled = true;
  setDocMode('edit');
  $('editorBody').focus();
};
$('btnSaveFile').onclick = () => withBusy($('btnSaveFile'), async () => {
  const path = $('editorPath').value.trim();
  if (!path) throw new Error('Enter a relative file path first.');
  await api('/api/files/write', { method: 'POST', body: JSON.stringify({ path, content: $('editorBody').value }) });
  state.selectedFile = path;
  $('btnDownloadFile').disabled = false;
  $('btnDeleteFile').disabled = false;
  $('btnAskAboutDoc').disabled = false;
  updateDocPreview();
  showToast(`Saved ${path}`);
  await loadFiles(state.cwd, 'docs');
}).catch((e) => showToast(e.message, true));
$('btnDeleteFile').onclick = () => withBusy($('btnDeleteFile'), async () => {
  if (!state.selectedFile) return;
  await api(`/api/files?path=${encodeURIComponent(state.selectedFile)}`, { method: 'DELETE' });
  showToast(`Deleted ${state.selectedFile}`);
  state.selectedFile = null;
  $('editorPath').value = '';
  $('editorBody').value = '';
  $('btnDownloadFile').disabled = true;
  $('btnDeleteFile').disabled = true;
  $('btnAskAboutDoc').disabled = true;
  updateDocPreview();
  await loadFiles(state.cwd, 'docs');
}).catch((e) => showToast(e.message, true));
$('btnDownloadFile').onclick = () => {
  if (!state.selectedFile) return;
  const qs = state.token ? `&token=${encodeURIComponent(state.token)}` : '';
  window.open(endpoint(`/api/files/download?path=${encodeURIComponent(state.selectedFile)}${qs}`), '_blank', 'noopener');
};
$('btnAskAboutDoc').onclick = () => {
  if (!state.selectedFile) return;
  switchView('chat');
  $('chatInput').value = `Read ${state.selectedFile} and give me a crisp Markdown summary with key action items.`;
  autoResizeInput();
  $('chatInput').focus();
};

// Memory & Settings Forms
$('memForm').onsubmit = (e) => {
  e.preventDefault();
  withBusy($('btnSaveMem'), async () => {
    await api('/api/memories', {
      method: 'POST',
      body: JSON.stringify({ key: $('memKey').value.trim(), value: $('memVal').value.trim(), tags: $('memTags').value.trim() }),
    });
    $('memForm').reset();
    showToast('Memory saved');
    await refreshState();
  }).catch((err) => showToast(err.message, true));
};

$('settingsForm').onsubmit = (e) => {
  e.preventDefault();
  withBusy($('btnSaveSettings'), async () => {
    await api('/api/settings', {
      method: 'POST',
      body: JSON.stringify({
        llm_provider: $('setProvider').value,
        default_language: $('setLanguage').value,
        openai_compat_base_url: $('setCompatUrl').value,
        openai_compat_model: $('setCompatModel').value,
        gemini_api_key: $('setGeminiKey').value,
        gemini_model: $('setGeminiModel').value,
        groq_api_key: $('setGroqKey').value,
        groq_model: $('setGroqModel').value,
        vm_exec_url: $('setVmUrl').value,
        vm_exec_token: $('setVmToken').value,
      }),
    });
    $('setGeminiKey').value = '';
    $('setGroqKey').value = '';
    $('setVmToken').value = '';
    state.language = $('setLanguage').value;
    $('langSelect').value = state.language;
    localStorage.setItem('sakhi_lang', state.language);
    showToast('Settings saved securely');
    await refreshState();
  }).catch((err) => showToast(err.message, true));
};

// Virtual System & Terminal
async function loadVmStatus() {
  const vm = await api('/api/vm/status');
  const ch = vm.cloud_vm_health;
  const cloudLive = Boolean(ch && ch.ok);
  $('vmRuntime').textContent = cloudLive ? 'Oracle + Colab Ubuntu' : 'Oracle Sandbox';
  if (cloudLive && ch.ram_avail_mb) {
    $('vmRam').textContent = `${Math.round(ch.ram_avail_mb / 1024)} / ${Math.round(ch.ram_total_mb / 1024)} GB (Cloud)`;
    $('vmDisk').textContent = `${ch.disk_free_gb} GB (Cloud)`;
    $('vmBridge').textContent = ch.gpu ? ch.gpu.split(',')[0] : 'Live';
  } else {
    $('vmRam').textContent = vm.mem_avail_mb ? `${vm.mem_avail_mb} / ${vm.mem_total_mb} MiB` : '—';
    $('vmDisk').textContent = `${vm.disk_free_gb} / ${vm.disk_total_gb} GB`;
    $('vmBridge').textContent = vm.cloud_vm_configured ? 'Offline' : 'Not linked';
  }
  $('vmTargetWrap').hidden = !vm.cloud_vm_configured;
  if (cloudLive && $('termUseCloudVm')) $('termUseCloudVm').checked = true;
  const binSrc = cloudLive && ch.binaries ? ch.binaries : (vm.binaries || {});
  const binBadges = Object.entries(binSrc).map(([k, ok]) => `<span class="badge-mini ${ok ? 'badge-ok' : ''}">${escHtml(k)}: ${ok ? 'yes' : 'no'}</span>`);
  const srcBadges = (vm.internet_search || []).map((s) => `<span class="badge-mini badge-accent">${escHtml(s)}</span>`);
  $('vmBinsRow').innerHTML = [...binBadges, ...srcBadges].join('');
}

$('btnRefreshVm').onclick = () => withBusy($('btnRefreshVm'), () => loadVmStatus()).catch((e) => showToast(e.message, true));
document.querySelectorAll('[data-cmd]').forEach((b) => {
  b.onclick = () => { $('termCmd').value = b.dataset.cmd; $('termCmd').focus(); };
});
$('termForm').onsubmit = (e) => {
  e.preventDefault();
  const cmd = $('termCmd').value.trim();
  if (!cmd) return;
  withBusy($('btnRunTerm'), async () => {
    const useCloudVm = Boolean($('termUseCloudVm')?.checked);
    const out = $('termOutput');
    out.textContent += `\n$ ${cmd}\n`;
    const res = await api('/api/terminal', { method: 'POST', body: JSON.stringify({ command: cmd, use_cloud_vm: useCloudVm }) });
    const body = res.stdout || res.stderr || res.error || '(no output)';
    out.textContent += `${body.trim()}\n[rc=${res.returncode ?? (res.ok ? 0 : 'err')} · ${res.runtime || 'sandbox'}${res.elapsed_sec !== undefined ? ` · ${res.elapsed_sec}s` : ''}]\n`;
    out.scrollTop = out.scrollHeight;
  }).catch((err) => showToast(err.message, true));
};

// Boot
renderHomeCards();
$('langSelect').value = state.language;
$('langSelect').onchange = () => {
  state.language = $('langSelect').value;
  localStorage.setItem('sakhi_lang', state.language);
  showToast(`Language: ${state.language}`);
};
if ($('btnMobileSettings')) $('btnMobileSettings').onclick = () => switchView('settings');
if ($('btnMobileTheme')) $('btnMobileTheme').onclick = () => $('themeToggle').click();
if (isRemoteHost && (!state.apiBase || !state.token)) {
  showAuthGate();
} else {
  refreshState().then(() => connectSSE()).catch(() => {});
}
