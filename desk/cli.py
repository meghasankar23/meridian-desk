import argparse
import json
from pathlib import Path
import sys
from desk.client import ask_once, stream_chat
from desk.extractor import extract_email
from desk.eval import evaluate_results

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
    # Keep messages[0:2] pinned (first user + first assistant exchange)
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


def run_chat(model_id: str | None = None) -> None:
    messages: list[dict] = []
    totals = {"input_tokens": 0, "output_tokens": 0, "cost": 0.0}

    print("Desk Chat (Meridian Supply Co.)")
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

        # Append user turn and enforce sliding window
        messages.append({"role": "user", "content": [{"text": user_input}]})
        dropped = trim_history(messages)
        if dropped:
            print(f"[Window trimmed {dropped} oldest turn(s) to stay within token budget]")

        # Stream assistant response
        print("Desk: ", end="", flush=True)
        try:
            result = stream_chat(messages=messages, model_id=model_id)
        except RuntimeError as e:
            messages.pop()  # Roll back failed user turn so history stays valid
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
    parser = argparse.ArgumentParser(prog="desk", description="Desk CLI - Customer operations assistant for Meridian Supply Co.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    # 'ask' subcommand (Challenge 1)
    ask_parser = subparsers.add_parser("ask", help="Ask Desk a single question")
    ask_parser.add_argument("question", help="The question to ask")
    ask_parser.add_argument("--model", default=None, help="Override Bedrock model ID")
    ask_parser.add_argument("--temperature", type=float, default=None, help="Sampling temperature")

    # 'chat' subcommand (Challenge 2)
    chat_parser = subparsers.add_parser("chat", help="Start an interactive conversation with Desk")
    chat_parser.add_argument("--model", default=None, help="Override Bedrock model ID")

    # 'extract' subcommand (Challenge 3)
    extract_parser = subparsers.add_parser("extract", help="Batch-extract structured order JSON from emails")
    extract_parser.add_argument("--input", type=Path, default=Path("data/emails.jsonl"), help="Input JSONL file")
    extract_parser.add_argument("--output", type=Path, default=Path("results.jsonl"), help="Output valid JSONL file")
    extract_parser.add_argument("--review", type=Path, default=Path("needs_review.jsonl"), help="Failed records JSONL")
    extract_parser.add_argument("--model", default=None, help="Override Bedrock model ID")

    # 'eval' subcommand (Challenge 3)
    eval_parser = subparsers.add_parser("eval", help="Evaluate extracted results against ground truth")
    eval_parser.add_argument("--results", type=Path, default=Path("results.jsonl"), help="Extracted results JSONL")
    eval_parser.add_argument("--truth", type=Path, default=Path("data/ground_truth.jsonl"),
                             help="Hand-labeled ground truth JSONL")

    args = parser.parse_args()

    if args.command == "ask":
        try:
            result = ask_once(question=args.question, model_id=args.model, temperature=args.temperature)
        except RuntimeError as e:
            print(f"Error: {e}", file=sys.stderr)
            sys.exit(1)
        print(result["answer"])
        print(
            f"\n[Tokens: {result['input_tokens']} in / {result['output_tokens']} out | "
            f"Latency: {result['latency']:.2f}s | Est. Cost: ${result['cost']:.6f}]"
        )
    elif args.command == "chat":
        run_chat(model_id=args.model)
    elif args.command == "extract":
        run_extract(
            input_path=args.input,
            output_path=args.output,
            review_path=args.review,
            model_id=args.model,
        )
    elif args.command == "eval":
        evaluate_results(results_path=args.results, truth_path=args.truth)


if __name__ == "__main__":
    main()