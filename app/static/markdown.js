// Lightweight XSS-safe Markdown + GFM Table + Syntax Highlighter for Sakhi (zero external CDN!)

export function escHtml(s) {
  return String(s ?? '').replace(/[&<>"']/g, (c) => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]
  ));
}

function safeUrl(raw) {
  const s = String(raw || '').trim();
  if (/^(https?:\/\/|mailto:)/i.test(s)) return s;
  return '#';
}

const KW_MAP = {
  py: /\b(def|class|return|import|from|as|if|elif|else|for|while|try|except|finally|with|async|await|True|False|None|and|or|not|in|is|lambda|yield|pass|break|continue|raise)\b/g,
  python: /\b(def|class|return|import|from|as|if|elif|else|for|while|try|except|finally|with|async|await|True|False|None|and|or|not|in|is|lambda|yield|pass|break|continue|raise)\b/g,
  js: /\b(const|let|var|function|return|import|export|from|default|if|else|for|while|try|catch|finally|async|await|new|class|extends|true|false|null|undefined|typeof|instanceof)\b/g,
  javascript: /\b(const|let|var|function|return|import|export|from|default|if|else|for|while|try|catch|finally|async|await|new|class|extends|true|false|null|undefined|typeof|instanceof)\b/g,
  ts: /\b(const|let|var|function|return|import|export|from|default|interface|type|if|else|for|while|try|catch|finally|async|await|new|class|extends|true|false|null|undefined|readonly|as)\b/g,
  typescript: /\b(const|let|var|function|return|import|export|from|default|interface|type|if|else|for|while|try|catch|finally|async|await|new|class|extends|true|false|null|undefined|readonly|as)\b/g,
  bash: /\b(if|then|else|fi|for|do|done|while|export|local|return|echo|cd|ls|mkdir|rm|cp|mv|grep|sed|awk|curl|git|python3|node|npx|sudo|systemctl|chmod)\b/g,
  sh: /\b(if|then|else|fi|for|do|done|while|export|local|return|echo|cd|ls|mkdir|rm|cp|mv|grep|sed|awk|curl|git|python3|node|npx|sudo|systemctl|chmod)\b/g,
  sql: /\b(SELECT|FROM|WHERE|INSERT|INTO|VALUES|UPDATE|SET|DELETE|CREATE|TABLE|INDEX|IF|NOT|EXISTS|PRIMARY|KEY|FOREIGN|REFERENCES|ORDER|BY|LIMIT|JOIN|ON|GROUP|AS|AND|OR|DESC|ASC)\b/gi,
};

export function highlightCode(rawCode, lang = '') {
  const escaped = escHtml(rawCode);
  const key = String(lang || '').toLowerCase().trim();
  if (key === 'json') {
    return escaped
      .replace(/(&quot;(?:\\.|[^&]|&(?!quot;))*?&quot;)(\s*:)/g, '<span class="syn-kw">$1</span>$2')
      .replace(/(&quot;(?:\\.|[^&]|&(?!quot;))*?&quot;)/g, '<span class="syn-str">$1</span>')
      .replace(/\b(-?\d+(?:\.\d+)?)\b/g, '<span class="syn-num">$1</span>')
      .replace(/\b(true|false|null)\b/g, '<span class="syn-kw">$1</span>');
  }

  const slots = [];
  const stash = (html) => {
    const idx = slots.length;
    slots.push(html);
    return `\u0000S${idx}\u0000`;
  };

  let out = escaped;
  // Comments
  if (key === 'py' || key === 'python' || key === 'bash' || key === 'sh' || key === 'yaml' || key === 'yml') {
    out = out.replace(/(#[^\n]*)/g, (m) => stash(`<span class="syn-com">${m}</span>`));
  } else if (key === 'sql') {
    out = out.replace(/(--[^\n]*)/g, (m) => stash(`<span class="syn-com">${m}</span>`));
  } else {
    out = out.replace(/(\/\/[^\n]*|\/\*[\s\S]*?\*\/)/g, (m) => stash(`<span class="syn-com">${m}</span>`));
  }
  // Strings
  out = out.replace(/(&quot;(?:\\.|(?!&quot;)[\s\S])*?&quot;|&#39;(?:\\.|(?!&#39;)[\s\S])*?&#39;|`[^`]*`)/g, (m) => stash(`<span class="syn-str">${m}</span>`));
  // Keywords (stashed so numbers/later passes NEVER match inside HTML attributes like class="syn-kw"!)
  const kwRe = KW_MAP[key];
  if (kwRe) out = out.replace(kwRe, (m) => stash(`<span class="syn-kw">${m}</span>`));
  // Numbers (stashed too — zero regex interference!)
  out = out.replace(/\b(\d+(?:\.\d+)?)\b/g, (m) => stash(`<span class="syn-num">${m}</span>`));
  // Restore stashed tokens
  return out.replace(/\u0000S(\d+)\u0000/g, (_, i) => slots[Number(i)] || '');
}

function renderInline(raw) {
  const slots = [];
  const stash = (html) => {
    const i = slots.length;
    slots.push(html);
    return `\u0000I${i}\u0000`;
  };

  let s = escHtml(raw);
  // Inline code first so inner * _ [ ] stay literal
  s = s.replace(/`([^`\n]+)`/g, (_, code) => stash(`<code>${code}</code>`));
  // Markdown links [label](url)
  s = s.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (_, label, url) => {
    const safe = safeUrl(url);
    return stash(`<a href="${escHtml(safe)}" target="_blank" rel="noopener noreferrer">${label}</a>`);
  });
  // Auto-link bare URLs
  s = s.replace(/(^|\s)(https?:\/\/[^\s<]+)/g, (_, lead, url) => (
    `${lead}${stash(`<a href="${escHtml(safeUrl(url))}" target="_blank" rel="noopener noreferrer">${url}</a>`)}`
  ));
  // Bold / Italic / Strike
  s = s.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
  s = s.replace(/~~([^~]+)~~/g, '<del>$1</del>');
  s = s.replace(/(^|[^\*])\*([^*\n]+)\*/g, '$1<em>$2</em>');
  return s.replace(/\u0000I(\d+)\u0000/g, (_, i) => slots[Number(i)] || '');
}

function parseTable(lines, start) {
  if (start + 1 >= lines.length) return null;
  const header = lines[start].trim();
  const sep = lines[start + 1].trim();
  if (!header.includes('|') || !/^\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?$/.test(sep)) return null;
  const splitRow = (ln) => ln.replace(/^\||\|$/g, '').split('|').map((c) => c.trim());
  const ths = splitRow(header).map((c) => `<th>${renderInline(c)}</th>`).join('');
  let i = start + 2;
  const bodyRows = [];
  while (i < lines.length && lines[i].trim().includes('|') && lines[i].trim() !== '') {
    const tds = splitRow(lines[i].trim()).map((c) => `<td>${renderInline(c)}</td>`).join('');
    bodyRows.push(`<tr>${tds}</tr>`);
    i += 1;
  }
  return {
    html: `<div class="md-table-wrap"><table><thead><tr>${ths}</tr></thead><tbody>${bodyRows.join('')}</tbody></table></div>`,
    next: i,
  };
}

export function extractArtifacts(rawText) {
  const artifacts = [];
  const fenceRe = /```([a-zA-Z0-9_-]*)\n([\s\S]*?)```/g;
  let m;
  let idx = 0;
  while ((m = fenceRe.exec(String(rawText || ''))) !== null) {
    idx += 1;
    const lang = (m[1] || 'text').toLowerCase();
    const code = m[2].replace(/\n$/, '');
    if (code.split('\n').length >= 6 || code.length >= 220) {
      artifacts.push({ id: `art_${idx}`, title: `Code Snippet #${idx} (${lang})`, lang, content: code });
    }
  }
  return artifacts;
}

export function renderMarkdown(rawText) {
  const src = String(rawText ?? '').replace(/\r\n/g, '\n');
  if (!src.trim()) return '';

  // 1. Stash fenced code blocks so inner text is never parsed as Markdown
  const blocks = [];
  const withPlaceholders = src.replace(/```([a-zA-Z0-9_-]*)\n([\s\S]*?)```/g, (_, lang, code) => {
    const idx = blocks.length;
    const cleanLang = (lang || 'text').toLowerCase();
    const trimmed = code.replace(/\n$/, '');
    blocks.push({ lang: cleanLang, code: trimmed });
    return `\n\u0000B${idx}\u0000\n`;
  });

  const lines = withPlaceholders.split('\n');
  const html = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    const trimmed = line.trim();
    if (!trimmed) { i += 1; continue; }

    const bMatch = /^\u0000B(\d+)\u0000$/.exec(trimmed);
    if (bMatch) {
      const b = blocks[Number(bMatch[1])];
      const safeRaw = encodeURIComponent(b.code);
      html.push(
        `<div class="code-block" data-lang="${escHtml(b.lang)}" data-raw="${safeRaw}">` +
        `<div class="code-head"><span>${escHtml(b.lang)}</span>` +
        `<div class="code-head-actions">` +
        `<button class="code-btn" type="button" data-code-act="doc">Open in Doc</button>` +
        `<button class="code-btn" type="button" data-code-act="copy">Copy</button>` +
        `</div></div>` +
        `<pre><code>${highlightCode(b.code, b.lang)}</code></pre></div>`
      );
      i += 1;
      continue;
    }

    // Horizontal rule
    if (/^(-{3,}|\*{3,}|_{3,})$/.test(trimmed)) {
      html.push('<hr />');
      i += 1;
      continue;
    }

    // Headings
    const hMatch = /^(#{1,4})\s+(.+)$/.exec(trimmed);
    if (hMatch) {
      const lvl = hMatch[1].length;
      html.push(`<h${lvl}>${renderInline(hMatch[2])}</h${lvl}>`);
      i += 1;
      continue;
    }

    // GFM Table
    const tbl = parseTable(lines, i);
    if (tbl) {
      html.push(tbl.html);
      i = tbl.next;
      continue;
    }

    // Blockquote
    if (trimmed.startsWith('>')) {
      const quoteLines = [];
      while (i < lines.length && lines[i].trim().startsWith('>')) {
        quoteLines.push(lines[i].trim().replace(/^>\s?/, ''));
        i += 1;
      }
      html.push(`<blockquote>${quoteLines.map((q) => renderInline(q)).join('<br />')}</blockquote>`);
      continue;
    }

    // Unordered list
    if (/^[-*+]\s+/.test(trimmed)) {
      const items = [];
      while (i < lines.length && /^[-*+]\s+/.test(lines[i].trim())) {
        items.push(`<li>${renderInline(lines[i].trim().replace(/^[-*+]\s+/, ''))}</li>`);
        i += 1;
      }
      html.push(`<ul>${items.join('')}</ul>`);
      continue;
    }

    // Ordered list
    if (/^\d+\.\s+/.test(trimmed)) {
      const items = [];
      while (i < lines.length && /^\d+\.\s+/.test(lines[i].trim())) {
        items.push(`<li>${renderInline(lines[i].trim().replace(/^\d+\.\s+/, ''))}</li>`);
        i += 1;
      }
      html.push(`<ol>${items.join('')}</ol>`);
      continue;
    }

    // Paragraph (join contiguous plain lines)
    const para = [];
    while (i < lines.length) {
      const cur = lines[i].trim();
      if (!cur || /^\u0000B\d+\u0000$/.test(cur) || /^(#{1,4}\s|[-*+]\s|\d+\.\s|>|(-{3,}|\*{3,}|_{3,})$)/.test(cur)) break;
      if (parseTable(lines, i)) break;
      para.push(renderInline(cur));
      i += 1;
    }
    html.push(`<p>${para.join('<br />')}</p>`);
  }

  return html.join('');
}
