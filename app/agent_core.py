"""Multi-provider autonomous Brain loop with reliable native + JSON tool-calling for Gemma 3 4B."""
from __future__ import annotations

import json
import os
import re
from typing import Any, Callable, Dict, List, Optional

import httpx

from . import db
from .sandbox_tools import TOOL_SPECS, WORKSPACE_ROOT, execute_tool

SYSTEM_PROMPT = (
    "You are Sakhi, an autonomous personal AI assistant and operations agent living inside an isolated workspace sandbox. "
    "You have a real Body (shell commands, file ops, read-only public HTTP fetch, persistent memory) "
    "and full control over your own Trigger Engine (create_trigger, enable_trigger, disable_trigger, "
    "fire_trigger, list_triggers, delete_trigger). "
    "Work directly and efficiently without asking unnecessary permission inside the sandbox. "
    "Format final answers in crisp, readable Markdown: use clear headings, bullet lists, compact tables, "
    "and properly fenced code blocks with language identifiers (e.g. ```python, ```bash, ```json). "
    "Verify actions with tools and save useful facts to memory."
)

JSON_TOOLS_SYSTEM_PROMPT = (
    SYSTEM_PROMPT
    + "\n\nTOOL CALL PROTOCOL (strictly follow!):\n"
    + "To call a tool, respond with ONLY a single raw JSON object (no markdown fences, no extra prose):\n"
    + '{"tool": "<tool_name>", "args": {<arguments>}}\n'
    + "Available tools:\n"
    + json.dumps([{"name": t["name"], "description": t["description"], "params": list(t["parameters"].get("properties", {}).keys())} for t in TOOL_SPECS], ensure_ascii=False)
    + "\nWhen you have finished using tools and have the final answer for the user, respond in plain concise English (NOT a JSON tool object)."
)


def get_provider_status() -> Dict[str, Any]:
    provider = (os.environ.get("LLM_PROVIDER") or "openai_compat").lower()
    return {
        "provider": provider,
        "gemini_configured": bool(os.environ.get("GEMINI_API_KEY")),
        "gemini_model": os.environ.get("GEMINI_MODEL", "gemini-2.5-flash"),
        "groq_configured": bool(os.environ.get("GROQ_API_KEY")),
        "groq_model": os.environ.get("GROQ_MODEL", "llama-3.3-70b-versatile"),
        "openai_compat_configured": bool(os.environ.get("OPENAI_COMPAT_BASE_URL")),
        "openai_compat_base_url": os.environ.get("OPENAI_COMPAT_BASE_URL", ""),
        "openai_compat_model": os.environ.get("OPENAI_COMPAT_MODEL", "gemma3:4b"),
        "workspace_root": str(WORKSPACE_ROOT),
        "auth_enabled": bool(os.environ.get("AGENT_ACCESS_TOKEN")),
        "max_steps": int(os.environ.get("MAX_STEPS_PER_RUN", "10")),
        "max_daily_runs": int(os.environ.get("MAX_DAILY_RUNS", "60")),
        "max_triggers": int(os.environ.get("MAX_TRIGGERS", "20")),
        "min_interval_seconds": int(os.environ.get("MIN_INTERVAL_SECONDS", "300")),
    }


def _active_brain_mode() -> str:
    p = (os.environ.get("LLM_PROVIDER") or "openai_compat").lower()
    if p == "gemini" and os.environ.get("GEMINI_API_KEY"):
        return "gemini"
    if p == "groq" and os.environ.get("GROQ_API_KEY"):
        return "groq"
    if p == "openai_compat" and os.environ.get("OPENAI_COMPAT_BASE_URL"):
        return "openai_compat"
    if os.environ.get("OPENAI_COMPAT_BASE_URL"):
        return "openai_compat"
    if os.environ.get("GEMINI_API_KEY"):
        return "gemini"
    if os.environ.get("GROQ_API_KEY"):
        return "groq"
    return "offline"


def _extract_json_tool_call(text: str) -> Optional[Dict[str, Any]]:
    """Parse strict JSON tool call emitted by Gemma / local open-weight models (handles optional code fences)."""
    raw = (text or "").strip()
    if not raw:
        return None
    fenced = re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", raw, re.IGNORECASE)
    candidate = fenced.group(1) if fenced else raw
    if not (candidate.startswith("{") and candidate.endswith("}")):
        m = re.search(r'\{\s*"tool"\s*:\s*"[^"]+"[\s\S]*\}', candidate)
        if not m:
            return None
        candidate = m.group(0)
    try:
        obj = json.loads(candidate)
        if isinstance(obj, dict) and isinstance(obj.get("tool"), str):
            valid_names = {t["name"] for t in TOOL_SPECS}
            if obj["tool"] in valid_names:
                args = obj.get("args") if isinstance(obj.get("args"), dict) else {}
                return {"tool": obj["tool"], "args": args}
    except Exception:
        return None
    return None


def _trim_history(history: Optional[List[Dict[str, Any]]], max_msgs: int = 8) -> List[Dict[str, str]]:
    if not history:
        return []
    out: List[Dict[str, str]] = []
    for item in history[-max_msgs:]:
        role = item.get("role")
        content = str(item.get("content") or "").strip()
        if role in ("user", "assistant") and content:
            out.append({"role": role, "content": content[:2400]})
    return out


def _run_gemini(
    goal: str,
    steps_out: List[Dict[str, Any]],
    max_steps: int,
    fire_cb,
    change_cb,
    history: Optional[List[Dict[str, Any]]] = None,
) -> str:
    api_key = os.environ["GEMINI_API_KEY"]
    model = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    contents: List[Dict[str, Any]] = []
    for h in _trim_history(history):
        contents.append({"role": "model" if h["role"] == "assistant" else "user", "parts": [{"text": h["content"]}]})
    contents.append({"role": "user", "parts": [{"text": goal}]})

    with httpx.Client(timeout=45.0) as client:
        for _ in range(max_steps):
            r = client.post(
                url,
                headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
                json={
                    "system_instruction": {"parts": [{"text": SYSTEM_PROMPT}]},
                    "contents": contents,
                    "tools": [{"function_declarations": TOOL_SPECS}],
                    "generationConfig": {"temperature": 0.2},
                },
            )
            r.raise_for_status()
            data = r.json()
            cand = (data.get("candidates") or [{}])[0]
            content = cand.get("content") or {"role": "model", "parts": []}
            parts = content.get("parts") or []
            contents.append(content)

            fn_calls = [p["functionCall"] for p in parts if "functionCall" in p]
            if not fn_calls:
                texts = [p.get("text", "") for p in parts if "text" in p]
                return "\n".join(texts).strip() or "Completed."

            resp_parts = []
            for fc in fn_calls:
                name = fc["name"]
                args = fc.get("args") or {}
                res = execute_tool(name, args, actor="brain:gemini", on_fire_trigger=fire_cb, on_change=change_cb)
                steps_out.append({"tool": name, "args": args, "result": res})
                resp_parts.append({"functionResponse": {"name": name, "response": {"result": res}}})
            contents.append({"role": "user", "parts": resp_parts})

    return f"Reached step cap ({max_steps}). Review executed actions in trace."


def _run_openai_compat(
    base_url: str,
    api_key: str,
    model: str,
    actor: str,
    goal: str,
    steps_out: List[Dict[str, Any]],
    max_steps: int,
    fire_cb,
    change_cb,
    history: Optional[List[Dict[str, Any]]] = None,
) -> str:
    url = base_url.rstrip("/") + "/chat/completions"
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    prior = _trim_history(history)

    # Gemma 3 / local Ollama models execute tool calls most reliably via structured JSON protocol!
    use_json_mode = "gemma" in model.lower() or "127.0.0.1" in base_url or "localhost" in base_url
    if use_json_mode:
        messages: List[Dict[str, Any]] = [
            {"role": "system", "content": JSON_TOOLS_SYSTEM_PROMPT},
            *prior,
            {"role": "user", "content": goal},
        ]
        with httpx.Client(timeout=120.0) as client:
            for _ in range(max_steps):
                r = client.post(
                    url,
                    headers=headers,
                    json={"model": model, "messages": messages, "temperature": 0.1, "stream": False},
                )
                r.raise_for_status()
                msg = r.json()["choices"][0]["message"]
                text = (msg.get("content") or "").strip()
                tc = _extract_json_tool_call(text)
                if not tc:
                    return text or "Completed."
                name, args = tc["tool"], tc["args"]
                res = execute_tool(name, args, actor=actor, on_fire_trigger=fire_cb, on_change=change_cb)
                steps_out.append({"tool": name, "args": args, "result": res})
                messages.append({"role": "assistant", "content": text})
                messages.append({
                    "role": "user",
                    "content": (
                        f"TOOL RESULT for {name}: {json.dumps(res, ensure_ascii=False)[:4000]}\n"
                        "If another tool step is needed, output ONLY the next JSON tool object; "
                        "otherwise give the concise final plain-text answer summarizing what you did and verified."
                    ),
                })
        return f"Reached step cap ({max_steps}). Review executed actions in trace."

    # Native OpenAI function calling (Groq Llama 3.3 70B etc.)
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        *prior,
        {"role": "user", "content": goal},
    ]
    openai_tools = [{"type": "function", "function": t} for t in TOOL_SPECS]
    with httpx.Client(timeout=45.0) as client:
        for _ in range(max_steps):
            r = client.post(
                url,
                headers=headers,
                json={"model": model, "messages": messages, "tools": openai_tools, "tool_choice": "auto", "temperature": 0.2},
            )
            r.raise_for_status()
            msg = r.json()["choices"][0]["message"]
            messages.append(msg)
            tcs = msg.get("tool_calls") or []
            if not tcs:
                return (msg.get("content") or "").strip() or "Completed."
            for tc in tcs:
                fn = tc["function"]
                name = fn["name"]
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                except Exception:
                    args = {}
                res = execute_tool(name, args, actor=actor, on_fire_trigger=fire_cb, on_change=change_cb)
                steps_out.append({"tool": name, "args": args, "result": res})
                messages.append({"role": "tool", "tool_call_id": tc["id"], "content": json.dumps(res, ensure_ascii=False)[:6000]})
    return f"Reached step cap ({max_steps}). Review executed actions in trace."


def _run_offline_local(goal: str, steps_out: List[Dict[str, Any]], fire_cb, change_cb) -> str:
    low = goal.lower().strip()

    def call(name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        res = execute_tool(name, args, actor="brain:offline", on_fire_trigger=fire_cb, on_change=change_cb)
        steps_out.append({"tool": name, "args": args, "result": res})
        return res

    m_disable = re.search(r"(disable|pause|stop)\s+(?:trigger\s+)?(trg_[a-f0-9]+)", low)
    if m_disable:
        r = call("disable_trigger", {"trigger_id": m_disable.group(2)})
        return f"Disabled trigger {m_disable.group(2)}." if r.get("ok") else f"Failed: {r.get('error')}"

    m_enable = re.search(r"(enable|resume|start)\s+(?:trigger\s+)?(trg_[a-f0-9]+)", low)
    if m_enable:
        r = call("enable_trigger", {"trigger_id": m_enable.group(2)})
        return f"Enabled trigger {m_enable.group(2)}." if r.get("ok") else f"Failed: {r.get('error')}"

    m_fire = re.search(r"(fire|run)\s+(?:trigger\s+)?(trg_[a-f0-9]+)", low)
    if m_fire:
        r = call("fire_trigger", {"trigger_id": m_fire.group(2)})
        return f"Fired trigger {m_fire.group(2)} -> {r.get('status', r.get('error'))}"

    if "list triggers" in low or "show triggers" in low:
        r = call("list_triggers", {})
        return f"Found {len(r.get('triggers', []))} trigger(s) in database."

    m_daily = re.search(r"(?:every day|daily)\s+(?:at\s+)?(\d{1,2}:\d{2})\s+(.*)", goal, re.IGNORECASE)
    if m_daily:
        hhmm, task = m_daily.group(1), m_daily.group(2).strip()
        r = call("create_trigger", {"name": task[:42] or "Daily Task", "trigger_type": "daily", "spec": hhmm, "goal_prompt": task, "enabled": True})
        return f"Created daily trigger ({hhmm}): {r['trigger']['id']}" if r.get("ok") else f"Error: {r.get('error')}"

    m_write = re.search(r"(?:write|create|save)\s+file\s+([^\s:]+)(?:\s+with(?:\s+content)?\s*:?|\s*:)\s*(.+)", goal, re.IGNORECASE | re.DOTALL)
    if m_write:
        r = call("write_file", {"path": m_write.group(1), "content": m_write.group(2).strip()})
        return f"Wrote {r.get('path')} ({r.get('bytes')} bytes)." if r.get("ok") else f"Error: {r.get('error')}"

    m_sh = re.match(r"^(?:run|exec|shell)\s*:\s*(.+)", goal, re.IGNORECASE | re.DOTALL)
    if m_sh:
        r = call("shell_exec", {"command": m_sh.group(1).strip()})
        if not r.get("ok"):
            return f"Blocked/Failed: {(r.get('error') or r.get('stderr') or '').strip()}"
        return f"Shell rc={r.get('returncode')}:\n{(r.get('stdout') or '').strip()}"

    m_rem = re.match(r"^remember\s+([^=:]+)[=:]\s*(.+)", goal, re.IGNORECASE)
    if m_rem:
        r = call("remember", {"key": m_rem.group(1).strip(), "value": m_rem.group(2).strip()})
        return f"Saved memory '{r['memory']['key']}'." if r.get("ok") else f"Error: {r.get('error')}"

    call("list_dir", {"path": "."})
    call("shell_exec", {"command": "date -u '+%Y-%m-%d %H:%M:%S UTC' && ls -1 | wc -l | xargs echo 'workspace_items='"})
    call("write_file", {"path": "logs/last_heartbeat.txt", "content": f"Goal received (offline mode): {goal}\n"})
    return "Executed in Offline Sandbox Mode."


def run_goal(
    goal: str,
    source: str = "gui",
    trigger_id: Optional[str] = None,
    trigger_name: Optional[str] = None,
    on_fire_trigger: Optional[Callable[[str], Dict[str, Any]]] = None,
    on_change: Optional[Callable[[], None]] = None,
    history: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    max_daily = int(os.environ.get("MAX_DAILY_RUNS", "60"))
    if db.count_runs_last_24h() >= max_daily:
        db.log_audit(source, "budget_blocked", f"Daily cap {max_daily} reached for goal: {goal[:120]}", ok=False)
        return {"ok": False, "status": "budget_blocked", "summary": f"Daily run limit ({max_daily}) reached."}

    run = db.create_run(goal=goal, source=source, trigger_id=trigger_id, trigger_name=trigger_name)
    steps: List[Dict[str, Any]] = []
    max_steps = int(os.environ.get("MAX_STEPS_PER_RUN", "10"))
    mode = _active_brain_mode()

    try:
        if mode == "gemini":
            summary = _run_gemini(goal, steps, max_steps, on_fire_trigger, on_change, history=history)
        elif mode == "groq":
            summary = _run_openai_compat(
                "https://api.groq.com/openai/v1",
                os.environ["GROQ_API_KEY"],
                os.environ.get("GROQ_MODEL", "llama-3.3-70b-versatile"),
                "brain:groq",
                goal,
                steps,
                max_steps,
                on_fire_trigger,
                on_change,
                history=history,
            )
        elif mode == "openai_compat":
            model_name = os.environ.get("OPENAI_COMPAT_MODEL", "gemma3:4b")
            summary = _run_openai_compat(
                os.environ["OPENAI_COMPAT_BASE_URL"],
                os.environ.get("OPENAI_COMPAT_API_KEY", ""),
                model_name,
                f"brain:{model_name}",
                goal,
                steps,
                max_steps,
                on_fire_trigger,
                on_change,
                history=history,
            )
        else:
            summary = _run_offline_local(goal, steps, on_fire_trigger, on_change)
        any_blocked = mode == "offline" and any(not bool((s.get("result") or {}).get("ok", True)) for s in steps)
        run_status = "blocked" if any_blocked else "ok"
        finished = db.finish_run(run["id"], run_status, summary, steps)
        finished["steps"] = steps
        finished["mode"] = mode
        db.log_audit(source, "run_finished", f"{run['id']} [{mode}] steps={len(steps)} status={run_status}", ok=(not any_blocked))
        return {"ok": not any_blocked, "run": finished}
    except Exception as exc:
        summary = f"Run failed ({mode}): {exc}"
        finished = db.finish_run(run["id"], "error", summary, steps)
        finished["steps"] = steps
        finished["mode"] = mode
        db.log_audit(source, "run_error", f"{run['id']} [{mode}] {exc}", ok=False)
        return {"ok": False, "run": finished, "error": str(exc)}
