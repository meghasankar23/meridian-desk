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

TOOL_SYSTEM_PROMPT = [
    {
        "text": (
            "You are Desk, the operations assistant for Meridian Supply Co. "
            "You have access to live tools for checking warehouse stock, looking up customer orders, "
            "searching the product catalog, running exact arithmetic calculations, and searching company policies.\n\n"
            "STRICT RULES:\n"
            "1. Never guess order statuses, stock quantities, catalog prices, or policy rules—always call the appropriate tool.\n"
            "2. Always use the `calculate` tool for any multiplication, bulk discount calculation, or total—never do mental math.\n"
            "3. When citing policy rules returned by `search_policies`, include inline citations like [pricing_and_catalog.md#sec-2].\n"
            "4. If a tool returns an error (such as an unknown order ID or SKU), explain clearly and politely what was not found."
        )
    }
]


def _converse_with_retry(
    client,
    model_id: str,
    messages: list[dict[str, Any]],
    tool_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "modelId": model_id,
        "system": TOOL_SYSTEM_PROMPT,
        "messages": messages,
        "inferenceConfig": {"maxTokens": 1024},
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


def ask_with_tools_single_round(
    question: str,
    model_id: str | None = None,
    debug: bool = False,
) -> dict[str, Any]:
    """
    Execute a single round of Bedrock tool calling:
    1. Send user request with tool definitions.
    2. If model emits 1..N toolUse blocks in one round, validate & execute all of them.
    3. Send toolResult blocks back to the model and generate the final response.
    """
    client, resolved_model_id = _get_client_and_model(model_id)
    messages: list[dict[str, Any]] = [{"role": "user", "content": [{"text": question}]}]

    total_in = 0
    total_out = 0
    tool_trace: list[dict[str, Any]] = []
    start = time.perf_counter()

    resp1 = _converse_with_retry(
        client=client,
        model_id=resolved_model_id,
        messages=messages,
        tool_config=BEDROCK_TOOL_CONFIG,
    )
    total_in += resp1["usage"]["inputTokens"]
    total_out += resp1["usage"]["outputTokens"]

    stop_reason = resp1.get("stopReason")
    assistant_msg = resp1["output"]["message"]
    messages.append(assistant_msg)

    if stop_reason != "tool_use":
        answer = "".join(b.get("text", "") for b in assistant_msg.get("content", []))
        latency = time.perf_counter() - start
        cost = (total_in * 2.00 / 1_000_000) + (total_out * 10.00 / 1_000_000)
        return {
            "answer": answer,
            "tool_calls": tool_trace,
            "input_tokens": total_in,
            "output_tokens": total_out,
            "latency": latency,
            "cost": cost,
            "truncated_multi_round": False,
        }

    tool_result_blocks: list[dict[str, Any]] = []
    for block in assistant_msg.get("content", []):
        if "toolUse" not in block:
            continue
        tu = block["toolUse"]
        tu_id = tu["toolUseId"]
        tu_name = tu["name"]
        tu_input = tu.get("input", {})

        status, result_payload = execute_tool(tu_name, tu_input)
        tool_trace.append(
            {
                "toolUseId": tu_id,
                "name": tu_name,
                "input": tu_input,
                "status": status,
                "output": result_payload,
            }
        )
        if debug:
            print(f"[Tool Call] {tu_name}({tu_input}) -> {status}: {result_payload}")

        tool_result_blocks.append(
            {
                "toolResult": {
                    "toolUseId": tu_id,
                    "content": [{"json": result_payload}],
                    "status": status,
                }
            }
        )

    messages.append({"role": "user", "content": tool_result_blocks})

    resp2 = _converse_with_retry(
        client=client,
        model_id=resolved_model_id,
        messages=messages,
        tool_config=BEDROCK_TOOL_CONFIG,
    )
    total_in += resp2["usage"]["inputTokens"]
    total_out += resp2["usage"]["outputTokens"]

    stop_reason_2 = resp2.get("stopReason")
    final_msg = resp2["output"]["message"]
    text_parts = [b.get("text", "") for b in final_msg.get("content", []) if "text" in b]
    truncated = stop_reason_2 == "tool_use"

    if truncated:
        pending_tools = [b["toolUse"]["name"] for b in final_msg.get("content", []) if "toolUse" in b]
        note = (
            f"\n\n[Single-Round Limit Reached: Model requested follow-up tool(s) {pending_tools} "
            f"which require a multi-step agent loop.]"
        )
        answer = ("".join(text_parts).strip() or "Partial progress after Round 1 tool calls.") + note
    else:
        answer = "".join(text_parts)

    latency = time.perf_counter() - start
    cost = (total_in * 2.00 / 1_000_000) + (total_out * 10.00 / 1_000_000)
    return {
        "answer": answer,
        "tool_calls": tool_trace,
        "input_tokens": total_in,
        "output_tokens": total_out,
        "latency": latency,
        "cost": cost,
        "truncated_multi_round": truncated,
    }
