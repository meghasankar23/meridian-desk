import argparse
import json
from pathlib import Path
import sys
from desk.agent import run_agent
from desk.workflow.refund_graph import (
    apply_human_decision,
    replay_workflow_from_step,
    start_refund_workflow,
)
from desk.workflow.server import serve_approval_api
from desk.workflow.store import WorkflowStore, format_timeline
from desk.agent_tools import ask_with_tools_single_round
from desk.client import ask_once, stream_chat
from desk.extractor import extract_email
from desk.eval import evaluate_results
from desk.rag import (
    RAG_SYSTEM_PROMPT,
    ask_with_rag,
    ingest_policies,
    retrieve_chunks,
    rewrite_followup_query,
)

SESSIONS_DIR = Path("sessions")
MAX_HISTORY_TOKENS = 6000  # Sliding window budget (~24,000 chars)


def estimate_tokens(messages: list[dict]) -> int:
    total_chars = sum(
        len(block.get("text", ""))
        for msg in messages
        for block in msg.get("content", [])
    )
    return total_chars // 4


def trim_history(messages: list[dict], max_tokens: int = MAX_HISTORY_TOKENS) -> int:
    """Drop oldest (user, assistant) pairs after the pinned first turn when over budget."""
    dropped_turns = 0
    while estimate_tokens(messages) > max_tokens and len(messages) > 4:
        del messages[2:4]
        dropped_turns += 1
    return dropped_turns


def save_session(name: str, messages: list[dict], totals: dict) -> Path:
    SESSIONS_DIR.mkdir(exist_ok=True)
    safe_name = Path(name).name
    path = SESSIONS_DIR / f"{safe_name}.json"
    payload = {"messages": messages, "totals": totals}
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return path


def load_session(name: str) -> tuple[list[dict], dict]:
    safe_name = Path(name).name
    path = SESSIONS_DIR / f"{safe_name}.json"
    if not path.exists():
        raise FileNotFoundError(f"Session '{safe_name}' not found at {path}")
    payload = json.loads(path.read_text(encoding="utf-8"))
    return payload.get("messages", []), payload.get(
        "totals", {"input_tokens": 0, "output_tokens": 0, "cost": 0.0}
    )


def run_chat(
    model_id: str | None = None,
    use_rag: bool = False,
    debug: bool = False,
    min_effective_date: str | None = None,
) -> None:
    messages: list[dict] = []
    totals = {"input_tokens": 0, "output_tokens": 0, "cost": 0.0}

    mode_label = " [RAG Policy Mode]" if use_rag else ""
    print(f"Desk Chat (Meridian Supply Co.){mode_label}")
    print("Commands: /reset | /save <name> | /load <name> | exit\n")

    while True:
        try:
            user_input = input("You: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nExiting chat.")
            break

        if not user_input:
            continue
        if user_input.lower() in {"exit", "quit"}:
            print("Exiting chat.")
            break

        # Handle slash commands
        if user_input.startswith("/"):
            parts = user_input.split(maxsplit=1)
            cmd = parts[0].lower()
            arg = parts[1].strip() if len(parts) > 1 else ""

            if cmd == "/reset":
                messages.clear()
                totals = {"input_tokens": 0, "output_tokens": 0, "cost": 0.0}
                print("[Session reset]\n")
            elif cmd == "/save":
                if not arg:
                    print("Usage: /save <name>\n")
                else:
                    path = save_session(arg, messages, totals)
                    print(f"[Saved session to {path}]\n")
            elif cmd == "/load":
                if not arg:
                    print("Usage: /load <name>\n")
                else:
                    try:
                        messages, totals = load_session(arg)
                        print(f"[Loaded session '{arg}' ({len(messages) // 2} turns)]\n")
                    except FileNotFoundError as e:
                        print(f"[Error: {e}]\n")
            else:
                print(f"[Unknown command: {cmd}. Available: /reset, /save <name>, /load <name>]\n")
            continue

        # Store ONLY clean user question in history (prevents multi-turn chunk token bloat)
        messages.append({"role": "user", "content": [{"text": user_input}]})
        dropped = trim_history(messages)
        if dropped:
            print(f"[Window trimmed {dropped} oldest turn(s) to stay within token budget]")

        request_messages = list(messages)
        if use_rag:
            try:
                standalone_query = rewrite_followup_query(
                    question=user_input,
                    chat_history=messages[:-1],
                    model_id=model_id,
                )
                if debug and standalone_query != user_input:
                    print(f"[Rewritten Query] {standalone_query}")

                hits = retrieve_chunks(
                    question=standalone_query,
                    top_k=5,
                    min_effective_date=min_effective_date,
                    model_id=model_id,
                )
            except RuntimeError as e:
                messages.pop()
                print(f"[Error: {e}]\n")
                continue

            if debug:
                print("=== Retrieved Chunks (--debug) ===")
                for rank, h in enumerate(hits, start=1):
                    eff = h["metadata"].get("effective_date", "?")
                    preview = h["text"].replace("\n", " ")[:90]
                    print(f"  {rank}. [{h['id']}] score={h['similarity']:.4f} (date={eff}) | {preview}...")
                print("==================================")

            ctx = "\n\n---\n\n".join(f"[{h['id']}]\n{h['text']}" for h in hits)
            augmented_prompt = f"CONTEXT CHUNKS:\n{ctx}\n\n---\n\nQUESTION: {user_input}"
            request_messages[-1] = {"role": "user", "content": [{"text": augmented_prompt}]}
            active_system = RAG_SYSTEM_PROMPT
        else:
            active_system = None

        # Stream assistant response
        print("Desk: ", end="", flush=True)
        try:
            result = stream_chat(
                messages=request_messages,
                model_id=model_id,
                system_prompt=active_system,
            )
        except RuntimeError as e:
            messages.pop()
            print(f"\n[Error: {e}]\n")
            continue

        messages.append({"role": "assistant", "content": [{"text": result["answer"]}]})

        totals["input_tokens"] += result["input_tokens"]
        totals["output_tokens"] += result["output_tokens"]
        totals["cost"] += result["cost"]

        print(
            f"[Turn: {result['input_tokens']} in / {result['output_tokens']} out | "
            f"Total: {totals['input_tokens']} in / {totals['output_tokens']} out | "
            f"Latency: {result['latency']:.2f}s | Session Cost: ${totals['cost']:.6f}]\n"
        )


def run_extract(
    input_path: Path,
    output_path: Path,
    review_path: Path,
    model_id: str | None = None,
) -> None:
    if not input_path.exists():
        print(f"Error: Input file not found: {input_path}", file=sys.stderr)
        sys.exit(1)

    emails = [
        json.loads(line)
        for line in input_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    valid_records = []
    review_records = []
    total_in = 0
    total_out = 0
    total_cost = 0.0
    total_latency = 0.0

    print(f"Extracting {len(emails)} emails from {input_path}...\n")

    for idx, email in enumerate(emails, start=1):
        res = extract_email(email=email, model_id=model_id)
        total_in += res["input_tokens"]
        total_out += res["output_tokens"]
        total_cost += res["cost"]
        total_latency += res["latency"]

        if res["status"] == "valid":
            record = {"email_id": res["email_id"], **res["data"]}
            valid_records.append(record)
            data = res["data"]
            intents = [data["primary_intent"]] + data["secondary_intents"]
            print(
                f"[{idx}/{len(emails)}] {res['email_id']} -> VALID | "
                f"intents={intents} | items={len(data['line_items'])} | "
                f"repairs={res['repairs_used']} | ${res['cost']:.5f}"
            )
        else:
            review_records.append(res)
            print(
                f"[{idx}/{len(emails)}] {res['email_id']} -> NEEDS_REVIEW | "
                f"repairs={res['repairs_used']} | error={res['error'][:80]}"
            )

    output_path.write_text(
        "\n".join(json.dumps(r) for r in valid_records) + ("\n" if valid_records else ""),
        encoding="utf-8",
    )
    review_path.write_text(
        "\n".join(json.dumps(r) for r in review_records) + ("\n" if review_records else ""),
        encoding="utf-8",
    )

    avg_cost = total_cost / len(emails) if emails else 0.0
    print("\n--- Batch Extraction Summary ---")
    print(f"Total emails:   {len(emails)}")
    print(f"Valid (JSON):   {len(valid_records)} -> {output_path}")
    print(f"Needs review:   {len(review_records)} -> {review_path}")
    print(f"Total tokens:   {total_in} in / {total_out} out")
    print(f"Total latency:  {total_latency:.2f}s")
    print(f"Total cost:     ${total_cost:.6f} (avg ${avg_cost:.6f}/email)")


def main():
    parser = argparse.ArgumentParser(
        prog="desk",
        description="Desk CLI - Customer operations assistant for Meridian Supply Co.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    # 'ingest' subcommand (Challenge 4)
    ingest_parser = subparsers.add_parser("ingest", help="Chunk, embed, and index policies/ into ChromaDB")
    ingest_parser.add_argument("--dir", type=Path, default=Path("policies"), help="Policy markdown directory")

    # 'ask' subcommand (Challenge 1 + Challenge 4 RAG)
    ask_parser = subparsers.add_parser("ask", help="Ask Desk a question grounded in policies/")
    ask_parser.add_argument("question", help="The question to ask")
    ask_parser.add_argument("--model", default=None, help="Override Bedrock model ID")
    ask_parser.add_argument("--temperature", type=float, default=None, help="Sampling temperature")
    ask_parser.add_argument("--min-date", type=str, default=None, help="Filter policies by YYYY-MM-DD effective date")
    ask_parser.add_argument("--debug", action="store_true", help="Print retrieved chunks and similarity scores")

    # 'chat' subcommand (Challenge 2 + Challenge 4 --rag)
    chat_parser = subparsers.add_parser("chat", help="Start an interactive conversation with Desk")
    chat_parser.add_argument("--model", default=None, help="Override Bedrock model ID")
    chat_parser.add_argument("--rag", action="store_true", help="Ground responses in policies/ via Naive RAG")
    chat_parser.add_argument("--min-date", type=str, default=None, help="Filter policies by YYYY-MM-DD effective date")
    chat_parser.add_argument("--debug", action="store_true", help="Print retrieved chunks in --rag chat mode")

    # 'tools' subcommand (Challenge 6)
    tools_parser = subparsers.add_parser("tools", help="Ask Desk using live single-round tools")
    tools_parser.add_argument("question", help="The question to ask")
    tools_parser.add_argument("--model", default=None, help="Override Bedrock model ID")
    tools_parser.add_argument("--debug", action="store_true", help="Print tool calls and outputs")

    # 'agent' subcommand (Challenge 7)
    agent_parser = subparsers.add_parser("agent", help="Run the multi-step autonomous agent loop")
    agent_parser.add_argument("goal", nargs="?", default="", help="Task or goal for the agent")
    agent_parser.add_argument("--model", default=None, help="Override Bedrock model ID")
    agent_parser.add_argument("--max-steps", type=int, default=12, help="Max tool-use steps (default: 12)")
    agent_parser.add_argument("--max-cost", type=float, default=0.25, help="Max USD spend budget (default: 0.25)")
    agent_parser.add_argument("--timeout", type=float, default=90.0, help="Wall-clock timeout in seconds (default: 90)")
    agent_parser.add_argument("--no-trace", action="store_true", help="Hide step-by-step trace")
    agent_parser.add_argument("--plan", action="store_true", help="Require todo-list planning first")
    agent_parser.add_argument("--mode", choices=["read-only", "ask-on-write", "auto"], default="ask-on-write", help="Permission mode")
    agent_parser.add_argument("--resume", default=None, help="Resume an interrupted session by session_id")

    # 'extract' subcommand (Challenge 3)
    extract_parser = subparsers.add_parser("extract", help="Batch-extract structured order JSON from emails")
    extract_parser.add_argument("--input", type=Path, default=Path("data/emails.jsonl"), help="Input JSONL file")
    extract_parser.add_argument("--output", type=Path, default=Path("results.jsonl"), help="Output valid JSONL file")
    extract_parser.add_argument("--review", type=Path, default=Path("needs_review.jsonl"), help="Failed records JSONL")
    extract_parser.add_argument("--model", default=None, help="Override Bedrock model ID")

    # 'eval' subcommand (Challenge 3)
    wf_parser = subparsers.add_parser("workflow", help="Durable human-in-the-loop refund workflows")
    wf_sub = wf_parser.add_subparsers(dest="wf_command", required=True)

    wf_start = wf_sub.add_parser("start", help="Start a durable refund workflow")
    wf_start.add_argument("request", help="Customer refund request text")
    wf_start.add_argument("--model", default=None, help="Bedrock model ID override")

    wf_status = wf_sub.add_parser("status", help="Inspect current workflow run state")
    wf_status.add_argument("run_id", help="Workflow run ID (wf_...)")

    wf_approve = wf_sub.add_parser("approve", help="Approve (and optionally edit amount) a paused workflow")
    wf_approve.add_argument("run_id", help="Workflow run ID (wf_...)")
    wf_approve.add_argument("--amount", type=float, default=None, help="Edited refund amount in INR")
    wf_approve.add_argument("--approver", default="Operations Manager", help="Approver name")
    wf_approve.add_argument("--reason", default="", help="Optional approval note")
    wf_approve.add_argument("--model", default=None, help="Bedrock model ID override")

    wf_reject = wf_sub.add_parser("reject", help="Reject a paused workflow")
    wf_reject.add_argument("run_id", help="Workflow run ID (wf_...)")
    wf_reject.add_argument("--approver", default="Operations Manager", help="Approver name")
    wf_reject.add_argument("--reason", default="Manager rejected request", help="Rejection reason")
    wf_reject.add_argument("--model", default=None, help="Bedrock model ID override")

    wf_tl = wf_sub.add_parser("timeline", help="Print chronological state-transition timeline")
    wf_tl.add_argument("run_id", help="Workflow run ID (wf_...)")

    wf_esc = wf_sub.add_parser("escalate", help="Escalate paused approvals older than N hours")
    wf_esc.add_argument("--hours", type=float, default=24.0, help="SLA timeout in hours (default: 24)")

    wf_rep = wf_sub.add_parser("replay", help="Replay a workflow from a checkpoint step")
    wf_rep.add_argument("run_id", help="Workflow run ID (wf_...)")
    wf_rep.add_argument("--from-step", default="classify_request", help="Step to replay from")
    wf_rep.add_argument("--prompt", default=None, help="Optional updated system prompt")
    wf_rep.add_argument("--model", default=None, help="Bedrock model ID override")

    wf_srv = wf_sub.add_parser("serve", help="Run lightweight HTTP approval webhook server")
    wf_srv.add_argument("--host", default="127.0.0.1")
    wf_srv.add_argument("--port", type=int, default=8780)

    eval_parser = subparsers.add_parser("eval", help="Evaluate extracted results against ground truth")
    eval_parser.add_argument("--results", type=Path, default=Path("results.jsonl"), help="Extracted results JSONL")
    eval_parser.add_argument("--truth", type=Path, default=Path("data/ground_truth.jsonl"),
                             help="Hand-labeled ground truth JSONL")

    args = parser.parse_args()

    if args.command == "ingest":
        try:
            stats = ingest_policies(policies_dir=args.dir)
        except FileNotFoundError as e:
            print(f"Error: {e}", file=sys.stderr)
            sys.exit(1)
        print(
            f"Ingested {stats['files_processed']} files -> "
            f"{stats['chunks_upserted']} chunks upserted (total in DB: {stats['total_in_db']})."
        )
    elif args.command == "ask":
        try:
            result = ask_with_rag(
                question=args.question,
                model_id=args.model,
                temperature=args.temperature,
                min_effective_date=getattr(args, "min_date", None),
            )
        except RuntimeError as e:
            print(f"Error: {e}", file=sys.stderr)
            sys.exit(1)

        if args.debug:
            print("=== Retrieved Chunks (--debug) ===")
            for rank, chunk in enumerate(result["chunks"], start=1):
                preview = chunk["text"].replace("\n", " ")[:120]
                print(f"  {rank}. [{chunk['id']}] similarity={chunk['similarity']:.4f} | {preview}...")
            print("==================================\n")

        print(result["answer"])
        print(
            f"\n[Tokens: {result['input_tokens']} in / {result['output_tokens']} out | "
            f"Latency: {result['latency']:.2f}s | Est. Cost: ${result['cost']:.6f}]"
        )
    elif args.command == "chat":
        run_chat(model_id=args.model, use_rag=args.rag, debug=args.debug, min_effective_date=getattr(args, "min_date", None))
    elif args.command == "tools":
        try:
            res = ask_with_tools_single_round(
                question=args.question,
                model_id=args.model,
                debug=args.debug,
            )
        except RuntimeError as e:
            print(f"Error: {e}", file=sys.stderr)
            sys.exit(1)
        print(res["answer"])
        print(
            f"\n[Tools used: {len(res['tool_calls'])} | "
            f"Tokens: {res['input_tokens']} in / {res['output_tokens']} out | "
            f"Latency: {res['latency']:.2f}s | Cost: ${res['cost']:.6f}]"
        )
    elif args.command == "agent":
        try:
            res = run_agent(
                goal=args.goal,
                model_id=args.model,
                max_steps=args.max_steps,
                max_cost_usd=args.max_cost,
                timeout_seconds=args.timeout,
                trace=not args.no_trace,
                plan_first=args.plan,
                permission_mode=args.mode,
                resume_session_id=args.resume,
            )
        except RuntimeError as e:
            print(f"Error: {e}", file=sys.stderr)
            sys.exit(1)
        print(res["answer"])
        print(
            f"\n[Steps: {res['steps']} | "
            f"Tokens: {res['input_tokens']} in / {res['output_tokens']} out | "
            f"Latency: {res['latency']:.2f}s | Cost: ${res['cost']:.6f}]"
        )
    elif args.command == "extract":
        run_extract(
            input_path=args.input,
            output_path=args.output,
            review_path=args.review,
            model_id=args.model,
        )
    elif args.command == "workflow":
        store = WorkflowStore()
        if args.wf_command == "start":
            res = start_refund_workflow(args.request, store=store, model_id=args.model)
            st = res["state"]
            print(f"[Workflow] run_id={res['run_id']} | status={res['status']} | step={res['current_step']}")
            print(f"Routing  : {st.get('routing', {})}")
            if res["status"] == "PAUSED_APPROVAL":
                print(
                    f"Paused for human approval. Process exited cleanly (no blocked terminal)."
                    f"Approve as-is : desk workflow approve {res['run_id']}"
                    f"Edit amount   : desk workflow approve {res['run_id']} --amount 5500"
                    f"Reject        : desk workflow reject {res['run_id']} --reason "
                )
            elif "notification" in st:
                print(f"Outbox   : {st['notification']['outbox_path']}")
                print(f"Eval     : {st['notification']['evaluator_rounds']}")
        elif args.wf_command == "status":
            res = store.get_run(args.run_id)
            print(f"run_id={res['run_id']} | status={res['status']} | step={res['current_step']} | escalated={bool(res['escalated'])}")
            print(f"routing={res['state'].get('routing')}")
            if "refund_execution" in res["state"]:
                print(f"refund={res['state']['refund_execution']}")
            if "notification" in res["state"]:
                print(f"notification={res['state']['notification']}")
        elif args.wf_command == "approve":
            res = apply_human_decision(
                run_id=args.run_id,
                action="approve",
                edited_amount_inr=args.amount,
                approver=args.approver,
                reason=args.reason,
                store=store,
                model_id=args.model,
            )
            st = res["state"]
            print(f"[Workflow RESUMED] run_id={res['run_id']} | status={res['status']}")
            print(f"Refund   : {st.get('refund_execution')}")
            print(f"Outbox   : {st.get('notification', {}).get('outbox_path')}")
            print(f"Eval     : {st.get('notification', {}).get('evaluator_rounds')}")
        elif args.wf_command == "reject":
            res = apply_human_decision(
                run_id=args.run_id,
                action="reject",
                approver=args.approver,
                reason=args.reason,
                store=store,
                model_id=args.model,
            )
            st = res["state"]
            print(f"[Workflow RESUMED] run_id={res['run_id']} | status={res['status']}")
            print(f"Outbox   : {st.get('notification', {}).get('outbox_path')}")
        elif args.wf_command == "timeline":
            print(format_timeline(store, args.run_id))
        elif args.wf_command == "escalate":
            esc = store.escalate_stale_approvals(timeout_hours=args.hours)
            print(f"Escalated {len(esc)} stale workflow(s): {esc}")
        elif args.wf_command == "replay":
            res = replay_workflow_from_step(
                run_id=args.run_id,
                from_step=args.from_step,
                custom_classify_prompt=args.prompt,
                store=store,
                model_id=args.model,
            )
            print(f"[Workflow REPLAYED] run_id={res['run_id']} | status={res['status']} | step={res['current_step']}")
        elif args.wf_command == "serve":
            serve_approval_api(host=args.host, port=args.port)
    elif args.command == "eval":
        evaluate_results(results_path=args.results, truth_path=args.truth)


if __name__ == "__main__":
    main()