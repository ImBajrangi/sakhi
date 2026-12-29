"""Jailed Body Tools — Safe Workspace FS, Hardened Shell, SSRF-Protected Fetch, Memory & Self-Triggers."""
from __future__ import annotations

import ipaddress
import os
import re
import socket
import subprocess
import time
import urllib.parse
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import httpx

from . import db

PROJECT_ROOT = Path(__file__).resolve().parent.parent
WORKSPACE_ROOT = Path(os.environ.get("SANDBOX_WORKSPACE", str(PROJECT_ROOT / "sandbox_workspace"))).resolve()
WORKSPACE_ROOT.mkdir(parents=True, exist_ok=True)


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
    return None  # webhook & file_watch are event-driven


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


def _scrubbed_env() -> Dict[str, str]:
    """Strip all API keys & secrets before executing sandboxed shell commands."""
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
    if len(data) > 200_000:
        data = data[:200_000]
        truncated = True
    else:
        truncated = False
    return {"ok": True, "path": str(target.relative_to(WORKSPACE_ROOT)), "content": data.decode("utf-8", "replace"), "truncated": truncated}


def write_file(path: str, content: str) -> Dict[str, Any]:
    target = resolve_safe_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    raw = content.encode("utf-8")
    if len(raw) > 2_000_000:
        return {"ok": False, "error": "File exceeds 2 MB sandbox write cap."}
    target.write_bytes(raw)
    return {"ok": True, "path": str(target.relative_to(WORKSPACE_ROOT)), "bytes": len(raw)}


def delete_file(path: str) -> Dict[str, Any]:
    target = resolve_safe_path(path)
    if target == WORKSPACE_ROOT:
        return {"ok": False, "error": "Refusing to delete workspace root."}
    if not target.exists():
        return {"ok": False, "error": f"Not found: {path}"}
    if target.is_dir():
        import shutil
        shutil.rmtree(target)
    else:
        target.unlink()
    return {"ok": True, "deleted": path}


def shell_exec(command: str) -> Dict[str, Any]:
    if not command or not command.strip():
        return {"ok": False, "error": "Empty command."}
    # Extra defense-in-depth inside non-Docker local preview runs (in Docker, container itself isolates OS!)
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
            "returncode": proc.returncode,
            "elapsed_sec": round(time.time() - t0, 2),
            "stdout": (proc.stdout or "")[-4000:],
            "stderr": (proc.stderr or "")[-2000:],
        }
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"Command timed out after {_cmd_timeout()}s"}


def http_fetch(url: str) -> Dict[str, Any]:
    err = _is_private_or_blocked_host(url)
    if err:
        return {"ok": False, "error": err}
    try:
        with httpx.Client(timeout=12.0, follow_redirects=False) as client:
            r = client.get(url, headers={"User-Agent": "PersonalAgentSandbox/1.0"})
        body = r.text[:12000]
        return {"ok": r.status_code < 400, "status": r.status_code, "url": url, "body": body}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


# OpenAI/Gemini/Groq compatible tool declarations
TOOL_SPECS: List[Dict[str, Any]] = [
    {
        "name": "list_dir",
        "description": "List files and folders inside the isolated sandbox workspace.",
        "parameters": {"type": "object", "properties": {"path": {"type": "string", "description": "Relative path, default '.'"}}, "required": []},
    },
    {
        "name": "read_file",
        "description": "Read a text file inside the sandbox workspace.",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
    },
    {
        "name": "write_file",
        "description": "Create or overwrite a text file inside the sandbox workspace.",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}}, "required": ["path", "content"]},
    },
    {
        "name": "delete_file",
        "description": "Delete a file or subfolder strictly inside the sandbox workspace.",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
    },
    {
        "name": "shell_exec",
        "description": "Run a shell command strictly inside the isolated sandbox workspace (secrets stripped).",
        "parameters": {"type": "object", "properties": {"command": {"type": "string"}}, "required": ["command"]},
    },
    {
        "name": "http_fetch",
        "description": "Fetch a public HTTP/HTTPS webpage or JSON API (read-only, blocks private IPs).",
        "parameters": {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]},
    },
    {
        "name": "remember",
        "description": "Save a persistent fact, note, or preference into the agent memory vault.",
        "parameters": {"type": "object", "properties": {"key": {"type": "string"}, "value": {"type": "string"}, "tags": {"type": "string"}}, "required": ["key", "value"]},
    },
    {
        "name": "recall",
        "description": "Search the persistent memory vault.",
        "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": []},
    },
    {
        "name": "create_trigger",
        "description": "Create a new automated trigger for yourself ('interval' seconds >=300, 'daily' HH:MM, 'webhook' slug, or 'file_watch' glob).",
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
        "description": "List all configured triggers and their enabled/disabled state.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "enable_trigger",
        "description": "Enable one of your own triggers by ID.",
        "parameters": {"type": "object", "properties": {"trigger_id": {"type": "string"}}, "required": ["trigger_id"]},
    },
    {
        "name": "disable_trigger",
        "description": "Disable one of your own triggers by ID.",
        "parameters": {"type": "object", "properties": {"trigger_id": {"type": "string"}}, "required": ["trigger_id"]},
    },
    {
        "name": "fire_trigger",
        "description": "Fire/execute another trigger immediately by ID.",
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
        if name == "list_dir":
            res = list_dir(args.get("path", "."))
        elif name == "read_file":
            res = read_file(args["path"])
        elif name == "write_file":
            res = write_file(args["path"], args["content"])
        elif name == "delete_file":
            res = delete_file(args["path"])
        elif name == "shell_exec":
            res = shell_exec(args["command"])
        elif name == "http_fetch":
            res = http_fetch(args["url"])
        elif name == "remember":
            raw_tags = args.get("tags", "")
            norm_tags = ",".join(str(x).strip() for x in raw_tags if str(x).strip()) if isinstance(raw_tags, list) else str(raw_tags or "")
            res = {"ok": True, "memory": db.put_memory(str(args["key"]), str(args["value"]), norm_tags)}
        elif name == "recall":
            res = {"ok": True, "memories": db.list_memories(args.get("query", ""))}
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
            if not on_fire_trigger:
                res = {"ok": False, "error": "Trigger runner unavailable in this context."}
            else:
                res = on_fire_trigger(args["trigger_id"])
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
