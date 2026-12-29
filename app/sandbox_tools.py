"""Jailed Body Tools — Real Web Search, Clean Article Reader, Code/File Ops, Python Runner, Tasks, Triggers & Cloud VM Bridge."""
from __future__ import annotations

import fnmatch
import html as html_lib
import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import time
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import httpx

from . import db

PROJECT_ROOT = Path(__file__).resolve().parent.parent
WORKSPACE_ROOT = Path(os.environ.get("SANDBOX_WORKSPACE", str(PROJECT_ROOT / "sandbox_workspace"))).resolve()
WORKSPACE_ROOT.mkdir(parents=True, exist_ok=True)

USER_AGENT = "SakhiPersonalAgent/1.0 (+https://github.com/ImBajrangi/sakhi)"


def _max_triggers() -> int:
    return int(os.environ.get("MAX_TRIGGERS", "20"))


def _min_interval_sec() -> int:
    return max(60, int(os.environ.get("MIN_INTERVAL_SECONDS", "300")))


def _cmd_timeout() -> int:
    return max(5, min(180, int(os.environ.get("COMMAND_TIMEOUT_SECONDS", "45"))))


def resolve_safe_path(rel_path: str) -> Path:
    """Guarantee path stays strictly inside WORKSPACE_ROOT (prevents ../../ escapes & symlink jailbreak)."""
    cleaned = (rel_path or ".").lstrip("/")
    candidate = (WORKSPACE_ROOT / cleaned).resolve()
    if candidate != WORKSPACE_ROOT and not candidate.is_relative_to(WORKSPACE_ROOT):
        raise ValueError(f"Sandbox boundary violation: {rel_path!r} escapes workspace.")
    return candidate


def compute_next_run(trigger_type: str, spec: str, now_ts: Optional[float] = None) -> Optional[float]:
    now = now_ts if now_ts is not None else time.time()
    if trigger_type == "interval":
        sec = max(_min_interval_sec(), int(float(spec)))
        return now + sec
    if trigger_type == "daily":
        m = re.fullmatch(r"(\d{1,2}):(\d{2})", spec.strip())
        if not m:
            raise ValueError("daily trigger spec must be HH:MM (24-hour)")
        hh, mm = int(m.group(1)), int(m.group(2))
        if not (0 <= hh <= 23 and 0 <= mm <= 59):
            raise ValueError("Invalid HH:MM time")
        dt = datetime.fromtimestamp(now)
        target = dt.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if target.timestamp() <= now + 5:
            target += timedelta(days=1)
        return target.timestamp()
    return None


def _is_private_or_blocked_host(url: str) -> Optional[str]:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return f"Blocked URL scheme: {parsed.scheme!r}"
    host = (parsed.hostname or "").strip()
    if not host:
        return "Missing hostname"
    if host.lower() in ("localhost", "metadata.google.internal"):
        return f"Blocked internal host: {host}"
    try:
        infos = socket.getaddrinfo(host, None)
        for info in infos:
            ip = ipaddress.ip_address(info[4][0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                return f"Blocked non-public IP: {ip}"
    except Exception:
        return f"Unable to resolve host: {host}"
    return None


def _safe_http_get(url: str, timeout: float = 12.0, max_redirects: int = 4) -> httpx.Response:
    """Follow public HTTP redirects safely while SSRF-checking every hop."""
    cur = url
    with httpx.Client(timeout=timeout, follow_redirects=False, headers={"User-Agent": USER_AGENT}) as client:
        for _ in range(max_redirects + 1):
            err = _is_private_or_blocked_host(cur)
            if err:
                raise ValueError(err)
            r = client.get(cur)
            if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                cur = urllib.parse.urljoin(cur, r.headers["location"])
                continue
            return r
    raise ValueError("Too many redirects")


class _CleanTextExtractor(HTMLParser):
    """Lightweight stdlib HTML -> readable article text extractor (zero RAM bloat)."""

    SKIP_TAGS = {"script", "style", "noscript", "svg", "head", "nav", "footer", "aside", "form", "iframe", "button"}
    BLOCK_TAGS = {"p", "div", "article", "section", "h1", "h2", "h3", "h4", "li", "tr", "br", "blockquote", "pre"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._in_title = False
        self.title = ""
        self.description = ""
        self._chunks: List[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        if t == "meta":
            ad = {k.lower(): (v or "") for k, v in attrs}
            if ad.get("name", "").lower() == "description" or ad.get("property", "").lower() == "og:description":
                if not self.description and ad.get("content"):
                    self.description = ad["content"].strip()[:400]
        if t == "title":
            self._in_title = True
        if t in self.SKIP_TAGS:
            self._skip_depth += 1
        elif self._skip_depth == 0 and t in self.BLOCK_TAGS:
            self._chunks.append("\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "title":
            self._in_title = False
        if t in self.SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
        elif self._skip_depth == 0 and t in self.BLOCK_TAGS:
            self._chunks.append("\n")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
        if self._skip_depth == 0:
            s = data.strip()
            if s:
                self._chunks.append(s + " ")

    def text(self) -> str:
        raw = "".join(self._chunks)
        raw = re.sub(r"[ \t]+", " ", raw)
        lines = [ln.strip() for ln in raw.splitlines()]
        clean = [ln for ln in lines if len(ln) >= 2]
        return re.sub(r"\n{3,}", "\n\n", "\n".join(clean)).strip()


def _strip_tags(s: str) -> str:
    return html_lib.unescape(re.sub(r"<[^>]+>", " ", s or "")).strip()


def _parse_rss_or_atom(xml_text: str, limit: int = 8) -> List[Dict[str, str]]:
    items: List[Dict[str, str]] = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return items

    # RSS 2.0 <item>
    for el in root.findall(".//item")[:limit]:
        title = _strip_tags(el.findtext("title") or "")
        link = (el.findtext("link") or "").strip()
        desc = _strip_tags(el.findtext("description") or "")[:320]
        pub = (el.findtext("pubDate") or "").strip()[:32]
        if title and link:
            items.append({"title": title, "url": link, "snippet": desc, "published": pub})

    if items:
        return items

    # Atom <entry>
    ns = {"a": "http://www.w3.org/2005/Atom"}
    entries = root.findall(".//a:entry", ns) or root.findall(".//entry")
    for el in entries[:limit]:
        title_el = el.find("a:title", ns)
        if title_el is None:
            title_el = el.find("title")
        link_el = el.find("a:link", ns)
        if link_el is None:
            link_el = el.find("link")
        sum_el = el.find("a:summary", ns)
        if sum_el is None:
            sum_el = el.find("a:content", ns) or el.find("summary") or el.find("content")
        pub_el = el.find("a:published", ns)
        if pub_el is None:
            pub_el = el.find("a:updated", ns) or el.find("published") or el.find("updated")
        title = _strip_tags("".join(title_el.itertext()) if title_el is not None else "")
        link = (link_el.attrib.get("href") if link_el is not None else "") or ""
        desc = _strip_tags("".join(sum_el.itertext()) if sum_el is not None else "")[:320]
        pub = (pub_el.text or "").strip()[:32] if pub_el is not None else ""
        if title and link:
            items.append({"title": title, "url": link, "snippet": desc, "published": pub})
    return items


def web_search(query: str, scope: str = "web", lang: str = "en") -> Dict[str, Any]:
    """Live zero-key internet search across Bing Web RSS, Google/Bing News RSS, The Verge, TechCrunch, HN, GitHub, ArXiv & Wikipedia."""
    q = (query or "").strip()
    sc = (scope or "web").lower().strip()
    if not q and sc != "tech_news":
        return {"ok": False, "error": "Empty search query."}
    enc = urllib.parse.quote_plus(q)
    results: List[Dict[str, str]] = []
    sources_used: List[str] = []
    errors: List[str] = []

    def fetch_rss(label: str, url: str, lim: int = 8) -> None:
        try:
            r = _safe_http_get(url, timeout=9.0)
            if r.status_code == 200:
                parsed = _parse_rss_or_atom(r.text, limit=lim)
                if parsed:
                    results.extend(parsed)
                    sources_used.append(label)
            else:
                errors.append(f"{label}:HTTP_{r.status_code}")
        except Exception as exc:
            errors.append(f"{label}:{exc}")

    try:
        if sc == "tech_news" or (sc == "news" and any(k in q.lower() for k in ("tech", "ai", "software", "chip", "gpu"))):
            fetch_rss("the_verge", "https://www.theverge.com/rss/index.xml", 4)
            fetch_rss("techcrunch", "https://techcrunch.com/feed/", 4)
            if q:
                hl = "hi" if lang == "hi" else "en-IN"
                ceid = "IN:hi" if lang == "hi" else "IN:en"
                fetch_rss("google_news", f"https://news.google.com/rss/search?q={enc}&hl={hl}&gl=IN&ceid={ceid}", 5)
            try:
                r = _safe_http_get("https://hn.algolia.com/api/v1/search?tags=front_page&hitsPerPage=4", timeout=8.0)
                if r.status_code == 200:
                    for h in r.json().get("hits", []):
                        results.append({
                            "title": h.get("title") or "",
                            "url": h.get("url") or f"https://news.ycombinator.com/item?id={h.get('objectID')}",
                            "snippet": f"HN points={h.get('points', 0)} comments={h.get('num_comments', 0)}",
                            "published": (h.get("created_at") or "")[:10],
                        })
                    sources_used.append("hacker_news")
            except Exception as exc:
                errors.append(f"hn:{exc}")

        elif sc == "news":
            hl = "hi" if lang == "hi" else "en-IN"
            ceid = "IN:hi" if lang == "hi" else "IN:en"
            fetch_rss("google_news", f"https://news.google.com/rss/search?q={enc}&hl={hl}&gl=IN&ceid={ceid}", 6)
            fetch_rss("bing_news", f"https://www.bing.com/news/search?q={enc}&format=rss", 5)

        elif sc == "github":
            r = _safe_http_get(f"https://api.github.com/search/repositories?q={enc}&sort=stars&per_page=6", timeout=9.0)
            if r.status_code == 200:
                for it in r.json().get("items", []):
                    results.append({
                        "title": f"{it.get('full_name')} (★ {it.get('stargazers_count', 0)})",
                        "url": it.get("html_url") or "",
                        "snippet": (it.get("description") or "")[:280],
                        "published": (it.get("pushed_at") or "")[:10],
                    })
                sources_used.append("github")

        elif sc == "arxiv":
            fetch_rss("arxiv", f"https://export.arxiv.org/api/query?search_query=all:{enc}&max_results=6", 6)

        elif sc == "hn":
            r = _safe_http_get(f"https://hn.algolia.com/api/v1/search?query={enc}&hitsPerPage=6", timeout=9.0)
            if r.status_code == 200:
                for h in r.json().get("hits", []):
                    results.append({
                        "title": h.get("title") or h.get("story_title") or "",
                        "url": h.get("url") or f"https://news.ycombinator.com/item?id={h.get('objectID')}",
                        "snippet": f"HN points={h.get('points', 0)} author={h.get('author', '')}",
                        "published": (h.get("created_at") or "")[:10],
                    })
                sources_used.append("hacker_news")

        elif sc == "wiki":
            wiki_host = "hi.wikipedia.org" if lang == "hi" else "en.wikipedia.org"
            r = _safe_http_get(f"https://{wiki_host}/w/api.php?action=opensearch&search={enc}&limit=5&format=json", timeout=8.0)
            if r.status_code == 200:
                arr = r.json()
                for t, d, u in zip(arr[1], arr[2], arr[3]):
                    results.append({"title": t, "url": u, "snippet": d or "Wikipedia article", "published": ""})
                sources_used.append(wiki_host)

        else:  # general web search
            fetch_rss("bing_web", f"https://www.bing.com/search?q={enc}&format=rss", 8)
            if len(results) < 3:
                fetch_rss("google_news", f"https://news.google.com/rss/search?q={enc}&hl=en-IN&gl=IN&ceid=IN:en", 4)
            if len(results) < 2:
                r = _safe_http_get(f"https://hn.algolia.com/api/v1/search?query={enc}&hitsPerPage=4", timeout=8.0)
                if r.status_code == 200:
                    for h in r.json().get("hits", []):
                        results.append({
                            "title": h.get("title") or "",
                            "url": h.get("url") or f"https://news.ycombinator.com/item?id={h.get('objectID')}",
                            "snippet": f"HN points={h.get('points', 0)}",
                            "published": (h.get("created_at") or "")[:10],
                        })
                    sources_used.append("hacker_news")
    except Exception as exc:
        errors.append(str(exc))

    # Deduplicate by URL/title
    seen = set()
    deduped = []
    for it in results:
        key = (it.get("url") or it.get("title") or "").lower()
        if not key or key in seen:
            continue
        seen.add(key)
        deduped.append(it)
        if len(deduped) >= 10:
            break

    return {
        "ok": len(deduped) > 0,
        "query": q,
        "scope": sc,
        "sources": sources_used,
        "results": deduped,
        "errors": errors[:3],
    }


def web_read(url: str) -> Dict[str, Any]:
    """Fetch any public URL and return clean readable text (HTML stripped!) or formatted JSON/text."""
    try:
        r = _safe_http_get(url, timeout=12.0)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}

    ctype = (r.headers.get("content-type") or "").lower()
    final_url = str(r.url)
    if "json" in ctype:
        return {"ok": r.status_code < 400, "status": r.status_code, "url": final_url, "content_type": ctype, "text": r.text[:9000]}
    if "html" in ctype or r.text.lstrip().lower().startswith(("<!doctype", "<html")):
        parser = _CleanTextExtractor()
        try:
            parser.feed(r.text)
            parser.close()
        except Exception:
            pass
        body_text = parser.text()
        if len(body_text) < 40 and parser.description:
            body_text = parser.description
        return {
            "ok": r.status_code < 400,
            "status": r.status_code,
            "url": final_url,
            "title": parser.title.strip()[:200],
            "description": parser.description,
            "text": body_text[:9000],
        }
    return {"ok": r.status_code < 400, "status": r.status_code, "url": final_url, "content_type": ctype, "text": r.text[:9000]}


def download_url(url: str, dest_path: str) -> Dict[str, Any]:
    """Download a public file straight into the isolated sandbox workspace (15 MB cap)."""
    target = resolve_safe_path(dest_path)
    try:
        r = _safe_http_get(url, timeout=20.0)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    if r.status_code >= 400:
        return {"ok": False, "error": f"HTTP {r.status_code} downloading {url}"}
    data = r.content
    if len(data) > 15_000_000:
        return {"ok": False, "error": "File exceeds 15 MB sandbox download cap."}
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return {"ok": True, "url": str(r.url), "path": str(target.relative_to(WORKSPACE_ROOT)), "bytes": len(data)}


def _scrubbed_env() -> Dict[str, str]:
    """Strip all API keys & secrets before executing sandboxed shell/python commands."""
    safe_keys = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "TERM")
    env = {k: os.environ[k] for k in safe_keys if k in os.environ}
    env["HOME"] = str(WORKSPACE_ROOT)
    env["SANDBOX_MODE"] = "1"
    env.setdefault("PATH", "/usr/local/bin:/usr/bin:/bin")
    return env


def list_dir(path: str = ".") -> Dict[str, Any]:
    target = resolve_safe_path(path)
    if not target.exists():
        return {"ok": False, "error": f"Path not found: {path}"}
    if not target.is_dir():
        return {"ok": False, "error": f"Not a directory: {path}"}
    items = []
    for entry in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
        try:
            st = entry.stat()
            items.append({
                "name": entry.name,
                "path": str(entry.relative_to(WORKSPACE_ROOT)),
                "is_dir": entry.is_dir(),
                "size": st.st_size,
                "mtime": st.st_mtime,
            })
        except OSError:
            continue
    return {"ok": True, "path": str(target.relative_to(WORKSPACE_ROOT)) or ".", "items": items[:200]}


def read_file(path: str) -> Dict[str, Any]:
    target = resolve_safe_path(path)
    if not target.exists() or not target.is_file():
        return {"ok": False, "error": f"File not found: {path}"}
    data = target.read_bytes()
    truncated = len(data) > 200_000
    if truncated:
        data = data[:200_000]
    return {"ok": True, "path": str(target.relative_to(WORKSPACE_ROOT)), "content": data.decode("utf-8", "replace"), "truncated": truncated}


def write_file(path: str, content: str) -> Dict[str, Any]:
    target = resolve_safe_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    raw = content.encode("utf-8")
    if len(raw) > 2_000_000:
        return {"ok": False, "error": "File exceeds 2 MB sandbox write cap."}
    target.write_bytes(raw)
    return {"ok": True, "path": str(target.relative_to(WORKSPACE_ROOT)), "bytes": len(raw)}


def replace_in_file(path: str, target_text: str, replacement: str) -> Dict[str, Any]:
    target = resolve_safe_path(path)
    if not target.exists() or not target.is_file():
        return {"ok": False, "error": f"File not found: {path}"}
    content = target.read_text(encoding="utf-8", errors="replace")
    count = content.count(target_text)
    if count == 0:
        return {"ok": False, "error": "Target text not found in file."}
    updated = content.replace(target_text, replacement)
    target.write_text(updated, encoding="utf-8")
    return {"ok": True, "path": str(target.relative_to(WORKSPACE_ROOT)), "replacements": count}


def search_files(pattern: str, path: str = ".") -> Dict[str, Any]:
    root = resolve_safe_path(path)
    if not root.exists():
        return {"ok": False, "error": f"Path not found: {path}"}
    hits = []
    pat_low = pattern.lower()
    for p in root.rglob("*"):
        if not p.is_file() or ".git" in p.parts:
            continue
        rel = str(p.relative_to(WORKSPACE_ROOT))
        if fnmatch.fnmatch(p.name.lower(), f"*{pat_low}*"):
            hits.append({"path": rel, "match": "filename"})
            if len(hits) >= 40:
                break
            continue
        try:
            if p.stat().st_size <= 300_000:
                txt = p.read_text(encoding="utf-8", errors="ignore")
                if pat_low in txt.lower():
                    ln = next((i + 1 for i, l in enumerate(txt.splitlines()) if pat_low in l.lower()), 1)
                    hits.append({"path": rel, "match": f"content:line {ln}"})
        except OSError:
            continue
        if len(hits) >= 40:
            break
    return {"ok": True, "pattern": pattern, "hits": hits}


def delete_file(path: str) -> Dict[str, Any]:
    target = resolve_safe_path(path)
    if target == WORKSPACE_ROOT:
        return {"ok": False, "error": "Refusing to delete workspace root."}
    if not target.exists():
        return {"ok": False, "error": f"Not found: {path}"}
    if target.is_dir():
        shutil.rmtree(target)
    else:
        target.unlink()
    return {"ok": True, "deleted": path}


def shell_exec(command: str, use_cloud_vm: bool = False) -> Dict[str, Any]:
    if not command or not command.strip():
        return {"ok": False, "error": "Empty command."}
    vm_url = (os.environ.get("VM_EXEC_URL") or "").strip().rstrip("/")
    vm_tok = (os.environ.get("VM_EXEC_TOKEN") or "").strip()
    if use_cloud_vm and vm_url:
        try:
            hdr = {"Content-Type": "application/json"}
            if vm_tok:
                hdr["Authorization"] = f"Bearer {vm_tok}"
            with httpx.Client(timeout=120.0) as client:
                r = client.post(f"{vm_url}/exec", headers=hdr, json={"command": command})
            if r.status_code < 400:
                out = r.json()
                out["runtime"] = "cloud_vm"
                return out
            return {"ok": False, "error": f"Cloud VM HTTP {r.status_code}: {r.text[:400]}", "runtime": "cloud_vm"}
        except Exception as exc:
            return {"ok": False, "error": f"Cloud VM unreachable: {exc}", "runtime": "cloud_vm"}

    blocked_patterns = [r"\bsudo\b", r"\brm\s+-rf\s+/\s*$", r"\bmkfs\b", r"\bshutdown\b", r"\breboot\b"]
    for pat in blocked_patterns:
        if re.search(pat, command, re.IGNORECASE):
            return {"ok": False, "error": f"Blocked destructive host command pattern: {pat}"}
    t0 = time.time()
    try:
        proc = subprocess.run(
            command,
            shell=True,
            cwd=str(WORKSPACE_ROOT),
            env=_scrubbed_env(),
            capture_output=True,
            text=True,
            timeout=_cmd_timeout(),
        )
        return {
            "ok": proc.returncode == 0,
            "runtime": "oracle_sandbox",
            "returncode": proc.returncode,
            "elapsed_sec": round(time.time() - t0, 2),
            "stdout": (proc.stdout or "")[-6000:],
            "stderr": (proc.stderr or "")[-2500:],
        }
    except subprocess.TimeoutExpired:
        return {"ok": False, "runtime": "oracle_sandbox", "error": f"Command timed out after {_cmd_timeout()}s"}


def python_exec(code: str) -> Dict[str, Any]:
    """Execute Python 3 code strictly inside the sandbox workspace (no secrets in env)."""
    if not code or not code.strip():
        return {"ok": False, "error": "Empty Python code."}
    tmp_script = WORKSPACE_ROOT / ".tmp_sakhi_run.py"
    tmp_script.write_text(code, encoding="utf-8")
    try:
        return shell_exec(f"python3 {tmp_script.name}")
    finally:
        try:
            tmp_script.unlink()
        except OSError:
            pass


def get_vm_status() -> Dict[str, Any]:
    """Report Sakhi's real virtual system capabilities, binaries, RAM, disk, and Cloud VM bridge status."""
    bins = {}
    for b in ("python3", "git", "curl", "ffmpeg", "jq", "node", "npm", "tar", "grep", "awk", "sed"):
        bins[b] = bool(shutil.which(b))
    disk = shutil.disk_usage(str(WORKSPACE_ROOT))
    mem_avail_mb = None
    mem_total_mb = None
    try:
        meminfo = Path("/proc/meminfo").read_text()
        mt = re.search(r"MemTotal:\s+(\d+)", meminfo)
        ma = re.search(r"MemAvailable:\s+(\d+)", meminfo)
        if mt:
            mem_total_mb = round(int(mt.group(1)) / 1024)
        if ma:
            mem_avail_mb = round(int(ma.group(1)) / 1024)
    except OSError:
        pass
    vm_url = (os.environ.get("VM_EXEC_URL") or "").strip().rstrip("/")
    vm_health = None
    if vm_url:
        try:
            r = _safe_http_get(f"{vm_url}/health", timeout=4.0)
            if r.status_code == 200:
                vm_health = r.json()
        except Exception as exc:
            vm_health = {"ok": False, "error": str(exc)[:180]}
    return {
        "runtime": "oracle_sandbox",
        "workspace_root": str(WORKSPACE_ROOT),
        "binaries": bins,
        "disk_free_gb": round(disk.free / (1024 ** 3), 1),
        "disk_total_gb": round(disk.total / (1024 ** 3), 1),
        "mem_avail_mb": mem_avail_mb,
        "mem_total_mb": mem_total_mb,
        "internet_search": ["bing_web_rss", "google_news_rss", "bing_news_rss", "verge_atom", "techcrunch_rss", "hn_algolia", "github_api", "arxiv_api", "wikipedia"],
        "cloud_vm_configured": bool(vm_url),
        "cloud_vm_url": vm_url,
        "cloud_vm_health": vm_health,
    }


TOOL_SPECS: List[Dict[str, Any]] = [
    {
        "name": "web_search",
        "description": "Search the live internet cleanly. Returns structured title, url, snippet, published date. Use scope='tech_news' for breaking tech/AI news, 'news' for general news, 'github' for repos, 'arxiv' for papers, 'wiki' for Wikipedia, 'hn' for Hacker News, or 'web' for general search.",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "scope": {"type": "string", "enum": ["web", "news", "tech_news", "github", "arxiv", "hn", "wiki"]},
                "lang": {"type": "string", "enum": ["en", "hi"]},
            },
            "required": ["query"],
        },
    },
    {
        "name": "web_read",
        "description": "Read a public webpage URL and extract clean readable text (HTML/scripts/nav stripped) or JSON.",
        "parameters": {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]},
    },
    {
        "name": "download_url",
        "description": "Download a public file from the internet into the sandbox workspace.",
        "parameters": {"type": "object", "properties": {"url": {"type": "string"}, "dest_path": {"type": "string"}}, "required": ["url", "dest_path"]},
    },
    {
        "name": "shell_exec",
        "description": "Run bash commands (git, curl, python3, ffmpeg, jq, etc.) inside the sandbox virtual system (secrets stripped). Set use_cloud_vm=true if a Cloud VM is connected for heavy installs/renders.",
        "parameters": {"type": "object", "properties": {"command": {"type": "string"}, "use_cloud_vm": {"type": "boolean"}}, "required": ["command"]},
    },
    {
        "name": "python_exec",
        "description": "Execute Python 3 code directly inside the sandbox and return stdout/stderr.",
        "parameters": {"type": "object", "properties": {"code": {"type": "string"}}, "required": ["code"]},
    },
    {
        "name": "list_dir",
        "description": "List files and folders inside the sandbox workspace. ONLY call when the user explicitly asks about workspace files.",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": []},
    },
    {
        "name": "read_file",
        "description": "Read a text file inside the sandbox workspace.",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
    },
    {
        "name": "write_file",
        "description": "Create or overwrite a text/code/markdown file inside the sandbox workspace.",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}}, "required": ["path", "content"]},
    },
    {
        "name": "replace_in_file",
        "description": "Replace exact text inside an existing workspace file.",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}, "target_text": {"type": "string"}, "replacement": {"type": "string"}}, "required": ["path", "target_text", "replacement"]},
    },
    {
        "name": "search_files",
        "description": "Search filenames and text inside the sandbox workspace.",
        "parameters": {"type": "object", "properties": {"pattern": {"type": "string"}, "path": {"type": "string"}}, "required": ["pattern"]},
    },
    {
        "name": "delete_file",
        "description": "Delete a file or subfolder strictly inside the sandbox workspace.",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
    },
    {
        "name": "remember",
        "description": "Save a persistent fact, note, or preference into memory.",
        "parameters": {"type": "object", "properties": {"key": {"type": "string"}, "value": {"type": "string"}, "tags": {"type": "string"}}, "required": ["key", "value"]},
    },
    {
        "name": "recall",
        "description": "Search persistent memory.",
        "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": []},
    },
    {
        "name": "create_task",
        "description": "Add a personal to-do task in Sakhi's Tasks tab.",
        "parameters": {"type": "object", "properties": {"title": {"type": "string"}, "notes": {"type": "string"}, "priority": {"type": "string", "enum": ["low", "normal", "high"]}, "due_date": {"type": "string"}}, "required": ["title"]},
    },
    {
        "name": "list_tasks",
        "description": "List the user's personal tasks.",
        "parameters": {"type": "object", "properties": {"status": {"type": "string"}}, "required": []},
    },
    {
        "name": "complete_task",
        "description": "Mark a personal task as done by task_id.",
        "parameters": {"type": "object", "properties": {"task_id": {"type": "string"}}, "required": ["task_id"]},
    },
    {
        "name": "create_trigger",
        "description": "Create an automated trigger ('interval' sec>=300, 'daily' HH:MM, 'webhook' slug, or 'file_watch' glob).",
        "parameters": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "trigger_type": {"type": "string", "enum": ["interval", "daily", "webhook", "file_watch"]},
                "spec": {"type": "string"},
                "goal_prompt": {"type": "string"},
                "enabled": {"type": "boolean"},
            },
            "required": ["name", "trigger_type", "spec", "goal_prompt"],
        },
    },
    {
        "name": "list_triggers",
        "description": "List all configured automated triggers.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "enable_trigger",
        "description": "Enable a trigger by ID.",
        "parameters": {"type": "object", "properties": {"trigger_id": {"type": "string"}}, "required": ["trigger_id"]},
    },
    {
        "name": "disable_trigger",
        "description": "Disable a trigger by ID.",
        "parameters": {"type": "object", "properties": {"trigger_id": {"type": "string"}}, "required": ["trigger_id"]},
    },
    {
        "name": "fire_trigger",
        "description": "Fire a trigger immediately by ID.",
        "parameters": {"type": "object", "properties": {"trigger_id": {"type": "string"}}, "required": ["trigger_id"]},
    },
    {
        "name": "delete_trigger",
        "description": "Delete a trigger by ID.",
        "parameters": {"type": "object", "properties": {"trigger_id": {"type": "string"}}, "required": ["trigger_id"]},
    },
]


def execute_tool(
    name: str,
    args: Dict[str, Any],
    actor: str = "brain",
    on_fire_trigger: Optional[Callable[[str], Dict[str, Any]]] = None,
    on_change: Optional[Callable[[], None]] = None,
) -> Dict[str, Any]:
    """Dispatch one tool call with strict sandbox boundaries & audit logging."""
    try:
        if name == "web_search":
            res = web_search(args.get("query", ""), args.get("scope", "web"), args.get("lang", "en"))
        elif name in ("web_read", "http_fetch"):
            res = web_read(args["url"])
        elif name == "download_url":
            res = download_url(args["url"], args["dest_path"])
        elif name == "list_dir":
            res = list_dir(args.get("path", "."))
        elif name == "read_file":
            res = read_file(args["path"])
        elif name == "write_file":
            res = write_file(args["path"], args["content"])
        elif name == "replace_in_file":
            res = replace_in_file(args["path"], args["target_text"], args["replacement"])
        elif name == "search_files":
            res = search_files(args["pattern"], args.get("path", "."))
        elif name == "delete_file":
            res = delete_file(args["path"])
        elif name == "shell_exec":
            res = shell_exec(args["command"], use_cloud_vm=bool(args.get("use_cloud_vm", False)))
        elif name == "python_exec":
            res = python_exec(args["code"])
        elif name == "remember":
            raw_tags = args.get("tags", "")
            norm_tags = ",".join(str(x).strip() for x in raw_tags if str(x).strip()) if isinstance(raw_tags, list) else str(raw_tags or "")
            res = {"ok": True, "memory": db.put_memory(str(args["key"]), str(args["value"]), norm_tags)}
        elif name == "recall":
            res = {"ok": True, "memories": db.list_memories(args.get("query", ""))}
        elif name == "create_task":
            t = db.create_task(args["title"], args.get("notes", ""), args.get("priority", "normal"), args.get("due_date", ""))
            if on_change:
                on_change()
            res = {"ok": True, "task": t}
        elif name == "list_tasks":
            res = {"ok": True, "tasks": db.list_tasks(args.get("status", ""))}
        elif name == "complete_task":
            t = db.update_task(args["task_id"], status="done")
            if on_change:
                on_change()
            res = {"ok": bool(t), "task": t} if t else {"ok": False, "error": "Task not found"}
        elif name == "create_trigger":
            if db.count_triggers() >= _max_triggers():
                res = {"ok": False, "error": f"Trigger limit ({_max_triggers()}) reached."}
            else:
                tt = args["trigger_type"]
                spec = str(args["spec"])
                if tt == "interval":
                    spec = str(max(_min_interval_sec(), int(float(spec))))
                enabled = bool(args.get("enabled", True))
                nxt = compute_next_run(tt, spec) if enabled else None
                trg = db.create_trigger(args["name"], tt, spec, args["goal_prompt"], enabled=enabled, created_by=actor, next_run_at=nxt)
                if on_change:
                    on_change()
                res = {"ok": True, "trigger": trg}
        elif name == "list_triggers":
            res = {"ok": True, "triggers": db.list_triggers()}
        elif name == "enable_trigger":
            trg = db.get_trigger(args["trigger_id"])
            if not trg:
                res = {"ok": False, "error": "Trigger not found"}
            else:
                nxt = compute_next_run(trg["trigger_type"], trg["spec"])
                upd = db.update_trigger(trg["id"], enabled=1, next_run_at=nxt)
                if on_change:
                    on_change()
                res = {"ok": True, "trigger": upd}
        elif name == "disable_trigger":
            trg = db.get_trigger(args["trigger_id"])
            if not trg:
                res = {"ok": False, "error": "Trigger not found"}
            else:
                upd = db.update_trigger(trg["id"], enabled=0, next_run_at=None)
                if on_change:
                    on_change()
                res = {"ok": True, "trigger": upd}
        elif name == "fire_trigger":
            res = on_fire_trigger(args["trigger_id"]) if on_fire_trigger else {"ok": False, "error": "Trigger runner unavailable."}
        elif name == "delete_trigger":
            ok = db.delete_trigger(args["trigger_id"])
            if on_change:
                on_change()
            res = {"ok": ok, "deleted": args["trigger_id"]}
        else:
            res = {"ok": False, "error": f"Unknown tool: {name}"}
    except Exception as exc:
        res = {"ok": False, "error": str(exc)}

    db.log_audit(actor, f"tool:{name}", f"args={str(args)[:320]} -> ok={res.get('ok')}", ok=bool(res.get("ok", False)))
    return res
