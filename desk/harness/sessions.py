from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any
import uuid

SESSIONS_LOG_DIR = Path("data/sessions")


class SessionJournal:
    """Append-only JSONL session event journal supporting crash recovery via --resume <session_id>."""

    def __init__(self, session_id: str | None = None, base_dir: Path = SESSIONS_LOG_DIR):
        self.base_dir = base_dir
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.session_id = session_id or f"sess_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
        self.path = self.base_dir / f"{self.session_id}.jsonl"

    def append(self, event_type: str, payload: dict[str, Any]) -> None:
        record = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "session_id": self.session_id,
            "event": event_type,
            **payload,
        }
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, default=str) + "\n")

    @classmethod
    def load_state(cls, session_id: str, base_dir: Path = SESSIONS_LOG_DIR) -> dict[str, Any]:
        path = base_dir / f"{session_id}.jsonl"
        if not path.exists():
            raise FileNotFoundError(f"No session journal found for '{session_id}' at {path}")

        goal = ""
        messages: list[dict[str, Any]] = []
        loaded_tools: list[str] = []
        last_step = 0
        completed = False
        final_answer = ""

        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            ev = json.loads(line)
            etype = ev.get("event")
            if etype == "session_start":
                goal = ev.get("goal", "")
                messages = ev.get("messages", [])
            elif etype == "step_checkpoint":
                last_step = ev.get("step", last_step)
                messages = ev.get("messages", messages)
                loaded_tools = ev.get("loaded_tools", loaded_tools)
            elif etype == "session_finish":
                completed = True
                final_answer = ev.get("answer", "")

        return {
            "session_id": session_id,
            "goal": goal,
            "messages": messages,
            "loaded_tools": loaded_tools,
            "last_step": last_step,
            "completed": completed,
            "final_answer": final_answer,
        }
