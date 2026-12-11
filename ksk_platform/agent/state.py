"""Persistent state for coding-agent runs.

Tables live in the same SQLite file as workflows (``KSK_DB``) but are separate:
``agent_runs`` / ``agent_steps`` / ``agent_events``.  Every transition is
recorded, cancel is a DB flag checked between actions, and observations are
persisted so a killed process can resume from the last step.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..config import DB_PATH

RUN_STATES = ("QUEUED", "PLANNING", "RUNNING", "WAITING_APPROVAL",
              "SUCCEEDED", "PARTIAL_SUCCESS", "FAILED", "CANCELLED", "TIMED_OUT")
TERMINAL = {"SUCCEEDED", "PARTIAL_SUCCESS", "FAILED", "CANCELLED", "TIMED_OUT"}
ALLOWED = {
    "QUEUED": {"PLANNING", "CANCELLED", "FAILED"},
    "PLANNING": {"RUNNING", "FAILED", "CANCELLED", "TIMED_OUT"},
    "RUNNING": {"RUNNING", "WAITING_APPROVAL", "SUCCEEDED", "PARTIAL_SUCCESS",
                "FAILED", "CANCELLED", "TIMED_OUT", "PLANNING"},
    "WAITING_APPROVAL": {"RUNNING", "CANCELLED", "FAILED", "TIMED_OUT"},
    "SUCCEEDED": set(), "PARTIAL_SUCCESS": set(), "FAILED": set(),
    "CANCELLED": set(), "TIMED_OUT": set(),
}


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class AgentStore:
    def __init__(self, db_path: str | Path | None = None):
        self.db_path = Path(db_path or DB_PATH)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        with self._connect() as conn:
            conn.executescript("""
            CREATE TABLE IF NOT EXISTS agent_runs (
                run_id TEXT PRIMARY KEY,
                task TEXT NOT NULL,
                project_root TEXT NOT NULL,
                state TEXT NOT NULL,
                metadata_json TEXT,
                observation_json TEXT,
                pending_action_json TEXT,
                cancel_requested INTEGER DEFAULT 0,
                iteration INTEGER DEFAULT 0,
                max_iterations INTEGER DEFAULT 6,
                time_budget_sec INTEGER DEFAULT 180,
                deadline TEXT,
                error TEXT,
                created_at TEXT,
                updated_at TEXT,
                started_at TEXT,
                finished_at TEXT
            );
            CREATE TABLE IF NOT EXISTS agent_steps (
                step_id TEXT PRIMARY KEY,
                run_id TEXT NOT NULL,
                idx INTEGER NOT NULL,
                action_json TEXT,
                result_json TEXT,
                status TEXT,
                created_at TEXT
            );
            CREATE TABLE IF NOT EXISTS agent_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL,
                event TEXT NOT NULL,
                payload_json TEXT,
                level TEXT DEFAULT 'INFO',
                created_at TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_agent_steps_run ON agent_steps(run_id, idx);
            CREATE INDEX IF NOT EXISTS idx_agent_events_run ON agent_events(run_id, id);
            """)

    def _connect(self):
        conn = sqlite3.connect(self.db_path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    # ------------------------------------------------------------------ runs
    def create_run(self, task: str, project_root: str | Path, *,
                   metadata: dict | None = None, max_iterations: int = 6,
                   time_budget_sec: int = 180) -> str:
        run_id = "agent_" + uuid.uuid4().hex[:12]
        now = utcnow()
        deadline = datetime.fromtimestamp(
            datetime.now(timezone.utc).timestamp() + int(time_budget_sec),
            timezone.utc).isoformat(timespec="seconds")
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO agent_runs (run_id, task, project_root, state, metadata_json,"
                " iteration, max_iterations, time_budget_sec, deadline, created_at, updated_at)"
                " VALUES (?,?,?,?,?,0,?,?,?,?,?)",
                (run_id, task, str(Path(project_root)), "QUEUED",
                 json.dumps(metadata or {}, ensure_ascii=False), max_iterations,
                 time_budget_sec, deadline, now, now))
            self._event(conn, run_id, "run.created", {"task": task}, "INFO")
        return run_id

    def get_run(self, run_id: str) -> dict | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM agent_runs WHERE run_id=?",
                               (run_id,)).fetchone()
        return self._run_row(row) if row else None

    def list_runs(self, limit: int = 30) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM agent_runs ORDER BY created_at DESC"
                                " LIMIT ?", (int(limit),)).fetchall()
        return [self._run_row(r) for r in rows]

    def update_run(self, run_id: str, **fields) -> None:
        allowed = {"state", "observation", "pending_action", "error", "iteration",
                   "started_at", "finished_at", "cancel_requested"}
        sets, vals = [], []
        for key, value in fields.items():
            if key not in allowed:
                raise ValueError(f"unsupported run field: {key}")
            col = {"observation": "observation_json",
                   "pending_action": "pending_action_json"}.get(key, key)
            if key in ("observation", "pending_action"):
                value = json.dumps(value, ensure_ascii=False) if value is not None else None
            sets.append(f"{col}=?")
            vals.append(value)
        sets.append("updated_at=?")
        vals.append(utcnow())
        vals.append(run_id)
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE agent_runs SET {', '.join(sets)} WHERE run_id=?", vals)

    def transition(self, run_id: str, new_state: str, payload: dict | None = None) -> str:
        run = self.get_run(run_id)
        if not run:
            raise KeyError(f"run not found: {run_id}")
        current = run["state"]
        if new_state not in ALLOWED.get(current, set()) and new_state != current:
            raise ValueError(f"illegal transition {current} -> {new_state}")
        fields: dict[str, Any] = {"state": new_state}
        if new_state in TERMINAL:
            fields["finished_at"] = utcnow()
        self.update_run(run_id, **fields)
        with self._lock, self._connect() as conn:
            self._event(conn, run_id, "run.state", {"from": current, "to": new_state,
                                                    **(payload or {})})
        return new_state

    def request_cancel(self, run_id: str) -> None:
        self.update_run(run_id, cancel_requested=1)
        with self._lock, self._connect() as conn:
            self._event(conn, run_id, "run.cancel_requested", {}, "WARN")

    def is_cancelled(self, run_id: str) -> bool:
        run = self.get_run(run_id)
        return bool(run and run["cancel_requested"])

    # ----------------------------------------------------------------- steps
    def add_step(self, run_id: str, idx: int, action: dict, result: dict,
                 status: str = "OK") -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO agent_steps (step_id, run_id, idx, action_json,"
                " result_json, status, created_at) VALUES (?,?,?,?,?,?,?)",
                ("step_" + uuid.uuid4().hex[:10], run_id, idx,
                 json.dumps(action, ensure_ascii=False),
                 json.dumps(result, ensure_ascii=False), status, utcnow()))
            self._event(conn, run_id, "step.recorded",
                        {"idx": idx, "tool": (action or {}).get("tool"),
                         "ok": (result or {}).get("ok"), "status": status})

    def list_steps(self, run_id: str) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM agent_steps WHERE run_id=? ORDER BY idx",
                                (run_id,)).fetchall()
        return [{"step_id": r["step_id"], "idx": r["idx"],
                 "action": json.loads(r["action_json"] or "{}"),
                 "result": json.loads(r["result_json"] or "{}"),
                 "status": r["status"], "created_at": r["created_at"]} for r in rows]

    def list_events(self, run_id: str, limit: int = 500) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM agent_events WHERE run_id=?"
                                " ORDER BY id LIMIT ?", (run_id, int(limit))).fetchall()
        return [{"event": r["event"], "payload": json.loads(r["payload_json"] or "{}"),
                 "level": r["level"], "created_at": r["created_at"]} for r in rows]

    # ----------------------------------------------------------------- utils
    @staticmethod
    def _event(conn, run_id: str, event: str, payload: dict, level: str = "INFO") -> None:
        conn.execute("INSERT INTO agent_events (run_id, event, payload_json, level,"
                     " created_at) VALUES (?,?,?,?,?)",
                     (run_id, event, json.dumps(payload, ensure_ascii=False),
                      level, utcnow()))

    @staticmethod
    def _run_row(row) -> dict:
        return {
            "run_id": row["run_id"], "task": row["task"],
            "project_root": row["project_root"], "state": row["state"],
            "metadata": json.loads(row["metadata_json"] or "{}"),
            "observation": json.loads(row["observation_json"] or "{}"),
            "pending_action": json.loads(row["pending_action_json"] or "null"),
            "cancel_requested": bool(row["cancel_requested"]),
            "iteration": row["iteration"],
            "max_iterations": row["max_iterations"],
            "time_budget_sec": row["time_budget_sec"], "deadline": row["deadline"],
            "error": row["error"], "created_at": row["created_at"],
            "updated_at": row["updated_at"], "started_at": row["started_at"],
            "finished_at": row["finished_at"],
        }
