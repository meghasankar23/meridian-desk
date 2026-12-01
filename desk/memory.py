from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Any

MEMORY_STORE_PATH = Path("data/customer_memory.json")
MEMORY_AUDIT_PATH = Path("data/memory_audit.jsonl")

# Hard rules for what must NEVER be stored in long-term customer memory
NEVER_STORE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("SSN / Tax ID", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
    ("Payment Card Number", re.compile(r"\b(?:\d[ -]*?){13,16}\b")),
    ("Secret / Password / API Token", re.compile(r"(?i)\b(?:password|passwd|secret|api[_-]?key|bearer\s+[a-z0-9._-]+|sk-[a-z0-9]+)\b")),
    ("Personal Medical / Health Info", re.compile(r"(?i)\b(?:diagnosis|medical condition|prescription|hospitalized|health record)\b")),
    ("Unverified Speculation / Rumor", re.compile(r"(?i)\b(?:rumor|unconfirmed|gossip|i guess|probably lying)\b")),
]


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _normalize_customer_key(customer_name: str) -> str:
    return re.sub(r"\s+", " ", customer_name.strip()).lower()


def _check_never_store_policy(text: str) -> str | None:
    """Return violation reason if text violates the Never-Store Policy, else None."""
    for label, pattern in NEVER_STORE_PATTERNS:
        if pattern.search(text):
            return f"Blocked by Never-Store Policy ({label}): sensitive or speculative content must not be persisted."
    return None


def _audit_event(action: str, customer: str, payload: dict[str, Any], allowed: bool, reason: str = "") -> None:
    MEMORY_AUDIT_PATH.parent.mkdir(parents=True, exist_ok=True)
    entry = {
        "timestamp": _now_iso(),
        "action": action,
        "customer": customer,
        "allowed": allowed,
        "reason": reason,
        "payload": payload,
    }
    with MEMORY_AUDIT_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")


def _load_store(store_path: Path = MEMORY_STORE_PATH) -> dict[str, Any]:
    if not store_path.exists():
        return {"customers": {}}
    try:
        return json.loads(store_path.read_text(encoding="utf-8"))
    except Exception:
        return {"customers": {}}


def _save_store(data: dict[str, Any], store_path: Path = MEMORY_STORE_PATH) -> None:
    store_path.parent.mkdir(parents=True, exist_ok=True)
    store_path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def read_customer_memory(customer_name: str, store_path: Path = MEMORY_STORE_PATH) -> dict[str, Any]:
    """Retrieve stored long-term facts & operational preferences for one customer on demand."""
    key = _normalize_customer_key(customer_name)
    store = _load_store(store_path)
    customers = store.get("customers", {})

    # Exact or partial substring match
    record = customers.get(key)
    if record is None:
        for k, v in customers.items():
            if key in k or k in key:
                record = v
                break

    if record is None:
        return {
            "found": False,
            "customer_name": customer_name,
            "message": f"No long-term memory found for '{customer_name}'.",
        }
    return {"found": True, **record}


def write_customer_memory(
    customer_name: str,
    fact: str,
    category: str = "preference",
    source: str = "conversation",
    store_path: Path = MEMORY_STORE_PATH,
) -> dict[str, Any]:
    """Store a new durable customer preference or operational fact after Never-Store Policy screening."""
    violation = _check_never_store_policy(f"{category} {fact}")
    if violation:
        _audit_event("write", customer_name, {"category": category, "fact": fact}, allowed=False, reason=violation)
        return {"saved": False, "error": violation}

    key = _normalize_customer_key(customer_name)
    store = _load_store(store_path)
    customers = store.setdefault("customers", {})
    record = customers.setdefault(
        key,
        {
            "customer_name": customer_name.strip(),
            "updated_at": _now_iso(),
            "facts": [],
        },
    )

    # Deduplicate identical facts
    for existing in record["facts"]:
        if existing["fact"].strip().lower() == fact.strip().lower():
            return {"saved": True, "deduplicated": True, "customer_name": record["customer_name"], "fact": existing}

    item = {
        "id": f"mem_{len(record['facts']) + 1:03d}",
        "category": category.strip() or "preference",
        "fact": fact.strip(),
        "source": source,
        "recorded_at": _now_iso(),
    }
    record["facts"].append(item)
    record["updated_at"] = _now_iso()
    _save_store(store, store_path)
    _audit_event("write", record["customer_name"], item, allowed=True, reason="Durable operational fact")
    return {"saved": True, "customer_name": record["customer_name"], "entry": item}


def update_customer_memory(
    customer_name: str,
    fact_id: str,
    new_fact: str,
    store_path: Path = MEMORY_STORE_PATH,
) -> dict[str, Any]:
    """Update an existing customer memory entry by fact_id after Never-Store Policy screening."""
    violation = _check_never_store_policy(new_fact)
    if violation:
        _audit_event("update", customer_name, {"fact_id": fact_id, "new_fact": new_fact}, allowed=False, reason=violation)
        return {"updated": False, "error": violation}

    key = _normalize_customer_key(customer_name)
    store = _load_store(store_path)
    record = store.get("customers", {}).get(key)
    if not record:
        return {"updated": False, "error": f"No memory record found for '{customer_name}'."}

    for item in record.get("facts", []):
        if item["id"] == fact_id:
            old_fact = item["fact"]
            item["fact"] = new_fact.strip()
            item["updated_at"] = _now_iso()
            record["updated_at"] = _now_iso()
            _save_store(store, store_path)
            _audit_event(
                "update",
                record["customer_name"],
                {"fact_id": fact_id, "old_fact": old_fact, "new_fact": item["fact"]},
                allowed=True,
                reason="Updated customer memory",
            )
            return {"updated": True, "customer_name": record["customer_name"], "entry": item}

    return {"updated": False, "error": f"Fact ID '{fact_id}' not found for '{customer_name}'."}


def get_memory_audit_log(limit: int = 20) -> list[dict[str, Any]]:
    if not MEMORY_AUDIT_PATH.exists():
        return []
    lines = MEMORY_AUDIT_PATH.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines[-limit:] if line.strip()]
