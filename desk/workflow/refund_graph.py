from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
from typing import Any

from desk.client import _get_client_and_model
from desk.rag import ask_with_rag
from desk.workflow.store import WorkflowStore, run_with_retry, utc_now_iso

ORDERS_DB_PATH = Path("data/meridian.db")
OUTBOX_DIR = Path("outbox")

AUTO_APPROVE_LIMIT_INR = 5_000.0
MAX_REFUND_CEILING_INR = 25_000.0
USD_TO_INR_RATE = 84.0

STEP_ORDER = [
    "classify_request",
    "fetch_order",
    "parallel_checks",
    "compute_and_route",
    "human_approval_gate",
    "execute_refund",
    "draft_and_notify",
]


def _call_llm_json(
    system_prompt: str,
    user_prompt: str,
    model_id: str | None = None,
) -> tuple[dict[str, Any], dict[str, int]]:
    client, resolved_model = _get_client_and_model(model_id)
    resp = client.converse(
        modelId=resolved_model,
        system=[{"text": system_prompt}],
        messages=[{"role": "user", "content": [{"text": user_prompt}]}],
        inferenceConfig={"maxTokens": 1200},
    )
    text_parts = [
        b["text"] for b in resp["output"]["message"]["content"] if "text" in b
    ]
    raw = "\n".join(text_parts).strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", raw, flags=re.DOTALL)
    json_str = fence_match.group(1) if fence_match else raw
    parsed = json.loads(json_str)
    usage = resp.get("usage", {})
    return parsed, {
        "input_tokens": int(usage.get("inputTokens", 0)),
        "output_tokens": int(usage.get("outputTokens", 0)),
    }


def _step_classify_request(state: dict[str, Any], model_id: str | None = None) -> dict[str, Any]:
    """Step 1 (Prompt Chaining): Extract structured refund intent from raw customer/operator request."""
    custom_prompt = state.get("custom_classify_prompt")
    sys_prompt = custom_prompt or (
        "You are a refund intake classifier for Meridian Supply Co. "
        "Extract structured fields from the refund request and return ONLY valid JSON with keys:\n"
        '{"is_refund_request": bool, "order_id": string|null, "customer_name": string|null, '
        '"requested_amount_inr": number, "reason": string, "urgency": "low"|"medium"|"high"}\n'
        "If an amount is given in USD, convert to INR using 1 USD = 84 INR. Never invent an order_id."
    )
    parsed, usage = _call_llm_json(sys_prompt, f"Request:\n{state['request_text']}", model_id=model_id)
    state["classification"] = parsed
    state["token_usage"]["input_tokens"] += usage["input_tokens"]
    state["token_usage"]["output_tokens"] += usage["output_tokens"]
    return state


def _step_fetch_order(state: dict[str, Any], db_path: Path = ORDERS_DB_PATH) -> dict[str, Any]:
    """Step 2 (Prompt Chaining): Deterministically look up order & line items from SQLite."""
    cls = state.get("classification", {})
    order_id = (cls.get("order_id") or "").strip().upper()
    if not order_id or not db_path.exists():
        state["order"] = {"found": False, "order_id": order_id or None}
        return state

    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,)).fetchone()
        if row is None:
            state["order"] = {"found": False, "order_id": order_id}
            return state
        items = conn.execute(
            """
            SELECT oi.sku, oi.qty, oi.unit_price_usd, ci.name
            FROM order_items oi
            LEFT JOIN catalog_inventory ci ON oi.sku = ci.sku
            WHERE oi.order_id = ?
            """,
            (order_id,),
        ).fetchall()
        item_list = [dict(i) for i in items]
        total_usd = sum(float(i["qty"]) * float(i["unit_price_usd"]) for i in item_list)
        order_dict = dict(row)
        order_dict["found"] = True
        order_dict["items"] = item_list
        order_dict["total_usd"] = round(total_usd, 2)
        order_dict["total_inr"] = round(total_usd * USD_TO_INR_RATE, 2)
        state["order"] = order_dict
    finally:
        conn.close()
    return state


def _run_policy_check(state: dict[str, Any], model_id: str | None = None) -> dict[str, Any]:
    cls = state.get("classification", {})
    order = state.get("order", {})
    query = (
        f"What is Meridian's refund, return, and shipping delay compensation policy for "
        f"order status '{order.get('status', 'unknown')}' with reason '{cls.get('reason', '')}'?"
    )
    rag_res = ask_with_rag(query, model_id=model_id)
    return {
        "policy_answer": rag_res.get("answer", ""),
        "citations": rag_res.get("citations", []),
        "input_tokens": int(rag_res.get("input_tokens", 0)),
        "output_tokens": int(rag_res.get("output_tokens", 0)),
    }


def _run_fraud_check(state: dict[str, Any], db_path: Path = ORDERS_DB_PATH) -> dict[str, Any]:
    cls = state.get("classification", {})
    order = state.get("order", {})
    req_amt = float(cls.get("requested_amount_inr") or 0.0)
    order_inr = float(order.get("total_inr") or 0.0)

    flags: list[str] = []
    if not order.get("found"):
        flags.append("ORDER_NOT_FOUND")
    if order_inr > 0 and req_amt > order_inr:
        flags.append(f"REQUEST_EXCEEDS_ORDER_VALUE (₹{req_amt:,.2f} > ₹{order_inr:,.2f})")
    if "test" in (cls.get("reason") or "").lower() and req_amt > 10_000:
        flags.append("SUSPICIOUS_HIGH_VALUE_TEST_CLAIM")

    prior_refunds = 0
    wf_db = Path("data/workflows.db")
    if wf_db.exists() and order.get("order_id"):
        conn = sqlite3.connect(str(wf_db))
        try:
            rows = conn.execute(
                "SELECT idempotency_key FROM idempotency_ledger WHERE idempotency_key LIKE ?",
                (f"refund:%:{order['order_id']}:execute_refund",),
            ).fetchall()
            prior_refunds = len(rows)
        finally:
            conn.close()
    if prior_refunds > 0:
        flags.append(f"PRIOR_REFUND_EXISTS ({prior_refunds})")

    return {
        "passed": len(flags) == 0,
        "risk_score": min(100, len(flags) * 50),
        "flags": flags,
    }


def _step_parallel_checks(state: dict[str, Any], model_id: str | None = None) -> dict[str, Any]:
    """Step 3 (Parallelisation): Run Policy RAG check and Fraud check concurrently."""
    with ThreadPoolExecutor(max_workers=2) as pool:
        fut_policy = pool.submit(_run_policy_check, state, model_id)
        fut_fraud = pool.submit(_run_fraud_check, state)
        policy_res = fut_policy.result()
        fraud_res = fut_fraud.result()

    state["policy_check"] = {
        "answer": policy_res["policy_answer"],
        "citations": policy_res["citations"],
    }
    state["fraud_check"] = fraud_res
    state["token_usage"]["input_tokens"] += policy_res["input_tokens"]
    state["token_usage"]["output_tokens"] += policy_res["output_tokens"]
    return state


def _step_compute_and_route(state: dict[str, Any]) -> dict[str, Any]:
    """Step 4 (Routing): Compute eligible refund amount and route deterministically."""
    cls = state.get("classification", {})
    order = state.get("order", {})
    fraud = state.get("fraud_check", {})
    req_amt = round(float(cls.get("requested_amount_inr") or 0.0), 2)

    if not cls.get("is_refund_request") or not order.get("found"):
        state["routing"] = {
            "decision": "REJECT",
            "approved_amount_inr": 0.0,
            "reason": "Order not found or request is not a valid refund claim.",
        }
        return state

    if not fraud.get("passed", False):
        state["routing"] = {
            "decision": "REJECT",
            "approved_amount_inr": 0.0,
            "reason": f"Failed fraud/eligibility check: {', '.join(fraud.get('flags', []))}",
        }
        return state

    if req_amt <= 0 or req_amt > MAX_REFUND_CEILING_INR:
        state["routing"] = {
            "decision": "REJECT",
            "approved_amount_inr": 0.0,
            "reason": f"Requested amount ₹{req_amt:,.2f} outside policy ceiling (₹1 – ₹{MAX_REFUND_CEILING_INR:,.2f}).",
        }
        return state

    if req_amt <= AUTO_APPROVE_LIMIT_INR:
        state["routing"] = {
            "decision": "AUTO_APPROVE",
            "approved_amount_inr": req_amt,
            "reason": f"Eligible refund ₹{req_amt:,.2f} is within auto-approval threshold (<= ₹{AUTO_APPROVE_LIMIT_INR:,.2f}).",
        }
    else:
        state["routing"] = {
            "decision": "HUMAN_APPROVAL",
            "approved_amount_inr": req_amt,
            "reason": f"Eligible refund ₹{req_amt:,.2f} exceeds ₹{AUTO_APPROVE_LIMIT_INR:,.2f} and requires manager approval.",
        }
    return state


def _step_execute_refund(store: WorkflowStore, run_id: str, state: dict[str, Any]) -> dict[str, Any]:
    """Step 6 (Idempotent Side Effect): Execute mock refund at most once via idempotency_ledger."""
    order_id = state["order"]["order_id"]
    idem_key = f"refund:{run_id}:{order_id}:execute_refund"
    existing = store.get_idempotent(idem_key)
    if existing is not None:
        state["refund_execution"] = {**existing, "idempotent_replay": True}
        store.record_event(run_id, "execute_refund", "IDEMPOTENCY_HIT", {"idempotency_key": idem_key})
        return state

    amount = float(state["routing"]["approved_amount_inr"])
    tx_result = {
        "status": "REFUND_EXECUTED",
        "transaction_id": f"TXN-{run_id[-6:].upper()}-{order_id}",
        "order_id": order_id,
        "amount_inr": amount,
        "executed_at": utc_now_iso(),
        "idempotency_key": idem_key,
        "idempotent_replay": False,
    }
    store.record_idempotent(idem_key, run_id, "execute_refund", tx_result)
    state["refund_execution"] = tx_result
    return state


def _step_draft_and_notify(
    store: WorkflowStore,
    run_id: str,
    state: dict[str, Any],
    model_id: str | None = None,
) -> dict[str, Any]:
    """Step 7 (Evaluator-Optimiser + Idempotent Outbox): Draft, critique, revise (max 2 rounds), and save email."""
    order = state.get("order", {})
    order_id = order.get("order_id") or "UNKNOWN"
    idem_key = f"notify:{run_id}:{order_id}:outbox_email"
    existing = store.get_idempotent(idem_key)
    if existing is not None:
        state["notification"] = {**existing, "idempotent_replay": True}
        store.record_event(run_id, "draft_and_notify", "IDEMPOTENCY_HIT", {"idempotency_key": idem_key})
        return state

    routing = state["routing"]
    decision = routing["decision"]
    approved_amt = float(routing.get("approved_amount_inr", 0.0))
    customer = order.get("customer_name") or state["classification"].get("customer_name") or "Customer"
    policy_summary = state.get("policy_check", {}).get("answer", "not in the documents")
    tx_id = state.get("refund_execution", {}).get("transaction_id", "N/A")

    drafter_sys = (
        "You are a customer operations specialist at Meridian Supply Co. "
        "Draft a clear, polite customer email about a refund decision. Return ONLY valid JSON:\n"
        '{"subject": string, "body": string}\n'
        "Rules: Use the exact order_id, exact approved INR amount (if approved), transaction ID (if approved), "
        "and cite policy bracket tags like [returns.md#sec-1] if present in the policy notes."
    )
    critic_sys = (
        "You are a strict QA compliance reviewer for Meridian Supply Co. customer emails. "
        "Evaluate the email draft against the facts. Return ONLY valid JSON:\n"
        '{"score": int (1-10), "needs_revision": bool, "critique": string}\n'
        "Check: (1) Exact order_id present, (2) Exact INR amount matches approved_amount_inr, "
        "(3) Clear explanation of approval or rejection, (4) Professional tone with no hallucinated promises."
    )

    critique_feedback = ""
    draft: dict[str, str] = {"subject": "", "body": ""}
    revisions: list[dict[str, Any]] = []

    for round_idx in range(1, 3):
        user_msg = (
            f"Customer: {customer}\n"
            f"Order ID: {order_id}\n"
            f"Decision: {decision}\n"
            f"Approved Amount (INR): ₹{approved_amt:,.2f}\n"
            f"Reason: {routing.get('reason', '')}\n"
            f"Transaction ID: {tx_id}\n"
            f"Policy Notes: {policy_summary}\n"
        )
        if critique_feedback:
            user_msg += f"\nPrevious Draft:\n{json.dumps(draft)}\nReviewer Critique to Fix:\n{critique_feedback}\n"

        draft, u1 = _call_llm_json(drafter_sys, user_msg, model_id=model_id)
        state["token_usage"]["input_tokens"] += u1["input_tokens"]
        state["token_usage"]["output_tokens"] += u1["output_tokens"]

        eval_prompt = (
            f"Facts:\nOrder ID={order_id}, Decision={decision}, Approved INR=₹{approved_amt:,.2f}, "
            f"Transaction ID={tx_id}, Reason={routing.get('reason', '')}\n\n"
            f"Draft Email:\n{json.dumps(draft)}"
        )
        review, u2 = _call_llm_json(critic_sys, eval_prompt, model_id=model_id)
        state["token_usage"]["input_tokens"] += u2["input_tokens"]
        state["token_usage"]["output_tokens"] += u2["output_tokens"]

        revisions.append(
            {
                "round": round_idx,
                "score": review.get("score"),
                "needs_revision": review.get("needs_revision"),
                "critique": review.get("critique"),
            }
        )
        store.record_event(
            run_id,
            "draft_and_notify",
            "EVALUATOR_ROUND",
            {"round": round_idx, "score": review.get("score"), "needs_revision": review.get("needs_revision")},
        )
        if not review.get("needs_revision", False) and int(review.get("score", 10)) >= 8:
            break
        critique_feedback = str(review.get("critique", "Improve clarity and verify exact figures."))

    OUTBOX_DIR.mkdir(parents=True, exist_ok=True)
    ts_slug = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_path = OUTBOX_DIR / f"{ts_slug}_{run_id}_{order_id.lower()}_refund.md"
    out_path.write_text(
        f"To: {customer}\n"
        f"Subject: {draft.get('subject', f'Update on Refund Request for {order_id}')}\n"
        f"Status: DRAFT (NOT SENT)\n"
        f"Workflow Run: {run_id}\n\n"
        f"{draft.get('body', '')}\n",
        encoding="utf-8",
    )

    notif_res = {
        "status": "EMAIL_DRAFTED",
        "outbox_path": str(out_path),
        "subject": draft.get("subject", ""),
        "evaluator_rounds": revisions,
        "idempotency_key": idem_key,
        "idempotent_replay": False,
    }
    store.record_idempotent(idem_key, run_id, "draft_and_notify", notif_res)
    state["notification"] = notif_res
    return state


def run_refund_workflow(
    run_id: str,
    store: WorkflowStore | None = None,
    model_id: str | None = None,
) -> dict[str, Any]:
    """Advances a durable refund workflow run deterministically until COMPLETED, REJECTED, or PAUSED_APPROVAL."""
    store = store or WorkflowStore()
    run = store.get_run(run_id)
    state = run["state"]
    step = run["current_step"]

    if run["status"] in {"COMPLETED", "REJECTED", "PAUSED_APPROVAL"}:
        return run

    if step == "classify_request":
        state = run_with_retry(store, run_id, "classify_request", lambda: _step_classify_request(state, model_id))
        store.checkpoint(
            run_id,
            "classify_request",
            "fetch_order",
            "RUNNING",
            state,
            details={"classification": state["classification"]},
        )
        step = "fetch_order"

    if step == "fetch_order":
        state = run_with_retry(store, run_id, "fetch_order", lambda: _step_fetch_order(state))
        store.checkpoint(
            run_id,
            "fetch_order",
            "parallel_checks",
            "RUNNING",
            state,
            details={"found": state["order"].get("found"), "order_id": state["order"].get("order_id")},
        )
        step = "parallel_checks"

    if step == "parallel_checks":
        state = run_with_retry(store, run_id, "parallel_checks", lambda: _step_parallel_checks(state, model_id))
        store.checkpoint(
            run_id,
            "parallel_checks",
            "compute_and_route",
            "RUNNING",
            state,
            details={
                "fraud_passed": state["fraud_check"]["passed"],
                "citations": state["policy_check"]["citations"],
            },
        )
        step = "compute_and_route"

    if step == "compute_and_route":
        state = _step_compute_and_route(state)
        decision = state["routing"]["decision"]
        if decision == "HUMAN_APPROVAL":
            now = utc_now_iso()
            store.checkpoint(
                run_id,
                "compute_and_route",
                "human_approval_gate",
                "PAUSED_APPROVAL",
                state,
                event="PAUSED_FOR_HUMAN_APPROVAL",
                details=state["routing"],
                paused_at=now,
            )
            return store.get_run(run_id)
        elif decision == "REJECT":
            store.checkpoint(
                run_id,
                "compute_and_route",
                "draft_and_notify",
                "RUNNING",
                state,
                event="ROUTED_REJECT",
                details=state["routing"],
            )
            step = "draft_and_notify"
        else:
            store.checkpoint(
                run_id,
                "compute_and_route",
                "execute_refund",
                "RUNNING",
                state,
                event="ROUTED_AUTO_APPROVE",
                details=state["routing"],
            )
            step = "execute_refund"

    if step == "execute_refund":
        state = run_with_retry(store, run_id, "execute_refund", lambda: _step_execute_refund(store, run_id, state))
        store.checkpoint(
            run_id,
            "execute_refund",
            "draft_and_notify",
            "RUNNING",
            state,
            event="REFUND_EXECUTED",
            details=state["refund_execution"],
        )
        step = "draft_and_notify"

    if step == "draft_and_notify":
        state = run_with_retry(
            store, run_id, "draft_and_notify", lambda: _step_draft_and_notify(store, run_id, state, model_id)
        )
        final_status = "REJECTED" if state["routing"]["decision"] == "REJECT" else "COMPLETED"
        store.checkpoint(
            run_id,
            "draft_and_notify",
            "DONE",
            final_status,
            state,
            event=f"WORKFLOW_{final_status}",
            details={"outbox_path": state["notification"]["outbox_path"]},
        )

    return store.get_run(run_id)


def start_refund_workflow(
    request_text: str,
    store: WorkflowStore | None = None,
    model_id: str | None = None,
) -> dict[str, Any]:
    store = store or WorkflowStore()
    initial_state: dict[str, Any] = {
        "request_text": request_text,
        "token_usage": {"input_tokens": 0, "output_tokens": 0},
    }
    run_id = store.create_run("refund_workflow", "classify_request", initial_state)
    return run_refund_workflow(run_id, store=store, model_id=model_id)


def apply_human_decision(
    run_id: str,
    action: str,
    edited_amount_inr: float | None = None,
    approver: str = "Operations Manager",
    reason: str = "",
    store: WorkflowStore | None = None,
    model_id: str | None = None,
) -> dict[str, Any]:
    """Resumes a PAUSED_APPROVAL workflow with approve, reject, or an edited refund amount."""
    store = store or WorkflowStore()
    run = store.get_run(run_id)
    if run["status"] != "PAUSED_APPROVAL":
        raise ValueError(f"Run '{run_id}' is in status '{run['status']}', not PAUSED_APPROVAL.")

    state = run["state"]
    act = action.strip().lower()
    if act == "approve":
        original_amt = float(state["routing"]["approved_amount_inr"])
        final_amt = round(float(edited_amount_inr), 2) if edited_amount_inr is not None else original_amt
        if final_amt <= 0 or final_amt > MAX_REFUND_CEILING_INR:
            raise ValueError(f"Edited amount ₹{final_amt:,.2f} must be between ₹1 and ₹{MAX_REFUND_CEILING_INR:,.2f}.")
        state["routing"]["decision"] = "HUMAN_APPROVED"
        state["routing"]["approved_amount_inr"] = final_amt
        state["routing"]["approver"] = approver
        if edited_amount_inr is not None and final_amt != original_amt:
            state["routing"]["reason"] = (
                f"Manager ({approver}) approved with edited amount ₹{final_amt:,.2f} "
                f"(adjusted from ₹{original_amt:,.2f}). {reason}".strip()
            )
        else:
            state["routing"]["reason"] = f"Manager ({approver}) approved ₹{final_amt:,.2f}. {reason}".strip()

        store.checkpoint(
            run_id,
            "human_approval_gate",
            "execute_refund",
            "RUNNING",
            state,
            event="HUMAN_APPROVED",
            details={
                "approver": approver,
                "original_amount_inr": original_amt,
                "approved_amount_inr": final_amt,
                "edited": final_amt != original_amt,
            },
        )
    elif act == "reject":
        state["routing"]["decision"] = "REJECT"
        state["routing"]["approved_amount_inr"] = 0.0
        state["routing"]["approver"] = approver
        state["routing"]["reason"] = f"Rejected by {approver}: {reason or 'Policy/manager decline.'}"
        store.checkpoint(
            run_id,
            "human_approval_gate",
            "draft_and_notify",
            "RUNNING",
            state,
            event="HUMAN_REJECTED",
            details={"approver": approver, "reason": state["routing"]["reason"]},
        )
    else:
        raise ValueError(f"Unsupported human action '{action}'. Use 'approve' or 'reject'.")

    return run_refund_workflow(run_id, store=store, model_id=model_id)


def replay_workflow_from_step(
    run_id: str,
    from_step: str,
    custom_classify_prompt: str | None = None,
    store: WorkflowStore | None = None,
    model_id: str | None = None,
) -> dict[str, Any]:
    """STRETCH: Replays an existing workflow run from a checkpoint step with an updated prompt."""
    store = store or WorkflowStore()
    if from_step not in STEP_ORDER:
        raise ValueError(f"Invalid step '{from_step}'. Valid steps: {STEP_ORDER}")
    run = store.get_run(run_id)
    state = run["state"]
    if custom_classify_prompt:
        state["custom_classify_prompt"] = custom_classify_prompt
    store.checkpoint(
        run_id,
        run["current_step"],
        from_step,
        "RUNNING",
        state,
        event="REPLAY_FROM_CHECKPOINT",
        details={"from_step": from_step, "custom_prompt_applied": bool(custom_classify_prompt)},
    )
    return run_refund_workflow(run_id, store=store, model_id=model_id)
