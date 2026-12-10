"""SQLite-backed workflow and task state.

The database is the single source of truth: tasks survive process restarts,
pause/cancel flags live in the DB, and every transition is recorded in
``events`` (the execution trace).
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

STATUSES = (
    "PENDING", "READY", "RUNNING", "WAITING_APPROVAL", "PAUSED",
    "RETRYING", "SUCCEEDED", "FAILED", "CANCELLED", "SKIPPED", "BLOCKED",
)
TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED", "SKIPPED", "BLOCKED"}
SUCCESS = {"SUCCEEDED", "SKIPPED"}
ACTIVE = {"RUNNING", "RETRYING"}


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_id(prefix: str) -> str:
    return f"{prefix}_{datetime.now().strftime('%Y%m%d%H%M%S')}_{uuid.uuid4().hex[:8]}"


class TaskStore:
    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    # ------------------------------------------------------------------ infra
    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=30000")
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS schema_meta (
                    key TEXT PRIMARY KEY, value TEXT
                );
                CREATE TABLE IF NOT EXISTS workflows (
                    workflow_id TEXT PRIMARY KEY,
                    goal TEXT NOT NULL,
                    intent TEXT,
                    status TEXT NOT NULL DEFAULT 'PENDING',
                    plan_json TEXT NOT NULL,
                    context_json TEXT,
                    paused INTEGER NOT NULL DEFAULT 0,
                    cancelled INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS tasks (
                    task_id TEXT PRIMARY KEY,
                    workflow_id TEXT NOT NULL,
                    capability_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'PENDING',
                    input_json TEXT,
                    output_json TEXT,
                    depends_on_json TEXT,
                    priority INTEGER NOT NULL DEFAULT 0,
                    max_retries INTEGER NOT NULL DEFAULT 1,
                    retry_count INTEGER NOT NULL DEFAULT 0,
                    timeout_sec REAL NOT NULL DEFAULT 600,
                    approval_required INTEGER NOT NULL DEFAULT 0,
                    approved INTEGER NOT NULL DEFAULT 0,
                    optional INTEGER NOT NULL DEFAULT 0,
                    error TEXT,
                    execution_trace_json TEXT,
                    idempotency_key TEXT,
                    position INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    started_at TEXT,
                    finished_at TEXT,
                    FOREIGN KEY (workflow_id) REFERENCES workflows(workflow_id)
                );
                CREATE INDEX IF NOT EXISTS idx_tasks_workflow ON tasks(workflow_id, position);
                CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    workflow_id TEXT,
                    task_id TEXT,
                    ts TEXT NOT NULL,
                    level TEXT NOT NULL,
                    event TEXT NOT NULL,
                    payload_json TEXT
                );
                CREATE TABLE IF NOT EXISTS model_calls (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    workflow_id TEXT,
                    task_id TEXT,
                    task_type TEXT,
                    provider TEXT,
                    model TEXT,
                    prompt_tokens INTEGER,
                    completion_tokens INTEGER,
                    cost_usd REAL,
                    cached INTEGER DEFAULT 0,
                    latency_ms INTEGER,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS model_cache (
                    cache_key TEXT PRIMARY KEY,
                    provider TEXT,
                    model TEXT,
                    response_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS plugin_state (
                    plugin_id TEXT PRIMARY KEY,
                    version TEXT,
                    status TEXT,
                    manifest_json TEXT,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS approvals (
                    task_id TEXT PRIMARY KEY,
                    approved INTEGER NOT NULL DEFAULT 0,
                    approved_by TEXT,
                    note TEXT,
                    updated_at TEXT NOT NULL
                );
                """
            )
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(tasks)").fetchall()}
            if "optional" not in cols:
                conn.execute("ALTER TABLE tasks ADD COLUMN optional INTEGER NOT NULL DEFAULT 0")
            row = conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()
            if not row:
                conn.execute(
                    "INSERT INTO schema_meta(key, value) VALUES('schema_version','2')"
                )

    # --------------------------------------------------------------- workflows
    def create_workflow(self, goal: str, plan: dict, context: dict | None = None,
                        workflow_id: str | None = None) -> str:
        wid = workflow_id or new_id("wf")
        now = utcnow()
        tasks = plan.get("tasks", [])
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO workflows(workflow_id, goal, intent, status, plan_json, context_json,"
                " created_at, updated_at) VALUES(?,?,?,?,?,?,?,?)",
                (wid, goal, plan.get("intent", {}).get("domain", ""), "PENDING",
                 json.dumps(plan, ensure_ascii=False), json.dumps(context or {}, ensure_ascii=False),
                 now, now),
            )
            for pos, t in enumerate(tasks):
                retry = t.get("retry_policy") or {}
                max_retries = int(t.get("max_retries", retry.get("max_retries", 1)))
                conn.execute(
                    "INSERT INTO tasks(task_id, workflow_id, capability_id, name, status,"
                    " input_json, depends_on_json, priority, max_retries, timeout_sec,"
                    " approval_required, optional, idempotency_key, position, created_at, updated_at)"
                    " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (t["task_id"], wid, t["capability_id"], t.get("name", t["task_id"]),
                     "PENDING", json.dumps(t.get("input", {}), ensure_ascii=False),
                     json.dumps(t.get("depends_on", []), ensure_ascii=False),
                     int(t.get("priority", 0)), max_retries,
                     float(t.get("timeout_sec", 600)), int(bool(t.get("approval_required"))),
                     int(bool(t.get("optional"))), t.get("idempotency_key") or "", pos, now, now),
                )
            self._event(conn, wid, None, "INFO", "workflow.created",
                        {"tasks": [t["task_id"] for t in tasks]})
        return wid

    def get_workflow(self, workflow_id: str) -> dict | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM workflows WHERE workflow_id=?", (workflow_id,)).fetchone()
        return self._row_to_workflow(row) if row else None

    def list_workflows(self, limit: int = 50) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM workflows ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [self._row_to_workflow(r) for r in rows]

    @staticmethod
    def _row_to_workflow(row: sqlite3.Row) -> dict:
        d = dict(row)
        d["plan"] = json.loads(d.pop("plan_json"))
        d["context"] = json.loads(d.pop("context_json") or "{}")
        d["paused"] = bool(d["paused"])
        d["cancelled"] = bool(d["cancelled"])
        return d

    def set_paused(self, workflow_id: str, paused: bool) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE workflows SET paused=?, updated_at=? WHERE workflow_id=?",
                (int(paused), utcnow(), workflow_id),
            )
            self._event(conn, workflow_id, None, "INFO",
                        "workflow.paused" if paused else "workflow.resumed", {})
        self.refresh_workflow_status(workflow_id)

    def set_cancelled(self, workflow_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE workflows SET cancelled=1, status='CANCELLED', updated_at=?"
                " WHERE workflow_id=?", (utcnow(), workflow_id),
            )
            conn.execute(
                "UPDATE tasks SET status='CANCELLED', updated_at=?, finished_at=?"
                " WHERE workflow_id=? AND status IN ('PENDING','READY','WAITING_APPROVAL','PAUSED','RETRYING')",
                (utcnow(), utcnow(), workflow_id),
            )
            self._event(conn, workflow_id, None, "WARN", "workflow.cancelled", {})

    def refresh_workflow_status(self, workflow_id: str) -> str:
        wf = self.get_workflow(workflow_id)
        if not wf:
            return "MISSING"
        if wf["cancelled"]:
            status = "CANCELLED"
        elif wf["paused"]:
            status = "PAUSED"
        else:
            tasks = self.list_tasks(workflow_id)
            statuses = {t["status"] for t in tasks}
            if not tasks:
                status = "SUCCEEDED"
            elif any(s == "FAILED" for s in statuses):
                status = "FAILED"
            elif any(s == "BLOCKED" for s in statuses):
                status = "BLOCKED"
            elif any(s == "WAITING_APPROVAL" for s in statuses):
                status = "WAITING_APPROVAL"
            elif any(s in ACTIVE for s in statuses):
                status = "RUNNING"
            elif statuses and statuses <= {"SUCCEEDED", "SKIPPED"}:
                # A skipped optional task is a non-critical failure, not a full
                # success: surface it as PARTIAL_SUCCESS.
                status = "PARTIAL_SUCCESS" if "SKIPPED" in statuses else "SUCCEEDED"
            elif any(s in {"READY", "RETRYING"} for s in statuses):
                status = "RUNNING"
            elif statuses <= {"CANCELLED"}:
                status = "CANCELLED"
            else:
                status = "PENDING"
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE workflows SET status=?, updated_at=? WHERE workflow_id=?",
                (status, utcnow(), workflow_id),
            )
        return status

    # ------------------------------------------------------------------- tasks
    def list_tasks(self, workflow_id: str) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM tasks WHERE workflow_id=? ORDER BY position, created_at",
                (workflow_id,),
            ).fetchall()
        return [self._row_to_task(r) for r in rows]

    def get_task(self, task_id: str) -> dict | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM tasks WHERE task_id=?", (task_id,)).fetchone()
        return self._row_to_task(row) if row else None

    @staticmethod
    def _row_to_task(row: sqlite3.Row) -> dict:
        d = dict(row)
        d["input"] = json.loads(d.pop("input_json") or "{}")
        d["output"] = json.loads(d.pop("output_json") or "null")
        d["depends_on"] = json.loads(d.pop("depends_on_json") or "[]")
        d["execution_trace"] = json.loads(d.pop("execution_trace_json") or "[]")
        d["approval_required"] = bool(d["approval_required"])
        d["approved"] = bool(d["approved"])
        d["optional"] = bool(d.get("optional", 0))
        return d

    def get_outputs(self, workflow_id: str) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for t in self.list_tasks(workflow_id):
            if t["output"] is not None:
                out[t["task_id"]] = t["output"]
        return out

    def update_task(self, task_id: str, **fields: Any) -> None:
        if not fields:
            return
        allowed = {
            "status", "output", "input", "error", "retry_count", "started_at", "finished_at",
            "approved", "approval_required", "timeout_sec",
        }
        sets, vals = [], []
        for key, value in fields.items():
            if key not in allowed:
                raise ValueError(f"unsupported task field: {key}")
            col = {"output": "output_json", "input": "input_json"}.get(key, key)
            if key in ("output", "input"):
                value = json.dumps(value, ensure_ascii=False)
            sets.append(f"{col}=?")
            vals.append(value)
        sets.append("updated_at=?")
        vals.append(utcnow())
        vals.append(task_id)
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE tasks SET {', '.join(sets)} WHERE task_id=?", vals)

    def mark_status(self, task_id: str, status: str, *, error: str | None = None,
                    output: Any = None, trace: str | None = None,
                    started: bool = False, finished: bool = False,
                    clear_error: bool = False) -> None:
        if status not in STATUSES:
            raise ValueError(f"invalid status {status}")
        now = utcnow()
        sets = ["status=?", "updated_at=?"]
        vals: list[Any] = [status, now]
        if error is not None:
            sets.append("error=?")
            vals.append(error)
        elif clear_error:
            sets.append("error=NULL")
        if output is not None:
            sets.append("output_json=?")
            vals.append(json.dumps(output, ensure_ascii=False))
        if started:
            sets.append("started_at=?")
            vals.append(now)
        if finished:
            sets.append("finished_at=?")
            vals.append(now)
        vals.append(task_id)
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE tasks SET {', '.join(sets)} WHERE task_id=?", vals)
            if trace:
                level = "ERROR" if status == "FAILED" else "INFO"
                self._event(conn, None, task_id, level, trace, {"status": status})

    def claim_task(self, task_id: str) -> bool:
        """Atomically move READY/RETRYING -> RUNNING. Returns False if already claimed."""
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "UPDATE tasks SET status='RUNNING', updated_at=?, started_at=COALESCE(started_at, ?)"
                " WHERE task_id=? AND status IN ('READY','RETRYING')",
                (utcnow(), utcnow(), task_id),
            )
            return cur.rowcount == 1

    def increment_retry(self, task_id: str) -> int:
        with self._lock, self._connect() as conn:
            conn.execute("UPDATE tasks SET retry_count=retry_count+1, updated_at=? WHERE task_id=?",
                         (utcnow(), task_id))
            row = conn.execute("SELECT retry_count FROM tasks WHERE task_id=?", (task_id,)).fetchone()
        return int(row["retry_count"]) if row else 0

    def approve_task(self, task_id: str, approved_by: str = "user", note: str = "") -> None:
        now = utcnow()
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO approvals(task_id, approved, approved_by, note, updated_at)"
                " VALUES(?,1,?,?,?) ON CONFLICT(task_id) DO UPDATE SET"
                " approved=1, approved_by=excluded.approved_by, note=excluded.note,"
                " updated_at=excluded.updated_at",
                (task_id, approved_by, note, now),
            )
            conn.execute(
                "UPDATE tasks SET approved=1, status='READY', updated_at=? WHERE task_id=?"
                " AND status='WAITING_APPROVAL'", (now, task_id),
            )
            row = conn.execute("SELECT workflow_id FROM tasks WHERE task_id=?", (task_id,)).fetchone()
            self._event(conn, row["workflow_id"] if row else None, task_id,
                        "INFO", "task.approved", {"by": approved_by})
        task = self.get_task(task_id)
        if task:
            self.refresh_workflow_status(task["workflow_id"])

    def reset_for_resume(self, workflow_id: str, retry_failed: bool = False) -> dict:
        """Recover a workflow after restart.

        RUNNING tasks are re-queued (executors must be idempotent); RETRYING is
        re-queued; optionally FAILED tasks are retried.  Terminal successes are
        preserved.
        """
        counts = {"requeued": 0, "retry_failed": 0, "cancelled": 0}
        now = utcnow()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "UPDATE tasks SET status='READY', started_at=NULL, updated_at=?"
                " WHERE workflow_id=? AND status IN ('RUNNING','RETRYING')", (now, workflow_id),
            )
            counts["requeued"] = cur.rowcount
            if retry_failed:
                # BLOCKED tasks are not reset here: they depend on an upstream
                # task and will be promoted back to READY only when that
                # upstream actually succeeds.
                cur = conn.execute(
                    "UPDATE tasks SET status='READY', error=NULL, started_at=NULL,"
                    " finished_at=NULL, updated_at=? WHERE workflow_id=? AND status='FAILED'",
                    (now, workflow_id),
                )
                counts["retry_failed"] = cur.rowcount
            conn.execute("UPDATE workflows SET paused=0, updated_at=? WHERE workflow_id=?",
                         (now, workflow_id))
            self._event(conn, workflow_id, None, "INFO", "workflow.resume", counts)
        self.refresh_workflow_status(workflow_id)
        return counts

    def update_workflow_inputs(self, workflow_id: str, inputs: dict) -> None:
        """Merge new values into the workflow context inputs.

        ``$input`` references resolve from here, so a material swap must update
        both the ingest task input and the workflow context.
        """
        wf = self.get_workflow(workflow_id)
        if not wf:
            raise KeyError(f"workflow not found: {workflow_id}")
        context = wf.get("context") or {}
        context["inputs"] = {**(context.get("inputs") or {}), **inputs}
        with self._lock, self._connect() as conn:
            conn.execute("UPDATE workflows SET context_json=?, updated_at=? WHERE workflow_id=?",
                         (json.dumps(context, ensure_ascii=False), utcnow(), workflow_id))

    def reset_workflow_tasks(self, workflow_id: str,
                             task_ids: list[str] | None = None) -> int:
        """Re-queue selected tasks and clear their outputs (material replacement).

        Used after swapping a blocked asset for an authorized one: the whole
        downstream chain must be recomputed from the new catalog.
        """
        now = utcnow()
        with self._lock, self._connect() as conn:
            sql = ("UPDATE tasks SET status='PENDING', output_json=NULL, error=NULL,"
                   " retry_count=0, started_at=NULL, finished_at=NULL, updated_at=?"
                   " WHERE workflow_id=?")
            args: list[Any] = [now, workflow_id]
            if task_ids:
                sql += f" AND task_id IN ({','.join('?' for _ in task_ids)})"
                args += list(task_ids)
            cur = conn.execute(sql, args)
            conn.execute(
                "UPDATE workflows SET paused=0, cancelled=0, status='PENDING', updated_at=?"
                " WHERE workflow_id=?", (now, workflow_id))
            self._event(conn, workflow_id, None, "INFO", "workflow.tasks_reset",
                        {"tasks": len(task_ids) if task_ids else "all"})
        self.refresh_workflow_status(workflow_id)
        return cur.rowcount

    # ------------------------------------------------------------------ events
    def _event(self, conn: sqlite3.Connection, workflow_id: str | None, task_id: str | None,
               level: str, event: str, payload: dict) -> None:
        conn.execute(
            "INSERT INTO events(workflow_id, task_id, ts, level, event, payload_json)"
            " VALUES(?,?,?,?,?,?)",
            (workflow_id, task_id, utcnow(), level, event,
             json.dumps(payload, ensure_ascii=False)),
        )

    def record_event(self, workflow_id: str | None, task_id: str | None, event: str,
                     payload: dict | None = None, level: str = "INFO") -> None:
        with self._lock, self._connect() as conn:
            self._event(conn, workflow_id, task_id, level, event, payload or {})

    def list_events(self, workflow_id: str | None = None, task_id: str | None = None,
                    limit: int = 200) -> list[dict]:
        sql = "SELECT * FROM events WHERE 1=1"
        args: list[Any] = []
        if workflow_id:
            sql += " AND workflow_id=?"
            args.append(workflow_id)
        if task_id:
            sql += " AND task_id=?"
            args.append(task_id)
        sql += " ORDER BY id DESC LIMIT ?"
        args.append(limit)
        with self._connect() as conn:
            rows = conn.execute(sql, args).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["payload"] = json.loads(d.pop("payload_json") or "{}")
            out.append(d)
        return out

    # ------------------------------------------------------------ model stats
    def record_model_call(self, workflow_id: str | None, task_id: str | None,
                          task_type: str, provider: str, model: str,
                          prompt_tokens: int, completion_tokens: int,
                          cost_usd: float, cached: bool, latency_ms: int) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO model_calls(workflow_id, task_id, task_type, provider, model,"
                " prompt_tokens, completion_tokens, cost_usd, cached, latency_ms, created_at)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (workflow_id, task_id, task_type, provider, model, prompt_tokens,
                 completion_tokens, cost_usd, int(cached), latency_ms, utcnow()),
            )

    def model_stats(self, workflow_id: str | None = None) -> dict:
        sql = "SELECT COUNT(*) n, COALESCE(SUM(prompt_tokens),0) pt," \
              " COALESCE(SUM(completion_tokens),0) ct, COALESCE(SUM(cost_usd),0) cost," \
              " COALESCE(SUM(cached),0) cached FROM model_calls"
        args: list[Any] = []
        if workflow_id:
            sql += " WHERE workflow_id=?"
            args.append(workflow_id)
        with self._connect() as conn:
            row = conn.execute(sql, args).fetchone()
        return {"calls": row["n"], "prompt_tokens": row["pt"],
                "completion_tokens": row["ct"], "cost_usd": round(row["cost"], 6),
                "cached_calls": row["cached"]}

    def get_cached_model(self, cache_key: str) -> dict | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM model_cache WHERE cache_key=?", (cache_key,)).fetchone()
        if not row:
            return None
        return json.loads(row["response_json"])

    def put_cached_model(self, cache_key: str, provider: str, model: str, response: dict) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO model_cache(cache_key, provider, model, response_json, created_at)"
                " VALUES(?,?,?,?,?)",
                (cache_key, provider, model, json.dumps(response, ensure_ascii=False), utcnow()),
            )

    # ---------------------------------------------------------------- plugins
    def plugin_state(self, plugin_id: str) -> dict | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM plugin_state WHERE plugin_id=?", (plugin_id,)).fetchone()
        if not row:
            return None
        d = dict(row)
        d["manifest"] = json.loads(d.pop("manifest_json") or "{}")
        return d

    def set_plugin_state(self, plugin_id: str, version: str, status: str, manifest: dict) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO plugin_state(plugin_id, version, status, manifest_json, updated_at)"
                " VALUES(?,?,?,?,?) ON CONFLICT(plugin_id) DO UPDATE SET"
                " version=excluded.version, status=excluded.status,"
                " manifest_json=excluded.manifest_json, updated_at=excluded.updated_at",
                (plugin_id, version, status, json.dumps(manifest, ensure_ascii=False), utcnow()),
            )


def wait_for_status(store: TaskStore, workflow_id: str, timeout: float = 600,
                    poll: float = 1.0) -> str:
    """Small helper for CLI/tests; the scheduler itself does not poll this."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        wf = store.get_workflow(workflow_id)
        if wf:
            status = store.refresh_workflow_status(workflow_id)
            if status in TERMINAL or status == "WAITING_APPROVAL":
                return status
        time.sleep(poll)
    return "TIMEOUT"
