import argparse
import json
from pathlib import Path
import sys
from desk.client import ask_once, stream_chat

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


if __name__ == "__main__":
    main()