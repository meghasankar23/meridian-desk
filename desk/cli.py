import argparse
from desk.client import ask_once


def main():
    parser = argparse.ArgumentParser(prog="desk", description="Desk CLI - Customer operations assistant for Meridian Supply Co.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    # 'ask' subcommand
    ask_parser = subparsers.add_parser("ask", help="Ask Desk a single question")
    ask_parser.add_argument("question", help="The question to ask")
    ask_parser.add_argument("--model", default=None, help="Override Bedrock model ID")
    ask_parser.add_argument("--temperature", type=float, default=None, help="Sampling temperature")

    args = parser.parse_args()

    if args.command == "ask":
        result = ask_once(question=args.question, model_id=args.model, temperature=args.temperature)
        print(result["answer"])
        print(
            f"\n[Tokens: {result['input_tokens']} in / {result['output_tokens']} out | "
            f"Latency: {result['latency']:.2f}s | Est. Cost: ${result['cost']:.6f}]"
        )


if __name__ == "__main__":
    main()
