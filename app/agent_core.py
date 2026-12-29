"""Multi-provider autonomous Brain loop with EN/HI/Hinglish lock, zero CJK, real web search grounding & reliable JSON tool-calling."""
from __future__ import annotations

import json
import os
import re
from typing import Any, Callable, Dict, List, Optional

import httpx

from . import db
from .sandbox_tools import TOOL_SPECS, WORKSPACE_ROOT, execute_tool

LANG_DIRECTIVES = {
    "en": "LANGUAGE: Reply strictly in clear, natural English.",
    "hi": "LANGUAGE: केवल शुद्ध, स्वाभाविक हिंदी (देवनागरी लिपि) में उत्तर दें। Technical code identifiers English में रह सकते हैं।",
    "hinglish": "LANGUAGE: Reply strictly in natural Hinglish (Roman script Hindi mixed with English technical terms — crisp, friendly, practical).",
    "auto": (
        "LANGUAGE: Match the user's language strictly among ONLY these three: "
        "English, Hindi (Devanagari), or Hinglish (Roman Hindi+English). "
        "If the user writes Hinglish, reply in Hinglish. If Hindi script, reply in Hindi. Otherwise English."
    ),
}

BASE_SYSTEM_PROMPT = (
    "You are Sakhi, a sharp, highly capable autonomous AI engineer and personal assistant with your own Linux virtual sandbox, "
    "full internet search (`web_search`), clean webpage reader (`web_read`), file/code tools (`write_file`, `replace_in_file`, `search_files`, `read_file`), "
    "Python/Bash execution (`python_exec`, `shell_exec`), persistent memory (`remember`/`recall`), personal Tasks (`create_task`/`list_tasks`/`complete_task`), "
    "and self-managed Triggers (`create_trigger`, `enable_trigger`, `disable_trigger`, `fire_trigger`, `list_triggers`, `delete_trigger`).\n\n"
    "HARD RULES:\n"
    "1. NEVER output Chinese, Japanese, or Korean (CJK) characters under any circumstance. Use ONLY English, Hindi (Devanagari), or Hinglish.\n"
    "2. Do NOT call `list_dir` unless the user explicitly asks about workspace files or folders! For general questions (3D modeling, coding, ideas, explanations, plans), answer directly with complete, practical Markdown and working code.\n"
    "3. For ANY request about latest news, today's updates, current facts, internet search, repos, or papers, ALWAYS call `web_search` FIRST "
    "(e.g. scope='tech_news' for breaking tech/AI news, scope='news' for news, scope='web' for general search, scope='github' for repos, scope='arxiv' for papers, scope='wiki' for encyclopedic info). "
    "NEVER invent or hallucinate headlines, dates, or links — cite ONLY real items returned by `web_search` or `web_read`.\n"
    "4. Always verify coding or file tasks using tools when modifying files or running code.\n"
    "5. Format every final answer in crisp Markdown: headings, concise bullets, tables where helpful, clickable `[Source](url)` links, and fenced code blocks with language tags (```python, ```bash, ```js)."
)


def _system_prompt(language: str = "auto") -> str:
    lang_key = (language or os.environ.get("DEFAULT_LANGUAGE") or "auto").lower().strip()
    directive = LANG_DIRECTIVES.get(lang_key, LANG_DIRECTIVES["auto"])
    return f"{BASE_SYSTEM_PROMPT}\n6. {directive}"


def _json_tools_prompt(language: str = "auto") -> str:
    compact_tools = [
        {"name": t["name"], "when": t["description"][:140], "params": list(t["parameters"].get("properties", {}).keys())}
        for t in TOOL_SPECS
    ]
    return (
        _system_prompt(language)
        + "\n\nTOOL CALL PROTOCOL:\n"
        + "- If you need live internet data, files, code execution, memory, tasks, or triggers, respond with ONLY ONE raw JSON object:\n"
        + '{"tool": "<tool_name>", "args": {<arguments>}}\n'
        + "- If NO tool is needed (e.g. explaining how to make a 3D model, brainstorming, writing code directly), respond directly in rich Markdown right away — do NOT call `list_dir`!\n"
        + "- Available tools:\n"
        + json.dumps(compact_tools, ensure_ascii=False)
    )


def get_provider_status() -> Dict[str, Any]:
    provider = (os.environ.get("LLM_PROVIDER") or "openai_compat").lower()
    return {
        "provider": provider,
        "language": (os.environ.get("DEFAULT_LANGUAGE") or "auto").lower(),
        "gemini_configured": bool(os.environ.get("GEMINI_API_KEY")),
        "gemini_model": os.environ.get("GEMINI_MODEL", "gemini-2.5-flash"),
        "groq_configured": bool(os.environ.get("GROQ_API_KEY")),
        "groq_model": os.environ.get("GROQ_MODEL", "llama-3.3-70b-versatile"),
        "openai_compat_configured": bool(os.environ.get("OPENAI_COMPAT_BASE_URL")),
        "openai_compat_base_url": os.environ.get("OPENAI_COMPAT_BASE_URL", ""),
        "openai_compat_model": os.environ.get("OPENAI_COMPAT_MODEL", "gemma3:4b"),
        "vm_exec_configured": bool(os.environ.get("VM_EXEC_URL")),
        "vm_exec_url": os.environ.get("VM_EXEC_URL", ""),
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


def _contains_cjk(text: str) -> bool:
    return bool(re.search(r"[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]", text or ""))


def _extract_json_tool_call(text: str) -> Optional[Dict[str, Any]]:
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


def _looks_like_news_query(goal: str) -> bool:
    low = (goal or "").lower()
    return any(k in low for k in ("latest news", "breaking news", "tech news", "news from internet", "today's news", "aaj ki news", "taza khabar", "taaza khabar"))


def _run_gemini(
    goal: str,
    steps_out: List[Dict[str, Any]],
    max_steps: int,
    fire_cb,
    change_cb,
    history: Optional[List[Dict[str, Any]]] = None,
    language: str = "auto",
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
                    "system_instruction": {"parts": [{"text": _system_prompt(language)}]},
                    "contents": contents,
                    "tools": [{"function_declarations": TOOL_SPECS}],
                    "generationConfig": {"temperature": 0.25},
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
    language: str = "auto",
) -> str:
    url = base_url.rstrip("/") + "/chat/completions"
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    prior = _trim_history(history)
    use_json_mode = "gemma" in model.lower() or "127.0.0.1" in base_url or "localhost" in base_url or "trycloudflare.com" in base_url

    if use_json_mode:
        # Pre-ground obvious live news queries so even smaller 4B models get REAL verified headlines instead of raw HTML/hallucinations!
        prefetched_note = ""
        if _looks_like_news_query(goal):
            scope = "tech_news" if any(w in goal.lower() for w in ("tech", "ai", "software", "chip", "startup")) else "news"
            wlang = "hi" if language == "hi" else "en"
            res = execute_tool("web_search", {"query": goal[:80], "scope": scope, "lang": wlang}, actor=actor, on_fire_trigger=fire_cb, on_change=change_cb)
            steps_out.append({"tool": "web_search", "args": {"query": goal[:80], "scope": scope, "lang": wlang}, "result": res})
            prefetched_note = (
                "\n\nVERIFIED LIVE WEB SEARCH RESULTS (cite ONLY these real stories & URLs, do NOT invent any headline):\n"
                + json.dumps(res.get("results", [])[:8], ensure_ascii=False)[:6500]
            )

        messages: List[Dict[str, Any]] = [
            {"role": "system", "content": _json_tools_prompt(language)},
            *prior,
            {"role": "user", "content": goal + prefetched_note},
        ]
        with httpx.Client(timeout=120.0) as client:
            for _ in range(max_steps):
                r = client.post(
                    url,
                    headers=headers,
                    json={"model": model, "messages": messages, "temperature": 0.2, "stream": False},
                )
                r.raise_for_status()
                msg = r.json()["choices"][0]["message"]
                text = (msg.get("content") or "").strip()
                tc = _extract_json_tool_call(text)
                if not tc:
                    if _contains_cjk(text):
                        messages.append({"role": "assistant", "content": text})
                        messages.append({"role": "user", "content": "Rewrite your answer strictly in English, Hindi (Devanagari), or Hinglish — ZERO Chinese/CJK characters."})
                        continue
                    return text or "Completed."
                name, args = tc["tool"], tc["args"]
                res = execute_tool(name, args, actor=actor, on_fire_trigger=fire_cb, on_change=change_cb)
                steps_out.append({"tool": name, "args": args, "result": res})
                messages.append({"role": "assistant", "content": text})
                messages.append({
                    "role": "user",
                    "content": (
                        f"TOOL RESULT for {name}: {json.dumps(res, ensure_ascii=False)[:7500]}\n"
                        "If another tool step is genuinely needed (e.g. reading an article URL or writing a file), output ONLY the next JSON tool object; "
                        "otherwise give a thorough, well-formatted Markdown answer citing ONLY real facts and URLs from the tool result. ZERO Chinese/CJK characters."
                    ),
                })
        return f"Reached step cap ({max_steps}). Review executed actions in trace."

    # Native OpenAI function calling (Groq Llama 3.3 70B etc.)
    messages = [
        {"role": "system", "content": _system_prompt(language)},
        *prior,
        {"role": "user", "content": goal},
    ]
    openai_tools = [{"type": "function", "function": t} for t in TOOL_SPECS]
    with httpx.Client(timeout=45.0) as client:
        for _ in range(max_steps):
            r = client.post(
                url,
                headers=headers,
                json={"model": model, "messages": messages, "tools": openai_tools, "tool_choice": "auto", "temperature": 0.25},
            )
            r.raise_for_status()
            msg = r.json()["choices"][0]["message"]
            messages.append(msg)
            tcs = msg.get("tool_calls") or []
            if not tcs:
                out = (msg.get("content") or "").strip() or "Completed."
                if _contains_cjk(out):
                    messages.append({"role": "user", "content": "Rewrite strictly in English, Hindi (Devanagari), or Hinglish — zero Chinese/CJK characters."})
                    continue
                return out
            for tc in tcs:
                fn = tc["function"]
                name = fn["name"]
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                except Exception:
                    args = {}
                res = execute_tool(name, args, actor=actor, on_fire_trigger=fire_cb, on_change=change_cb)
                steps_out.append({"tool": name, "args": args, "result": res})
                messages.append({"role": "tool", "tool_call_id": tc["id"], "content": json.dumps(res, ensure_ascii=False)[:8000]})
    return f"Reached step cap ({max_steps}). Review executed actions in trace."


def _run_offline_local(goal: str, steps_out: List[Dict[str, Any]], fire_cb, change_cb, language: str = "auto") -> str:
    low = goal.lower().strip()

    def call(name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        res = execute_tool(name, args, actor="brain:offline", on_fire_trigger=fire_cb, on_change=change_cb)
        steps_out.append({"tool": name, "args": args, "result": res})
        return res

    m_search = re.match(r"^(?:search|web)\s*:\s*(.+)", goal, re.IGNORECASE)
    if m_search or _looks_like_news_query(goal):
        q = m_search.group(1).strip() if m_search else goal
        sc = "tech_news" if "tech" in low else ("news" if "news" in low else "web")
        r = call("web_search", {"query": q, "scope": sc, "lang": "hi" if language == "hi" else "en"})
        rows = r.get("results") or []
        if not rows:
            return "Koi live search result nahi mila. Retry with different keywords." if language == "hinglish" else "No live search results returned."
        lines = ["## Live Internet Results", ""]
        for it in rows[:8]:
            pub = f" *({it['published']})*" if it.get("published") else ""
            snip = f"\n  {it['snippet']}" if it.get("snippet") else ""
            lines.append(f"- **[{it['title']}]({it['url']})**{pub}{snip}")
        return "\n".join(lines)

    m_read = re.match(r"^(?:read|open)\s*:\s*(https?://\S+)", goal, re.IGNORECASE)
    if m_read:
        r = call("web_read", {"url": m_read.group(1)})
        return f"## {r.get('title') or r.get('url')}\n\n{r.get('text', '')[:3000]}" if r.get("ok") else f"Failed: {r.get('error')}"

    m_py = re.match(r"^(?:py|python)\s*:\s*(.+)", goal, re.IGNORECASE | re.DOTALL)
    if m_py:
        r = call("python_exec", {"code": m_py.group(1).strip()})
        return f"```text\n{(r.get('stdout') or r.get('stderr') or r.get('error') or '').strip()}\n```"

    m_disable = re.search(r"(disable|pause|stop)\s+(?:trigger\s+)?(trg_[a-f0-9]+)", low)
    if m_disable:
        r = call("disable_trigger", {"trigger_id": m_disable.group(2)})
        return f"Disabled trigger `{m_disable.group(2)}`." if r.get("ok") else f"Failed: {r.get('error')}"

    m_enable = re.search(r"(enable|resume|start)\s+(?:trigger\s+)?(trg_[a-f0-9]+)", low)
    if m_enable:
        r = call("enable_trigger", {"trigger_id": m_enable.group(2)})
        return f"Enabled trigger `{m_enable.group(2)}`." if r.get("ok") else f"Failed: {r.get('error')}"

    m_fire = re.search(r"(fire|run)\s+(?:trigger\s+)?(trg_[a-f0-9]+)", low)
    if m_fire:
        r = call("fire_trigger", {"trigger_id": m_fire.group(2)})
        return f"Fired trigger `{m_fire.group(2)}` → `{r.get('status', r.get('error'))}`"

    if "list triggers" in low or "show triggers" in low:
        r = call("list_triggers", {})
        return f"Found **{len(r.get('triggers', []))}** trigger(s) in database."

    m_task = re.match(r"^task\s*:\s*(.+)", goal, re.IGNORECASE)
    if m_task:
        r = call("create_task", {"title": m_task.group(1).strip()})
        return f"Added task: **{r['task']['title']}**" if r.get("ok") else f"Error: {r.get('error')}"

    m_write = re.search(r"(?:write|create|save)\s+file\s+([^\s:]+)(?:\s+with(?:\s+content)?\s*:?|\s*:)\s*(.+)", goal, re.IGNORECASE | re.DOTALL)
    if m_write:
        r = call("write_file", {"path": m_write.group(1), "content": m_write.group(2).strip()})
        return f"Wrote `{r.get('path')}` ({r.get('bytes')} bytes)." if r.get("ok") else f"Error: {r.get('error')}"

    m_sh = re.match(r"^(?:run|exec|shell)\s*:\s*(.+)", goal, re.IGNORECASE | re.DOTALL)
    if m_sh:
        r = call("shell_exec", {"command": m_sh.group(1).strip()})
        if not r.get("ok"):
            return f"Blocked/Failed: `{(r.get('error') or r.get('stderr') or '').strip()}`"
        return f"Shell rc=`{r.get('returncode')}`:\n```text\n{(r.get('stdout') or '').strip()}\n```"

    m_rem = re.match(r"^remember\s+([^=:]+)[=:]\s*(.+)", goal, re.IGNORECASE)
    if m_rem:
        r = call("remember", {"key": m_rem.group(1).strip(), "value": m_rem.group(2).strip()})
        return f"Saved memory `{r['memory']['key']}`." if r.get("ok") else f"Error: {r.get('error')}"

    call("list_dir", {"path": "."})
    return "Executed in **Offline Sandbox Mode** (use `search: ...`, `read: https://...`, `py: ...`, `run: ...`, `task: ...`, or connect Gemini/Groq/Colab Brain in Settings)."


def run_goal(
    goal: str,
    source: str = "gui",
    trigger_id: Optional[str] = None,
    trigger_name: Optional[str] = None,
    on_fire_trigger: Optional[Callable[[str], Dict[str, Any]]] = None,
    on_change: Optional[Callable[[], None]] = None,
    history: Optional[List[Dict[str, Any]]] = None,
    language: str = "auto",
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
            summary = _run_gemini(goal, steps, max_steps, on_fire_trigger, on_change, history=history, language=language)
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
                language=language,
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
                language=language,
            )
        else:
            summary = _run_offline_local(goal, steps, on_fire_trigger, on_change, language=language)
        any_blocked = mode == "offline" and any(not bool((s.get("result") or {}).get("ok", True)) for s in steps)
        run_status = "blocked" if any_blocked else "ok"
        finished = db.finish_run(run["id"], run_status, summary, steps)
        finished["steps"] = steps
        finished["mode"] = mode
        db.log_audit(source, "run_finished", f"{run['id']} [{mode}] steps={len(steps)} status={run_status}", ok=(not any_blocked))
        return {"ok": not any_blocked, "run": finished}
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.TimeoutException) as exc:
        if mode == "openai_compat":
            # Automatic failover if a cloud LLM key is configured
            fallback_note = f"\n\n> *Colab tunnel unreachable — switched automatically to backup Brain.*"
            try:
                if os.environ.get("GEMINI_API_KEY"):
                    summary = _run_gemini(goal, steps, max_steps, on_fire_trigger, on_change, history=history, language=language) + fallback_note
                    finished = db.finish_run(run["id"], "ok", summary, steps)
                    finished["steps"] = steps
                    finished["mode"] = "gemini:fallback"
                    db.log_audit(source, "run_fallback", f"{run['id']} openai_compat->gemini", ok=True)
                    return {"ok": True, "run": finished}
                if os.environ.get("GROQ_API_KEY"):
                    summary = _run_openai_compat(
                        "https://api.groq.com/openai/v1",
                        os.environ["GROQ_API_KEY"],
                        os.environ.get("GROQ_MODEL", "llama-3.3-70b-versatile"),
                        "brain:groq",
                        goal, steps, max_steps, on_fire_trigger, on_change, history=history, language=language,
                    ) + fallback_note
                    finished = db.finish_run(run["id"], "ok", summary, steps)
                    finished["steps"] = steps
                    finished["mode"] = "groq:fallback"
                    db.log_audit(source, "run_fallback", f"{run['id']} openai_compat->groq", ok=True)
                    return {"ok": True, "run": finished}
            except Exception:
                pass
            # Run obvious direct commands (web_search, news, read, py, run, task, triggers) without the dead GPU tunnel!
            low = goal.lower().strip()
            can_handle_direct = bool(
                re.match(r"^(?:search|web|read|open|py|python|run|exec|shell|task|remember)\s*[:=]", goal, re.IGNORECASE)
                or _looks_like_news_query(goal)
                or re.search(r"(list|show|disable|enable|pause|stop|resume|start|fire)\s+(?:trigger|trg_)", low)
            )
            if can_handle_direct:
                prev_ws = next((s.get("result") for s in reversed(steps) if s.get("tool") == "web_search" and (s.get("result") or {}).get("results")), None)
                if prev_ws and _looks_like_news_query(goal):
                    lines = ["## Live Internet Results", ""]
                    for it in prev_ws["results"][:8]:
                        pub = f" *({it['published']})*" if it.get("published") else ""
                        snip = f"\n  {it['snippet']}" if it.get("snippet") else ""
                        lines.append(f"- **[{it['title']}]({it['url']})**{pub}{snip}")
                    direct_out = "\n".join(lines)
                else:
                    direct_out = _run_offline_local(goal, steps, on_fire_trigger, on_change, language=language)
                note = (
                    "\n\n> **Colab GPU Brain Offline:** Temporary tunnel disconnected, so this ran directly on your 24/7 Oracle sandbox."
                    if language != "hinglish"
                    else "\n\n> **Colab GPU Brain Offline:** Temporary tunnel disconnect ho gaya, isliye yeh seedha 24/7 Oracle sandbox pe run hua."
                )
                finished = db.finish_run(run["id"], "ok", direct_out + note, steps)
                finished["steps"] = steps
                finished["mode"] = "offline:direct"
                db.log_audit(source, "run_fallback", f"{run['id']} openai_compat->offline_direct", ok=True)
                return {"ok": True, "run": finished}
            if language == "hi":
                summary = (
                    "### Colab Brain अभी ऑफ़लाइन है\n\n"
                    "आपका अस्थायी Cloudflare टनल (`trycloudflare.com`) बंद/एक्सपायर हो गया है।\n\n"
                    "- **तुरंत ठीक करने के लिए:** Google Colab नोटबुक (`Sakhi_Gemma3_Cloud_Brain.ipynb`) दोबारा चलाएं और **Settings** में नया URL पेस्ट करें।\n"
                    "- **स्थायी 24/7 विकल्प:** **Settings** में फ़्री **Gemini 2.5 Flash** या **Groq Llama 3.3 70B** API key जोड़ें — तब टनल कभी बंद नहीं होगा।\n"
                    "- **बिना Colab के भी चल रहे टूल्स:** `search: ...`, `read: https://...`, `py: ...`, `run: ...`, `task: ...`"
                )
            elif language == "hinglish":
                summary = (
                    "### Colab Brain abhi offline hai\n\n"
                    "Tumhara temporary `trycloudflare.com` tunnel expire ya disconnect ho gaya hai.\n\n"
                    "- **Fix (Colab):** `Sakhi_Gemma3_Cloud_Brain.ipynb` ko dobara run karo aur **Settings** mein naya URL update karo.\n"
                    "- **Best 24/7 fix (kabhi offline nahi):** **Settings** mein free **Gemini 2.5 Flash** ya **Groq Llama 3.3 70B** API key add kar do.\n"
                    "- **Abhi bina Colab ke bhi chalta hai:** `search: ...`, `read: https://...`, `py: ...`, `run: ...`, `task: ...`"
                )
            else:
                summary = (
                    "### Colab Brain Is Offline\n\n"
                    "Your temporary `trycloudflare.com` quick tunnel expired or disconnected (`Name or service not known`).\n\n"
                    "- **Reconnect Colab:** Re-run `Sakhi_Gemma3_Cloud_Brain.ipynb` and update the URL in **Settings**.\n"
                    "- **Always-on 24/7 fix:** Add a free **Gemini 2.5 Flash** or **Groq Llama 3.3 70B** API key in **Settings** — zero sleeping tunnels.\n"
                    "- **Still working right now:** `search: ...`, `read: https://...`, `py: ...`, `run: ...`, `task: ...`, Tasks, and Triggers."
                )
            finished = db.finish_run(run["id"], "offline", summary, steps)
            finished["steps"] = steps
            finished["mode"] = "offline"
            db.log_audit(source, "run_unreachable", f"{run['id']} [{mode}] {exc}", ok=False)
            return {"ok": False, "run": finished, "error": "Colab tunnel unreachable"}
        summary = f"Run failed ({mode}): {exc}"
        finished = db.finish_run(run["id"], "error", summary, steps)
        finished["steps"] = steps
        finished["mode"] = mode
        db.log_audit(source, "run_error", f"{run['id']} [{mode}] {exc}", ok=False)
        return {"ok": False, "run": finished, "error": str(exc)}
    except Exception as exc:
        summary = f"Run failed ({mode}): {exc}"
        finished = db.finish_run(run["id"], "error", summary, steps)
        finished["steps"] = steps
        finished["mode"] = mode
        db.log_audit(source, "run_error", f"{run['id']} [{mode}] {exc}", ok=False)
        return {"ok": False, "run": finished, "error": str(exc)}
