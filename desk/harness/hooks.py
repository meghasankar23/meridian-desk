from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
from typing import Any

AUDIT_LOG_PATH = Path("data/harness_audit.jsonl")
DB_PATH = Path("data/meridian.db")


class HookManager:
    """Lifecycle hooks: pre-tool, post-tool, and on-stop verification callbacks."""

    def __init__(self, audit_path: Path = AUDIT_LOG_PATH, db_path: Path = DB_PATH):
        self.audit_path = audit_path
        self.db_path = db_path
        self.audit_path.parent.mkdir(parents=True, exist_ok=True)
        self.drafted_files: list[str] = []

    def _log_audit(self, event: dict[str, Any]) -> None:
        record = {"ts": datetime.now(timezone.utc).isoformat(), **event}
        with self.audit_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, default=str) + "\n")

    def pre_tool(self, step: int, tool_name: str, args: dict[str, Any], perm_decision: str, permitted: bool) -> None:
        self._log_audit(
            {
                "hook": "pre_tool",
                "step": step,
                "tool": tool_name,
                "args": args,
                "permission": perm_decision,
                "permitted": permitted,
            }
        )

    def post_tool(self, step: int, tool_name: str, args: dict[str, Any], status: str, payload: Any) -> None:
        if tool_name == "draft_email" and status == "success" and isinstance(payload, dict):
            saved_path = payload.get("file") or payload.get("path")
            if saved_path:
                self.drafted_files.append(str(saved_path))
        self._log_audit(
            {
                "hook": "post_tool",
                "step": step,
                "tool": tool_name,
                "status": status,
                "output_chars": len(json.dumps(payload, default=str)),
            }
        )

    def _order_exists_in_db(self, order_id: str) -> bool:
        if not self.db_path.exists():
            return False
        conn = sqlite3.connect(self.db_path)
        try:
            cur = conn.execute("SELECT 1 FROM orders WHERE order_id = ? LIMIT 1", (order_id,))
            return cur.fetchone() is not None
        except sqlite3.Error:
            return False
        finally:
            conn.close()

    def on_stop_verify(self, final_answer: str) -> tuple[bool, str]:
        """Verify-before-finish hook: checks that all referenced MS-XXXXX order IDs exist in SQLite."""
        texts_to_check = [final_answer]
        for fpath in self.drafted_files:
            p = Path(fpath)
            if p.exists():
                texts_to_check.append(p.read_text(encoding="utf-8"))

        referenced_orders: set[str] = set()
        for txt in texts_to_check:
            referenced_orders.update(re.findall(r"\bMS-\d{4,6}\b", txt))

        missing = [oid for oid in sorted(referenced_orders) if not self._order_exists_in_db(oid)]
        if missing:
            msg = f"Verification failed on-stop: drafted response/email references non-existent order ID(s): {missing}"
            self._log_audit({"hook": "on_stop", "verified": False, "reason": msg})
            return False, msg

        self._log_audit({"hook": "on_stop", "verified": True, "checked_orders": sorted(referenced_orders)})
        return True, "Verified"
