"""FastAPI Control Plane with Bearer Token Auth, strict CORS, SSE & Jailed Sandbox APIs."""
from __future__ import annotations

import asyncio
import hmac
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, Optional

from dotenv import load_dotenv, set_key
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import db
from .agent_core import get_provider_status, run_goal
from .scheduler import TriggerEngine
from .sandbox_tools import (
    compute_next_run,
    delete_file,
    get_vm_status,
    list_dir,
    read_file,
    resolve_safe_path,
    shell_exec,
    web_search,
    write_file,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = PROJECT_ROOT / ".env"
RUNTIME_ENV_FILE = PROJECT_ROOT / "data" / "runtime.env"
STATIC_DIR = Path(__file__).resolve().parent / "static"

if ENV_FILE.exists():
    load_dotenv(ENV_FILE, override=False)
if RUNTIME_ENV_FILE.exists():
    load_dotenv(RUNTIME_ENV_FILE, override=True)

engine = TriggerEngine()


def _allowed_origins() -> list[str]:
    raw = os.environ.get(
        "ALLOWED_ORIGINS",
        "https://aether-sandbox-ui.mdark4025.workers.dev,https://aether-sandbox-ui.pages.dev,http://127.0.0.1:8787,http://localhost:8787",
    )
    return [o.strip().rstrip("/") for o in raw.split(",") if o.strip()]


def require_auth(request: Request) -> None:
    """Enforce Bearer token auth on every /api/* endpoint whenever AGENT_ACCESS_TOKEN is configured."""
    expected = (os.environ.get("AGENT_ACCESS_TOKEN") or "").strip()
    if not expected:
        return  # Local-only unauthenticated dev mode when unset
    auth_hdr = request.headers.get("Authorization", "")
    token = ""
    if auth_hdr.lower().startswith("bearer "):
        token = auth_hdr[7:].strip()
    elif request.query_params.get("token"):
        token = request.query_params.get("token", "").strip()
    if not token or not hmac.compare_digest(token, expected):
        raise HTTPException(status_code=401, detail="Unauthorized: valid Bearer access token required.")


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.init_db()
    if db.count_triggers() == 0:
        db.create_trigger(
            name="Morning Workspace Health Check",
            trigger_type="daily",
            spec="09:00",
            goal_prompt="List the sandbox workspace files and save a concise morning summary to logs/daily_status.txt.",
            enabled=False,
            created_by="seed",
            next_run_at=None,
        )
        db.create_trigger(
            name="Auto-Index Incoming Drop Files",
            trigger_type="file_watch",
            spec="inbox/*",
            goal_prompt="Inspect any file in inbox/, record a short summary in memory, and log it to logs/inbox_log.txt.",
            enabled=False,
            created_by="seed",
            next_run_at=None,
        )
    await engine.start()
    try:
        yield
    finally:
        await engine.stop()


app = FastAPI(title="Sakhi Personal AI Sandbox", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins(),
    allow_credentials=False,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)


class GoalPayload(BaseModel):
    goal: str = Field(min_length=1, max_length=2000)


class ThreadCreatePayload(BaseModel):
    title: str = Field(default="New Chat", max_length=80)


class ThreadPatchPayload(BaseModel):
    title: Optional[str] = Field(default=None, max_length=80)
    pinned: Optional[bool] = None


class ChatPayload(BaseModel):
    thread_id: Optional[str] = None
    message: str = Field(min_length=1, max_length=4000)
    language: str = Field(default="auto", pattern="^(auto|en|hi|hinglish)$")


class TerminalPayload(BaseModel):
    command: str = Field(min_length=1, max_length=2000)
    use_cloud_vm: bool = False


class SearchPayload(BaseModel):
    query: str = Field(min_length=1, max_length=300)
    scope: str = Field(default="web", pattern="^(web|news|tech_news|github|arxiv|hn|wiki)$")
    lang: str = Field(default="en", pattern="^(en|hi)$")


class TaskCreatePayload(BaseModel):
    title: str = Field(min_length=1, max_length=140)
    notes: str = Field(default="", max_length=2000)
    priority: str = Field(default="normal", pattern="^(low|normal|high)$")
    due_date: str = Field(default="", max_length=32)
    linked_trigger_id: Optional[str] = None


class TaskPatchPayload(BaseModel):
    title: Optional[str] = Field(default=None, max_length=140)
    notes: Optional[str] = Field(default=None, max_length=2000)
    priority: Optional[str] = Field(default=None, pattern="^(low|normal|high)$")
    status: Optional[str] = Field(default=None, pattern="^(todo|doing|done)$")
    due_date: Optional[str] = Field(default=None, max_length=32)
    linked_trigger_id: Optional[str] = None


class TriggerPayload(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    trigger_type: str = Field(pattern="^(interval|daily|webhook|file_watch)$")
    spec: str = Field(min_length=1, max_length=120)
    goal_prompt: str = Field(min_length=1, max_length=1200)
    enabled: bool = True


class MemoryPayload(BaseModel):
    key: str = Field(min_length=1, max_length=120)
    value: str = Field(min_length=1, max_length=4000)
    tags: str = ""


class FileWritePayload(BaseModel):
    path: str = Field(min_length=1, max_length=300)
    content: str = Field(default="")


class SettingsPayload(BaseModel):
    llm_provider: Optional[str] = None
    default_language: Optional[str] = None
    gemini_api_key: Optional[str] = None
    gemini_model: Optional[str] = None
    groq_api_key: Optional[str] = None
    groq_model: Optional[str] = None
    openai_compat_base_url: Optional[str] = None
    openai_compat_api_key: Optional[str] = None
    openai_compat_model: Optional[str] = None
    vm_exec_url: Optional[str] = None
    vm_exec_token: Optional[str] = None


@app.get("/api/health")
async def health() -> Dict[str, Any]:
    """Minimal public health probe (exposes zero secrets or workspace contents)."""
    return {"ok": True, "service": "aether-agent-sandbox", "auth_enabled": bool(os.environ.get("AGENT_ACCESS_TOKEN"))}


@app.get("/api/state", dependencies=[Depends(require_auth)])
async def get_state() -> Dict[str, Any]:
    return {
        "status": get_provider_status(),
        "triggers": db.list_triggers(),
        "runs": db.list_runs(25),
        "memories": db.list_memories(),
        "audit": db.list_audit(60),
        "threads": db.list_threads(limit=60),
        "tasks": db.list_tasks(),
        "runs_last_24h": db.count_runs_last_24h(),
    }


@app.get("/api/threads", dependencies=[Depends(require_auth)])
async def api_list_threads(q: str = ""):
    return {"threads": db.list_threads(q)}


@app.post("/api/threads", dependencies=[Depends(require_auth)])
async def api_create_thread(payload: ThreadCreatePayload):
    thr = db.create_thread(payload.title)
    engine.notify_change()
    return {"ok": True, "thread": thr}


@app.patch("/api/threads/{tid}", dependencies=[Depends(require_auth)])
async def api_patch_thread(tid: str, payload: ThreadPatchPayload):
    thr = db.update_thread(tid, title=payload.title, pinned=payload.pinned)
    if not thr:
        raise HTTPException(status_code=404, detail="Thread not found")
    engine.notify_change()
    return {"ok": True, "thread": thr}


@app.delete("/api/threads/{tid}", dependencies=[Depends(require_auth)])
async def api_delete_thread(tid: str):
    ok = db.delete_thread(tid)
    if not ok:
        raise HTTPException(status_code=404, detail="Thread not found")
    engine.notify_change()
    return {"ok": True}


@app.get("/api/threads/{tid}/messages", dependencies=[Depends(require_auth)])
async def api_thread_messages(tid: str):
    thr = db.get_thread(tid)
    if not thr:
        raise HTTPException(status_code=404, detail="Thread not found")
    return {"thread": thr, "messages": db.list_messages(tid)}


@app.post("/api/chat", dependencies=[Depends(require_auth)])
async def api_chat(payload: ChatPayload):
    text = payload.message.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Message cannot be empty.")
    thr = db.get_thread(payload.thread_id) if payload.thread_id else None
    if not thr:
        auto_title = text.splitlines()[0][:54].strip() or "New Chat"
        thr = db.create_thread(auto_title)
    else:
        existing_msgs = db.list_messages(thr["id"], limit=1)
        if not existing_msgs and thr["title"] in ("New Chat", "Untitled Chat"):
            thr = db.update_thread(thr["id"], title=text.splitlines()[0][:54].strip() or "New Chat") or thr

    prior = db.list_messages(thr["id"], limit=10)
    user_msg = db.add_message(thr["id"], "user", text)

    res = await asyncio.to_thread(
        run_goal,
        goal=text,
        source="chat",
        history=prior,
        language=payload.language,
        on_fire_trigger=lambda tid: engine.fire_trigger_sync(tid, source="chain:chat"),
        on_change=engine.notify_change,
    )
    run_obj = res.get("run") or {}
    assistant_text = run_obj.get("summary") or res.get("summary") or res.get("error") or "Done."
    meta = {
        "status": run_obj.get("status") or ("ok" if res.get("ok") else "error"),
        "mode": run_obj.get("mode") or "",
        "steps": run_obj.get("steps") or [],
        "ok": bool(res.get("ok")),
    }
    assistant_msg = db.add_message(thr["id"], "assistant", assistant_text, run_id=run_obj.get("id"), meta=meta)
    engine.broadcast("run_completed", {"ok": res.get("ok"), "thread_id": thr["id"], "run": run_obj})
    return {
        "ok": bool(res.get("ok")),
        "thread": db.get_thread(thr["id"]) or thr,
        "user_message": user_msg,
        "assistant_message": assistant_msg,
        "run": run_obj,
    }


@app.get("/api/tasks", dependencies=[Depends(require_auth)])
async def api_list_tasks(status: str = ""):
    return {"tasks": db.list_tasks(status)}


@app.post("/api/tasks", dependencies=[Depends(require_auth)])
async def api_create_task(payload: TaskCreatePayload):
    task = db.create_task(payload.title, payload.notes, payload.priority, payload.due_date, payload.linked_trigger_id)
    db.log_audit("user", "task_created", f"{task['id']} ({task['title']})", ok=True)
    engine.notify_change()
    return {"ok": True, "task": task}


@app.patch("/api/tasks/{task_id}", dependencies=[Depends(require_auth)])
async def api_patch_task(task_id: str, payload: TaskPatchPayload):
    task = db.update_task(
        task_id,
        title=payload.title,
        notes=payload.notes,
        priority=payload.priority,
        status=payload.status,
        due_date=payload.due_date,
        linked_trigger_id=payload.linked_trigger_id,
    )
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    db.log_audit("user", "task_updated", f"{task_id} status={task['status']}", ok=True)
    engine.notify_change()
    return {"ok": True, "task": task}


@app.delete("/api/tasks/{task_id}", dependencies=[Depends(require_auth)])
async def api_delete_task(task_id: str):
    ok = db.delete_task(task_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Task not found")
    db.log_audit("user", "task_deleted", task_id, ok=True)
    engine.notify_change()
    return {"ok": True}


@app.get("/api/events", dependencies=[Depends(require_auth)])
async def sse_events(request: Request):
    q = engine.subscribe()

    async def gen():
        try:
            yield f"event: connected\ndata: {json.dumps({'ok': True})}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    msg = await asyncio.wait_for(q.get(), timeout=15.0)
                    yield f"event: {msg['event']}\ndata: {json.dumps(msg['data'], ensure_ascii=False)}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            engine.unsubscribe(q)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@app.post("/api/run", dependencies=[Depends(require_auth)])
async def api_run_goal(payload: GoalPayload):
    res = await asyncio.to_thread(
        run_goal,
        goal=payload.goal.strip(),
        source="gui",
        on_fire_trigger=lambda tid: engine.fire_trigger_sync(tid, source="chain:gui"),
        on_change=engine.notify_change,
    )
    engine.broadcast("run_completed", {"ok": res.get("ok"), "run": res.get("run")})
    return res


@app.get("/api/triggers", dependencies=[Depends(require_auth)])
async def api_list_triggers():
    return {"triggers": db.list_triggers()}


@app.post("/api/triggers", dependencies=[Depends(require_auth)])
async def api_create_trigger(payload: TriggerPayload):
    max_t = int(os.environ.get("MAX_TRIGGERS", "20"))
    if db.count_triggers() >= max_t:
        raise HTTPException(status_code=400, detail=f"Trigger cap ({max_t}) reached.")
    spec = payload.spec.strip()
    if payload.trigger_type == "interval":
        min_i = max(60, int(os.environ.get("MIN_INTERVAL_SECONDS", "300")))
        spec = str(max(min_i, int(float(spec))))
    try:
        nxt = compute_next_run(payload.trigger_type, spec) if payload.enabled else None
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    trg = db.create_trigger(payload.name, payload.trigger_type, spec, payload.goal_prompt, enabled=payload.enabled, created_by="user", next_run_at=nxt)
    db.log_audit("user", "trigger_created", f"{trg['id']} ({trg['name']})", ok=True)
    engine.notify_change()
    return {"ok": True, "trigger": trg}


@app.post("/api/triggers/{tid}/toggle", dependencies=[Depends(require_auth)])
async def api_toggle_trigger(tid: str):
    trg = db.get_trigger(tid)
    if not trg:
        raise HTTPException(status_code=404, detail="Trigger not found")
    new_enabled = 0 if trg["enabled"] else 1
    nxt = compute_next_run(trg["trigger_type"], trg["spec"]) if new_enabled else None
    upd = db.update_trigger(tid, enabled=new_enabled, next_run_at=nxt)
    db.log_audit("user", "trigger_toggled", f"{tid} enabled={bool(new_enabled)}", ok=True)
    engine.notify_change()
    return {"ok": True, "trigger": upd}


@app.post("/api/triggers/{tid}/fire", dependencies=[Depends(require_auth)])
async def api_fire_trigger(tid: str):
    res = await asyncio.to_thread(engine.fire_trigger_sync, tid, "manual")
    if not res.get("ok") and "not found" in str(res.get("error", "")):
        raise HTTPException(status_code=404, detail=res["error"])
    return res


@app.delete("/api/triggers/{tid}", dependencies=[Depends(require_auth)])
async def api_delete_trigger(tid: str):
    ok = db.delete_trigger(tid)
    if not ok:
        raise HTTPException(status_code=404, detail="Trigger not found")
    db.log_audit("user", "trigger_deleted", tid, ok=True)
    engine.notify_change()
    return {"ok": True}


@app.post("/api/hooks/{slug}", dependencies=[Depends(require_auth)])
async def api_webhook(slug: str):
    matched = [t for t in db.list_triggers() if t["enabled"] and t["trigger_type"] == "webhook" and t["spec"] == slug]
    if not matched:
        raise HTTPException(status_code=404, detail=f"No enabled webhook trigger for slug {slug!r}")
    results = []
    for trg in matched:
        results.append(await asyncio.to_thread(engine.fire_trigger_sync, trg["id"], f"webhook:{slug}"))
    return {"ok": True, "fired": len(results), "results": results}


@app.get("/api/files", dependencies=[Depends(require_auth)])
async def api_list_files(path: str = "."):
    try:
        res = list_dir(path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error"))
    return res


@app.get("/api/files/read", dependencies=[Depends(require_auth)])
async def api_read_file(path: str):
    try:
        res = read_file(path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not res.get("ok"):
        raise HTTPException(status_code=404, detail=res.get("error"))
    return res


@app.post("/api/files/write", dependencies=[Depends(require_auth)])
async def api_write_file(payload: FileWritePayload):
    try:
        res = write_file(payload.path, payload.content)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error"))
    db.log_audit("user", "file_written", payload.path, ok=True)
    return res


@app.delete("/api/files", dependencies=[Depends(require_auth)])
async def api_delete_file(path: str):
    try:
        res = delete_file(path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error"))
    db.log_audit("user", "file_deleted", path, ok=True)
    return res


@app.get("/api/files/download", dependencies=[Depends(require_auth)])
async def api_download_file(path: str):
    try:
        target = resolve_safe_path(path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(str(target), filename=target.name)


@app.get("/api/memories", dependencies=[Depends(require_auth)])
async def api_list_memories(q: str = ""):
    return {"memories": db.list_memories(q)}


@app.post("/api/memories", dependencies=[Depends(require_auth)])
async def api_put_memory(payload: MemoryPayload):
    mem = db.put_memory(payload.key, payload.value, payload.tags)
    db.log_audit("user", "memory_saved", payload.key, ok=True)
    return {"ok": True, "memory": mem}


@app.delete("/api/memories/{key}", dependencies=[Depends(require_auth)])
async def api_delete_memory(key: str):
    return {"ok": db.delete_memory(key)}


@app.get("/api/vm/status", dependencies=[Depends(require_auth)])
async def api_vm_status():
    return get_vm_status()


@app.post("/api/terminal", dependencies=[Depends(require_auth)])
async def api_terminal(payload: TerminalPayload):
    res = await asyncio.to_thread(shell_exec, payload.command, payload.use_cloud_vm)
    db.log_audit("terminal", "exec", f"cmd={payload.command[:200]} vm={payload.use_cloud_vm} ok={res.get('ok')}", ok=bool(res.get("ok")))
    return res


@app.post("/api/search", dependencies=[Depends(require_auth)])
async def api_search(payload: SearchPayload):
    return await asyncio.to_thread(web_search, payload.query, payload.scope, payload.lang)


@app.post("/api/settings", dependencies=[Depends(require_auth)])
async def api_save_settings(payload: SettingsPayload):
    """Persist user-configured LLM provider & Cloud VM settings inside writable data/runtime.env (chmod 600)."""
    RUNTIME_ENV_FILE.parent.mkdir(parents=True, exist_ok=True)
    if not RUNTIME_ENV_FILE.exists():
        RUNTIME_ENV_FILE.touch(mode=0o600)
    mapping = {
        "LLM_PROVIDER": payload.llm_provider,
        "DEFAULT_LANGUAGE": payload.default_language,
        "GEMINI_API_KEY": payload.gemini_api_key,
        "GEMINI_MODEL": payload.gemini_model,
        "GROQ_API_KEY": payload.groq_api_key,
        "GROQ_MODEL": payload.groq_model,
        "OPENAI_COMPAT_BASE_URL": payload.openai_compat_base_url,
        "OPENAI_COMPAT_API_KEY": payload.openai_compat_api_key,
        "OPENAI_COMPAT_MODEL": payload.openai_compat_model,
        "VM_EXEC_URL": payload.vm_exec_url,
        "VM_EXEC_TOKEN": payload.vm_exec_token,
    }
    updated = []
    for k, v in mapping.items():
        if v is not None and str(v).strip() != "":
            os.environ[k] = str(v).strip()
            set_key(str(RUNTIME_ENV_FILE), k, str(v).strip())
            updated.append(k)
    try:
        os.chmod(RUNTIME_ENV_FILE, 0o600)
    except OSError:
        pass
    db.log_audit("user", "settings_updated", f"keys={','.join(updated)}", ok=True)
    return {"ok": True, "status": get_provider_status()}


@app.get("/")
async def index():
    return FileResponse(str(STATIC_DIR / "index.html"))


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
