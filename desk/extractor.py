import copy
import json
import time
from botocore.exceptions import (
    ClientError,
    ConnectTimeoutError,
    EndpointConnectionError,
    ReadTimeoutError,
)
from pydantic import ValidationError
from desk.client import RETRYABLE_ERROR_CODES, _get_client_and_model
from desk.schemas import OrderRequest

EXTRACTION_SYSTEM_PROMPT = [
    {
        "text": (
            "You are an order-extraction engine for Meridian Supply Co., a B2B industrial distributor. "
            "Extract structured order/request data from customer emails strictly according to the provided JSON schema. "
            "Rules:\n"
            "1. Only include a SKU if an explicit SKU/part code appears in the email; otherwise set sku to null.\n"
            "2. Capture multi-intent emails by setting primary_intent to the main request and listing additional intents in secondary_intents.\n"
            "3. Never invent quantities, dates, or product details not present in the email."
        )
    }
]


UNSUPPORTED_SCHEMA_KEYS = {"exclusiveMinimum", "exclusiveMaximum", "minimum", "maximum"}


def _prepare_bedrock_schema(node: dict) -> dict:
    """Recursively enforce additionalProperties=False and strip unsupported JSON Schema keywords."""
    if isinstance(node, dict):
        for key in list(node.keys()):
            if key in UNSUPPORTED_SCHEMA_KEYS:
                del node[key]
        if node.get("type") == "object" or "properties" in node:
            node["additionalProperties"] = False
        for value in node.values():
            if isinstance(value, dict):
                _prepare_bedrock_schema(value)
            elif isinstance(value, list):
                for item in value:
                    if isinstance(item, dict):
                        _prepare_bedrock_schema(item)
    return node


def get_order_request_json_schema() -> str:
    raw_schema = copy.deepcopy(OrderRequest.model_json_schema())
    strict_schema = _prepare_bedrock_schema(raw_schema)
    return json.dumps(strict_schema)


def _call_bedrock_json(
    client,
    model_id: str,
    messages: list[dict],
    schema_str: str,
) -> tuple[str, int, int]:
    """Call Bedrock converse with JSON schema structured output and 3-attempt transient retry."""
    for attempt in range(3):
        try:
            response = client.converse(
                modelId=model_id,
                system=EXTRACTION_SYSTEM_PROMPT,
                messages=messages,
                inferenceConfig={"maxTokens": 2048},
                outputConfig={
                    "textFormat": {
                        "type": "json_schema",
                        "structure": {
                            "jsonSchema": {
                                "schema": schema_str,
                                "name": "order_request",
                            }
                        },
                    }
                },
            )
            content_blocks = response["output"]["message"]["content"]
            raw_text = "".join(block.get("text", "") for block in content_blocks)
            usage = response["usage"]
            return raw_text, usage["inputTokens"], usage["outputTokens"]
        except (EndpointConnectionError, ConnectTimeoutError, ReadTimeoutError) as e:
            if attempt < 2:
                time.sleep(2**attempt)
                continue
            raise RuntimeError(f"Bedrock connection failed after 3 attempts: {e}") from e
        except ClientError as e:
            error_code = e.response.get("Error", {}).get("Code", "")
            if error_code in RETRYABLE_ERROR_CODES and attempt < 2:
                time.sleep(2**attempt)
                continue
            raise RuntimeError(
                f"Bedrock API error ({error_code}) after {attempt + 1} attempt(s): {e}"
            ) from e
    raise RuntimeError("Unexpected retry exit")


def extract_email(
    email: dict,
    model_id: str | None = None,
    max_repairs: int = 2,
) -> dict:
    """Extract and validate an OrderRequest from an email dict with up to `max_repairs` retries."""
    client, resolved_model_id = _get_client_and_model(model_id)
    schema_str = get_order_request_json_schema()

    email_prompt = (
        f"Email ID: {email.get('id', 'unknown')}\n"
        f"From: {email.get('sender', 'unknown')}\n"
        f"Subject: {email.get('subject', '')}\n\n"
        f"Body:\n{email.get('body', '')}"
    )
    messages = [{"role": "user", "content": [{"text": email_prompt}]}]

    total_in = 0
    total_out = 0
    last_error = ""
    start = time.perf_counter()

    for repair_attempt in range(max_repairs + 1):
        raw_text, in_tok, out_tok = _call_bedrock_json(
            client=client,
            model_id=resolved_model_id,
            messages=messages,
            schema_str=schema_str,
        )
        total_in += in_tok
        total_out += out_tok

        try:
            parsed_json = json.loads(raw_text)
            validated = OrderRequest.model_validate(parsed_json)
            latency = time.perf_counter() - start
            cost = (total_in * 2.00 / 1_000_000) + (total_out * 10.00 / 1_000_000)
            return {
                "status": "valid",
                "email_id": email.get("id"),
                "repairs_used": repair_attempt,
                "data": validated.model_dump(),
                "input_tokens": total_in,
                "output_tokens": total_out,
                "latency": latency,
                "cost": cost,
            }
        except (json.JSONDecodeError, ValidationError) as err:
            last_error = str(err)
            if repair_attempt < max_repairs:
                # Feed the invalid output + exact validation error back for repair
                messages.append({"role": "assistant", "content": [{"text": raw_text}]})
                messages.append(
                    {
                        "role": "user",
                        "content": [
                            {
                                "text": (
                                    f"Your previous JSON output failed schema validation with this error:\n"
                                    f"{last_error}\n\n"
                                    f"Return a corrected JSON object that satisfies every rule."
                                )
                            }
                        ],
                    }
                )

    latency = time.perf_counter() - start
    cost = (total_in * 2.00 / 1_000_000) + (total_out * 10.00 / 1_000_000)
    return {
        "status": "needs_review",
        "email_id": email.get("id"),
        "repairs_used": max_repairs,
        "error": last_error,
        "input_tokens": total_in,
        "output_tokens": total_out,
        "latency": latency,
        "cost": cost,
    }