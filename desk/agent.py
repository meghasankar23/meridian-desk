import json
import time
from typing import Any
from botocore.exceptions import (
    ClientError,
    ConnectTimeoutError,
    EndpointConnectionError,
    ReadTimeoutError,
)
from desk.client import RETRYABLE_ERROR_CODES, _get_client_and_model
from desk.tools import BEDROCK_TOOL_CONFIG, execute_tool

AGENT_SYSTEM_PROMPT = [
    {
        "text": (
            "You are Desk, an autonomous operations agent for Meridian Supply Co.\n"
            "You have access to tools for searching orders, looking up specific orders, checking warehouse stock, "
            "searching the product catalog, performing exact math calculations, searching company policy documents, "
            "and saving drafted emails to outbox/.\n\n"
            "OPERATING RULES:\n"
            "1. Break multi-step requests into logical tool calls. Inspect each tool result before deciding the next step.\n"
            "2. Never guess order IDs, SKUs, stock quantities, math results, or policy clauses—always verify via tools.\n"
            "3. Agentic RAG: When searching policies with `search_policies`, examine the returned chunks. If needed, refine your query at most once (max 2 policy searches total), then proceed using the closest applicable shipping/order policy clause.\n"
            "4. Always include inline policy citations like [shipping.md#sec-1] when referencing policy rules.\n"
            "5. Never repeat the exact same tool call with identical arguments.\n"
            "6. When asked to draft an email, save it using `draft_email` AND summarize what you saved in your final response."
        )
    }
]


def _converse_step(
    client,
    model_id: str,
    messages: list[dict[str, Any]],
    tool_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "modelId": model_id,
        "system": AGENT_SYSTEM_PROMPT,
        "messages": messages,
        "inferenceConfig": {"maxTokens": 1536},
    }
    if tool_config is not None:
        kwargs["toolConfig"] = tool_config

    for attempt in range(3):
        try:
            return client.converse(**kwargs)
        except (EndpointConnectionError, ConnectTimeoutError, ReadTimeoutError) as e:
            if attempt < 2:
                time.sleep(2**attempt)
                continue
            raise RuntimeError(f"Bedrock connection failed after 3 attempts: {e}") from e
        except ClientError as e:
            code = e.response.get("Error", {}).get("Code", "")
            if code in RETRYABLE_ERROR_CODES and attempt < 2:
                time.sleep(2**attempt)
                continue
            raise RuntimeError(f"Bedrock API error ({code}): {e}") from e
    raise RuntimeError("Unexpected retry exit")


def _synthesize_partial_report(
    client,
    model_id: str,
    messages: list[dict[str, Any]],
    stop_reason_note: str,
) -> tuple[str, int, int]:
    """Ask the model to summarize whatever progress it made before hitting a stop condition."""
    wrap_messages = list(messages)
    if wrap_messages and wrap_messages[-1]["role"] == "assistant":
        wrap_messages.pop()

    wrap_messages.append(
        {
            "role": "user",
            "content": [
                {
                    "text": (
                        f"STOP CONDITION TRIGGERED: {stop_reason_note}\n"
                        "Do not call any more tools. Clearly summarize everything you discovered so far "
                        "and explain what could not be completed before stopping."
                    )
                }
            ],
        }
    )
    resp = _converse_step(client=client, model_id=model_id, messages=wrap_messages, tool_config=BEDROCK_TOOL_CONFIG)
    usage = resp["usage"]
    text = "".join(b.get("text", "") for b in resp["output"]["message"].get("content", []))
    return text, usage["inputTokens"], usage["outputTokens"]


def run_agent(
    goal: str,
    model_id: str | None = None,
    max_steps: int = 8,
    max_cost_usd: float = 0.10,
    timeout_seconds: float = 45.0,
    trace: bool = True,
    plan_first: bool = False,
) -> dict[str, Any]:
    """
    Pure-Python multi-step agent loop with 4 stop conditions:
    1. max_steps
    2. max_cost_usd budget
    3. wall-clock timeout_seconds
    4. duplicate (tool_name, args) loop detector
    """
    client, resolved_model_id = _get_client_and_model(model_id)
    effective_goal = (
        f"FIRST call `manage_todo` to write a concise step-by-step plan before calling any data tools, "
        f"and update `manage_todo` before finishing.\n\nGOAL: {goal}"
        if plan_first else goal
    )
    messages: list[dict[str, Any]] = [{"role": "user", "content": [{"text": effective_goal}]}]

    seen_calls: set[tuple[str, str]] = set()
    step_traces: list[dict[str, Any]] = []
    total_in = 0
    total_out = 0
    start_time = time.perf_counter()
    halt_reason: str | None = None

    for step in range(1, max_steps + 1):
        elapsed = time.perf_counter() - start_time
        if elapsed > timeout_seconds:
            halt_reason = f"Wall-clock timeout exceeded ({elapsed:.1f}s > {timeout_seconds:.1f}s)"
            break

        current_cost = (total_in * 2.00 / 1_000_000) + (total_out * 10.00 / 1_000_000)
        if current_cost >= max_cost_usd:
            halt_reason = f"Cost budget exceeded (${current_cost:.6f} >= ${max_cost_usd:.6f})"
            break

        resp = _converse_step(
            client=client,
            model_id=resolved_model_id,
            messages=messages,
            tool_config=BEDROCK_TOOL_CONFIG,
        )
        step_in = resp["usage"]["inputTokens"]
        step_out = resp["usage"]["outputTokens"]
        total_in += step_in
        total_out += step_out
        step_cost = (step_in * 2.00 / 1_000_000) + (step_out * 10.00 / 1_000_000)
        cum_cost = (total_in * 2.00 / 1_000_000) + (total_out * 10.00 / 1_000_000)

        stop_reason = resp.get("stopReason")
        assistant_msg = resp["output"]["message"]
        messages.append(assistant_msg)

        if stop_reason != "tool_use":
            final_answer = "".join(b.get("text", "") for b in assistant_msg.get("content", []))
            if trace:
                print(
                    f"[Step {step}] FINISH (end_turn) | "
                    f"tokens={step_in} in / {step_out} out | total_cost=${cum_cost:.6f}\n"
                )
            return {
                "answer": final_answer,
                "steps": step,
                "halt_reason": None,
                "trace": step_traces,
                "input_tokens": total_in,
                "output_tokens": total_out,
                "latency": time.perf_counter() - start_time,
                "cost": cum_cost,
            }

        tool_result_blocks: list[dict[str, Any]] = []
        step_tools_summary: list[dict[str, Any]] = []

        for block in assistant_msg.get("content", []):
            if "toolUse" not in block:
                continue
            tu = block["toolUse"]
            tu_id = tu["toolUseId"]
            tu_name = tu["name"]
            tu_input = tu.get("input", {})

            canonical_args = json.dumps(tu_input, sort_keys=True) if isinstance(tu_input, dict) else str(tu_input)
            call_sig = (tu_name, canonical_args)

            if call_sig in seen_calls:
                status = "error"
                result_payload = {
                    "error": (
                        f"Duplicate tool call blocked: '{tu_name}' was already called with identical arguments "
                        f"{canonical_args}. Use the earlier result or choose a different tool/query."
                    )
                }
            else:
                seen_calls.add(call_sig)
                status, result_payload = execute_tool(tu_name, tu_input)

            result_chars = len(json.dumps(result_payload))
            step_tools_summary.append(
                {
                    "tool": tu_name,
                    "input": tu_input,
                    "status": status,
                    "result_chars": result_chars,
                }
            )
            if trace:
                print(
                    f"[Step {step}] {tu_name}({canonical_args}) -> {status} "
                    f"({result_chars} chars) | step_tokens={step_in} in / {step_out} out (${cum_cost:.6f} total)"
                )

            tool_result_blocks.append(
                {
                    "toolResult": {
                        "toolUseId": tu_id,
                        "content": [{"json": result_payload}],
                        "status": status,
                    }
                }
            )

        step_traces.append(
            {
                "step": step,
                "tools": step_tools_summary,
                "input_tokens": step_in,
                "output_tokens": step_out,
                "step_cost": round(step_cost, 6),
            }
        )
        messages.append({"role": "user", "content": tool_result_blocks})

        if cum_cost >= max_cost_usd:
            halt_reason = f"Cost budget exceeded (${cum_cost:.6f} >= ${max_cost_usd:.6f})"
            break
    else:
        halt_reason = f"Max steps reached ({max_steps} steps)"

    if trace:
        print(f"[HALTED] {halt_reason}\n")

    partial_summary, extra_in, extra_out = _synthesize_partial_report(
        client=client,
        model_id=resolved_model_id,
        messages=messages,
        stop_reason_note=halt_reason or "Stopped early",
    )
    total_in += extra_in
    total_out += extra_out
    final_cost = (total_in * 2.00 / 1_000_000) + (total_out * 10.00 / 1_000_000)

    return {
        "answer": f"[Agent Stopped: {halt_reason}]\n\n{partial_summary}",
        "steps": len(step_traces),
        "halt_reason": halt_reason,
        "trace": step_traces,
        "input_tokens": total_in,
        "output_tokens": total_out,
        "latency": time.perf_counter() - start_time,
        "cost": final_cost,
    }
