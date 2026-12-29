"""Zero-dependency asyncio trigger scheduler (interval, daily HH:MM, webhook, file_watch) + SSE broadcaster."""
from __future__ import annotations

import asyncio
import fnmatch
import time
from typing import Any, Dict, List, Optional, Set

from . import db
from .agent_core import run_goal
from .sandbox_tools import WORKSPACE_ROOT, compute_next_run


class TriggerEngine:
    def __init__(self) -> None:
        self._task: Optional[asyncio.Task] = None
        self._subscribers: Set[asyncio.Queue] = set()
        self._file_mtimes: Dict[str, float] = {}
        self._running = False
        self._active_fire_depth: Set[str] = set()

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=40)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._subscribers.discard(q)

    def broadcast(self, event: str, payload: Dict[str, Any]) -> None:
        msg = {"event": event, "data": payload, "ts": time.time()}
        dead = []
        for q in self._subscribers:
            try:
                q.put_nowait(msg)
            except asyncio.QueueFull:
                dead.append(q)
        for q in dead:
            self._subscribers.discard(q)

    def notify_change(self) -> None:
        self.broadcast("state_changed", {"triggers": db.list_triggers()})

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._snapshot_files()
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    def _snapshot_files(self) -> Dict[str, float]:
        snap: Dict[str, float] = {}
        try:
            for p in WORKSPACE_ROOT.rglob("*"):
                if p.is_file() and ".git" not in p.parts:
                    snap[str(p.relative_to(WORKSPACE_ROOT))] = p.stat().st_mtime
        except OSError:
            pass
        self._file_mtimes = snap
        return snap

    def fire_trigger_sync(self, trigger_id: str, source: str = "manual") -> Dict[str, Any]:
        """Execute a trigger synchronously with loop-recursion protection."""
        trg = db.get_trigger(trigger_id)
        if not trg:
            return {"ok": False, "error": f"Trigger {trigger_id} not found"}
        if trigger_id in self._active_fire_depth:
            return {"ok": False, "error": f"Recursion blocked: {trigger_id} is already running"}
        self._active_fire_depth.add(trigger_id)
        try:
            db.log_audit(source, "trigger_fired", f"{trg['id']} ({trg['name']})", ok=True)
            res = run_goal(
                goal=trg["goal_prompt"],
                source=source,
                trigger_id=trg["id"],
                trigger_name=trg["name"],
                on_fire_trigger=lambda tid: self.fire_trigger_sync(tid, source=f"chain:{trg['id']}"),
                on_change=self.notify_change,
            )
            now = time.time()
            nxt = compute_next_run(trg["trigger_type"], trg["spec"], now) if trg["enabled"] else None
            db.update_trigger(
                trg["id"],
                run_count=int(trg["run_count"]) + 1,
                last_run_at=now,
                next_run_at=nxt,
                last_status="ok" if res.get("ok") else "error",
            )
            self.broadcast("run_completed", {"trigger_id": trg["id"], "ok": res.get("ok"), "run": res.get("run")})
            self.notify_change()
            return {"ok": bool(res.get("ok")), "status": "ok" if res.get("ok") else "error", "run": res.get("run")}
        finally:
            self._active_fire_depth.discard(trigger_id)

    async def _loop(self) -> None:
        while self._running:
            try:
                now = time.time()
                triggers = db.list_triggers()

                # 1. Check interval & daily triggers
                for trg in triggers:
                    if not trg["enabled"]:
                        continue
                    if trg["trigger_type"] in ("interval", "daily"):
                        nxt = trg["next_run_at"]
                        if nxt is None:
                            nxt = compute_next_run(trg["trigger_type"], trg["spec"], now)
                            db.update_trigger(trg["id"], next_run_at=nxt)
                        elif now >= nxt:
                            await asyncio.to_thread(self.fire_trigger_sync, trg["id"], f"schedule:{trg['trigger_type']}")

                # 2. Check file_watch triggers (detect newly created/modified matching paths)
                prev = self._file_mtimes
                curr = self._snapshot_files()
                changed: List[str] = [
                    rel for rel, mt in curr.items() if rel not in prev or mt > prev[rel] + 0.001
                ]
                if changed:
                    for trg in triggers:
                        if not trg["enabled"] or trg["trigger_type"] != "file_watch":
                            continue
                        pat = trg["spec"] or "*"
                        if any(fnmatch.fnmatch(rel, pat) for rel in changed):
                            await asyncio.to_thread(self.fire_trigger_sync, trg["id"], "file_watch")
            except Exception as exc:
                db.log_audit("scheduler", "loop_error", str(exc), ok=False)
            await asyncio.sleep(5.0)
