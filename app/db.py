"""SQLite state store for triggers, runs, audit log, memory vault, and non-secret config."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "agent.db"

_LOCK = threading.RLock()


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def init_db() -> None:
    with _LOCK:
        c = _conn()
        try:
            c.executescript(
                """
                CREATE TABLE IF NOT EXISTS triggers (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    trigger_type TEXT NOT NULL CHECK(trigger_type IN ('interval','daily','webhook','file_watch')),
                    spec TEXT NOT NULL,
                    goal_prompt TEXT NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    created_by TEXT NOT NULL DEFAULT 'user',
                    run_count INTEGER NOT NULL DEFAULT 0,
                    last_run_at REAL,
                    next_run_at REAL,
                    last_status TEXT,
                    created_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY,
                    trigger_id TEXT,
                    trigger_name TEXT,
                    source TEXT NOT NULL,
                    goal TEXT NOT NULL,
                    status TEXT NOT NULL,
                    summary TEXT,
                    steps_json TEXT,
                    started_at REAL NOT NULL,
                    finished_at REAL
                );
                CREATE TABLE IF NOT EXISTS audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts REAL NOT NULL,
                    actor TEXT NOT NULL,
                    action TEXT NOT NULL,
                    detail TEXT NOT NULL,
                    ok INTEGER NOT NULL DEFAULT 1
                );
                CREATE TABLE IF NOT EXISTS memories (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    tags TEXT NOT NULL DEFAULT '',
                    updated_at REAL NOT NULL
                );
                """
            )
            c.commit()
        finally:
            c.close()


def log_audit(actor: str, action: str, detail: str, ok: bool = True) -> Dict[str, Any]:
    ts = time.time()
    clipped = (detail or "")[:1200]
    with _LOCK:
        c = _conn()
        try:
            cur = c.execute(
                "INSERT INTO audit_log (ts, actor, action, detail, ok) VALUES (?, ?, ?, ?, ?)",
                (ts, actor, action, clipped, 1 if ok else 0),
            )
            c.commit()
            return {"id": cur.lastrowid, "ts": ts, "actor": actor, "action": action, "detail": clipped, "ok": ok}
        finally:
            c.close()


def list_audit(limit: int = 80) -> List[Dict[str, Any]]:
    with _LOCK:
        c = _conn()
        try:
            rows = c.execute("SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
            return [dict(r) for r in rows]
        finally:
            c.close()


def count_triggers() -> int:
    with _LOCK:
        c = _conn()
        try:
            return int(c.execute("SELECT COUNT(*) FROM triggers").fetchone()[0])
        finally:
            c.close()


def create_trigger(
    name: str,
    trigger_type: str,
    spec: str,
    goal_prompt: str,
    enabled: bool = True,
    created_by: str = "user",
    next_run_at: Optional[float] = None,
) -> Dict[str, Any]:
    tid = "trg_" + uuid.uuid4().hex[:8]
    now = time.time()
    with _LOCK:
        c = _conn()
        try:
            c.execute(
                """INSERT INTO triggers
                   (id, name, trigger_type, spec, goal_prompt, enabled, created_by, next_run_at, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (tid, name.strip()[:80], trigger_type, spec.strip()[:120], goal_prompt.strip()[:1200], 1 if enabled else 0, created_by, next_run_at, now),
            )
            c.commit()
            row = c.execute("SELECT * FROM triggers WHERE id = ?", (tid,)).fetchone()
            return dict(row)
        finally:
            c.close()


def get_trigger(tid: str) -> Optional[Dict[str, Any]]:
    with _LOCK:
        c = _conn()
        try:
            row = c.execute("SELECT * FROM triggers WHERE id = ?", (tid,)).fetchone()
            return dict(row) if row else None
        finally:
            c.close()


def list_triggers() -> List[Dict[str, Any]]:
    with _LOCK:
        c = _conn()
        try:
            rows = c.execute("SELECT * FROM triggers ORDER BY created_at DESC").fetchall()
            return [dict(r) for r in rows]
        finally:
            c.close()


def update_trigger(tid: str, **fields: Any) -> Optional[Dict[str, Any]]:
    allowed = {"name", "trigger_type", "spec", "goal_prompt", "enabled", "next_run_at", "last_run_at", "last_status", "run_count"}
    updates = {k: v for k, v in fields.items() if k in allowed}
    if not updates:
        return get_trigger(tid)
    cols = ", ".join(f"{k} = ?" for k in updates)
    vals = list(updates.values()) + [tid]
    with _LOCK:
        c = _conn()
        try:
            c.execute(f"UPDATE triggers SET {cols} WHERE id = ?", vals)
            c.commit()
            row = c.execute("SELECT * FROM triggers WHERE id = ?", (tid,)).fetchone()
            return dict(row) if row else None
        finally:
            c.close()


def delete_trigger(tid: str) -> bool:
    with _LOCK:
        c = _conn()
        try:
            cur = c.execute("DELETE FROM triggers WHERE id = ?", (tid,))
            c.commit()
            return cur.rowcount > 0
        finally:
            c.close()


def create_run(goal: str, source: str = "gui", trigger_id: Optional[str] = None, trigger_name: Optional[str] = None) -> Dict[str, Any]:
    rid = "run_" + uuid.uuid4().hex[:8]
    now = time.time()
    with _LOCK:
        c = _conn()
        try:
            c.execute(
                """INSERT INTO runs (id, trigger_id, trigger_name, source, goal, status, steps_json, started_at)
                   VALUES (?, ?, ?, ?, ?, 'running', '[]', ?)""",
                (rid, trigger_id, trigger_name, source, goal[:2000], now),
            )
            c.commit()
            row = c.execute("SELECT * FROM runs WHERE id = ?", (rid,)).fetchone()
            return dict(row)
        finally:
            c.close()


def finish_run(rid: str, status: str, summary: str, steps: List[Dict[str, Any]]) -> Dict[str, Any]:
    now = time.time()
    with _LOCK:
        c = _conn()
        try:
            c.execute(
                "UPDATE runs SET status = ?, summary = ?, steps_json = ?, finished_at = ? WHERE id = ?",
                (status, (summary or "")[:4000], json.dumps(steps, ensure_ascii=False), now, rid),
            )
            c.commit()
            row = c.execute("SELECT * FROM runs WHERE id = ?", (rid,)).fetchone()
            return dict(row)
        finally:
            c.close()


def list_runs(limit: int = 30) -> List[Dict[str, Any]]:
    with _LOCK:
        c = _conn()
        try:
            rows = c.execute("SELECT * FROM runs ORDER BY started_at DESC LIMIT ?", (limit,)).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                try:
                    d["steps"] = json.loads(d.pop("steps_json") or "[]")
                except Exception:
                    d["steps"] = []
                out.append(d)
            return out
        finally:
            c.close()


def count_runs_last_24h() -> int:
    cutoff = time.time() - 86400.0
    with _LOCK:
        c = _conn()
        try:
            return int(c.execute("SELECT COUNT(*) FROM runs WHERE started_at >= ?", (cutoff,)).fetchone()[0])
        finally:
            c.close()


def put_memory(key: str, value: str, tags: str = "") -> Dict[str, Any]:
    now = time.time()
    k = key.strip()[:120]
    with _LOCK:
        c = _conn()
        try:
            c.execute(
                """INSERT INTO memories (key, value, tags, updated_at) VALUES (?, ?, ?, ?)
                   ON CONFLICT(key) DO UPDATE SET value=excluded.value, tags=excluded.tags, updated_at=excluded.updated_at""",
                (k, value[:4000], tags[:200], now),
            )
            c.commit()
            return {"key": k, "value": value[:4000], "tags": tags[:200], "updated_at": now}
        finally:
            c.close()


def list_memories(query: str = "") -> List[Dict[str, Any]]:
    with _LOCK:
        c = _conn()
        try:
            if query.strip():
                q = f"%{query.strip()}%"
                rows = c.execute(
                    "SELECT * FROM memories WHERE key LIKE ? OR value LIKE ? OR tags LIKE ? ORDER BY updated_at DESC",
                    (q, q, q),
                ).fetchall()
            else:
                rows = c.execute("SELECT * FROM memories ORDER BY updated_at DESC LIMIT 100").fetchall()
            return [dict(r) for r in rows]
        finally:
            c.close()


def delete_memory(key: str) -> bool:
    with _LOCK:
        c = _conn()
        try:
            cur = c.execute("DELETE FROM memories WHERE key = ?", (key,))
            c.commit()
            return cur.rowcount > 0
        finally:
            c.close()
