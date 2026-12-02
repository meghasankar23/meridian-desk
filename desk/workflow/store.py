from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import time
from typing import Any, Callable, TypeVar
import uuid

WORKFLOW_DB_PATH = Path("data/workflows.db")
T = TypeVar("T")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class WorkflowStore:
    """Durable SQLite persistence for workflow runs, transitions, and idempotency keys."""

    def __init__(self, db_path: Path = WORKFLOW_DB_PATH):
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS workflow_runs (
                    run_id TEXT PRIMARY KEY,
                    workflow_name TEXT NOT NULL,
                    status TEXT NOT NULL,
                    current_step TEXT NOT NULL,
                    state_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    paused_at TEXT,
                    escalated INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS workflow_transitions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL,
                    ts TEXT NOT NULL,
                    from_step TEXT,
                    to_step TEXT NOT NULL,
                    event TEXT NOT NULL,
                    details_json TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS idempotency_ledger (
                    idempotency_key TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    step_name TEXT NOT NULL,
                    result_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )

    def create_run(self, workflow_name: str, initial_step: str, state: dict[str, Any]) -> str:
        run_id = f"wf_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
        now = utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO workflow_runs (run_id, workflow_name, status, current_step, state_json, created_at, updated_at)
                VALUES (?, ?, 'RUNNING', ?, ?, ?, ?)
                """,
                (run_id, workflow_name, initial_step, json.dumps(state, default=str), now, now),
            )
            conn.execute(
                """
                INSERT INTO workflow_transitions (run_id, ts, from_step, to_step, event, details_json)
                VALUES (?, ?, NULL, ?, 'WORKFLOW_STARTED', ?)
                """,
                (run_id, now, initial_step, json.dumps({"goal": state.get("request_text", "")})),
            )
        return run_id

    def get_run(self, run_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM workflow_runs WHERE run_id = ?", (run_id,)).fetchone()
        if row is None:
            raise KeyError(f"Workflow run '{run_id}' not found.")
        data = dict(row)
        data["state"] = json.loads(data.pop("state_json"))
        return data

    def checkpoint(
        self,
        run_id: str,
        from_step: str | None,
        to_step: str,
        status: str,
        state: dict[str, Any],
        event: str = "STEP_COMPLETED",
        details: dict[str, Any] | None = None,
        paused_at: str | None = None,
    ) -> None:
        now = utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE workflow_runs
                SET status = ?, current_step = ?, state_json = ?, updated_at = ?,
                    paused_at = COALESCE(?, paused_at)
                WHERE run_id = ?
                """,
                (status, to_step, json.dumps(state, default=str), now, paused_at, run_id),
            )
            conn.execute(
                """
                INSERT INTO workflow_transitions (run_id, ts, from_step, to_step, event, details_json)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (run_id, now, from_step, to_step, event, json.dumps(details or {}, default=str)),
            )

    def record_event(self, run_id: str, step: str, event: str, details: dict[str, Any] | None = None) -> None:
        now = utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO workflow_transitions (run_id, ts, from_step, to_step, event, details_json)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (run_id, now, step, step, event, json.dumps(details or {}, default=str)),
            )

    def get_idempotent(self, idempotency_key: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT result_json FROM idempotency_ledger WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
        if row is None:
            return None
        return json.loads(row["result_json"])

    def record_idempotent(self, idempotency_key: str, run_id: str, step_name: str, result: dict[str, Any]) -> None:
        now = utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO idempotency_ledger (idempotency_key, run_id, step_name, result_json, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (idempotency_key, run_id, step_name, json.dumps(result, default=str), now),
            )

    def get_timeline(self, run_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, ts, from_step, to_step, event, details_json FROM workflow_transitions WHERE run_id = ? ORDER BY id ASC",
                (run_id,),
            ).fetchall()
        out = []
        for r in rows:
            item = dict(r)
            item["details"] = json.loads(item.pop("details_json"))
            out.append(item)
        return out

    def escalate_stale_approvals(self, timeout_hours: float = 24.0) -> list[str]:
        """Marks PAUSED_APPROVAL runs older than timeout_hours as escalated."""
        cutoff = datetime.now(timezone.utc) - timedelta(hours=timeout_hours)
        escalated_ids: list[str] = []
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT run_id, paused_at, state_json FROM workflow_runs WHERE status = 'PAUSED_APPROVAL' AND escalated = 0"
            ).fetchall()
            for r in rows:
                paused_str = r["paused_at"]
                if not paused_str:
                    continue
                paused_dt = datetime.fromisoformat(paused_str)
                if paused_dt <= cutoff:
                    rid = r["run_id"]
                    state = json.loads(r["state_json"])
                    state["escalated_to"] = "VP_OPERATIONS"
                    now = utc_now_iso()
                    conn.execute(
                        "UPDATE workflow_runs SET escalated = 1, state_json = ?, updated_at = ? WHERE run_id = ?",
                        (json.dumps(state, default=str), now, rid),
                    )
                    conn.execute(
                        """
                        INSERT INTO workflow_transitions (run_id, ts, from_step, to_step, event, details_json)
                        VALUES (?, ?, 'human_approval_gate', 'human_approval_gate', 'SLA_ESCALATED_24H', ?)
                        """,
                        (rid, now, json.dumps({"escalated_to": "VP_OPERATIONS", "threshold_hours": timeout_hours})),
                    )
                    escalated_ids.append(rid)
        return escalated_ids


def run_with_retry(
    store: WorkflowStore,
    run_id: str,
    step_name: str,
    fn: Callable[[], T],
    max_attempts: int = 3,
    base_delay: float = 0.4,
) -> T:
    """Executes a workflow step with exponential backoff and logs retry events."""
    last_err: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            return fn()
        except Exception as exc:
            last_err = exc
            store.record_event(
                run_id,
                step_name,
                "STEP_RETRY",
                {"attempt": attempt, "max_attempts": max_attempts, "error": str(exc)},
            )
            if attempt < max_attempts:
                time.sleep(base_delay * (2 ** (attempt - 1)))
    assert last_err is not None
    raise last_err


def format_timeline(store: WorkflowStore, run_id: str) -> str:
    run = store.get_run(run_id)
    events = store.get_timeline(run_id)
    lines = [
        f"=== Workflow Timeline: {run_id} ===",
        f"Workflow : {run['workflow_name']}",
        f"Status   : {run['status']} | Current Step: {run['current_step']} | Escalated: {bool(run['escalated'])}",
        f"Created  : {run['created_at']} | Updated: {run['updated_at']}",
        "-" * 78,
    ]
    for ev in events:
        arrow = f"{ev['from_step'] or 'START'} -> {ev['to_step']}"
        detail_str = json.dumps(ev["details"], ensure_ascii=False)
        if len(detail_str) > 120:
            detail_str = detail_str[:117] + "..."
        lines.append(f"[{ev['id']:02d}] {ev['ts']} | {ev['event']:<22} | {arrow:<36} | {detail_str}")
    return "\n".join(lines)
